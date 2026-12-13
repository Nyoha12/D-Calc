"""Study stopping on synthetic window scalars. No fit or trajectory is scheduled."""
from copy import deepcopy
from itertools import product
import math
import random

import pytest

from didgeridoo_optimizer.nonlinear.register_target import evaluate_criteria
from didgeridoo_optimizer.optimization import played_search as core, played_witness as gate
from didgeridoo_optimizer.optimization.assembly_repeats import repeat_evidence
from didgeridoo_optimizer.pipeline import assembly_play as play, played_search as flow
from didgeridoo_optimizer.reporting.played_search import summary
from didgeridoo_optimizer.tests.test_assembly_play import FIXED, PLANS, kit, read, result, save


def _prepare(folder, inputs, program, study, *, comparisons=()):
    """Attach the policy in memory, independently of CLI compilation and replay."""
    play.prepare(*inputs, PLANS / program, output_dir=folder)
    contract, plan = flow.load_inputs(folder / 'job.json')
    manifest = read(folder / 'links.json')
    raw, origin = flow._source(study)
    manifest.update(witness_policy='study', study=raw, study_source=origin)
    manifest['comparisons'].extend(comparisons)
    source = dict(sha256=play._hash(play._encode(manifest)))
    policy = deepcopy({k: manifest[k] for k in ('links', 'comparisons', 'study', 'study_source')})
    plan['job']['metadata'] = dict(assembly_play_sha256=source['sha256'], assembly_study_stop=policy)
    plan['job']['search']['stop_on_witness'] = True
    core.validate_job(plan['job'])
    gate.check_program(contract, plan, manifest, source)
    return contract, plan, manifest, source


@pytest.fixture(scope='module')
def fixed(tmp_path_factory):
    inputs = (FIXED / 'config.yaml', FIXED / 'assembly.yaml', PLANS / 'fixed_request.yaml')
    return _prepare(tmp_path_factory.mktemp('fixed') / 'job', inputs,
                    'fixed_repeat.yaml', PLANS / 'fixed_study.yaml')


@pytest.fixture
def guided(kit, tmp_path):
    # An observed pitch can be the endpoint of a mandatory relation. It can
    # then be missing while the native obligations are still satisfied.
    request = read(kit[2])
    for part in request['projections']:
        for c in part['request']['criteria']:
            if c['id'] == 'toot_aigu':
                c['role'] = 'observe'
    raw, _ = flow._source(PLANS / 'study.yaml')
    raw['repeats'][0]['role'] = 'hard'
    inputs = (*kit[:2], save(tmp_path / 'request.json', request))
    extra = {
        'id': 'second', 'from': {'binding': 'aigu', 'window': 'early'},
        'to': {'binding': 'haut', 'window': 'late'}, 'role': 'hard',
        'ratio': [7, 5], 'tolerance_cents': 20}
    return _prepare(tmp_path / 'job', inputs, 'guided.yaml', save(tmp_path / 'study.json', raw),
                    comparisons=[extra])[1]


def _candidate(plan, samples):
    rows, units = [], []
    for s in plan['scenarios']:
        values = samples.get(s['id'], (110., 110.))
        windows = {name: dict(activity_rms_pa=200., pressure_max_pa=2000., duration_s=.5, frequency_hz=value)
                   for name, value in zip(('early', 'late'), values, strict=True)}
        native = evaluate_criteria(s['template'], windows)
        rows.extend(core.played_rows(s['template'], native['criteria'], s['configuration'], s['id']))
        units.append(dict(scenario=s['id'], configuration=s['configuration'], verified=True))
    return dict(candidate=1, criteria=rows, units=units, units_complete=True,
                **core.verdict(rows, units_complete=True))


def _trial(plan, samples, *, acquire=None):
    def evaluate(point, alternative, i, stage):
        if acquire is not None:
            return summary(samples[i - 1])
        return _candidate(plan, samples[i - 1])

    return core.poll(plan['variables'], plan['initial'], plan['alternatives'], plan['job']['search'],
                     len(samples), evaluate, interval_check=gate.interval_check(plan, acquire=acquire),
                     study_check=gate.study_check(plan, acquire=acquire))


def _pitches(early, late, bass, top):
    return dict(courtA=(early, late), longB=(bass, top))


def _decisions(trial):
    return [(d.get('mandatory_intervals'), d.get('mandatory_repeats'))
            for d in trial['decisions'] if 'candidate' in d]


