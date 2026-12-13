"""Historique synthétique à partir du programme public de coulisse, sans solveur."""
from copy import deepcopy
import json
from math import log2

import pytest

from didgeridoo_optimizer.nonlinear.passive_resonator import digest
from didgeridoo_optimizer.optimization.played_budget import estimate_played_budget
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_study as study
from didgeridoo_optimizer.reporting.study_progress import progress, render_progress
from didgeridoo_optimizer.tests.test_assembly_registers import synthetic
from didgeridoo_optimizer.tests.test_assembly_study import PLANS, fixed


# Hz des deux fenêtres de chaque position. L'octave compare les fenêtres finales.
PITCH = (143., 143., 70., 70.)
INTERVAL = (140.6, 140.6, 69.7, 69.7)
SPREAD = (140.6, 140., 70., 70.)
SUCCESS = (140., 140., 70., 70.)


@pytest.fixture(scope='module')
def history(tmp_path_factory):
    source = PLANS.parent / 'assembly_path'
    folder = tmp_path_factory.mktemp('slider') / 'ready'
    play.prepare(source / 'config.yaml', source / 'assembly.yaml', PLANS / 'slider_request.yaml',
                 PLANS / 'slider.yaml', output_dir=folder)
    plan, manifest = play._checked(folder)
    spec, _, _ = study._study(PLANS / 'slider_study.yaml', plan, manifest)

    def evaluate(*cases, pressure=3500., observe=False):
        rows = []
        for i, case in enumerate(cases, 1):
            values = {} if case is None else dict(position1=case[:2], position2=case[2:])
            row, = synthetic(plan, manifest, values, screened=case is None, pressure=pressure)['candidates']
            if case is None:
                row['criteria'].insert(0, dict(kind='static', id='native_geometry', observable='mechanics',
                                               configuration='all', scenario=None, window=None,
                                               role='hard', status='violated'))
                for binding in row['bindings']:
                    binding['row_indices'] = [j + 1 for j in binding['row_indices']]
                row.update(status='violated', errors=['proved_static_violation; played_not_evaluated'])
            row.update(candidate=i, observation_rows=[], blocking_rows=[
                j for j, c in enumerate(row['criteria']) if c['role'] == 'hard' and c['status'] != 'pass'])
            rows.append(row)
        first = next((r['candidate'] for r in rows if r['conforming']), None)
        report = dict(ok=True, status='complete', context_sha256=plan['context_sha256'],
                      candidates=rows, conforming=first is not None, witness=first,
                      unsupported=[], termination='poll_exhausted')
        raw = deepcopy(spec)
        if observe:
            raw['repeats'][0]['role'] = 'observe'
        result = study._evaluate(plan, manifest, play._combine(report, manifest), raw, dict(sha256=digest(raw)))
        return result, estimate_played_budget(plan)

    return evaluate


def test_native_program_and_complete_have_distinct_first_successes(history):
    cases = [PITCH, INTERVAL, SPREAD, SUCCESS, SUCCESS]
    # Oracle indépendant des contrôles de la coulisse, hors frontières.
    def cents(ratio):
        return abs(1200 * log2(ratio))

    expected = []
    for a, b, c, d in cases:
        native = max(cents(a / 140), cents(b / 140), cents(c / 70), cents(d / 70)) <= 10
        program = native and cents(b / d / 2) <= 8
        complete = program and max(cents(a / b), cents(c / d)) <= 5
        expected.append((native, program, complete))
    data = history(*cases)
    before = deepcopy(data)
    outcome = progress(*data)
    assert 'progress' not in data[0] and data == before
    assert (outcome['first_native'], outcome['first_complete']) == (2, 4)
    assert outcome['counts'] == dict(examined=5, native=4, native_incomplete=2, program=3, complete=2,
                                     violated=3, unresolved=0, extra_after_native=2, after_complete=1)
    rows = outcome['candidates']
    assert [(r['conforming'], r['program_conforming'], r['status'] == 'satisfied') for r in rows] == expected
    assert 'pitch' in {x['axis'] for x in rows[0]['violations']}
    assert [r['violations'][0]['axis'] for r in rows[1:3]] == ['comparison', 'repeat']
    assert set(rows[2]['passed_axes']) == {'control', 'pitch', 'comparison'}
    assert outcome['costs']['executed'] == dict(candidates=5, acquired_candidates=5, verified_scenarios=10)
    assert outcome['costs']['at_maximum'] == dict(candidates=8, scenarios=16, fits_no_cache=16,
                                                 trajectories=16, steps=576000)
    text = render_progress(outcome)
    for part in ('intervalle entre montages', 'tenue', 'hauteur jouée', 'aucun gain de temps',
                 'appels de trajectoire — 16', 'sans cache', 'déjà examiné'):
        assert part in text
    assert json.loads(json.dumps(outcome, allow_nan=False)) == outcome
    outcome['costs']['at_maximum']['steps'] = 1
    assert data == before


