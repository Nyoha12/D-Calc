"""An actual partial budget closure, its adversarial copies and an open inventory."""
import json
import shutil

import pytest

from didgeridoo_optimizer.pipeline import assembly_play, played_search
from didgeridoo_optimizer.reporting import assembly_attempts as audit
from didgeridoo_optimizer.reporting import assembly_performance as performance
from didgeridoo_optimizer.reporting import played_search as native
from didgeridoo_optimizer.tests.test_assembly_play_cli import fixed_job, read, save


@pytest.fixture(scope='module')
def partial(tmp_path_factory):
    """The first length is rejected. The second runs out of budget BEFORE its fit."""
    root = tmp_path_factory.mktemp('attempts')
    args = fixed_job(root)
    request = read(root / 'request.json')
    request.update(variables=[], catalogue=[
        dict(id='first', values={}),
        dict(id='second', values={'pieces.body.segments.bore.length': dict(value=118., unit='cm')})])
    request['budgets']['seconds'] = 35
    save(root / 'request.json', request)
    program = read(root / 'program.json')
    program['budgets'].update(seconds=100, candidates=2)
    assert program['fit']['seconds'] > program['budgets']['seconds']
    save(root / 'program.json', program)
    prep, out = root / 'prepared', root / 'out'
    assembly_play.prepare(*args[1::2], output_dir=prep)
    receipt = assembly_play.execute(prep, out)
    assert not receipt['ok'] and receipt['status'] == 'partial'
    counters = receipt['native']['counters']
    assert counters['static_units'] == 2 and counters['fits'] == counters['trajectories'] == 0
    plan, manifest = assembly_play._checked(prep)
    return out, plan, manifest['links']


