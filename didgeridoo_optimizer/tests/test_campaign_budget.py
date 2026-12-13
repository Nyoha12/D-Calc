"""Checked nominal programs and controlled finite inventories. No acoustic solve."""
from copy import deepcopy
from itertools import product
import json

import pytest

from didgeridoo_optimizer.optimization.campaign_budget import estimate, render
from didgeridoo_optimizer.optimization.comparison_budget import estimate as nominal
from didgeridoo_optimizer.pipeline import assembly_play
from didgeridoo_optimizer.reporting import play_grid
from didgeridoo_optimizer.tests import test_play_grid as native
from didgeridoo_optimizer.tests.test_comparison_budget import plans as fixed_plans
from didgeridoo_optimizer.tests.test_played_budget import admit, kit


POINTS = ('minus', 'ref', 'plus')


def _grid(candidate, states=None, points=POINTS):
    """Only the ledger fields used by the planner. Observations may always fail."""
    rows = []
    for sid in points:
        state = (states or {}).get(sid, 'unexamined')
        game = None
        if state != 'unexamined':
            game = dict(status='satisfied' if state == 'descriptive' else state,
                        mandatory_play=state != 'descriptive',
                        observations=[dict(role='observe', status='violated')],
                        unresolved=[dict(role='hard', status='unresolved')] if state == 'unresolved' else [],
                        violations=[dict(role='hard', status='fail')] if state == 'violated' else [])
        rows.append(dict(id=sid, nominal=sid == 'ref', status=state, game=game))
    examined = [r['id'] for r in rows if r['game']]
    pending = [r['id'] for r in rows if not r['game']]
    failed = [r['id'] for r in rows if r['status'] == 'violated']
    status = ('violated' if failed else 'unexamined' if not examined else 'partial' if pending else
              'unresolved' if any(r['status'] == 'unresolved' for r in rows) else rows[0]['status'])
    return dict(schema='dcalc.assembly_play_grid.v1', candidate=candidate, nominal='ref', rows=rows,
                nominal_status=(states or {}).get('ref', 'unexamined'), examined=examined, pending=pending,
                counterexamples=failed, status=status)


def _cost(count):
    # Independent arithmetic for two 36,000-step pressures on one geometry.
    return dict(candidates=count, scenarios=2*count, fits_no_cache=count, trajectories=2*count, steps=72000*count)


def _pairs(value):
    return [(p['candidate'], p['point']) for p in value['queue']]


def test_nominal_first_in_source_order_then_all_offsets(fixed_plans):
    programs = dict(reversed(fixed_plans.items()))
    budget = nominal(programs)
    grids = {key: _grid(key) for key in programs}
    before = deepcopy((budget, grids))
    value = estimate(budget, grids, prepared=['court'])
    assert value['policy'] == 'complete'
    assert value['at_maximum'] == value['remaining'] == value['planned'] == _cost(6)
    assert value['deferred'] == _cost(0)
    assert list(value['per_candidate']) == ['long', 'court']
    assert _pairs(value) == [(c, p) for p in ('ref', 'minus', 'plus') for c in ('long', 'court')]
    assert [r['needs_preparation'] for r in value['queue']] == [False, False, True, False, True, False]
    assert value['limits_per_job'] == budget['limits_per_job'] and value['insufficient_for_one'] == {}
    assert value['per_candidate']['long']['planned_points'] == ['ref', 'minus', 'plus']
    assert value['per_candidate']['court']['prepared'] is True
    assert json.loads(json.dumps(value, allow_nan=False)) == value
    text = render(value)
    assert '6 couples variante-point' in text and '432000 pas' in text
    assert 'Prochain point · long / ref · programme disponible' in text
    assert 'long · écarts projetés' in text and 'court · grille préparée et vérifiée' in text
    assert '768 Mio' in text and '1536 Mio' not in text and 'consommation réelle' in text
    value['limits_per_job'].clear()
    value['per_candidate']['long']['pending'].clear()
    assert before == (budget, grids)


def test_native_grid_with_synthetic_hold_failure(tmp_path):
    # The native preparation audits only geometry. Inject synthetic pitches
    # in memory to exercise the exact grid and nominal budget APIs together.
    decision, points, report = native._setup(tmp_path)
    stock = native.STOCK
    plan, _ = assembly_play._checked(tmp_path / native.ZERO)
    budget = nominal({stock: plan}, examined=[stock])
    studies = {native.ZERO: report(native.ZERO, soft=71.)}
    grid = play_grid.evaluate(decision, stock, points, studies)
    value = estimate(budget, {stock: grid}, policy='stop_on_violation')
    assert value['remaining'] == value['planned'] == _cost(2)
    assert _pairs(value) == [(stock, native.MINUS), (stock, native.PLUS)]
    studies[native.PLUS] = report(native.PLUS, last=70.3)
    grid = play_grid.evaluate(decision, stock, points, studies)
    value = estimate(budget, {stock: grid}, prepared=[stock], policy='stop_on_violation')
    assert value['remaining'] == value['deferred'] == _cost(1)
    assert value['per_candidate'][stock]['deferred_points'] == [native.MINUS] and not value['queue']
    assert '1 couple variante-point' in render(value) and '1 ajustement sans cache' in render(value)


