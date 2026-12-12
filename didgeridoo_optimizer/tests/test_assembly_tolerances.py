"""Native preparation and bounded geometry-only replay on shared physical stock."""
from copy import deepcopy
import hashlib
from itertools import product
import json
import shutil

import pytest
import yaml

from didgeridoo_optimizer.geometry.tolerance_scenarios import perturb
from didgeridoo_optimizer.pipeline import assembly_tolerances as bridge
from didgeridoo_optimizer.pipeline import tolerance_audit as audit
from didgeridoo_optimizer.reporting import tolerance_audit as report
from didgeridoo_optimizer.tests.test_assemblies import q
from didgeridoo_optimizer.tests.test_assembly_contract import EXAMPLE, fixed_inputs
from didgeridoo_optimizer.tests.test_assembly_path import files
from didgeridoo_optimizer.tests.test_assembly_selection import _kit_data, _played, _run

BODY = 'pieces.body.segments.first.'
TUBE = 'pieces.inner.length'
BELL = 'pieces.large.segments.bell.length'


def study(*fields, mode='nominal', sampling='axes_and_corners'):
    return dict(schema=bridge.SCHEMA, mode=mode, sampling=sampling, coverage={'kind': 'finite'},
                budgets=dict(audit.LIMITS),
                uncertainties=[dict(id=f'u{i}', fields=[field], delta=q(.2, 'mm'), origin='essai synthétique')
                               for i, field in enumerate(fields)])


def write(folder, value):
    path = folder / 'study.yaml'
    path.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False))
    return path


@pytest.mark.parametrize('kind,n', [('axes', 8), ('corners', 6), ('axes_and_corners', 5),
                                    ('axes', 1), ('corners', 1), ('axes_and_corners', 1)])
def test_exact_ordered_union_no_double_count(kind, n):
    raw = study(*['test']*n, sampling=kind)
    original = deepcopy(raw)
    rows = bridge._scenarios(raw)
    assert rows[0]['id'] == 'nominal'
    assert len({r['id'] for r in rows}) == len(rows)
    names = [u['id'] for u in raw['uncertainties']]
    observed = [tuple(row['coefficients'][i] for i in names) for row in rows]
    expected = {(0,)*n}
    if kind != 'corners':
        expected.update(v for v in product((-1, 0, 1), repeat=n) if sum(map(abs, v)) == 1)
        assert observed[1:3] == [(-1,) + (0,)*(n-1), (1,) + (0,)*(n-1)]
    if kind != 'axes':
        expected.update(product((-1, 1), repeat=n))
    assert set(observed) == expected and len(observed) == len(expected)
    assert raw == original


@pytest.mark.parametrize('n,kind,cap', [(7, 'corners', 65), (6, 'axes_and_corners', 65),
                                         (3, 'axes', 6), (2, 'corners', True), (9, 'axes', 65)])
def test_reject_expansion_before_cartesian_product(n, kind, cap, monkeypatch):
    raw = study(*['test']*n, sampling=kind)
    raw['budgets']['scenarios'] = cap
    monkeypatch.setattr(bridge, 'product', lambda *a, **k: pytest.fail('unbounded expansion'))
    with pytest.raises(ValueError):
        bridge._scenarios(raw)


def test_native_preview_counts_slider_grids_without_evaluation(tmp_path, monkeypatch):
    def forbidden(*a, **k):
        pytest.fail('No evaluation during preparation')

    monkeypatch.setattr(audit.ProjectionEvaluator, 'evaluate_design', forbidden)
    monkeypatch.setattr(audit, 'run', forbidden)
    raw = study(TUBE, 'pieces.outer.wall')
    raw['coverage']['kind'] = 'continuous'
    spec = write(tmp_path, raw)
    dest = tmp_path / 'unused'
    result = bridge.prepare_tolerance(EXAMPLE / 'config.yaml', EXAMPLE / 'assembly.yaml',
                                      EXAMPLE / 'request.yaml', spec, output_dir=dest, dry_run=True)
    assert result['ok'] and result['status'] == 'preview' and result['job'] is None
    assert list(tmp_path.iterdir()) == [spec]
    assert result['selection'] is None and result['mode'] == 'nominal'
    assert result['mounted_in'][TUBE] == ['short', 'long']
    assert len(result['scenarios']) == 9 and result['projections'] == 18
    assert result['minimum_grid_cost']['spectral_calls'] == 54
    assert result['minimum_grid_cost']['frequencies'] > 0
    assert not result['continuous_robustness_certified'] and not result['physical_validation']
    assert result['uncovered'] and not result['geometry_issues']
    assert 'continuum dimensionnel non couvert' in bridge.render_tolerance(result)


@pytest.fixture(scope='module')
def selected(tmp_path_factory):
    return _run(tmp_path_factory.mktemp('kit'), _kit_data())


