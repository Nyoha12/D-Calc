"""Prescribed interval stopping, with scalar oracles and a real screened search.

No synthetic row is passed to the public result reader as player evidence.
"""
from copy import deepcopy

import pytest

from didgeridoo_optimizer.nonlinear.register_target import evaluate_criteria
from didgeridoo_optimizer.optimization import played_search as core, played_witness as gate
from didgeridoo_optimizer.pipeline import assembly_play, played_search as flow
from didgeridoo_optimizer.reporting import assembly_performance as ledger, played_search as report
from didgeridoo_optimizer.tests.test_assembly_play import kit, PLANS
from didgeridoo_optimizer.tests.test_prepare_profile_assembly import result, read, save


@pytest.fixture
def prepared(kit, tmp_path):
    """Build the native JOB directly to exercise admission independently of the CLI."""
    folder = tmp_path / 'prepared'
    folder.mkdir()
    paths = assembly_play._inputs(*kit, PLANS / 'search.yaml', None)
    files, manifest = assembly_play._compile(paths, folder)
    manifest['witness_policy'] = 'program'
    manifest['comparisons'].append({
        'id': 'second', 'from': {'binding': 'aigu', 'window': 'early'},
        'to': {'binding': 'haut', 'window': 'late'}, 'role': 'hard',
        'ratio': [7, 5], 'tolerance_cents': 20})
    files['links.json'] = assembly_play._encode(manifest)
    assembly_play._write(folder, files)
    path = folder / 'job.json'
    job = read(path)
    job['search']['stop_on_witness'] = True
    job['metadata'] = dict(assembly_play_sha256=assembly_play._hash(files['links.json']),
                           assembly_interval_stop={k: manifest[k] for k in ('links', 'comparisons')})
    return save(path, job)


# The first candidate fails the 5/6 comparison, the second has no upper
# frequency for 7/5, and the third satisfies both. The endpoints need not
# all have hard pitch targets. The observed target of 210 Hz still fails.
PITCHES = [(146., 125.8, 205.9), (147., 125., None), (147., 125., 205.8)]


def synthetic(plan, pitches=PITCHES):
    def evaluate(values, alternative, i, stage):
        high, low, upper = pitches[i - 1]
        rows, units = [], []
        for s in plan['scenarios']:
            windows = {name: dict(activity_rms_pa=200., pressure_max_pa=2000., duration_s=.5,
                                  frequency_hz=high if s['id'] == 'courtA' else low if name == 'early' else upper)
                       for name in ('early', 'late')}
            native = evaluate_criteria(s['template'], windows)
            rows.extend(core.played_rows(s['template'], native['criteria'], s['configuration'], s['id']))
            units.append(dict(scenario=s['id'], configuration=s['configuration'], verified=True))
        return dict(criteria=rows, units=units, units_complete=True, file=f'candidate-{i:03d}/candidate.json',
                    **core.verdict(rows, units_complete=True))

    return core.poll(plan['variables'], plan['initial'], plan['alternatives'], plan['job']['search'],
                     plan['job']['budgets']['candidates'], evaluate, interval_check=gate.interval_check(plan))


def test_discrete_oracle_for_interval_stops(prepared):
    """Eight candidates at a time. No sampler, acoustic model or player trajectories."""
    from collections import Counter
    from itertools import product
    import math
    import random

    plan = flow.preflight(prepared)
    pitches = list(product((None, 145.5, 145.9, 146.5, 147., 147.55, 147.8, 148.),
                           (None, 123.9, 124., 124.4, 125., 125.6, 126., 126.1),
                           (None, 195., 202.5, 204., 205.8, 206.5, 208., 210.)))

    def expected(values):
        high, low, top = values
        # Absolute D3 and 125 Hz obligations, then directed intervals. A
        # missing upper note cannot conceal a demonstrated 5/6 violation.
        if (high is None or low is None or abs(low - 125.) > 1
                or abs(1200 * math.log2(high / 440.) + 1900) > 12):
            return None
        if abs(1200 * math.log2(6 * low / (5 * high))) > 40:
            return 'violated'
        if top is None:
            return 'unresolved'
        return 'violated' if abs(1200 * math.log2(5 * top / (7 * high))) > 20 else 'satisfied'

    assert len(set(pitches)) == 512
    assert plan['job']['budgets']['candidates'] == 8
    single = deepcopy(plan)
    single['job']['budgets']['candidates'] = 1
    for point in pitches:
        trial = synthetic(single, [point])
        assert trial['decisions'][0].get('mandatory_intervals') == expected(point)
        assert (trial['termination'] == 'assembly_witness_found') == (expected(point) == 'satisfied')
    random.Random(3501).shuffle(pitches)
    counts = Counter()
    for i in range(0, len(pitches), 8):
        batch = pitches[i:i + 8]
        outcomes = list(map(expected, batch))
        native = next((k for k, item in enumerate(outcomes, 1) if item is not None), None)
        first = next((k for k, item in enumerate(outcomes, 1) if item == 'satisfied'), None)
        trial = synthetic(plan, batch)
        assert len(trial['history']) == (first or len(batch))
        assert (trial['witness'] and trial['witness']['candidate']) == native
        assert trial['termination'] == ('assembly_witness_found' if first else 'candidate_budget')
        decisions = [d.get('mandatory_intervals') for d in trial['decisions'] if 'candidate' in d]
        assert decisions == outcomes[:first]
        counts['none' if first is None else 'first' if first == native else 'later'] += 1
    assert counts == {'none': 25, 'first': 15, 'later': 24}


