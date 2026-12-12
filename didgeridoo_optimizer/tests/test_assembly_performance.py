"""One screened native CLI search and scalar oracles, without fits or player simulation."""
import copy
import json
import subprocess
import sys

import pytest

from didgeridoo_optimizer.nonlinear.register_target import evaluate_criteria
from didgeridoo_optimizer.optimization import played_search as core
from didgeridoo_optimizer.pipeline import played_search as workflow
from didgeridoo_optimizer.reporting import assembly_performance as ledger
from didgeridoo_optimizer.reporting import played_search as native
from didgeridoo_optimizer.tests.test_played_search import EXAMPLE, ROOT, change, job


def configure(job, *, screened):
    def assembly(request):
        request['variables'] = []
        first = request['projections'][0]
        other = copy.deepcopy(first)
        other['id'] = 'another'
        other['request']['criteria'][0]['role'] = 'observe'
        request['projections'].append(other)
        if not screened:
            request['catalogue'] = [dict(id='nominal', values={}), dict(id='mechanical_reject', values={
                'pieces.body.segments.bore.diameter_in': dict(value=0., unit='mm')})]
        if screened:
            request['projections'].append(dict(copy.deepcopy(first), id='third', configuration='extended'))
            criterion = first['request']['criteria'][0]
            del criterion['bounds']
            criterion['target'] = dict(value=118., unit='cm')
            field = 'pieces.body.segments.bore.length'
            request['catalogue'] = [dict(id='first', values={}),
                                    dict(id='second', values={field: dict(value=115., unit='cm')})]

    def scenarios(request):
        request['input'] = dict(kind='assembly', assembly='assembly.yaml', request='assembly_request.yaml')
        request['budgets']['candidates'] = 2
        # Same local id and windows in another scenario must not capture the link.
        configuration = 'extended' if screened else 'nominal'
        request['scenarios'].append(dict(request['scenarios'][0], id='other', configuration=configuration))

    if screened:
        change(job.parent / 'assembly.yaml', lambda raw: raw['configurations'].update(extended={}))
    change(job.parent / 'assembly_request.yaml', assembly)
    change(job, scenarios)
    contract, plan = workflow.load_inputs(job)
    pitch = plan['scenarios'][0]['template']['criteria'][0]
    link = {k: pitch[k] for k in ('id', 'windows', 'role', 'target', 'tolerance')}
    link.update(configuration='nominal', scenario='nominal3500', projection='nominal', criterion='note')
    return contract, plan, [link]