def test_selected_kit_replays_native_job_with_shared_stock_and_no_played_claim(tmp_path, selected):
    paths, selection = selected
    raw = study(TUBE, BELL, mode='selected')
    spec = write(tmp_path, raw)
    dest = tmp_path / 'prepared'
    summary = bridge.prepare_tolerance(*paths, spec, selected_dir=selection, output_dir=dest)
    assert summary['job'] == str(dest / 'job.json')
    assert summary['mounted_in'][BELL] == ['short', 'long']
    assert summary['mounted_in'][TUBE] == ['short', 'long', 'other']
    assert summary['selection']['alternative'] == 'selected'
    assert summary['projections'] == 36 and not summary['geometry_issues']
    assert 'again:played' in bridge.render_tolerance(summary)
    unsupported, = summary['unavailable']
    assert unsupported['observable'] == 'played_frequency' and unsupported['role'] == 'observe'
    plan, links = bridge._checked(dest)
    assert links['origin']['selection'] == summary['selection']
    assert plan['nominal'] == json.loads((selection / 'assembly.json').read_text())
    assert plan['native_request'] == json.loads(paths[2].read_text())
    assert plan['native_request']['derived'] and plan['native_request']['variables']
    assert plan['job']['input']['assembly_request'] == (
        'request_' + hashlib.sha256((dest / 'links.json').read_bytes()).hexdigest() + '.json')
    out = tmp_path / 'out'
    assert audit.run(summary['job'], out)['ok']
    bundle = report.read_result(out)
    assert bundle['ok'] and bundle['semantic_verified'] and bundle['execution_complete']
    assert report.identity_plan(bundle['plan']) == report.identity_plan(plan)
    assert not bundle['request_fully_covered'] and not bundle['continuous_robustness_certified']
    assert bundle['counters']['spectral_calls'] == 0
    assert len(bundle['observations']) == summary['projections']
    nominal = {row['projection']: row['criteria'][0]['value_si'] for row in bundle['observations']
               if row['nominal']}
    for row in bundle['observations']:
        if row['projection'] == 'again':
            played = row['criteria'][1]
            assert played['status'] == 'unsupported' and played['value_si'] is None
        # Both tubes are shared. Only two mounts contain the large bell.
        offset = row['coefficients']['u0']
        if row['configuration'] != 'other':
            offset += row['coefficients']['u1']
        actual = row['criteria'][0]['value_si']
        assert actual == pytest.approx(nominal[row['projection']] + offset*.0002, abs=1.e-12)
    for scenario in summary['scenarios']:
        stock = json.loads((out / f"assembly_{scenario['id']}.json").read_text())
        assert stock['configurations'] == plan['nominal']['configurations']
        assert list(stock['pieces']) == list(plan['nominal']['pieces'])


@pytest.mark.parametrize('field,reason', [
    ('pieces.small.segments.cone.length', 'relation dérivée'),
    ('configurations.long.q.slide', 'q est constant'),
])
def test_selection_does_not_unlock_derived_links_or_slide_settings(tmp_path, selected, field, reason):
    paths, selection = selected
    dest = tmp_path / 'unpublished'
    spec = write(tmp_path, study(field, mode='selected'))
    with pytest.raises(ValueError, match=reason):
        bridge.prepare_tolerance(*paths, spec, selected_dir=selection, output_dir=dest)
    assert not dest.exists()


def test_linked_fixed_dimensions_share_one_offset_without_search_clipping(tmp_path):
    data = fixed_inputs()
    fields = [BODY + side for side in ('diameter_in', 'diameter_out')]
    data[2]['variables'] = [dict(id='bore', fields=fields, unit='mm', bounds=[29.99, 30.01])]
    paths = files(tmp_path, data)
    spec = write(tmp_path, study(*fields))
    dest = tmp_path / 'prepared'
    with pytest.raises(ValueError, match='liaison native'):
        bridge.prepare_tolerance(*paths, spec, output_dir=dest)
    raw = study(fields[0])
    raw['uncertainties'][0]['fields'] = fields
    bridge.prepare_tolerance(*paths, write(tmp_path, raw), output_dir=dest)
    result = bridge.check_tolerance(dest)
    assert result['status'] == 'checked' and len(result['scenarios']) == 3
    plan = bridge.checked_tolerance(dest)
    for scenario in result['scenarios']:
        assembly = perturb(plan['nominal'], plan['parsed'], scenario, 'assembly')
        bore, bell = assembly['pieces']['body']['segments']
        assert bore['diameter_in'] == bore['diameter_out']
        assert bore['diameter_in']['value'] == pytest.approx(.03 + scenario['coefficients']['u0']*.0002)
        assert bell == data[1]['pieces']['body']['segments'][1]


def test_preview_preserves_bad_mount_and_projects_no_spectrum_for_it(tmp_path):
    raw = study('pieces.outer.inner_diameter')
    raw['uncertainties'][0]['delta'] = q(9, 'mm')
    info = bridge.prepare_tolerance(EXAMPLE / 'config.yaml', EXAMPLE / 'assembly.yaml',
                                    EXAMPLE / 'request.yaml', write(tmp_path, raw), dry_run=True)
    assert info['projections'] == 6 and len(info['scenarios']) == 3
    assert info['minimum_grid_cost']['spectral_calls'] == 12
    assert {g['projection'] for g in info['geometry_issues']} == {'short', 'long'}
    assert all(g['status'] == 'geometry_violated' and g['scenario'] == 'axis1_minus'
               for g in info['geometry_issues'])
    assert 'geometry_violated' in bridge.render_tolerance(info)