def test_actual_closed_partial_is_never_played_evidence(partial, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('A diagnostic must never run an evaluation')

    monkeypatch.setattr(played_search, 'launch', forbidden)
    monkeypatch.setattr(played_search, 'static_unit', forbidden)
    out, plan, links = partial
    original = native.manifest(out)
    with pytest.raises(ValueError):
        performance.read_performance(*partial)
    diagnostic = audit.read_attempts(*partial)
    assert diagnostic['diagnostic_only'] and diagnostic['closure_confirmed']
    assert diagnostic['status'] == 'partial' and not diagnostic['ok'] and not diagnostic['physical_validation']
    assert diagnostic['context_sha256'] == read(out / 'plan.json')['context_sha256']
    serialized = json.dumps(diagnostic, allow_nan=False)
    for token in ('value_si', 'target_si', 'conforming', 'witness', 'error_cents', str(out)):
        assert token not in serialized
    first, second = diagnostic['candidates']
    assert first['alternative'] == 'first' and first['scenarios'][0]['reason'] == 'screened'
    assert second['reported_stop_reason'] == 'child_does_not_fit_remaining_wall_budget'
    assert second['alternative'] == 'second' and second['scenarios'][0]['reason'] == 'not_reached'
    early, late = second['scenarios'][0]['windows']
    assert early['bindings'] == [dict(id='solo', projection='nominal', criterion='explicit', role='hard')]
    assert late['id'] == 'late' and late['bindings'] == []
    text = audit.render_attempts(diagnostic)
    for token in ('rejet statique', 'temps restant', 'nominal/explicit', 'hold/late', 'aucune conclusion'):
        assert token in text
    assert native.manifest(out) == original


@pytest.fixture
def opened(partial, tmp_path):
    out, plan, links = partial
    shutil.copyfile(out / 'plan.json', tmp_path / 'plan.json')
    return tmp_path, plan, links


def test_open_inventory_does_not_read_candidate_or_experiment(opened):
    out, plan, links = opened
    folder = out / 'candidate-001'
    folder.mkdir()
    (folder / 'candidate.json').write_text('{"conforming":true}')
    (folder / 'plan-essai.json').write_text('invalid')
    (folder / 'experiment-essai').mkdir()
    (out / 'checkpoint-00001.json').write_text('broken')
    (out / 'candidate-003').mkdir()  # Above the declared budget. Never scanned.
    report = audit.read_attempts(out, plan, links)
    assert report['status'] == 'unconfirmed' and not report['closure_confirmed']
    candidate, = report['candidates']
    assert candidate['candidate'] == 1 and candidate['alternative'] is None
    assert candidate['candidate_file_present'] and not candidate['static_file_present']
    spec, = candidate['scenarios']
    assert spec['reason'] == 'unconfirmed'
    assert spec['request_file_present'] and spec['experiment_directory_present']
    assert 'inventaire non confirmé' in audit.render_attempts(report)


def test_missing_candidate_folder_does_not_imply_a_failed_attempt(opened):
    report = audit.read_attempts(*opened)
    assert report['candidates'] == [] and 'Aucun dossier' in audit.render_attempts(report)
    with pytest.raises(ValueError):
        audit.render_attempts(dict(report, ok=True))


@pytest.mark.parametrize('name', ['execution.cancelled.json', 'execution.closed.json',
                                  'execution.completed.json', 'manifest.json'])
def test_damaged_or_cancelled_publication_never_becomes_an_open_inventory(opened, name):
    (opened[0] / name).write_text('{}')
    with pytest.raises(ValueError):
        audit.read_attempts(*opened)


def test_unattached_plan_rejected_even_without_closure(opened):
    out, plan, links = opened
    recorded = read(out / 'plan.json')
    recorded['scenarios'][0]['configuration'] = 'another'
    recorded['context_sha256'] = native.digest({k: v for k, v in recorded.items() if k != 'context_sha256'})
    save(out / 'plan.json', recorded)
    with pytest.raises(ValueError, match='autre programme'):
        audit.read_attempts(out, plan, links)


def test_links_are_bound_even_when_all_played_rows_are_missing(opened):
    out, plan, links = opened
    with pytest.raises(ValueError, match='Liaisons'):
        audit.read_attempts(out, plan, [])
    with pytest.raises(ValueError, match='Liaisons'):
        audit.read_attempts(out, plan, [dict(links[0], criterion='another')])


def test_directory_symlink_is_not_a_trace(opened):
    out, plan, links = opened
    (out / 'candidate-001').symlink_to(out, target_is_directory=True)
    with pytest.raises(ValueError):
        audit.read_attempts(out, plan, links)


def _reseal(path, original):
    """Refresh all native hashes and tables to isolate semantic checks."""
    result = read(path / 'result.json')
    rows = [read(path / s['file']) for s in result['search']['history']]
    search = result['search']
    search['history'] = [native.summary(row) for row in rows]
    if search['best']:
        search['best'] = search['history'][search['best']['candidate'] - 1]
    save(path / 'result.json', result)
    expanded = dict(result, search=dict(search, history=rows))
    for name, records, fields in native.export_tables(expanded):
        (path / name).write_bytes(native.table_bytes(records, fields))
    execution = read(original / 'execution.json')
    native.prepare_completion(path, execution)
    native.publish_completion(path)


@pytest.mark.parametrize('mutation', ['window', 'measurement', 'stop', 'geometry', 'unit', 'sum'])
def test_resealed_partial_rejects_reassignment(partial, tmp_path, mutation):
    original, plan, links = partial
    for name in read(original / 'manifest.json'):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original / name, path)
    path = tmp_path / 'candidate-002/candidate.json'
    candidate = read(path)
    if mutation == 'window':
        candidate['criteria'][-1]['window'] = 'late'
    elif mutation == 'measurement':
        candidate['criteria'][-1]['value_si'] = 125.
    elif mutation == 'stop':
        candidate['errors'] = []
    elif mutation == 'geometry':
        geo = path.parent / 'geometry-nominal.json'
        save(geo, dict(read(geo), deployed_length_m=2.))
    elif mutation == 'unit':
        candidate['units'].append(dict(scenario='essai', configuration='another', verified=False))
    elif mutation == 'sum':
        candidate['candidate'] = True
    save(path, candidate)
    _reseal(tmp_path, original)
    with pytest.raises(ValueError):
        audit.read_attempts(tmp_path, plan, links)


def test_incomplete_unit_and_later_unreached_scenario_stay_distinct(partial):
    # Synthetic unit bookkeeping only. No claim that a fit has run.
    _, plan, links = partial
    spec = plan['scenarios'][0]
    unit = dict(scenario='essai', configuration='nominal', fit='candidate-001/fit-nominal',
                status='fit_rejected', verified=False)
    assert audit._scenario(spec, links, 'fit_rejected')['windows'][0]['bindings'][0]['id'] == 'solo'
    other = dict(spec, id='other')
    assert not audit._scenario(other, links, 'not_reached')['windows'][0]['bindings']
    for field in (dict(verified=1), dict(configuration='other'), dict(scenario='other')):
        with pytest.raises(ValueError, match='réattribuée'):
            audit._check_unit(dict(unit, **field), spec, {}, plan, None, None, set())