def test_first_complete_joint_witness_without_rescoring(prepared):
    contract, plan = flow.load_inputs(prepared)
    search = synthetic(plan)
    assert search['termination'] == 'assembly_witness_found'
    assert [r['mandatory_intervals'] for r in search['decisions'] if 'candidate' in r] == [
        'violated', 'unresolved', 'satisfied']
    assert search['witness']['candidate'] == search['best']['candidate'] == 1
    assert [r['max_violation_normalized'] for r in search['history']] == [0., 0., 0.]
    assert all(r['conforming'] for r in search['history'])
    assert any(r['id'] == 'haut' and r['status'] == 'fail' for r in search['history'][2]['criteria'])

    # Independent use of the public programme combination logic, on synthetic rows only.
    candidates = [dict(row, verified_scenarios=[u['scenario'] for u in row['units']])
                  for row in search['history']]
    combined = assembly_play._combine(dict(candidates=candidates, termination=search['termination']),
                                      read(prepared.parent / 'links.json'))
    assert combined['program_witnesses'] == [3]
    assert combined['program_conforming']

    # Rebuild from native summaries and re-open the designated scalar rows.
    files = {r['file']: r for r in search['history']}
    saved = dict(search, history=[report.summary(r) for r in search['history']],
                 best=report.summary(search['best']), witness=report.summary(search['witness']))
    result = dict(conforming=True, search=saved, counters=dict(candidates=len(files)))
    ledger._check_search(contract, plan, result, read=files.__getitem__)
    with pytest.raises(ValueError, match='Relecture obligatoire'):
        ledger._check_search(contract, plan, result)
    forged = deepcopy(result)
    forged['search']['decisions'][0]['mandatory_intervals'] = 'satisfied'
    with pytest.raises(ValueError, match='Historique'):
        ledger._check_search(contract, plan, forged, read=files.__getitem__)
    forged = deepcopy(result)
    forged['search']['termination'] = 'candidate_budget'
    with pytest.raises(ValueError, match='Historique'):
        ledger._check_search(contract, plan, forged, read=files.__getitem__)
    last = files['candidate-003/candidate.json']
    next(r for r in last['criteria'] if r['id'] == 'grave')['value_si'] = 126.
    with pytest.raises(ValueError, match='prématuré'):
        ledger._check_search(contract, plan, result, read=files.__getitem__)


def test_budget_native_failure_and_observation_policy(prepared):
    _, plan = flow.load_inputs(prepared)
    job = plan['job']
    job['budgets']['candidates'] = 2
    search = synthetic(plan)
    assert search['termination'] == 'candidate_budget'
    assert search['witness']['candidate'] == 1
    assert len(search['history']) == 2

    # Both ratios are exact on the first candidate, but native pitch targets fail.
    search = synthetic(plan, [(144., 120., 201.6), PITCHES[-1]])
    assert search['termination'] == 'assembly_witness_found'
    assert search['witness']['candidate'] == 2
    assert 'mandatory_intervals' not in search['decisions'][0]
    job['metadata'][gate.KEY]['comparisons'][1]['role'] = 'observe'
    observed = synthetic(plan)
    assert observed['termination'] == 'assembly_witness_found' and len(observed['history']) == 2
    del job['metadata'][gate.KEY]
    original = synthetic(plan)
    assert original['termination'] == 'feasible_witness_found'
    assert len(original['history']) == 1
    assert 'mandatory_intervals' not in original['decisions'][0]


