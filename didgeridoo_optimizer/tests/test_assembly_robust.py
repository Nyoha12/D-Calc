"""Cross-module preparation, source binding and joint failures, without a solver."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from didgeridoo_optimizer.pipeline import assembly_robust as robust

EXAMPLES = Path(__file__).resolve().parents[2] / 'project_specs/examples'
FIXED = EXAMPLES / 'played_search'
SLIDER = EXAMPLES / 'assembly_path'
AP = EXAMPLES / 'assembly_play'


def inputs(kind='fixed'):
    source = FIXED if kind == 'fixed' else SLIDER
    request = source / ('assembly_request.yaml' if source == FIXED else 'request.yaml')
    return dict(config=source/'config.yaml', assembly=source/'assembly.yaml', request=request,
                tolerances=AP/f'{kind}_tolerances.yaml', search=AP/f'{kind}_robust.yaml')


@pytest.mark.parametrize('kind,n,m', [('fixed', 3, 9), ('slider', 4, 24)])
def test_preview_replay(tmp_path, kind, n, m, monkeypatch):
    monkeypatch.setattr(robust.audit, 'run', lambda *args: pytest.fail('calcul inattendu'))
    folder = tmp_path / 'jobs'
    args = inputs(kind)
    preview = robust.prepare(**args, output_dir=folder, dry_run=True)
    assert not folder.exists()
    done = robust.prepare(**args, output_dir=folder)
    check = robust.check(folder)
    assert {**preview, 'prepared': str(folder), 'status': 'checked'} == check
    assert {**done, 'status': 'checked'} == check
    assert check['projections'] == m and len(check['candidates']) == n
    assert (check['minimum_grid_cost']['frequencies'] == 0) == (kind == 'fixed')
    assert all(c['alternative'] == 'nominal' for c in check['candidates'])
    assert 'mm' in robust.render(check)
    with pytest.raises(FileExistsError):
        robust.prepare(**args, output_dir=folder)


@pytest.mark.parametrize('target', ['links.json', 'trial-002/job.json', 'trial-003/assembly.json'])
def test_all_jobs_rechecked_before_trial_one(tmp_path, target, monkeypatch):
    folder, root = tmp_path/'jobs', tmp_path/'result'
    robust.prepare(**inputs(), output_dir=folder)
    monkeypatch.setattr(robust.audit, 'run', lambda *args: pytest.fail('calcul inattendu'))
    f = folder / target
    f.write_bytes(f.read_bytes() + b' ')
    with pytest.raises(ValueError):
        robust.run(folder, root, limit=1)
    assert not root.exists()


@pytest.mark.parametrize('limit', [0, -1, 17, True, 1.0, '1'])
def test_limit_before_io(limit):
    with pytest.raises(ValueError, match='limit'):
        robust.run('absent', 'absent', limit=limit)


def test_refuse_mutated_sources_and_nested_outputs(tmp_path):
    folder = tmp_path/'jobs'
    args = inputs()
    local = tmp_path/'search.yaml'
    local.write_bytes(args['search'].read_bytes())
    args['search'] = local
    robust.prepare(**args, output_dir=folder)
    with pytest.raises(ValueError, match='hors des dossiers'):
        robust.run(folder, folder/'result')
    local.write_bytes(local.read_bytes() + b'\n')
    with pytest.raises(ValueError):
        robust.check(folder)


def test_refusal_is_not_a_losing_candidate(tmp_path, monkeypatch):
    folder, root = tmp_path/'jobs', tmp_path/'results'
    robust.prepare(**inputs(), output_dir=folder)
    calls = []

    def interrupted(job, dest):
        calls.append(job)
        dest.mkdir()
        return dict(ok=True, execution_complete=True, closure_confirmed=False)

    monkeypatch.setattr(robust.audit, 'run', interrupted)
    with pytest.raises(ValueError, match='non confirmé'):
        robust.run(folder, root)
    with pytest.raises(ValueError):
        robust.run(folder, root, resume=True)
    assert len(calls) == 1
    assert (root/'trial-001').is_dir()


def test_exclusion_and_gap(tmp_path):
    folder = tmp_path / 'results'
    folder.mkdir()
    with robust._locked(folder):
        with pytest.raises(ValueError, match='déjà utilisée'):
            with robust._locked(folder, write=True):
                pytest.fail('écriture concurrente')
    with robust._locked(folder, write=True):
        with pytest.raises(ValueError, match='déjà utilisée'):
            with robust._locked(folder):
                pytest.fail('lecture pendant écriture')
    (folder/'search.json').write_bytes(robust._encode({}))
    (folder/'trial-002').mkdir()
    manifest = dict(candidates=[dict(job=f'trial-{i:03}/job.json') for i in (1, 2)])
    with pytest.raises(ValueError, match='discontinu'):
        robust._prefix(folder, manifest, {})


def test_changes_compared_at_identical_coordinate():
    scenarios = [dict(id='n', kind='nominal'), dict(id='u', kind='isolated'), dict(id='uv', kind='joint')]
    rows = [dict(scenario=s, status=v) for s, v in zip(('n', 'u', 'uv'),
                                                       ('satisfied', 'unresolved', 'violated'))]
    control = dict(id='pitch', role='hard', observations=rows)
    other = dict(id='shape', role='observe', observations=deepcopy(rows))
    old = dict(scenarios=scenarios, projections=[dict(id='p', configuration='m', criteria=[control, other])])
    new = deepcopy(old)
    changed = new['projections'][0]['criteria'][0]['observations']
    changed[0]['status'], changed[2]['status'] = 'violated', 'satisfied'
    changed.reverse()
    new['projections'][0]['criteria'][1]['observations'][0]['status'] = 'violated'
    comparison = robust._contrasts([dict(id='a', result=old), dict(id='b', result=new),
                                    dict(id='c', result=None)])
    assert len(comparison) == 2 and comparison[1]['reference'] == 'a'
    assert [r['scenario'] for r in comparison[1]['nominal']] == ['n']
    assert comparison[0]['hard_criteria']['joint']['violated'] == 1
    assert comparison[1]['hard_criteria']['isolated']['unknown'] == 1
    assert [(r['scenario'], r['before']['status'], r['after']['status']) for r in comparison[1]['changes']] == [
        ('uv', 'violated', 'satisfied'), ('n', 'satisfied', 'violated')]
    json.dumps(comparison, allow_nan=False)


def test_new_grid_counts_real_offsets_not_scenario_names():
    def shifts(groups, coefficients):
        return robust._shifts(dict(
            uncertainties=[dict(id=i, fields=fields, delta=dict(value=value, unit=unit))
                           for i, fields, value, unit in groups],
            scenarios=[dict(id='x', coefficients=coefficients)]))['x']

    paired = shifts([('a', ['tube', 'bell'], 1, 'mm')], dict(a=1))
    independent = [('b', ['bell'], .2, 'cm'), ('c', ['tube'], .001, 'm')]
    assert paired == shifts(independent, dict(b=.5, c=1))
    assert paired != shifts(independent, dict(b=.5, c=-1))
    assert () == shifts(independent, dict(b=0, c=0))


@pytest.mark.parametrize('bad', ['missing', 'optimistic', 'interval', 'ratio', 'cent', 'boolean'])
def test_resolved_estimates_follow_all_three_peaks(bad):
    import math
    from didgeridoo_optimizer.tests.test_assembly_sensitivity import _passive

    _, obs = _passive()
    data = obs['acoustics']
    for group in [data['peaks']] + [[m['peak'] for m in level['selected_modes'].values()]
                                     for level in data['refinement_levels']]:
        for peak in group:
            hz = peak['frequency_hz']
            peak.update(frequency_estimate_hz=.125, refinement_interval_hz=[hz-.125, hz+.125])
    data['peaks'][0].update(frequency_hz=70.5, refinement_interval_hz=[70.375, 70.625])
    specs, rows = obs['effective_request']['criteria'], obs['criteria']
    specs[0]['tolerance'] = dict(value=30, unit='cent' if bad == 'cent' else 'Hz')
    specs[1]['tolerance'] = dict(value=.1, unit='1')
    rows[0]['convergence_estimate'] = 1200*.875/(math.log(2)*70) if bad == 'cent' else .875
    rows[1]['convergence_estimate'] = (180/70)*(.375/180+.875/70)
    robust._check_precision(obs)
    if bad == 'missing':
        rows[0].pop('convergence_estimate')
    elif bad == 'interval':
        data['peaks'][0]['refinement_interval_hz'][1] += .125
    else:
        rows[int(bad == 'ratio')]['convergence_estimate'] = False if bad == 'boolean' else 0.
    with pytest.raises(ValueError, match='raffinement'):
        robust._check_precision(obs)
