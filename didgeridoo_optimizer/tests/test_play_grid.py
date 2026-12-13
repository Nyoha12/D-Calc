"""One audited stock, native frozen declarations and synthetic playing windows.

No trajectory is run and no synthetic scalar is passed off as a closed result.
"""
from copy import deepcopy
import json
from math import log2

import pytest
import yaml

from didgeridoo_optimizer.geometry.tolerance_scenarios import perturb
from didgeridoo_optimizer.nonlinear.passive_resonator import digest
from didgeridoo_optimizer.optimization import played_search as core
from didgeridoo_optimizer.optimization.assembly_robustness import decide
from didgeridoo_optimizer.optimization.played_budget import estimate_played_budget
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_study as study
from didgeridoo_optimizer.pipeline import assembly_tolerances, played_search
from didgeridoo_optimizer.reporting.play_grid import _inventory, evaluate, render
from didgeridoo_optimizer.tests.test_assembly_registers import synthetic
from didgeridoo_optimizer.tests.test_assembly_robust import AP, FIXED
from didgeridoo_optimizer.tests.test_assembly_robustness import _confirmed


STOCK = 'candidate_001'
ZERO, MINUS, PLUS = 'nominal', 'axis1_minus', 'axis1_plus'
FIELD = 'pieces.body.segments.bore.length'


def _save(path, value):
    path.write_text(json.dumps(value, allow_nan=False))
    return path


def _setup(folder, descriptive=False, *, extra_pitch=False):
    request = yaml.safe_load((AP / 'fixed_request.yaml').read_text())
    request['variables'] = []
    program = AP / 'fixed_repeat.yaml'
    spec = AP / 'fixed_study.yaml'
    if descriptive:
        request['projections'][0]['request']['criteria'][1]['role'] = 'observe'
        controls = yaml.safe_load(program.read_text())
        for s in controls['scenarios']:
            template = yaml.safe_load((AP / s['template']).read_text())
            for criterion in template['criteria']:
                criterion['role'] = 'observe'
            (folder / s['template']).write_text(yaml.safe_dump(template, sort_keys=False))
        program = _save(folder / 'program.json', controls)
        declarations = yaml.safe_load(spec.read_text())
        for group in declarations['repeats']:
            group['role'] = 'observe'
        spec = _save(folder / 'study.json', declarations)
    if extra_pitch:
        controls = yaml.safe_load(program.read_text())
        for s in controls['scenarios']:
            template = yaml.safe_load((AP / s['template']).read_text())
            if s['id'] == 'essai':
                template['criteria'].append(dict(
                    id='controle_libre', observable='played_frequency', windows=['late'], role='hard',
                    target=dict(value=70.3, unit='Hz'), tolerance=dict(value=5, unit='cent')))
            (folder / s['template']).write_text(yaml.safe_dump(template, sort_keys=False))
        program = _save(folder / 'program.json', controls)
    config = FIXED / 'config.yaml'
    target = _save(folder / 'request.json', request)
    job = folder / 'audit'
    assembly_tolerances.prepare_tolerance(config, FIXED / 'assembly.yaml', target,
                                          AP / 'fixed_tolerances.yaml', output_dir=job)
    entry = _confirmed(folder, job / 'job.json', STOCK)
    decision = decide([entry])
    plan = entry['plan']
    items, examples = [], {}
    for case in plan['parsed']['scenarios']:
        sid = case['id']
        raw = perturb(plan['nominal'], plan['parsed'], case, 'assembly')
        geometry = next(g['geometry_sha256'] for g in plan['geometry'] if g['scenario'] == sid)
        mm = case['coefficients']['coupe']
        items.append(dict(case, kind='isolated' if mm else 'nominal', geometry_sha256=geometry,
                          shifts_mm={FIELD: mm} if mm else {}))
        source = _save(folder / (sid + '.json'), raw)
        play.prepare(config, source, target, program, output_dir=folder / sid)
        native, manifest = play._checked(folder / sid)
        declared, origin, _ = study._study(spec, native, manifest)
        static = played_search.static_unit(dict(plan=native, values=[], alternative='nominal'))
        assert static['rows'][0]['status'] == 'satisfied'
        examples[sid] = native, manifest, declared, origin, static['rows']

    def report(sid, first=70., last=70., soft=70., pressure=3500., screened=False):
        native, manifest, declared, origin, static = examples[sid]
        samples = dict(essai=[first, last], pression_basse=[soft, soft])
        answer = synthetic(native, manifest, samples, pressure=pressure, screened=screened)
        row, = answer['candidates']
        if screened:
            # Exercise the native ledger for a mechanical rejection without
            # altering any real stock or presenting this as a physical finding.
            static = [dict(kind='static', id='native_geometry', observable='mechanics', configuration='all',
                           scenario=None, window=None, role='hard', status='violated')]
            row.update(errors=['proved_static_violation; played_not_evaluated'])
        for binding in row['bindings']:
            binding['row_indices'] = [j + len(static) for j in binding['row_indices']]
        criteria = row['criteria']
        criteria[:0] = deepcopy(static)
        row.update(core.verdict(criteria, units_complete=not screened))
        row.update(variables_si=[], static_projections=[None if screened else 'nominal'],
                   observation_rows=[j for j, r in enumerate(criteria) if r['role'] == 'observe'],
                   blocking_rows=[j for j, r in enumerate(criteria) if r['role'] == 'hard'
                                  and r['status'] not in ('pass', 'satisfied')])
        answer.update(context_sha256=native['context_sha256'], witness=1 if row['conforming'] else None,
                      conforming=row['conforming'], termination='poll_exhausted', unsupported=[])
        result = study._evaluate(native, manifest, play._combine(answer, manifest), declared, origin)
        result['progress'] = study.progress(result, estimate_played_budget(native))
        return result

    return decision, items, report