def test_native_cli_rejections_keep_all_windows_and_both_alternatives(job, tmp_path, monkeypatch):
    contract, plan, links = configure(job, screened=True)
    out = tmp_path / 'out'
    p = subprocess.run([sys.executable, '-B', '-m', 'tools.played_search', '--job', str(job),
                        '--output-dir', str(out)], cwd=ROOT, timeout=40, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    counters = json.loads(p.stdout)['counters']
    assert counters['static_units'] == 2 and counters['fits'] == counters['trajectories'] == 0

    def unexpected(*args, **kwargs):
        pytest.fail('A reader must not schedule evaluations')

    monkeypatch.setattr(workflow, 'launch', unexpected)
    monkeypatch.setattr(workflow, 'static_unit', unexpected)
    report = ledger.read_performance(out, plan, links)
    assert report['ok'] and report['witness'] is None and not report['conforming']
    assert report['context_sha256'] == native.read_json(out / 'plan.json')['context_sha256']
    assert [r['alternative'] for r in report['candidates']] == ['first', 'second']
    assert len({r['configurations']['nominal']['profile_sha256'] for r in report['candidates']}) == 2
    for i, candidate in enumerate(report['candidates'], 1):
        assert candidate['candidate'] == i and candidate['status'] == 'violated'
        assert not candidate['verified_scenarios'] and not candidate['units_complete']
        assert candidate['static_projections'] == ['nominal', 'another', 'third']
        assert set(candidate['configurations']) == {'nominal', 'extended'}
        assert candidate['observation_rows'] == [1]
        assert candidate['criteria'] == native.read_json(out / f'candidate-{i:03d}/candidate.json')['criteria']
        binding, = candidate['bindings']
        assert binding['status'] == 'not_evaluated' and binding['blocking'] and not binding['verified']
        assert binding['row_indices'] == [3, 4]
        assert all(r['value_si'] is None for r in candidate['criteria'][3:])
    tampered = native.read_json(out / 'result.json')
    tampered['search']['history'][1]['alternative'] = 'first'
    with pytest.raises(ValueError, match='Identité'):
        ledger._check_search(contract, plan, tampered)
    text = ledger.render_performance(report)
    for token in ('Statique', 'Joué', 'indisponible', 'nominal/note', 'écart', 'motif', 'observation'):
        assert token in text
    # Actual producer and caller need not have imported the same modules.
    assert report['context_sha256'] != plan['context_sha256']
    wrong = copy.deepcopy(plan)
    wrong['scenarios'][0]['template']['criteria'][0]['target']['value'] = 75.
    wrong['context_sha256'] = native.digest({k: v for k, v in wrong.items() if k != 'context_sha256'})
    with pytest.raises(ValueError):
        ledger.read_performance(out, wrong, links)
    candidate_file = out / 'candidate-002/candidate.json'
    candidate_file.write_bytes(candidate_file.read_bytes() + b' ')
    with pytest.raises(ValueError, match='non confirmé'):
        ledger.read_performance(out, plan, links)


@pytest.fixture(scope='module')
def synthetic_source(tmp_path_factory):
    """Emulate already-read scalar evidence only, never a closed scientific run."""
    folder = tmp_path_factory.mktemp('synthetic')
    for name in ('request.yaml', 'assembly.yaml', 'assembly_request.yaml', 'experiment.yaml', 'config.yaml'):
        (folder / name).write_bytes((EXAMPLE / name).read_bytes())
    change(folder / 'config.yaml', lambda raw: raw['materials'].update({
        k: str((EXAMPLE / v).resolve()) for k, v in raw['materials'].items()}))
    contract, plan, links = configure(folder / 'request.yaml', screened=False)
    static = workflow.static_unit(dict(plan=plan, values=[], alternative='nominal'))
    folder = 'candidate-001/'
    item = static['configurations']['nominal']
    row = dict(candidate=1, file=folder + 'candidate.json', alternative='nominal',
               geometry_valid=True, variables_si=[], errors=[], assembly_file=folder + 'assembly.json',
               configurations=dict(nominal=dict(design=folder + 'design-nominal.json')),
               units=[], units_complete=True, criteria=copy.deepcopy(static['rows']))
    for s in plan['scenarios']:
        template = s['template']
        windows = {name: dict(frequency_hz=70., activity_rms_pa=200., pressure_max_pa=2000., duration_s=.5)
                   for name in ('early', 'late')}
        if s['id'] == 'nominal3500':
            windows['early']['frequency_hz'] = 68.
            windows['late']['frequency_hz'] = None
        values = evaluate_criteria(template, windows)['criteria']
        row['criteria'].extend(core.played_rows(template, values, s['configuration'], s['id']))
        row['units'].append(dict(scenario=s['id'], configuration=s['configuration'], verified=True))
    row.update(core.verdict(row['criteria'], units_complete=True))
    files = {row['file']: row, row['assembly_file']: static['assembly'], folder + 'static.json': static,
             folder + 'design-nominal.json': item['design'],
             folder + 'geometry-nominal.json': {k: v for k, v in item.items() if k != 'design'}}
    return contract, plan, links, row, files


@pytest.fixture
def synthetic(synthetic_source):
    contract, plan, links, row, files = synthetic_source
    return contract, plan, *copy.deepcopy((links, row, files))


def test_synthetic_unresolved_preserves_signed_error_and_no_window_substitution(synthetic):
    contract, plan, links, row, files = synthetic
    ledger._check_links(contract, plan, links)
    result = ledger._candidate(contract, plan, links, native.summary(row), files.__getitem__)
    assert result['status'] == 'unresolved' and not result['conforming']
    assert result['verified_scenarios'] == ['nominal3500', 'other']
    binding, = result['bindings']
    assert binding['status'] == 'unresolved' and binding['verified'] and binding['blocking']
    early, late = [result['criteria'][i] for i in binding['row_indices']]
    assert early['value_si'] == 68. and early['error_cents'] < 0
    assert late['value_si'] is late['error_cents'] is None
    assert late['reason'] == 'requested_observable_unavailable'
    assert any(r['value_si'] == 70. and r['scenario'] == 'other' for r in result['criteria'])


@pytest.mark.parametrize('field,value', [
    ('role', 'observe'), ('windows', ['late', 'early']), ('projection', 'absent'),
    ('configuration', 'other'), ('tolerance', dict(unit='Hz', value=5.)),
    ('target', dict(unit='Hz', value=72.)),
])
def test_synthetic_rejects_reassigned_links(synthetic, field, value):
    contract, plan, links, *_ = synthetic
    links[0][field] = value
    with pytest.raises(ValueError):
        ledger._check_links(contract, plan, links)


@pytest.mark.parametrize('change_row', [
    lambda r: r['criteria'].pop(2),
    lambda r: r['criteria'][2].update(window='late'),
    lambda r: r['criteria'][2].update(scenario='other'),
    lambda r: r['criteria'][2].update(target_si=72.),
    lambda r: r['criteria'][2].update(unit_si='m'),
    lambda r: r['criteria'][2].update(role='observe'),
    lambda r: r['criteria'][2].update(value_si=True),
    lambda r: r['criteria'][0].update(id='another'),
    lambda r: r['units'][0].update(verified=1),
    lambda r: r['units'][0].update(configuration='absent'),
    lambda r: r.update(status='conforming', conforming=True),
    lambda r: r['configurations'].clear(),
])
def test_synthetic_rejects_incomplete_or_inconsistent_candidates(synthetic, change_row):
    contract, plan, links, row, files = synthetic
    change_row(row)
    with pytest.raises(ValueError):
        ledger._candidate(contract, plan, links, native.summary(row), files.__getitem__)


def test_synthetic_detects_geometry_change_and_projection_swap(synthetic):
    contract, plan, links, row, files = synthetic
    geometry = files['candidate-001/geometry-nominal.json']
    geometry['positions'].append(dict(q_m=0.1))
    with pytest.raises(ValueError, match='montage'):
        ledger._candidate(contract, plan, links, native.summary(row), files.__getitem__)
    geometry['positions'].clear()
    details = files['candidate-001/static.json']['details']
    details['nominal'], details['another'] = details['another'], details['nominal']
    with pytest.raises(ValueError, match='projection'):
        ledger._candidate(contract, plan, links, native.summary(row), files.__getitem__)


def test_synthetic_rejects_relabelled_geometric_value_even_in_static_record(synthetic):
    contract, plan, links, row, files = synthetic
    static = files['candidate-001/static.json']
    for criterion in (row['criteria'][0], static['rows'][0], static['details']['nominal']['criteria'][0]):
        criterion['value_si'] += .1
    with pytest.raises(ValueError, match='géométrique'):
        ledger._candidate(contract, plan, links, native.summary(row), files.__getitem__)


def test_synthetic_binding_observation_does_not_invalidate_hard_witness(synthetic):
    contract, plan, links, row, files = synthetic
    plan = copy.deepcopy(plan)
    links[0]['role'] = plan['scenarios'][0]['template']['criteria'][0]['role'] = 'observe'
    for criterion in row['criteria']:
        if criterion['scenario'] == 'nominal3500' and criterion['id'] == 'pitch':
            criterion['role'] = 'observe'
    row.update(core.verdict(row['criteria'], units_complete=True))
    ledger._check_links(contract, plan, links)
    result = ledger._candidate(contract, plan, links, native.summary(row), files.__getitem__)
    assert result['status'] == 'conforming' and result['conforming']
    assert result['observation_rows'] == [1, 2, 3] and result['blocking_rows'] == []
    binding, = result['bindings']
    assert binding['status'] == 'unresolved' and not binding['blocking']


def test_mechanically_inadmissible_alternative_has_no_montage_or_played_value(synthetic):
    contract, plan, links, _, _ = synthetic
    static = workflow.static_unit(dict(plan=plan, values=[], alternative='mechanical_reject'))
    assert static['ok'] and static['geometry_valid'] is False
    row = dict(candidate=2, file='candidate-002/candidate.json', alternative='mechanical_reject',
               geometry_valid=False, variables_si=[], errors=['proved_static_violation; played_not_evaluated'],
               configurations={}, units=[], units_complete=False, criteria=static['rows'] + workflow._unplayed(plan))
    row.update(core.verdict(row['criteria'], units_complete=False))
    files = {row['file']: row, 'candidate-002/static.json': static}
    result = ledger._candidate(contract, plan, links, native.summary(row), files.__getitem__)
    assert result['status'] == 'violated' and result['criteria'][0]['id'] == 'native_geometry'
    assert not result['verified_scenarios'] and not result['configurations']
    assert all(r['value_si'] is None for r in result['criteria'])
    row['criteria'].pop()
    with pytest.raises(ValueError, match='rejet statique'):
        ledger._candidate(contract, plan, links, native.summary(row), files.__getitem__)
