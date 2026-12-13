"""Cross native finite stock audits and synthetic in-memory played studies.

The scalar windows are inputs to the native evaluators, never closed results.
"""
from copy import deepcopy
import json
from math import log2

import pytest
import yaml

from didgeridoo_optimizer.geometry.tolerance_scenarios import perturb
from didgeridoo_optimizer.optimization.assembly_robustness import decide
from didgeridoo_optimizer.optimization.played_budget import estimate_played_budget
from didgeridoo_optimizer.optimization.played_intervals import compare_intervals
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_robust as robust
from didgeridoo_optimizer.pipeline import assembly_study as study, played_search
from didgeridoo_optimizer.reporting import assembly_comparison, play_grid
from didgeridoo_optimizer.reporting.assembly_campaign import _measures, _record, compare, render
from didgeridoo_optimizer.tests.test_assembly_registers import synthetic
from didgeridoo_optimizer.tests.test_assembly_robust import AP, inputs
from didgeridoo_optimizer.tests.test_assembly_robustness import _synthetic
from didgeridoo_optimizer.tests.test_play_grid import FIELD, ZERO, MINUS, PLUS, _setup, _save


ONE, TWO, THREE = [f'candidate_{n:03d}' for n in range(1, 4)]
ALL = {sid: {} for sid in (PLUS, ZERO, MINUS)}


def _sample(example, *, first=70., last=70., soft=70., pressure=3500.):
    plan, manifest, declared, origin, static = example
    samples = dict(essai=[first, last], pression_basse=[soft, soft])
    answer = synthetic(plan, manifest, samples, pressure=pressure)
    row, = answer['candidates']
    for binding in row['bindings']:
        binding['row_indices'] = [j + len(static) for j in binding['row_indices']]
    criteria = row['criteria']
    criteria[:0] = deepcopy(static)
    row.update(variables_si=[], static_projections=['nominal'],
               observation_rows=[j for j, r in enumerate(criteria) if r['role'] == 'observe'],
               blocking_rows=[j for j, r in enumerate(criteria) if r['role'] == 'hard'
                              and r['status'] not in ('pass', 'satisfied')])
    answer.update(context_sha256=plan['context_sha256'], witness=1 if row['conforming'] else None,
                  conforming=row['conforming'], termination='poll_exhausted', unsupported=[])
    result = study._evaluate(plan, manifest, answer, declared, origin)
    result['progress'] = study.progress(result, estimate_played_budget(plan))
    return result


@pytest.fixture(scope='module')
def campaign(tmp_path_factory):
    folder = tmp_path_factory.mktemp('stocks')
    settings = inputs()
    spec = yaml.safe_load((AP / 'fixed_request.yaml').read_text())
    spec['projections'][0]['request']['criteria'][0]['bounds'] = [dict(value=v, unit='cm') for v in (119.7, 120.3)]
    settings['request'] = _save(folder / 'request.json', spec)
    prepared = folder / 'audits'
    robust.prepare(**settings, output_dir=prepared)
    decision = robust.run(prepared, folder / 'results')['decision']
    assert decision['passive_best'] == [TWO]
    _, plans = robust._checked(prepared)
    points, examples = {}, {}
    frozen = _save(folder / 'frozen.json', dict(spec, variables=[]))
    for stock, plan in zip(decision['candidates'], plans, strict=True):
        if stock['passive_status'] != 'satisfied':
            continue
        key = stock['id']
        points[key] = []
        for case in plan['parsed']['scenarios']:
            sid = case['id']
            geometry = next(g['geometry_sha256'] for g in plan['geometry'] if g['scenario'] == sid)
            mm = case['coefficients']['coupe']
            points[key].append(dict(case, kind='isolated' if mm else 'nominal', geometry_sha256=geometry,
                                    shifts_mm={FIELD: mm} if mm else {}))
            job = folder / (key + '-' + sid)
            job.mkdir()
            raw = perturb(plan['nominal'], plan['parsed'], case, 'assembly')
            source = _save(job.with_suffix('.json'), raw)
            paths = play._inputs(settings['config'], source, frozen, AP / 'fixed_repeat.yaml', None)
            files, manifest = play._compile(paths, job)
            play._write(job, files)
            native = play._preflight(job, files)
            declared, origin, _ = study._study(AP / 'fixed_study.yaml', native, manifest)
            static = played_search.static_unit(dict(plan=native, values=[], alternative='nominal'))
            assert static['rows'][0]['status'] == 'satisfied'
            examples[key, sid] = native, manifest, declared, origin, static['rows']

    def build(one=None, two=None):
        centres, grids = {}, {}
        for key, cases in ((ONE, one), (TWO, two)):
            studies = {sid: _sample(examples[key, sid], **params) for sid, params in (cases or {}).items()}
            if ZERO in studies:
                centres[key] = studies[ZERO]
            order = points[key][::-1] if key == TWO else points[key]
            grids[key] = play_grid.evaluate(decision, key, order, studies)
        return assembly_comparison.compare(decision, centres), grids

    return build