def test_gate_rejects_reassignment_and_unverified_scenarios(prepared):
    _, plan = flow.load_inputs(prepared)
    check = gate.interval_check(plan)
    valid = synthetic(plan)['history'][-1]
    assert check(valid) == 'satisfied'
    assert check(dict(valid, conforming=False)) == 'unresolved'
    assert check(dict(valid, criteria=[])) == 'unresolved'
    assert check(dict(valid, units_complete=False)) == 'unresolved'
    for mutation in (dict(verified=1), dict(configuration='long_large'), dict(scenario='longB')):
        row = deepcopy(valid)
        row['units'][0].update(mutation)
        with pytest.raises(ValueError, match='réattribués'):
            check(row)
    next(r for r in valid['criteria'] if r['id'] == 'grave')['candidate'] = 2
    with pytest.raises(ValueError, match='mélangés'):
        check(valid)


def test_refuse_decoupled_or_unpinned_controls_before_science(prepared, tmp_path):
    contract, plan = flow.load_inputs(prepared)
    pristine = read(prepared)
    links = pristine['metadata'][gate.KEY]['links']
    with pytest.raises(ValueError, match='Liaisons différentes'):
        ledger._check_links(contract, plan, links[:-1])
    mutations = [
        lambda j: j['input'].update(kind='fixed'),
        lambda j: j['search'].update(stop_on_witness=False),
        lambda j: j['metadata'].pop('assembly_play_sha256'),
        lambda j: j['metadata'].update(assembly_interval_stop=None),
        lambda j: j['metadata'][gate.KEY].update(extra=True),
        lambda j: j['metadata'][gate.KEY]['links'][0].pop('projection'),
        lambda j: j['metadata'][gate.KEY]['comparisons'][0]['to'].update(window='late'),
        lambda j: [x.update(role='observe') for x in j['metadata'][gate.KEY]['comparisons']],
    ]
    for mutate in mutations:
        job = deepcopy(pristine)
        mutate(job)
        with pytest.raises(ValueError):
            gate.validate_policy(job)
    edited = deepcopy(pristine)
    edited['metadata'][gate.KEY]['comparisons'][0]['ratio'].reverse()
    save(prepared, edited)
    with pytest.raises(ValueError, match='manifeste'):
        flow.run(prepared, tmp_path / 'new')
    assert not (tmp_path / 'new').exists()
    save(prepared, pristine)
    for path in ('didgeridoo_optimizer/optimization/played_witness.py',
                 'didgeridoo_optimizer/optimization/played_intervals.py', None):
        forged = deepcopy(plan)
        if path:
            forged['producer']['loaded_sources_sha256'].pop(path)
        else:
            forged['inputs'].pop('assembly_links')
        forged['context_sha256'] = flow.digest({k: v for k, v in forged.items() if k != 'context_sha256'})
        with pytest.raises(ValueError, match='producer sources|assembly interval source'):
            flow.check_plan(forged)
    manifest = prepared.parent / 'links.json'
    saved = read(manifest)
    for mutation in (dict(mode='selected'), dict(witness_policy='other'), dict(sha256={})):
        save(manifest, dict(saved, **mutation))
        with pytest.raises(ValueError):
            flow.check_plan(plan)
        edited = deepcopy(pristine)
        edited['metadata']['assembly_play_sha256'] = assembly_play._hash(manifest.read_bytes())
        save(prepared, edited)
        with pytest.raises(ValueError, match='manifeste'):
            flow.preflight(prepared)


def test_real_static_rejection_has_no_interval_or_witness(prepared, tmp_path, monkeypatch):
    job = read(prepared)
    job['budgets']['candidates'] = 1
    save(prepared, job)
    plan = flow.preflight(prepared)
    launch = flow.launch

    def static_only(kind, *args, **kwargs):
        assert kind == 'static'
        return launch(kind, *args, **kwargs)

    monkeypatch.setattr(flow, 'launch', static_only)
    out = tmp_path / 'screened'
    receipt = flow.run(prepared, out)
    assert receipt['ok'] and receipt['termination'] == 'candidate_budget'
    assert receipt['counters']['fits'] == receipt['counters']['trajectories'] == 0
    evidence = ledger.read_performance(out, plan, job['metadata'][gate.KEY]['links'])
    assert evidence['witness'] is None and not evidence['conforming']
    assert not evidence['candidates'][0]['verified_scenarios']
    assert 'mandatory_intervals' not in read(out / 'result.json')['search']['decisions'][0]
