"""Manufacturing points of frozen stocks. All native audits here are geometric only."""
from copy import deepcopy
from fractions import Fraction
import json
from shutil import copytree

import pytest
import yaml

from didgeridoo_optimizer.geometry.assemblies import field_info
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_robust as robust
from didgeridoo_optimizer.pipeline import assembly_tolerances, play_grid_stock as stock, tolerance_audit as audit
from didgeridoo_optimizer.reporting import tolerance_audit as native
from didgeridoo_optimizer.tests.test_assembly_robust import AP, inputs


TUBES = ['pieces.inner.length', 'pieces.outer.length']
PREFIX = 'pieces.prefix.segments.bore.length'
BORE = 'pieces.body.segments.bore.length'
VARIANT = 'candidate_002'


@pytest.fixture(scope='module')
def slider(tmp_path_factory):
    """Two locked slide positions, one shared cut and one independent prefix cut."""
    folder = tmp_path_factory.mktemp('cuts')
    options = inputs('slider')
    request = yaml.safe_load((AP / 'slider_request.yaml').read_text())
    length = yaml.safe_load((AP / 'fixed_request.yaml').read_text())['projections'][0]['request']['criteria'][0]
    length['bounds'] = [dict(value=v, unit='cm') for v in (1, 250)]
    for p in request['projections']:
        p['request']['modes'] = []
        p['request']['criteria'][0] = deepcopy(length)
    spec = yaml.safe_load(options['tolerances'].read_text())
    spec['sampling'] = 'axes_and_corners'
    spec['uncertainties'][0]['fields'] = TUBES
    spec['uncertainties'].append(dict(id='prefix', fields=[PREFIX], delta=dict(value=0.5, unit='mm'),
                                      origin='coupe indépendante'))
    spec['budgets'].update(fields=3, scenario_fields=27)
    search = yaml.safe_load(options['search'].read_text())
    search['search']['directions'] = search['search']['directions'][1:]  # vary the long setting only
    for name, value in [('request', request), ('tolerances', spec), ('search', search)]:
        options[name] = folder / (name + '.json')
        options[name].write_bytes(play._encode(value))
    jobs, results = folder / 'jobs', folder / 'results'
    preview = robust.prepare(**options, output_dir=jobs)
    assert preview['minimum_grid_cost']['frequencies'] == 0 and preview['projections'] == 36
    assert robust.run(jobs, results)['ok']
    data = robust.shortlist(jobs, results)
    assert list(data['exports']) == ['candidate_001', VARIANT]
    return jobs, data


def test_reconstruct_native_shortlist(slider, monkeypatch):
    jobs, data = slider
    export = data['exports'][VARIANT]
    monkeypatch.setattr(audit, 'run', lambda *args: pytest.fail('nouvel audit inattendu'))
    result = stock.reconstruct(jobs, VARIANT, data['search_sha256'], export)
    assert result['candidate'] == VARIANT
    assert result['plan_sha256'] == data['decision']['candidates'][1]['plan_sha256']
    ids = ['nominal', 'axis1_minus', 'axis1_plus', 'axis2_minus', 'axis2_plus',
           'corner_mm', 'corner_mp', 'corner_pm', 'corner_pp']
    assert [p['id'] for p in result['points']] == list(result['assemblies']) == ids
    assert result['assemblies'][result['nominal']] == export['assembly.json']
    nominal = json.loads(export['assembly.json'])
    assert nominal['configurations']['long']['q']['slide'] == dict(value=0.399, unit='m')
    for point in result['points']:
        actual = json.loads(result['assemblies'][point['id']])
        assert actual['configurations'] == nominal['configurations']
        assert list(actual['pieces']) == list(nominal['pieces'])
        assert native.fingerprint(actual) == point['geometry_sha256']
        for field in [*TUBES, PREFIX]:
            delta = field_info(actual, field, exact=True)[0] - field_info(nominal, field, exact=True)[0]
            assert Fraction(str(point['shifts_mm'].get(field, 0))) == delta * 1000
    nominal_point, cut, *_, joint, last = result['points']
    assert nominal_point['nominal'] is True and nominal_point['kind'] == 'nominal'
    assert nominal_point['shifts_mm'] == {}
    assert cut['kind'] == 'isolated' and cut['shifts_mm'] == dict.fromkeys(TUBES, -0.2)
    assert joint['kind'] == 'joint' and joint['nominal'] is False
    assert joint['coefficients'] == {'tube': 1, 'prefix': -1}
    assert joint['shifts_mm'] == {**dict.fromkeys(TUBES, 0.2), PREFIX: -0.5}
    assert last['shifts_mm'] == {**dict.fromkeys(TUBES, 0.2), PREFIX: 0.5}