def test_every_subset_keeps_its_place_after_resume(fixed_plans):
    full = [(c, p) for p in ('ref', 'minus', 'plus') for c in fixed_plans]
    budgets = {flags: nominal(fixed_plans, examined=[c for c, f in zip(fixed_plans, flags) if f])
               for flags in product((False, True), repeat=2)}
    for mask in product((False, True), repeat=len(full)):
        read = {pair for pair, present in zip(full, mask) if present}
        grids = {c: _grid(c, {p: 'satisfied' for k, p in read if k == c}) for c in fixed_plans}
        value = estimate(budgets[mask[:2]], grids, prepared=list(grids))
        assert _pairs(value) == [pair for pair in full if pair not in read]
        assert value['remaining'] == value['planned'] == _cost(6 - len(read))
        assert value['at_maximum'] == _cost(6) and value['deferred'] == _cost(0)
        assert not any(p['needs_preparation'] for p in value['queue'])
        for c in grids:
            assert value['per_candidate'][c]['remaining'] == _cost(3 - sum(k == c for k, _ in read))
    assert value['queue'] == [] and 'Prochain point' not in render(value)


def test_optional_deferral_even_if_failure_precedes_nominal(fixed_plans):
    budget = nominal(fixed_plans, examined=['long'])
    grids = dict(court=_grid('court', {'plus': 'violated'}), long=_grid('long', {'ref': 'unresolved'}))
    failed = grids['court']['rows'][2]['game']
    failed['unresolved'] = [dict(role='hard', status='unresolved')]
    complete = estimate(budget, grids, prepared=['court'])
    assert _pairs(complete) == [('court', 'ref'), ('court', 'minus'), ('long', 'minus'), ('long', 'plus')]
    value = estimate(budget, grids, prepared=['court'], policy='stop_on_violation')
    assert _pairs(value) == [('long', 'minus'), ('long', 'plus')]
    assert value['remaining'] == complete['remaining'] == _cost(4)
    assert value['planned'] == value['deferred'] == _cost(2)
    item = value['per_candidate']['court']
    assert item['deferred_points'] == ['ref', 'minus'] and item['counterexamples'] == ['plus']
    assert item['planned'] == _cost(0) and item['remaining'] == item['deferred'] == _cost(2)
    assert value['per_candidate']['long']['deferred'] == _cost(0)
    assert 'Prochain point · long / minus · préparer la grille' in render(value)
    assert not {'executed', 'consumed', 'elapsed_seconds'} & value.keys()


@pytest.mark.parametrize('state', ['satisfied', 'descriptive', 'unresolved'])
def test_observation_failure_or_unknown_never_stops_a_pass(fixed_plans, state):
    budget = nominal(fixed_plans, examined=list(fixed_plans))
    grids = {c: _grid(c, {'ref': state}) for c in fixed_plans}
    value = estimate(budget, grids, policy='stop_on_violation')
    assert value['planned'] == value['remaining'] == _cost(4) and value['deferred'] == _cost(0)
    assert all(p['needs_preparation'] for p in value['queue'])


def test_screened_nominal_is_examined_without_implying_a_single_call(fixed_plans):
    budget = nominal(fixed_plans, examined=list(fixed_plans))
    grids = {c: _grid(c, {'ref': 'violated'}) for c in fixed_plans}
    for grid in grids.values():
        nominal_row = grid['rows'][1]
        nominal_row['acquired'] = False
        nominal_row['game'].update(mandatory_play=False,
                                   violations=[dict(axis='static', status='violated', role='hard')])
    value = estimate(budget, grids, policy='stop_on_violation')
    assert value['deferred'] == value['remaining'] == _cost(4)
    assert value['queue'] == [] and value['planned'] == _cost(0)
    assert 'échec obligatoire confirmé' in render(value)


def test_chunked_calls_and_quota_warnings_never_cancel_pending_work(tmp_path, kit):
    kit['request'].update(variables=[], derived=[])
    kit['request'].pop('catalogue')
    kit['job']['scenarios'][1]['steps_per_call'] = 96
    kit['job']['budgets'].update(fits=1, trajectories=2, steps=191)
    _, plan = admit(tmp_path, kit)
    budget = nominal(dict(test=plan))
    value = estimate(budget, dict(test=_grid('test')), policy='stop_on_violation')
    assert value['planned'] == dict(candidates=3, scenarios=6, fits_no_cache=6, trajectories=9, steps=576)
    assert value['insufficient_for_one'] == dict(test=['fits', 'trajectories', 'steps'])
    assert value['limits_per_job'] == plan['job']['budgets']
    assert 'quotas insuffisants' in render(value) and '9 appels de trajectoire' in render(value)
    assert len(value['queue']) == 3 and value['deferred'] == dict.fromkeys(_cost(1), 0)
    # A cumulative projection neither raises a job quota nor assumes a cache hit.
    capped = estimate(budget, dict(test=_grid('test')), caps={'fits': 3, 'trajectories': 7})
    assert capped['window']['within'] == dict(candidates=1, scenarios=2, fits_no_cache=2, trajectories=3, steps=192)
    assert capped['window']['blocking_next'] == ['fits']
    assert capped['limits_per_job'] == value['limits_per_job']
    assert capped['insufficient_for_one'] == value['insufficient_for_one']