@pytest.mark.parametrize('change', [
    {'mode': 'selected'}, {'mode': 'search'}, {'schema': 'other'}, {'sampling': 'monte_carlo'},
    {'unrelated': True}, {'uncertainties': []}, {'coverage': {'kind': 'guaranteed'}},
])
def test_strict_request_before_publication(tmp_path, change):
    paths = files(tmp_path)
    spec = write(tmp_path, dict(study(BODY + 'length'), **change))
    with pytest.raises(ValueError):
        bridge.prepare_tolerance(*paths, spec, output_dir=tmp_path / 'unused')
    assert not (tmp_path / 'unused').exists()


def test_native_duplicate_key_and_no_overwrite(tmp_path):
    paths = files(tmp_path)
    spec = write(tmp_path, study(BODY + 'length'))
    spec.write_text(spec.read_text() + 'mode: nominal\n')
    with pytest.raises(ValueError, match='duplicate'):
        bridge.prepare_tolerance(*paths, spec, dry_run=True)
    with pytest.raises(FileExistsError):
        bridge.prepare_tolerance(*paths, spec, output_dir=tmp_path)
    with pytest.raises(ValueError, match='Destination'):
        bridge.prepare_tolerance(*paths, spec)


def test_no_staging_in_original_selection(tmp_path, selected):
    paths, original = selected
    with pytest.raises(ValueError, match='hors du résultat'):
        bridge.prepare_tolerance(*paths, write(tmp_path, study(TUBE, mode='selected')),
                                 selected_dir=original, output_dir=original / 'child')
    with pytest.raises(ValueError, match='nominal'):
        bridge.prepare_tolerance(*paths, write(tmp_path, study(TUBE)),
                                 selected_dir=original, output_dir=tmp_path / 'child')


@pytest.fixture(scope='module')
def prepared(tmp_path_factory):
    folder = tmp_path_factory.mktemp('fixed')
    inputs = fixed_inputs()
    inputs[2]['projections'][0]['request']['criteria'].append(_played('hard'))
    paths = files(folder, inputs)
    spec = write(folder, study(BODY + 'length'))
    dest = folder / 'prepared'
    result = bridge.prepare_tolerance(*paths, spec, output_dir=dest)
    assert 'Obligation non évaluée' in bridge.render_tolerance(result)
    assert result['unavailable'][0]['role'] == 'hard'
    return dest


@pytest.mark.parametrize('target', ['job.json', 'assembly.json', 'links.json', 'request',
                                     'forged', 'extra', 'symlink'])
def test_exact_recompilation_rejects_changes(prepared, target):
    dest = shutil.copytree(prepared, prepared.parent / ('tamper_' + target))
    if target == 'forged':
        # Recompute the request name and JOB too. The byte chain now agrees,
        # but the declaration no longer comes from the original native request.
        path = next(dest.glob('request_*.json'))
        request = json.loads(path.read_text())
        request['projections'][0]['request']['criteria'][1]['role'] = 'observe'
        path.write_text(json.dumps(request))
        links = dest / 'links.json'
        manifest = json.loads(links.read_text())
        manifest['request_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        links.write_text(json.dumps(manifest))
        name = 'request_' + hashlib.sha256(links.read_bytes()).hexdigest() + '.json'
        path.rename(dest / name)
        job = dest / 'job.json'
        data = json.loads(job.read_text())
        data['input']['assembly_request'] = name
        job.write_text(json.dumps(data))
    elif target == 'symlink':
        original = dest / 'job.json'
        replacement = dest.parent / 'backup.json'
        shutil.move(original, replacement)
        original.symlink_to(replacement)
    elif target == 'extra':
        (dest / 'bonus').write_text('unexpected')
    else:
        path = next(dest.glob('request_*.json')) if target == 'request' else dest / target
        path.write_bytes(path.read_bytes() + b'\n')
    with pytest.raises(ValueError):
        bridge.checked_tolerance(dest)


def test_source_changed_after_publication_invalidates_even_identical_semantics(tmp_path):
    spec = write(tmp_path, study(BODY + 'length'))
    dest = tmp_path / 'prepared'
    bridge.prepare_tolerance(*files(tmp_path), spec, output_dir=dest)
    spec.write_text(spec.read_text() + '# Same semantics, different source\n')
    with pytest.raises(ValueError):
        bridge.checked_tolerance(dest)


def test_native_read_cannot_swallow_a_source_change(tmp_path, monkeypatch):
    paths = files(tmp_path)
    spec = write(tmp_path, study(BODY + 'length'))
    real = audit.load_inputs

    def change(job):
        value = real(job)
        spec.write_bytes(spec.read_bytes() + b'\n')
        return value

    monkeypatch.setattr(audit, 'load_inputs', change)
    dest = tmp_path / 'prepared'
    with pytest.raises(ValueError, match='Sources modifiées'):
        bridge.prepare_tolerance(*paths, spec, output_dir=dest)
    assert not dest.exists()
