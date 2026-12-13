"""Manufacturing evidence on real finite geometry and synthetic played windows.

Nothing is passed to the public result reader as measured or simulated sound.
"""
from copy import deepcopy
import json
import math

import pytest

from didgeridoo_optimizer.optimization.assembly_robustness import decide
from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.optimization.played_budget import estimate_played_budget
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_robust as robust
from didgeridoo_optimizer.pipeline import assembly_study as study, played_search
from didgeridoo_optimizer.reporting.assembly_comparison import compare, render_comparison
from didgeridoo_optimizer.reporting.study_progress import progress
from didgeridoo_optimizer.tests.test_assembly_registers import synthetic
from didgeridoo_optimizer.tests.test_assembly_robust import AP, inputs
from didgeridoo_optimizer.tests.test_assembly_robustness import _synthetic
from didgeridoo_optimizer.tests.test_study_progress import PITCH, INTERVAL, SPREAD, SUCCESS


CENTRE, SECOND, OUTSIDE, FOURTH = [f'candidate_{i:03d}' for i in range(1, 5)]


@pytest.fixture(scope='module')
def grid(tmp_path_factory):
    """Four profiles, each at ±0.2 mm and at nominal length, without an acoustic solve."""
    folder = tmp_path_factory.mktemp('grids')
    settings = inputs('slider')
    spec = read_request(AP / 'slider_request.yaml')[0]
    for part, length, tolerance in zip(spec['projections'], (600.4, 989.8), (1.5, 1.2), strict=True):
        part['request']['modes'] = []
        part['request']['criteria'][0] = dict(
            id='length', observable='geometry', expression={'total_length': True}, unit='m', scope={},
            level='geometry', role='hard', target=dict(value=length, unit='mm'),
            tolerance=dict(value=tolerance, unit='mm'))
    settings['request'] = folder / 'request.json'
    settings['request'].write_text(json.dumps(spec))
    prepared = folder / 'grid'
    robust.prepare(**settings, output_dir=prepared)
    response = robust.run(prepared, folder / 'results')
    assert response['ok']
    decision = response['decision']
    _, plans = robust._checked(prepared)
    # Independent arithmetic in mm. Each position sees the same cut.
    for row, (tube, travel) in zip(decision['candidates'], [(0, 0), (0, -1), (1, 0), (1, -1)], strict=True):
        margins = [min(1-abs(tube+cut-.4)/1.5, 1-abs(tube+travel+cut+.2)/1.2) for cut in (-.2, 0, .2)]
        assert row['worst_margin'] == pytest.approx(min(margins))
    assert decision['passive_best'] == [CENTRE]

    # Reuse the admitted geometry, keep the same obligations and remove search freedoms.
    examples = {}
    frozen = dict(spec, variables=[])
    del frozen['catalogue']
    request = folder / 'frozen.json'
    request.write_text(json.dumps(frozen))
    for item, plan in zip(decision['candidates'], plans, strict=True):
        if item['passive_status'] != 'satisfied':
            continue
        key = item['id']
        source = folder / (key + '.json')
        source.write_text(json.dumps(plan['nominal']))
        play.prepare(settings['config'], source, request, AP / 'slider.yaml', output_dir=folder / key)
        native, manifest = play._checked(folder / key)
        raw, origin, _ = study._study(AP / 'slider_study.yaml', native, manifest)
        static = played_search.static_unit(dict(plan=native, values=[], alternative='nominal'))
        assert all(r['status'] == 'satisfied' for r in static['rows'])
        examples[key] = native, manifest, raw, origin, static['rows']

    def evaluate(key, pitches, *, pressure=3500., observe=False):
        plan, manifest, raw, origin, rows = examples[key]
        samples = dict(position1=pitches[:2], position2=pitches[2:])
        report = synthetic(plan, manifest, samples, pressure=pressure)
        row, = report['candidates']
        for binding in row['bindings']:
            binding['row_indices'] = [j + len(rows) for j in binding['row_indices']]
        row['criteria'][:0] = deepcopy(rows)
        row.update(variables_si=[], static_projections=['short', 'long'], observation_rows=[],
                   blocking_rows=[i for i, c in enumerate(row['criteria']) if c['status'] not in ('pass', 'satisfied')])
        report.update(context_sha256=plan['context_sha256'], witness=1 if row['conforming'] else None,
                      conforming=row['conforming'], termination='poll_exhausted', unsupported=[])
        if observe:
            raw = deepcopy(raw)
            raw['repeats'][0]['role'] = 'observe'
        result = study._evaluate(plan, manifest, report, raw, origin)
        result['progress'] = progress(result, estimate_played_budget(plan))
        return result

    return decision, evaluate