def test_child_receipts_are_bound_to_static_and_reserved_resources(partial):
    out, plan, _ = partial
    result = read(out / 'result.json')
    children = read(out / 'execution.json')['children']
    manifest = read(out / 'manifest.json')
    assert len(audit._receipts(plan, result, children, manifest)) == 2
    for field in (dict(static_units=3), dict(trajectories=True), dict(accepted_steps=1)):
        altered = dict(result, counters=dict(result['counters'], **field))
        with pytest.raises(ValueError):
            audit._receipts(plan, altered, children, manifest)
    with pytest.raises(ValueError):
        audit._receipts(plan, result, children[::-1], manifest)
    for field in (dict(steps_charged=1), dict(fits=1), dict(children=0)):
        reserved = dict(result['counters']['reserved'], **field)
        altered = dict(result, counters=dict(result['counters'], reserved=reserved))
        with pytest.raises(ValueError):
            audit._receipts(plan, altered, children, manifest)


def test_failed_fit_cache_must_come_from_same_design_and_child(partial, tmp_path):
    # Synthetic failed receipt. Both profiles have the same bytes initially.
    _, plan, links = partial
    spec = plan['scenarios'][0]
    for i in (1, 2):
        folder = tmp_path / f'candidate-{i:03d}'
        folder.mkdir()
        save(folder / 'design-nominal.json', {'fixture': True})
    child = dict(kind='fit', launched=True)
    fit = 'candidate-001/fit-nominal'
    (tmp_path / fit).mkdir()
    save(tmp_path / fit / 'child.json', child)
    row = dict(candidate=2, configurations={'nominal': dict(design='candidate-002/design-nominal.json')})
    unit = dict(scenario='essai', configuration='nominal', fit=fit, verified=False, status='fit_rejected')

    def check(value, children):
        return audit._check_unit(value, spec, row, plan, tmp_path, lambda name: read(tmp_path / name), children)

    children = {native.digest(child)}
    assert check(unit, children) == 'fit_rejected'
    with pytest.raises(ValueError, match='non prévue'):
        check(dict(unit, status='fit_reader_unconfirmed'), children)
    assert check(dict(unit, status='partial'), children) == 'interrupted'
    with pytest.raises(ValueError, match='Reçu'):
        check(unit, set())
    with pytest.raises(ValueError, match='Trajectoire'):
        check(dict(unit, output='invented'), children)
    trajectory = dict(kind='trajectory', launched=True)
    children.add(native.digest(trajectory))
    dest = 'candidate-002/experiment-essai'
    (tmp_path / dest).mkdir()
    model = save(tmp_path / fit / 'model.json', {})
    request = played_search.instantiate(spec['template'], plan['paths']['config'], folder / 'design-nominal.json', model)
    save(tmp_path / dest / 'plan.json', dict(context_sha256='example', request=request))
    pending = dict(unit, output=dest, status='partial', child=trajectory, context_sha256='example')
    assert check(pending, children) == 'trajectory_unconfirmed'
    with pytest.raises(ValueError, match='Contexte'):
        check(dict(pending, context_sha256='wrong'), children)
    with pytest.raises(ValueError, match='réattribuée'):
        check(dict(pending, output='candidate-001/experiment-essai'), children)
    save(folder / 'design-nominal.json', {'fixture': False})
    with pytest.raises(ValueError, match='profil'):
        check(unit, children)


def test_closed_partial_before_static_has_only_declared_rows(partial):
    _, plan, links = partial
    expected = played_search._unplayed(plan)
    row = dict(candidate=1, alternative='nominal', geometry_valid=False, configurations={},
               units=[], units_complete=False, errors=['child_does_not_fit_remaining_wall_budget'],
               stop_reason='child_does_not_fit_remaining_wall_budget', file='candidate-001/candidate.json',
               criteria=expected, **audit.core.verdict(expected, units_complete=False))

    def check():
        return audit._candidate(None, plan, links, native.summary(row), lambda name: row, {}, None, set())[0]

    assert check()['scenarios'][0]['reason'] == 'before_static'
    row['criteria'][-1]['value_si'] = 1.
    with pytest.raises(ValueError, match='Critères acquis'):
        check()