@pytest.fixture(scope='module')
def grid(tmp_path_factory):
    return _setup(tmp_path_factory.mktemp('length'))


def test_complete_grid_keeps_order_and_nonblocking_observations(grid):
    decision, points, report = grid
    studies = {sid: report(sid, soft=71.) for sid in (PLUS, ZERO, MINUS)}
    before = deepcopy((decision, points, studies))
    value = evaluate(decision, STOCK, points, studies)
    assert value['witness_on_tested_grid'] and value['status'] == value['nominal_status'] == 'satisfied'
    assert value['nominal'] == ZERO and not value['pending']
    assert value['examined'] == value['acquired'] == [ZERO, MINUS, PLUS]
    assert [r['nominal'] for r in value['rows']] == [True, False, False]
    assert all(r['game']['observations'] and r['game']['repeats'][1]['status'] == 'violated'
               for r in value['rows'])
    assert not value['counterexamples'] and not value['unresolved']
    assert not value['continuous_robustness_certified'] and not value['physical_validation']
    assert not value['physiological_guarantee'] and value['accessibility'] is None
    assert json.loads(json.dumps(value, allow_nan=False)) == value
    text = render(value)
    assert 'Témoin limité' in text and 'Aucune garantie entre les points' in text
    assert FIELD + ' -1 mm' in text and FIELD + ' +1 mm' in text
    assert 'Tenue variation_pression (observation) · en échec' in text
    assert 'marge +6 cents' in text and 'marge +10 cent' in text
    value['rows'][0]['game']['pitches'].clear()
    value['rows'][1]['shifts_mm'].clear()
    assert before == (decision, points, studies)


def test_nominal_success_never_rescues_one_strict_failure_even_incomplete(grid):
    decision, points, report = grid
    studies = {ZERO: report(ZERO), PLUS: report(PLUS, last=70.3)}
    partial = evaluate(decision, STOCK, points, studies)
    assert partial['status'] == 'violated' and partial['nominal_status'] == 'satisfied'
    assert partial['counterexamples'] == [PLUS] and partial['pending'] == [MINUS]
    assert partial['rows'][1]['status'] == 'unexamined' and partial['rows'][1]['game'] is None
    failed = partial['rows'][2]['game']
    assert failed['program_conforming'] and failed['violations'][0]['axis'] == 'repeat'
    expected = 6 - 1200 * log2(70.3 / 70)
    assert failed['repeats'][0]['margin_cents'] == pytest.approx(expected)
    assert 'Contre-exemples · ' + PLUS in render(partial)
    assert 'Points non examinés · ' + MINUS in render(partial)
    full = evaluate(decision, STOCK, points, {**studies, MINUS: report(MINUS)})
    assert not full['pending'] and full['status'] == 'violated'
    assert not full['witness_on_tested_grid'] and not partial['witness_on_tested_grid']