def test_keep_less_promising_profiles_and_unexamined_studies(grid):
    decision, evaluate = grid
    nothing = compare(decision, {})
    assert nothing['pending'] == nothing['admitted'] == [CENTRE, SECOND, FOURTH]
    assert not nothing['examined'] and not nothing['witnesses_nominal_play_and_passive_grid']
    assert [r['status'] for r in nothing['candidates']] == [
        'unexamined', 'unexamined', 'not_admitted', 'unexamined']
    assert nothing['candidates'][2]['fabrication']['counterexamples']
    assert 'Contre-exemple' in render_comparison(nothing)
    assert ' · valeur ' in render_comparison(nothing) and ' · tolérance ' in render_comparison(nothing)
    studies = {SECOND: evaluate(SECOND, SUCCESS), CENTRE: evaluate(CENTRE, SPREAD)}
    before = deepcopy((decision, studies))
    comparison = compare(decision, studies)
    assert comparison['examined'] == [CENTRE, SECOND] and comparison['pending'] == [FOURTH]
    assert comparison['passive_best'] == [CENTRE]
    assert comparison['witnesses_nominal_play_and_passive_grid'] == [SECOND]
    assert all(r['play_on_grid'] == 'unresolved' for r in comparison['candidates'])
    assert not any(comparison[k] for k in ('physical_validation', 'continuous_robustness_certified',
                                          'global_optimum_proven'))
    assert [o['criterion'] for o in comparison['untested_on_grid']] == ['hauteur', 'hauteur']
    assert json.loads(json.dumps(comparison, allow_nan=False)) == comparison
    text = render_comparison(comparison)
    assert 'En tête sur la grille passive mais en échec au jeu nominal · ' + CENTRE in text
    assert 'Témoins limités à la grille passive et au jeu nominal · ' + SECOND in text
    assert 'Tenue tenue_courte (obligation) · en échec · marge -' in text
    assert 'marge +8 cents' in text and 'Obligation non vérifiée sur grille · short/hauteur' in text
    assert 'Le jeu sous écarts de fabrication reste inconnu' in text
    assert 'Marge passive limitante' in text and 'cible 140 Hz · early 140.6 Hz · late 140 Hz' in text
    assert {p['target_hz'] for p in comparison['candidates'][0]['nominal_play']['pitches']} == {70., 140.}
    comparison['candidates'][0]['nominal_play']['repeats'].clear()
    comparison['candidates'][2]['fabrication']['counterexamples'].clear()
    assert before == (decision, studies)


def test_one_complete_candidate_required_no_compensation(grid):
    decision, evaluate = grid
    value = compare(decision, {CENTRE: evaluate(CENTRE, INTERVAL), SECOND: evaluate(SECOND, SPREAD),
                               FOURTH: evaluate(FOURTH, (140., 140., 70., None))})
    assert not value['pending'] and not value['witnesses_nominal_play_and_passive_grid']
    first, second, _, fourth = value['candidates']
    assert [r['status'] for r in (first, second, fourth)] == ['violated', 'violated', 'unresolved']
    game = first['nominal_play']
    assert game['conforming'] and not game['program_conforming']
    assert game['comparisons'][0]['margin_cents'] == pytest.approx(8 - abs(1200*math.log2(140.6/69.7/2)))
    assert second['nominal_play']['program_conforming']
    assert second['nominal_play']['repeats'][0]['margin_cents'] == pytest.approx(5 - 1200*math.log2(140.6/140))
    assert {q['axis'] for q in fourth['nominal_play']['unresolved']} == {'pitch', 'comparison', 'repeat'}
    assert fourth['nominal_play']['comparisons'][0]['margin_cents'] is None
    assert 'marge indéterminée' in render_comparison(value)


def test_observation_alone_does_not_remove_a_witness(grid):
    decision, evaluate = grid
    value = compare(decision, {CENTRE: evaluate(CENTRE, SPREAD, observe=True)})
    assert value['witnesses_nominal_play_and_passive_grid'] == [CENTRE]
    observations = value['candidates'][0]['nominal_play']['observations']
    assert observations == [dict(axis='repeat', id='tenue_courte', role='observe', status='violated')]
    assert 'Observation' in render_comparison(value)


def test_native_failure_and_unknown_window_remain_visible(grid):
    decision, evaluate = grid
    value = compare(decision, {CENTRE: evaluate(CENTRE, (140., 140., 70., None), pressure=4500.),
                               SECOND: evaluate(SECOND, PITCH)})
    row = value['candidates'][0]['nominal_play']
    assert row['status'] == 'violated' and row['unresolved'] and row['violations']
    assert not value['witnesses_nominal_play_and_passive_grid']
    assert 'hauteur jouée' in render_comparison(value)