def test_joint_stop_keeps_first_native_witness_and_reacquires_once(guided):
    samples = [_pitches(147., 146., 125., 205.8), _pitches(146., 146., 125.9, None),
               _pitches(147., None, 125., 205.8), _pitches(147., 147., 125., None),
               _pitches(147., 147., 125., 205.8), _pitches(147., 147., 125., 205.8)]
    trial = _trial(guided, samples)
    assert _decisions(trial) == [('satisfied', 'violated'), ('violated', 'satisfied'),
                                 ('satisfied', 'unresolved'), ('unresolved', 'satisfied'),
                                 ('satisfied', 'satisfied')]
    assert trial['termination'] == 'assembly_witness_found'
    rows = trial['history']
    assert len(rows) == 5 and trial['witness'] is trial['best'] is rows[0]
    assert all(r['conforming'] and r['max_violation_normalized'] == 0 for r in rows)
    assert all('mandatory_intervals' not in r and 'mandatory_repeats' not in r for r in rows)
    assert any(r['id'] == 'haut' and r['status'] == 'fail' for r in rows[-1]['criteria'])
    assert _trial(guided, samples[:4])['termination'] == 'candidate_budget'

    acquired = []

    def acquire(record):
        assert 'criteria' not in record
        acquired.append(record['candidate'])
        return rows[record['candidate'] - 1]

    replay = _trial(guided, rows, acquire=acquire)
    assert acquired == [1, 2, 3, 4, 5]
    assert replay['decisions'] == trial['decisions'] and replay['termination'] == trial['termination']
    assert replay['witness'] == summary(rows[0])

    for relation in guided['job']['metadata'][gate.STUDY_KEY]['comparisons']:
        relation['role'] = 'observe'
    assert _decisions(_trial(guided, [samples[1]])) == [('satisfied', 'satisfied')]


def test_scalar_oracle_for_every_combination_and_first_joint_witness(guided):
    def expected(point):
        early, late, bass, top = point
        if bass is None or abs(bass - 125.) > 1:
            return None, None
        intervals = 'satisfied'
        if early is None or top is None:
            intervals = 'unresolved'
        if early is not None and (abs(1200 * math.log2(6*bass/(5*early))) > 40 or
                                  (top is not None and abs(1200 * math.log2(5*top/(7*early))) > 20)):
            intervals = 'violated'
        if early is None or late is None:
            return intervals, 'unresolved'
        spread = abs(1200 * math.log2(early / late))
        return intervals, 'violated' if spread > 8 else 'satisfied'

    points = list(product((146., 147., 148., None), (146., 147., 148., None),
                          (125., 125.9, 126.1, None), (205.8, 210., None)))
    assert len(points) == 192
    for point in points:
        trial = _trial(guided, [_pitches(*point)])
        assert _decisions(trial) == [expected(point)], point
        assert (trial['termination'] == 'assembly_witness_found') == (expected(point) == ('satisfied',)*2)

    random.Random(3701).shuffle(points)
    for i in range(0, len(points), 8):
        batch = points[i:i + 8]
        outcomes = list(map(expected, batch))
        native = next((k for k, item in enumerate(outcomes, 1) if item != (None, None)), None)
        first = next((k for k, item in enumerate(outcomes, 1) if item == ('satisfied',)*2), None)
        trial = _trial(guided, [_pitches(*p) for p in batch])
        assert _decisions(trial) == outcomes[:first]
        assert (trial['witness'] and trial['witness']['candidate']) == native
        assert trial['termination'] == ('assembly_witness_found' if first else 'candidate_budget')


def test_empty_interval_set_and_observations_do_not_block(fixed):
    _, plan, manifest, _ = fixed
    assert gate.study_enabled(plan['job']) and not gate.enabled(plan['job'])
    assert gate.interval_check(plan) is None
    samples = [dict(essai=(70., 70.3), pression_basse=(70., 70.)),
               dict(essai=(70., 70.), pression_basse=(70., None))]
    trial = _trial(plan, samples)
    assert _decisions(trial) == [('satisfied', 'violated'), ('satisfied', 'satisfied')]
    assert trial['termination'] == 'assembly_witness_found'
    rows = [dict(r, verified_scenarios=['essai', 'pression_basse']) for r in trial['history']]
    report = dict(candidates=rows, ok=True, status='complete', physical_validation=False)
    study = manifest['study']
    groups = repeat_evidence(study['repeats'], study['registers'], plan, manifest, report)['candidates']
    assert [g['groups'][0]['status'] for g in groups] == [d[1] for d in _decisions(trial)]
    assert groups[-1]['groups'][1]['status'] == 'unresolved'
    off_target = [dict(essai=(70., 70.), pression_basse=(70., 80.))]
    assert _trial(plan, off_target)['termination'] == 'assembly_witness_found'

    changed = deepcopy(plan)
    policy = changed['job']['metadata'][gate.STUDY_KEY]
    policy['study']['repeats'][1]['role'] = 'hard'
    assert _decisions(_trial(changed, samples)) == [('satisfied', 'violated'), ('satisfied', 'unresolved')]
    assert _decisions(_trial(changed, off_target)) == [('satisfied', 'violated')]
    mixed = [dict(essai=(70., 70.3), pression_basse=(70., None))]
    assert _decisions(_trial(changed, mixed)) == [('satisfied', 'violated')]
    policy['links'].pop()
    policy['study']['registers'].pop()
    policy['study']['repeats'].pop()
    assert _trial(changed, samples)['termination'] == 'assembly_witness_found'