@pytest.fixture(scope='module')
def full(campaign):
    return campaign(ALL, {**ALL, PLUS: dict(last=70.3)})


def test_nominal_pass_then_failure_and_a_witness_behind_the_passive_best(full):
    before = deepcopy(full)
    value = compare(*full)
    assert value['admitted'] == value['witnesses_nominal_play_and_passive_grid'] == [ONE, TWO]
    assert value['passive_best'] == [TWO] and value['witnesses_on_tested_grid'] == [ONE]
    best, failed, rejected = value['candidates']
    assert [r['status'] for r in value['candidates']] == ['satisfied', 'violated', 'not_admitted']
    assert rejected['fabrication']['counterexamples']
    assert failed['nominal_status'] == 'satisfied' and failed['counterexamples'] == [PLUS]
    assert failed['examined'] == [PLUS, MINUS, ZERO]
    assert failed['point_status'] == {PLUS: 'violated', MINUS: 'satisfied', ZERO: 'satisfied'}
    hold = next(m for m in failed['tightest_margins'] if m['id'] == 'tenue')
    assert hold['role'] == 'hard' and hold['unit'] == 'cent'
    assert hold['margin'] == pytest.approx(6 - 1200 * log2(70.3 / 70))
    assert hold['locations'] == [dict(point=PLUS, endpoints=[
        dict(binding='nominal', scenario='essai', window=w) for w in ('early', 'late')])]
    pitch = next(m for m in best['tightest_margins'] if m['id'] == 'nominal')
    assert pitch['margin'] == 10 and len(pitch['locations']) == 6
    assert json.loads(json.dumps(value, allow_nan=False)) == value
    text = render(value)
    assert 'En tête sur la grille passive' in text and 'Témoins de jeu sur tous les points de la grille · ' + ONE in text
    assert 'Tenue tenue (obligation) · marge -' in text and 'essai/nominal/late' in text
    assert THREE + ' · non admis' in text and 'Aucune garantie entre les points' in text
    assert FIELD + ' -1 mm' in text and FIELD + ' +1 mm' in text
    assert not value['physical_validation'] and not value['continuous_robustness_certified']
    value['candidates'][2]['fabrication']['counterexamples'].clear()
    value['points'][PLUS]['shifts_mm'].clear()
    assert before == full


def test_no_compensation_and_no_elimination_for_missing_frequencies(campaign):
    empty = compare(*campaign())
    assert [r['status'] for r in empty['candidates']] == ['unexamined', 'unexamined', 'not_admitted']
    study = compare(*campaign({PLUS: {}, MINUS: dict(last=None)}, {ZERO: {}}))
    a, b, _ = study['candidates']
    assert a['status'] == b['status'] == 'partial'
    assert a['unresolved'] == [MINUS] and a['pending'] == [ZERO] and b['pending'] == [PLUS, MINUS]
    assert study['witnesses_nominal_play_and_passive_grid'] == [TWO]
    assert study['witnesses_on_tested_grid'] == []
    assert 'Inconnues' in render(study) and 'Non examinés' in render(study)
    study = compare(*campaign({**ALL, ZERO: dict(last=None)}, {MINUS: dict(last=None, pressure=4200.)}))
    a, b, _ = study['candidates']
    assert a['status'] == a['nominal_status'] == 'unresolved'
    assert b['status'] == 'violated' and b['counterexamples'] == b['unresolved'] == [MINUS]
    assert not study['witnesses_on_tested_grid'] and not study['witnesses_nominal_play_and_passive_grid']
    assert 'marge -200 Pa' in render(study)