def test_unexamined_partial_and_inconclusive_are_distinct(grid):
    decision, points, report = grid
    empty = evaluate(decision, STOCK, points, {})
    assert empty['status'] == empty['nominal_status'] == 'unexamined'
    assert empty['pending'] == [ZERO, MINUS, PLUS]
    studies = {MINUS: report(MINUS, last=None), PLUS: report(PLUS)}
    partial = evaluate(decision, STOCK, points, studies)
    assert partial['nominal_status'] == 'unexamined' and partial['status'] == 'partial'
    assert partial['pending'] == [ZERO] and partial['unresolved'] == [MINUS]
    full = evaluate(decision, STOCK, points, {ZERO: report(ZERO), **studies})
    assert full['status'] == 'unresolved' and not full['pending']
    assert full['unresolved'] == [MINUS] and not full['counterexamples']
    assert 'fréquence indisponible · marge indéterminée' in render(full)
    assert 'Inconnues' in render(full)
    for result in (empty, partial, full):
        assert not result['witness_on_tested_grid']


def test_violation_and_unknown_in_same_study_survive(grid):
    decision, points, report = grid
    result = evaluate(decision, STOCK, points, {PLUS: report(PLUS, last=None, pressure=4500.)})
    assert result['status'] == 'violated'
    assert result['unresolved'] == result['counterexamples'] == [PLUS]
    assert 'Échecs' in render(result) and 'Inconnues' in render(result)
    assert '4500 Pa · marge -500 Pa' in render(result)


def test_static_screen_is_examined_but_never_counted_as_an_acquisition(grid):
    decision, points, report = grid
    value = evaluate(decision, STOCK, points, {ZERO: report(ZERO), MINUS: report(MINUS, screened=True)})
    assert value['status'] == 'violated' and value['counterexamples'] == [MINUS]
    assert value['examined'] == [ZERO, MINUS] and value['acquired'] == [ZERO]
    assert value['pending'] == [PLUS] and not value['rows'][1]['acquired']
    assert value['rows'][1]['game']['violations'][0]['axis'] == 'static'
    assert 'Rejet statique avant acquisition' in render(value)


def test_unbound_pitch_retains_its_simulated_value_without_borrowing_a_register(tmp_path):
    decision, points, report = _setup(tmp_path, extra_pitch=True)
    value = evaluate(decision, STOCK, points, {ZERO: report(ZERO)})
    row = value['rows'][0]
    assert row['status'] == 'violated' and not value['witness_on_tested_grid']
    control, = row['blocking_controls']
    assert control['id'] == 'controle_libre' and control['observable'] == 'played_frequency'
    assert control['value_si'] == 70. and control['margin'] == pytest.approx(5 - 1200 * log2(70.3 / 70))
    assert all(p['binding'] != control['id'] for p in row['game']['pitches'])
    assert 'essai/controle_libre · late · 70 Hz · marge -' in render(value)


def test_description_only_never_grants_a_witness(tmp_path):
    decision, points, report = _setup(tmp_path, descriptive=True)
    value = evaluate(decision, STOCK, points, {p['id']: report(p['id'], last=None) for p in points})
    assert value['status'] == 'descriptive' and not value['witness_on_tested_grid']
    assert not value['pending'] and all(not row['game']['mandatory_play'] for row in value['rows'])
    assert 'observation seule' in render(value)


def test_point_order_not_study_or_coefficient_order(grid):
    decision, points, report = grid
    swapped = [points[2], points[0], points[1]]
    value = evaluate(decision, STOCK, swapped, {ZERO: report(ZERO), PLUS: report(PLUS, first=72.)})
    assert value['nominal'] == ZERO and value['nominal_status'] == 'satisfied'
    assert value['examined'] == [PLUS, ZERO] and value['counterexamples'] == [PLUS]
    assert value['rows'][0]['game']['violations'][0]['axis'] == 'pitch'