def test_fixed_nominal_by_coefficients_not_label_or_position(tmp_path, monkeypatch):
    original = assembly_tolerances._scenarios

    def reordered(spec):
        centre, minus, plus = original(spec)
        centre['id'], minus['id'] = 'reference', 'nominal'
        return [minus, centre, plus]

    monkeypatch.setattr(assembly_tolerances, '_scenarios', reordered)
    jobs = tmp_path / 'fixed'
    robust.prepare(**inputs(), output_dir=jobs)
    context, plan = audit.load_inputs(jobs / 'trial-001/job.json')
    result = stock._grid(plan, context)
    assert list(result['assemblies']) == ['nominal', 'reference', 'axis1_plus']
    assert result['nominal'] == 'reference'
    assert [p['shifts_mm'] for p in result['points']] == [{BORE: -1}, {}, {BORE: 1}]
    assert result['assemblies']['reference'] == (jobs / 'trial-001/assembly.json').read_bytes()


def test_refuse_foreign_or_rehashed_export(slider, monkeypatch):
    jobs, data = slider
    verified = robust._checked(jobs)
    monkeypatch.setattr(robust, '_checked', lambda folder: verified)
    digest, original = data['search_sha256'], data['exports'][VARIANT]
    for name, sha, export in [('absent', digest, original), (VARIANT, 'f' * 64, original),
                              (VARIANT, digest, data['exports']['candidate_001']),
                              (VARIANT, digest, dict(original, extra=b''))]:
        with pytest.raises(ValueError):
            stock.reconstruct(jobs, name, sha, export)

    for name, mutate in [
        ('assembly.json', lambda r: r['pieces'].update(prefix=r['pieces'].pop('prefix'))),
        ('assembly.json', lambda r: r['configurations']['long']['q']['slide'].update(value=0.4)),
        ('request.json', lambda r: r.update(variables=data['variables'])),
        ('original_request.json', lambda r: r.pop('catalogue')),
        ('selection.json', lambda r: r['decision'].update(passive_status='violated')),
        ('selection.json', lambda r: r['decision'].update(request_fully_covered=True)),
        ('selection.json', lambda r: r['decision']['nominal_limiting'][0].update(scenario='axis1_minus')),
        ('selection.json', lambda r: r['decision']['worst_limiting'][0].update(projection='unknown')),
        ('selection.json', lambda r: r['plan'].update(sha256='a' * 64)),
        ('selection.json', lambda r: r.update(physical_validation=True)),
    ]:
        files = original.copy()
        changed = json.loads(files[name])
        mutate(changed)
        files[name] = play._encode(changed)
        if name != 'selection.json':
            receipt = json.loads(files['selection.json'])
            receipt['files'][name] = play._hash(files[name])
            files['selection.json'] = play._encode(receipt)
        with pytest.raises(ValueError):
            stock.reconstruct(jobs, VARIANT, digest, files)

    context, changed = audit.load_inputs(jobs / 'trial-002/job.json')
    changed['geometry'].reverse()
    monkeypatch.setattr(audit, 'load_inputs', lambda path: (context, changed))
    with pytest.raises(ValueError, match='Plan natif modifié'):
        stock.reconstruct(jobs, VARIANT, digest, original)


def test_refuse_edited_other_trial(slider, tmp_path):
    jobs, data = slider
    copied = copytree(jobs, tmp_path / 'jobs')
    job = copied / 'trial-001/job.json'
    job.write_bytes(job.read_bytes() + b' ')
    with pytest.raises(ValueError):
        stock.reconstruct(copied, VARIANT, data['search_sha256'], data['exports'][VARIANT])


def test_every_projection_and_stock_checked(slider, monkeypatch):
    jobs, _ = slider
    context, plan = audit.load_inputs(jobs / 'trial-002/job.json')
    for mutate in [
        lambda p: p['geometry'][-1].update(profile_sha256='0' * 64),
        lambda p: p['geometry'][-1].update(geometry_sha256='0' * 64),
        lambda p: p['geometry'][-1].update(issue={'status': 'unresolved'}),
        lambda p: p['geometry'][-1]['piece_order'].reverse(),
        lambda p: p['geometry'].reverse(),
        lambda p: p['parsed']['scenarios'].append(p['parsed']['scenarios'][-1]),
        lambda p: p['parsed']['scenarios'][-1].update(coefficients=p['parsed']['scenarios'][-2]['coefficients']),
    ]:
        changed = deepcopy(plan)
        mutate(changed)
        with pytest.raises(ValueError):
            stock._grid(changed, context)

    changed = deepcopy(plan)
    changed['parsed']['uncertainties'][0]['delta']['value'] = 1e-22
    with pytest.raises(ValueError, match='non représentable'):
        stock._grid(changed, context)

    perturb = stock.scenarios.perturb

    def moved(*args):
        effective = perturb(*args)
        effective['configurations']['long']['q']['slide']['value'] = 0.4
        return effective

    monkeypatch.setattr(stock.scenarios, 'perturb', moved)
    with pytest.raises(ValueError, match='masque'):
        stock._grid(plan, context)