def test_missing_window_keeps_native_priority_over_a_local_miss(campaign):
    nominal, grids = campaign({**ALL, PLUS: dict(first=71., last=None)})
    point = next(row for row in grids[ONE]['rows'] if row['id'] == PLUS)
    pitch = next(p for p in point['game']['pitches'] if p['binding'] == 'nominal')
    assert [w['status'] for w in pitch['windows']] == ['fail', 'unresolved']
    assert pitch['status'] == 'unresolved'
    result = compare(nominal, grids)
    row = result['candidates'][0]
    assert row['status'] == 'unresolved' and row['unresolved'] == [PLUS]
    assert not row['counterexamples'] and not result['witnesses_on_tested_grid']


def test_contradictory_window_cannot_retain_a_grid_witness(full):
    nominal, grids = deepcopy(full)
    point = next(row for row in grids[ONE]['rows'] if row['id'] == PLUS)
    pitch = next(p for p in point['game']['pitches'] if p['binding'] == 'nominal')
    assert pitch['status'] == 'pass' and grids[ONE]['witness_on_tested_grid']
    pitch['windows'][0].update(status='fail', margin=-1.)
    with pytest.raises(ValueError, match='verdict de liaison'):
        compare(nominal, grids)


def test_observed_pitch_is_not_a_hard_failure(campaign):
    result = compare(*campaign({**ALL, MINUS: dict(soft=71.)}, ALL))
    assert result['witnesses_on_tested_grid'] == [ONE, TWO]
    first = result['candidates'][0]
    assert not first['counterexamples']
    assert first['issues'][0]['observations']
    assert 'Observations non bloquantes' in render(result)


def test_descriptive_program_never_produces_a_witness(tmp_path):
    decision, points, report = _setup(tmp_path, descriptive=True)
    studies = {p['id']: report(p['id']) for p in points}
    nominal = assembly_comparison.compare(decision, {ONE: studies[ZERO]})
    result = compare(nominal, {ONE: play_grid.evaluate(decision, ONE, points, studies)})
    assert result['candidates'][0]['status'] == 'descriptive'
    assert not result['witnesses_on_tested_grid'] and not result['witnesses_nominal_play_and_passive_grid']


def test_empty_shortlist_never_creates_a_witness(tmp_path):
    unresolved = decide([_synthetic(tmp_path, played=True, uncertainty=1.)])
    result = compare(assembly_comparison.compare(unresolved, {}), {})
    assert result['admitted'] == result['witnesses_on_tested_grid'] == []
    assert 'non admis' in render(result) and 'indéterminé' in render(result)


def test_same_geometry_at_different_offsets_never_borrows_a_result(full):
    n, grids = deepcopy(full)
    # A synthetic overlap between different coordinates of two grids.
    grids[ONE]['rows'][1]['geometry_sha256'] = grids[TWO]['rows'][0]['geometry_sha256']
    assert compare(n, grids)['witnesses_on_tested_grid'] == [ONE]


def test_directed_intervals_keep_both_labels_in_the_margin(full):
    # Pure in-memory unit case with two synthetic mountings at the same pitch.
    row = deepcopy(full[1][ONE]['rows'][0])
    game = row['game']
    game['repeats'] = []
    game['pitches'][1]['configuration'] = 'extension'
    links, criteria = [], []
    for pitch in game['pitches']:
        fields = {k: pitch[k] for k in ('scenario', 'configuration', 'role')}
        fields['id'] = pitch['binding']
        links.append(dict(fields, windows=[w['window'] for w in pitch['windows']]))
        criteria.extend(dict(fields, kind='played', observable='played_frequency', unit_si='Hz',
                             window=w['window'], value_si=w['hz'], status='pass') for w in pitch['windows'])
    request = dict(id='same', role='hard', ratio=[1, 1], tolerance_cents=5,
                   **{'from': dict(binding='nominal', window='late'), 'to': dict(binding='doux', window='late')})
    candidate = dict(candidate=1, units_complete=True, verified_scenarios=['essai', 'pression_basse'], criteria=criteria)
    game['comparisons'] = compare_intervals([request], links, candidate)
    minima = {}
    _measures(row, minima)
    interval = next(m for m in minima.values() if m['axis'] == 'comparison')
    assert interval['margin'] == 5 and interval['unit'] == 'cent'
    assert [p['binding'] for p in interval['locations'][0]['endpoints']] == ['nominal', 'doux']