def test_joint_points_and_linked_dimensions(grid):
    decision, points, _ = grid
    combined = deepcopy(points)
    for p in combined:
        p['coefficients']['second'] = 0
    for a in (0, -1, 1):
        for b in (-1, 1):
            shifts = {'f1': b * .1, 'f2': b * .1}
            if a:
                shifts[FIELD] = a
            combined.append(dict(id=f'p{len(combined)}', nominal=False, kind='joint' if a else 'isolated',
                                 coefficients=dict(second=b, coupe=a), shifts_mm=shifts, geometry_sha256=digest([a, b])))
    result = evaluate(decision, STOCK, combined, {})
    assert len(result['pending']) == 9 and 'écarts conjoints' in render(result)
    # Isolate the inventory check on a corners-only declaration.
    corners = [p for p in combined if p['kind'] != 'isolated']
    stock = dict(nominal_limiting=[dict(scenario=ZERO)], worst_limiting=[dict(scenario=corners[2]['id'])])
    assert _inventory(corners, stock) == (ZERO, {p['id'] for p in corners})
    with pytest.raises(ValueError):
        _inventory(corners[:-1], stock)
    combined[-1]['shifts_mm']['f2'] *= -1
    with pytest.raises(ValueError):
        evaluate(decision, STOCK, combined, {})


@pytest.mark.parametrize('change', [
    lambda pts: pts.pop(),
    lambda pts: pts.pop(0),
    lambda pts: pts[0].update(nominal=1),
    lambda pts: pts[1].update(kind='joint'),
    lambda pts: pts[1].update(id=ZERO),
    lambda pts: pts[1].update(id='bad/name'),
    lambda pts: pts[1].update(geometry_sha256=pts[0]['geometry_sha256']),
    lambda pts: pts[1].update(geometry_sha256='bad'),
    lambda pts: pts[1].update(coefficients=dict(unknown=-1)),
    lambda pts: pts[1].update(coefficients=dict(coupe=True)),
    lambda pts: pts[1].update(coefficients=dict(coupe=1)),
    lambda pts: pts[1].update(coefficients=dict(coupe=-.5)),
    lambda pts: pts[1].update(shifts_mm={}),
    lambda pts: pts[1].update(shifts_mm={FIELD: True}),
    lambda pts: pts[1].update(shifts_mm={FIELD: float('inf')}),
    lambda pts: pts[1].update(shifts_mm={FIELD: -2}),
    lambda pts: pts[1].update(shifts_mm={FIELD: 1}),
])
def test_bad_point_inventory_refused(grid, change):
    decision, points, _ = grid
    altered = deepcopy(points)
    change(altered)
    with pytest.raises(ValueError):
        evaluate(decision, STOCK, altered, {})


@pytest.mark.parametrize('change', [
    lambda r: r.update(ok=False),
    lambda r: r['program'].update(status='partial'),
    lambda r: r['program']['candidates'][0].update(variables_si=[1.]),
    lambda r: r['repeats']['candidates'][0]['groups'][0].update(margin_cents=-100.),
    lambda r: r['registers']['scenarios']['essai']['plateaus'][0].update(pressure_pa=2001.),
    lambda r: r['registers']['scenarios']['essai'].update(template_sha256='2' * 64),
    lambda r: r.update(study_sha256='3' * 64),
    lambda r: r.update(physical_validation=True),
])
def test_reject_incomplete_or_incomparable_studies(grid, change):
    decision, points, report = grid
    altered = report(PLUS)
    change(altered)
    with pytest.raises(ValueError):
        evaluate(decision, STOCK, points, {ZERO: report(ZERO), PLUS: altered})


def test_reject_wrong_stock_missing_grid_reassigned_scenario_or_reused_context(grid):
    decision, points, report = grid
    good = report(ZERO)
    for stock, studies in [('absent', {}), (STOCK, {'absent': good}), (STOCK, {ZERO: good, MINUS: deepcopy(good)})]:
        with pytest.raises(ValueError):
            evaluate(decision, stock, points, studies)
    for bad in (dict(decision, execution_complete=False), deepcopy(decision)):
        if bad['execution_complete']:
            bad['candidates'][0]['nominal_limiting'][0]['scenario'] = MINUS
        with pytest.raises(ValueError):
            evaluate(bad, STOCK, points, {})