def test_show_local_pitch_without_overriding_the_aggregate(history):
    result, budget = history((140., 143., 70., 70.))
    diagnostic = progress(result, budget)
    pitches = [r for r in diagnostic['candidates'][0]['violations'] if r['axis'] == 'pitch']
    assert [(r['window'], r['status'], r['window_status']) for r in pitches] == [
        ('early', 'fail', 'pass'), ('late', 'fail', 'fail')]
    assert all(r['status_scope'] == 'criterion' for r in pitches)
    text = render_progress(diagnostic)
    assert 'fenêtre early dans la tolérance' in text and 'fenêtre late hors tolérance' in text
    assert 'critère entier — échec' in text
    assert not result['study_conforming']


def test_no_extrapolation_past_last_candidate(history):
    value = progress(*history(INTERVAL, SPREAD))
    assert value['first_native'] == 1 and value['first_complete'] is None
    assert value['counts']['extra_after_native'] == 1
    assert value['counts']['after_complete'] is None
    assert 'sans témoin complet dans cet historique' in render_progress(value)
    assert 'Un arrêt à ce témoin' not in render_progress(value)


def test_same_candidate_can_have_both_failures_and_unknowns(history):
    value = progress(*history((140., None, 70., 70.), pressure=4200.))
    assert value['first_native'] is value['first_complete'] is None
    assert value['counts']['extra_after_native'] is None
    row, = value['candidates']
    assert row['status'] == 'violated'
    assert {r['axis'] for r in row['violations']} == {'control'}
    assert {r['axis'] for r in row['unresolved']} == {'pitch', 'comparison', 'repeat'}
    text = render_progress(value)
    assert 'contrôle natif' in text and 'Inconnues' in text
    assert 'Après le premier' not in text


def test_static_screen_is_a_completed_check_without_play(history):
    value = progress(*history(None, (140., None, 70., 70.)))
    assert value['counts']['unresolved'] == value['counts']['violated'] == 1
    assert value['costs']['executed'] == dict(candidates=2, acquired_candidates=1, verified_scenarios=2)
    first, second = value['candidates']
    assert first['violations'][0]['axis'] == 'static'
    assert {r['status'] for r in first['unresolved']} == {'not_evaluated', 'unresolved'}
    assert not second['violations'] and second['status'] == 'unresolved'


def test_observed_spread_does_not_change_success(history):
    value = progress(*history(SPREAD, observe=True))
    assert value['first_native'] == value['first_complete'] == 1
    assert value['counts']['extra_after_native'] == value['counts']['after_complete'] == 0
    row, = value['candidates']
    assert not row['violations'] and not row['unresolved']
    assert row['observations'] == [dict(axis='repeat', id='tenue_courte', role='observe', status='violated')]
    assert 'Observations non bloquantes' in render_progress(value)