def test_keep_native_units_and_roles_separate_and_all_exact_ties():
    minima = {}
    endpoints = [dict(scenario='s', window='w', binding='p')]
    for point, role, margin, unit in [(ZERO, 'hard', 1., 'Hz'), (PLUS, 'hard', .5, 'Hz'),
                                      (MINUS, 'hard', .5, 'Hz'), (MINUS, 'observe', -6., 'cent'),
                                      (PLUS, 'hard', .5, 'cent'), (ZERO, 'hard', None, None)]:
        _record(minima, point, 'pitch', 'p', role, margin, unit, endpoints)
    hz, observed, cents = minima.values()
    assert hz['unit'] == 'Hz' and [r['point'] for r in hz['locations']] == [PLUS, MINUS]
    assert observed['role'] == 'observe' and cents['unit'] == 'cent'


@pytest.mark.parametrize('change', [
    lambda n, g: g.pop(TWO),
    lambda n, g: g.update(extra=g[ONE]),
    lambda n, g: n.update(physical_validation=True),
    lambda n, g: n.update(passive_best=[ONE]),
    lambda n, g: n.update(witnesses_nominal_play_and_passive_grid=[TWO]),
    lambda n, g: n['candidates'][0].update(nominal_play=None),
    lambda n, g: g[ONE].update(candidate=TWO),
    lambda n, g: g[ONE].update(comparison_sha256='0' * 64),
    lambda n, g: g[ONE].update(plan_sha256=g[TWO]['plan_sha256']),
    lambda n, g: g[ONE].update(nominal=PLUS),
    lambda n, g: g[ONE].update(nominal_status='violated'),
    lambda n, g: g[ONE].update(acquired=[]),
    lambda n, g: g[ONE].update(witness_on_tested_grid=1),
    lambda n, g: g[TWO].update(status='satisfied', witness_on_tested_grid=True),
    lambda n, g: g[TWO].update(physiological_guarantee=True),
    lambda n, g: g[ONE]['rows'][1].update(geometry_sha256=g[TWO]['rows'][1]['geometry_sha256']),
    lambda n, g: g[ONE]['rows'][1].update(status='unexamined'),
    lambda n, g: g[ONE]['rows'][1]['game'].update(context_sha256=g[TWO]['rows'][0]['game']['context_sha256']),
    lambda n, g: g[ONE]['rows'][1]['game'].update(study_sha256='0' * 64),
    lambda n, g: g[ONE]['rows'][1]['game']['repeats'][0].update(max_spread_cents=7.),
    lambda n, g: g[ONE]['rows'][1]['game']['repeats'][0].update(margin_cents=-1.),
    lambda n, g: g[ONE]['rows'][1]['game']['repeats'][0].update(status='violated', margin_cents=-1.),
    lambda n, g: g[ONE]['rows'][1]['game']['pitches'][0]['windows'][0].update(margin_unit='Hz'),
    lambda n, g: g[ONE]['rows'][1]['game']['pitches'][0]['windows'][0].update(margin=-1.),
    lambda n, g: g[ONE]['rows'][1]['game']['pitches'][0]['tolerance'].update(value=11),
    lambda n, g: g[ONE]['rows'][1]['game']['pitches'][0]['windows'][0].update(margin=float('nan')),
    lambda n, g: g[ONE]['rows'][1]['game']['repeats'][0]['points'][0].update(hz=65.),
    lambda n, g: [p.update(shifts_mm={FIELD: 2 * p['shifts_mm'][FIELD]})
                  for p in g[ONE]['rows'] if not p['nominal']],
])
def test_reject_cross_assignment_changed_scope_or_unsupported_claims(full, change):
    data = deepcopy(full)
    change(*data)
    with pytest.raises(ValueError):
        compare(*data)