@pytest.mark.parametrize('change', [
    lambda d: d.update(execution_complete=False),
    lambda d: d.update(physical_validation=True),
    lambda d: d.update(continuous_robustness_certified=True),
    lambda d: d.update(global_optimum_proven=True),
    lambda d: d.update(pareto=[SECOND]),
    lambda d: d.update(passive_best=[OUTSIDE]),
    lambda d: d.update(passive_best=[SECOND]),
    lambda d: d['candidates'][0]['worst_limiting'].clear(),
    lambda d: d['candidates'][0].update(id=SECOND),
    lambda d: d['candidates'][0].update(passive_status='unexamined'),
    lambda d: d['candidates'][0].update(worst_margin=float('nan')),
    lambda d: d['candidates'][2]['counterexamples'].clear(),
    lambda d: d['obligations'][1]['request']['target'].update(value=141.),
])
def test_bad_grid_or_other_pitch_request_refused(grid, change):
    decision, evaluate = grid
    altered = deepcopy(decision)
    change(altered)
    with pytest.raises(ValueError):
        compare(altered, {CENTRE: evaluate(CENTRE, SUCCESS)})


def _window(report):
    configs = report['registers']['candidates'][0]['configurations']
    groups = next(iter(configs.values()))['registers']
    return next(iter(groups.values()))['bindings'][0]['windows'][0]


@pytest.mark.parametrize('change', [
    lambda r: r.update(ok=1),
    lambda r: r.update(status='partial'),
    lambda r: r.update(physical_validation=True),
    lambda r: r.update(manufacturing={}),
    lambda r: r.update(study_conforming=False),
    lambda r: _window(r).update(hz=999.),
    lambda r: _window(r).update(residual_hz=999.),
    lambda r: _window(r).update(status='fail'),
    lambda r: _window(r).update(error_cents=-999.),
    lambda r: r['program'].update(mode='selected'),
    lambda r: r['program'].update(status='partial'),
    lambda r: r['program'].update(program_witnesses=[]),
    lambda r: r['program']['candidates'][0].update(variables_si=[1.]),
    lambda r: r['program']['candidates'][0]['static_projections'].reverse(),
    lambda r: r['program']['candidates'][0]['bindings'][0].update(row_indices=[0, 1]),
    lambda r: next(iter(r['registers']['candidates'][0]['configurations'].values()))['registers'].clear(),
    lambda r: r['program']['candidates'][0].update(alternative='other'),
    lambda r: r['program']['candidates'][0]['comparisons'][0].update(margin_cents=-1.),
    lambda r: r['repeats']['candidates'][0]['groups'][0].update(margin_cents=-1.),
    lambda r: r['registers']['candidates'][0].update(candidate=True),
    lambda r: r['repeats']['candidates'].clear(),
    lambda r: r['decisions'][0].update(status='violated'),
    lambda r: r['progress']['candidates'][0].update(status='unresolved'),
    lambda r: r['progress']['costs']['at_maximum'].update(candidates=2),
    lambda r: r['progress']['costs']['at_maximum'].update(candidates=True),
])
def test_bad_nominal_ledger_refused(grid, change):
    decision, evaluate = grid
    report = evaluate(CENTRE, SUCCESS)
    change(report)
    with pytest.raises(ValueError):
        compare(decision, {CENTRE: report})


def test_refuse_cross_assignment_duplicate_study_and_mixed_protocols(grid):
    decision, evaluate = grid
    report = evaluate(CENTRE, SUCCESS)
    for wrong in ('other', OUTSIDE):
        with pytest.raises(ValueError):
            compare(decision, {wrong: report})
    with pytest.raises(ValueError, match='réutilisé'):
        compare(decision, {CENTRE: report, SECOND: deepcopy(report)})
    with pytest.raises(ValueError, match='protocoles'):
        compare(decision, {CENTRE: report, SECOND: evaluate(SECOND, SUCCESS, observe=True)})


def test_uncertain_grid_or_incomplete_execution_do_not_create_admissibles(tmp_path):
    entry = _synthetic(tmp_path, played=True, uncertainty=1.)
    result = compare(decide([entry]), {})
    assert result['admitted'] == result['examined'] == result['pending'] == []
    assert result['nominal_best'] == ['synthetic'] and not result['passive_best']
    assert result['candidates'][0]['status'] == 'not_admitted'
    assert result['candidates'][0]['fabrication']['passive_status'] == 'unresolved'
    assert 'toot_accessibility' in render_comparison(result)
    with pytest.raises(ValueError):
        compare(decide([dict(entry, result=None)]), {})


def test_tied_grid_and_unsupported_requirement_remain_visible(tmp_path):
    entry = _synthetic(tmp_path, played=True)
    result = compare(decide([entry, dict(entry, id='tie')]), {})
    assert result['pending'] == result['passive_best'] == result['pareto'] == ['synthetic', 'tie']
    assert not result['witnesses_nominal_play_and_passive_grid']
    assert 'cent' in render_comparison(result)