def test_sixteen_stocks_sixty_four_corners_and_one_nominal_each(fixed_plans):
    ids = [f'profile_{i}' for i in range(16)]
    points = [f'corner_{i}' for i in range(64)]
    points.insert(32, 'ref')
    grids = {key: _grid(key, points=points) for key in ids}
    # Extend the accounting ledger only. No cloned geometry is admitted.
    budget = nominal(fixed_plans)
    model = budget['per_candidate']['court']
    budget.update(per_candidate={key: deepcopy(model) for key in ids}, pending=list(ids),
                  at_maximum=_cost(16), remaining=_cost(16))
    value = estimate(budget, grids)
    assert value['at_maximum'] == value['planned'] == dict(
        candidates=1040, scenarios=2080, fits_no_cache=1040, trajectories=2080, steps=74880000)
    pairs = _pairs(value)
    assert len(set(pairs)) == len(pairs) == 1040
    assert pairs[:16] == [(key, 'ref') for key in ids]
    assert pairs[-16:] == [(key, 'corner_63') for key in ids]
    assert sum(r['needs_preparation'] for r in value['queue']) == 1024
    assert all(v['at_maximum'] == _cost(65) for v in value['per_candidate'].values())
    assert len(render(value).splitlines()) < 30


@pytest.mark.parametrize('options', [
    dict(policy='fast'), dict(policy=True), dict(prepared='long'), dict(prepared=None),
    dict(prepared=['absent']), dict(prepared=['court', 'court']), dict(prepared=[False]),
])
def test_bad_options(fixed_plans, options):
    with pytest.raises(ValueError):
        estimate(nominal(fixed_plans), {k: _grid(k) for k in fixed_plans}, **options)


@pytest.mark.parametrize('change', [
    lambda b: b.update(protocol_sha256=''),
    lambda b: b['per_candidate'].pop('court'),
    lambda b: b['examined'].append('court'),
    lambda b: b['pending'].clear(),
    lambda b: b['remaining'].update(candidates=True),
    lambda b: b['at_maximum'].update(trajectories=1),
    lambda b: b['insufficient_for_one'].update(court=['steps']),
    lambda b: b['limits_per_job'].update(memory_mib=1536),
    lambda b: b['per_candidate']['court']['at_maximum'].update(candidates=True),
    lambda b: b['per_candidate']['long']['limits'].update(fits=1),
    lambda b: b['per_candidate']['court']['scenario_details'][0].update(steps_per_call=False),
    lambda b: b['per_candidate']['court']['scenario_details'][0].update(last_call_steps=1),
    lambda b: b['per_candidate']['long']['scenario_details'][0].update(id='other'),
    lambda b: b['per_candidate']['long']['insufficient_for_one'].append('steps'),
])
def test_inconsistent_nominal_budget_rejected(fixed_plans, change):
    budget = nominal(fixed_plans)
    change(budget)
    with pytest.raises(ValueError):
        estimate(budget, {k: _grid(k) for k in fixed_plans})


@pytest.mark.parametrize('change', [
    lambda g: g.pop('long'),
    lambda g: g.update(court=_grid('other')),
    lambda g: g.update(court=_grid('court', {'minus': 'satisfied'})),
    lambda g: g.update(court=_grid('court', {'ref': 'satisfied'})),
    lambda g: g.update(court=_grid('court', points=('ref', 'other', 'plus'))),
    lambda g: g.update(court=_grid('court', points=['ref']+[f'p{i}' for i in range(65)])),
    lambda g: g['court']['rows'][0].update(id='plus'),
    lambda g: g['court']['rows'][0].update(id='bad point'),
    lambda g: g['court']['rows'][1].update(nominal=1),
    lambda g: g['court']['rows'][0].update(status='violated'),
    lambda g: g['court'].update(nominal='other'),
    lambda g: g['court'].update(status='violated'),
    lambda g: g['court'].update(status='satisfied'),
    lambda g: g['long']['rows'][1]['game'].update(mandatory_play=True, unresolved='false'),
    lambda g: g['court']['counterexamples'].append('ref'),
    lambda g: g['court']['pending'].pop(),
    lambda g: g['long']['rows'][1]['game']['violations'].clear(),
    lambda g: g['long']['rows'][1]['game']['violations'][0].update(role='observe'),
    lambda g: g['long']['rows'][1]['game']['violations'][0].update(status='unresolved'),
])
def test_inconsistent_grid_never_deletes_needed_work(fixed_plans, change):
    budget = nominal(fixed_plans, examined=['long'])
    grids = dict(court=_grid('court'), long=_grid('long', {'ref': 'violated'}))
    change(grids)
    with pytest.raises(ValueError):
        estimate(budget, grids, policy='stop_on_violation')