def test_reacquisition_rejects_reassignment_and_unverified_scenarios(fixed):
    plan = fixed[1]
    check = gate.study_check(plan)
    valid = _candidate(plan, dict(essai=(70., 70.)))
    assert check(valid)['mandatory_repeats'] == 'satisfied'
    for change in (dict(criteria=[]), dict(units_complete=False), dict(conforming=False)):
        assert check(dict(valid, **change))['mandatory_repeats'] == 'unresolved'
    for mutation in (dict(verified=1), dict(configuration='other'), dict(scenario='pression_basse')):
        row = deepcopy(valid)
        row['units'][0].update(mutation)
        with pytest.raises(ValueError, match='réattribués'):
            check(row)
    for mutation in (dict(candidate=2), dict(target_si=71.), dict(scenario='pression_basse'),
                     dict(configuration='other'), dict(role='observe'), dict(unit_si='cent')):
        row = deepcopy(valid)
        next(c for c in row['criteria'] if c['id'] == 'nominal').update(mutation)
        with pytest.raises(ValueError):
            check(row)
    for mutation in (dict(candidate=2), dict(alternative='other')):
        with pytest.raises(ValueError, match='Candidat réattribué'):
            gate.study_check(plan, acquire=lambda _: dict(valid, **mutation))(dict(summary(valid), alternative='nominal'))


def test_job_policy_is_exact_and_exclusive(fixed):
    pristine = fixed[1]['job']
    assert gate.study_enabled(dict(metadata={gate.STUDY_KEY: None}))
    assert not gate.study_enabled(dict(metadata={gate.KEY: {}}))
    assert gate.study_check(dict(job={})) is None
    mutations = [
        lambda j, p: j['input'].update(kind='fixed'),
        lambda j, p: j['search'].update(stop_on_witness=False),
        lambda j, p: j['search'].update(starts={}),
        lambda j, p: j['metadata'].update(assembly_interval_stop=None),
        lambda j, p: j['metadata'].pop('assembly_play_sha256'),
        lambda j, p: j['metadata'].update(assembly_study_stop=None),
        lambda j, p: p.update(extra=True),
        lambda j, p: p.pop('comparisons'),
        lambda j, p: p.update(links=[]),
        lambda j, p: p.update(links=p['links'][:1]*513),
        lambda j, p: p['links'][0].pop('projection'),
        lambda j, p: p['study_source'].update(path='relative.yaml'),
        lambda j, p: p['study_source'].update(sha256='ab' * 31),
        lambda j, p: p['study_source'].update(extra=True),
        lambda j, p: p['study'].update(schema='future'),
        lambda j, p: p['study'].update(ignore=True),
        lambda j, p: p['study']['registers'].pop(),
        lambda j, p: p['study']['registers'][0].update(register='other'),
        lambda j, p: p['study']['repeats'][0].update(role='observe'),
        lambda j, p: p['study']['repeats'][1].update(max_spread_cents=True),
        lambda j, p: p['study']['repeats'][1]['points'][0].update(window='unknown'),
    ]
    for mutate in mutations:
        job = deepcopy(pristine)
        mutate(job, job['metadata'][gate.STUDY_KEY])
        with pytest.raises(ValueError):
            gate.validate_policy(job)


def test_manifest_and_plan_must_agree_before_search(fixed):
    contract, plan, manifest, source = fixed
    for mutation in (dict(mode='selected'), dict(witness_policy='program'), dict(sha256={}),
                     dict(links=[]), dict(comparisons=[{}]), dict(study={}), dict(study_source={})):
        with pytest.raises(ValueError, match='manifeste'):
            gate.check_program(contract, plan, dict(manifest, **mutation), source)
    with pytest.raises(ValueError, match='manifeste'):
        gate.check_program(contract, plan, manifest, dict(sha256='0'*64))
    with pytest.raises(ValueError, match='Liaisons différentes'):
        gate.check_links(contract, plan, manifest['links'][:1])
    for change in ('target', 'overlap', 'protocol', 'ratio'):
        edited = deepcopy(plan)
        first, second = [s['template'] for s in edited['scenarios']]
        if change == 'target':
            first['criteria'][-1]['target']['value'] += 1
        elif change == 'overlap':
            first['windows'][1]['start_step'] -= 1
        elif change == 'protocol':
            second['observation']['hop_steps'] = 1000  # Even an observation must be well formed.
        else:
            first['criteria'].append(dict(id='ratio', observable='frequency_ratio', role='hard',
                                          windows=['early', 'late'], minimum=dict(value=1.01, unit='1')))
        with pytest.raises(ValueError):
            gate.check_program(contract, edited, manifest, source)


def test_poll_refuses_conflicting_or_malformed_callbacks(fixed):
    plan = fixed[1]
    search = plan['job']['search']
    for options in (dict(descriptive=True), dict(starts={}), dict(interval_check=lambda _: 'satisfied')):
        with pytest.raises(ValueError):
            core.poll([], [], ['nominal'], search, 1, None, study_check=gate.study_check(plan), **options)
    for invalid in (None, dict(mandatory_intervals='satisfied'),
                    dict(mandatory_intervals='satisfied', mandatory_repeats=True)):
        with pytest.raises(ValueError, match='Invalid study decision'):
            core.poll([], [], ['nominal'], search, 1,
                      lambda *args: _candidate(plan, dict(essai=(70., 70.))),
                      study_check=lambda _: invalid)