def test_no_intervals_and_unknown_observations_on_fixed_instrument(fixed):
    plan, manifest = fixed
    raw, source, _ = study._study(PLANS / 'fixed_study.yaml', plan, manifest)
    report = synthetic(plan, manifest, dict(essai=(70., 70.), pression_basse=(None, None)))
    report.update(conforming=True, witness=1, termination='poll_exhausted', unsupported=[])
    row, = report['candidates']
    row.update(blocking_rows=[], observation_rows=[j for j, r in enumerate(row['criteria'])
                                                   if r['role'] == 'observe'])
    result = study._evaluate(plan, manifest, report, raw, source)
    budget = estimate_played_budget(plan)
    value = progress(result, budget)
    candidate, = value['candidates']
    assert candidate['status'] == 'satisfied'
    assert 'comparison' not in candidate['passed_axes']
    assert [(r['axis'], r['status']) for r in candidate['observations']] == [
        ('pitch', 'unresolved'), ('repeat', 'unresolved')]
    assert value['costs']['per_candidate']['fits_no_cache'] == 1
    assert value['costs']['executed']['verified_scenarios'] == 2


def test_capacity_is_distinct_from_theoretical_maximum(history):
    result, budget = history(SUCCESS)
    budget['limits']['fits'] = 5
    budget.update(full_candidates_by_counts=2, insufficient_for_maximum=['fits'])
    value = progress(result, budget)
    assert value['costs']['at_maximum']['candidates'] == 8
    assert value['costs']['executed']['candidates'] == 1
    assert '2 au maximum' in render_progress(value)


@pytest.mark.parametrize('policy,cases', [('program', [INTERVAL, SUCCESS]), ('study', [SPREAD, SUCCESS])])
def test_stop_reconciled_at_the_correct_level(history, policy, cases):
    result, budget = history(*cases)
    result['program'].update(termination='assembly_witness_found', witness_policy=policy)
    assert progress(result, budget)['first_complete'] == 2
    result['program']['termination'] = 'candidate_budget'
    with pytest.raises(ValueError):
        progress(result, budget)


@pytest.mark.parametrize('tamper', [
    lambda r, b: r.update(ok=1),
    lambda r, b: r.update(status='partial'),
    lambda r, b: r['program'].update(status='partial'),
    lambda r, b: r['program'].update(termination='time_budget'),
    lambda r, b: r['program'].update(witness=True),
    lambda r, b: r['program'].update(program_witnesses=[1]),
    lambda r, b: r.update(study_conforming=False),
    lambda r, b: r.update(study_witnesses=[1]),
    lambda r, b: r['decisions'].pop(),
    lambda r, b: r['decisions'][0]['violations'].clear(),
    lambda r, b: r['registers'].update(context_sha256='0' * 64),
    lambda r, b: r['registers']['candidates'].reverse(),
    lambda r, b: r['program']['candidates'][0].update(candidate=1.),
    lambda r, b: r['program']['candidates'][0].update(units_complete=False),
    lambda r, b: r['program']['candidates'][0]['verified_scenarios'].pop(),
    lambda r, b: r['program']['candidates'][0]['criteria'][0].update(status='fail'),
    lambda r, b: r['program']['candidates'][0]['criteria'][0].update(value_si=None),
    lambda r, b: r['program']['candidates'][0]['comparisons'][0].update(candidate=2),
    lambda r, b: r['program']['candidates'][1]['comparisons'].clear(),
    lambda r, b: r['repeats']['candidates'][0]['groups'][0].update(role='observe'),
    lambda r, b: r['repeats']['candidates'][0]['groups'][0].update(status='satisfied'),
    lambda r, b: b['at_maximum'].update(candidates=1),
    lambda r, b: b['at_maximum'].update(steps=123),
    lambda r, b: b['scenario_details'].reverse(),
    lambda r, b: b.update(full_candidates_by_counts=0),
    lambda r, b: b.update(insufficient_for_maximum=['fits']),
    lambda r, b: r['program']['candidates'][0]['criteria'][0].update(configuration='absent'),
])
def test_refuse_partial_or_incoherent_views(history, tamper):
    data = history(SPREAD, SUCCESS)
    tamper(*data)
    with pytest.raises(ValueError):
        progress(*data)
