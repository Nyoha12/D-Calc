"""Planning with checked, incomplete runs. Synthetic counters, no player."""
from copy import deepcopy
from itertools import product

import pytest

from didgeridoo_optimizer.optimization.campaign_budget import actionable, estimate, render
from didgeridoo_optimizer.optimization.campaign_order import ORDERS
from didgeridoo_optimizer.optimization.comparison_budget import estimate as nominal
from didgeridoo_optimizer.tests.test_campaign_budget import _cost, _grid, _pairs
from didgeridoo_optimizer.tests.test_comparison_budget import plans as fixed_plans


def _attempt(candidate='court', point='ref', **usage):
    counters = dict(fits=1, trajectories=0, steps_charged=0, accepted_steps=0)
    counters.update(usage)
    return dict(candidate=candidate, point=point, usage=counters)


def test_no_implicit_retry_or_false_coverage_for_any_subset(fixed_plans):
    grids = {key: _grid(key) for key in fixed_plans}
    cost = nominal(fixed_plans)
    prepared = list(grids)
    before = estimate(cost, grids, prepared=prepared)
    assert 'held' not in before and 'window' not in before
    assert before == estimate(cost, grids, prepared=prepared, attempts=[], retry_attempts=True)
    sequences = {mode: _pairs(estimate(cost, grids, prepared=prepared, order=mode)) for mode in ORDERS}
    for mask in product([False, True], repeat=6):
        blocked = {pair for pair, hold in zip(_pairs(before), mask) if hold}
        if not blocked:
            continue
        attempts = [_attempt(*pair) for pair in sorted(blocked)]
        default = estimate(cost, grids, prepared=prepared, attempts=attempts)
        assert _pairs(default) == [pair for pair in _pairs(before) if pair not in blocked]
        assert 'window' not in default and default['held'] == _cost(len(blocked))
        assert default['remaining'] == _cost(6)
        for mode in ORDERS:
            report = estimate(cost, grids, prepared=prepared, attempts=attempts, order=mode, caps={'points': 5})
            assert _pairs(report) == [pair for pair in sequences[mode] if pair not in blocked]
            assert report['planned'] == _cost(6 - len(blocked))
            assert actionable(report) == max(5 - len(blocked), 0)
            for other in ORDERS:
                prefix = [pair for pair in sequences[other] if pair not in blocked][:actionable(report)]
                assert report['window']['by_order'][other] == dict(
                    touched=[k for k in grids if any(key == k for key, _ in prefix)],
                    nominals=[k for k in grids if (k, 'ref') in prefix],
                    finished=[k for k in grids if sum(key == k for key, _ in prefix) == 3])
    assert not default['queue'] and not actionable(default)
    assert 'Prochain point' not in render(default) and 'points suspendus' in render(default)
    assert not report['window']['blocking_next'] and report['window']['already_exceeded'] == ['points']


def test_repeated_and_superseded_attempts_still_count(fixed_plans):
    grids = dict(court=_grid('court'), long=_grid('long', {'ref': 'satisfied'}))
    attempts = (_attempt(), _attempt(trajectories=1, steps_charged=36000, accepted_steps=40),
                _attempt('long'))
    original = deepcopy((grids, attempts))
    cost = nominal(fixed_plans, examined=['long'])
    paid = dict(points=3, fits=3, trajectories=1, steps=36000)
    unit = dict(points=1, fits=1, trajectories=2, steps=72000)
    for field in paid:
        for delta in (-1, 0, unit[field] - 1, unit[field]):
            cap = paid[field] + unit[field] + delta
            for retry in (False, True):
                result = estimate(cost, grids, attempts=attempts, retry_attempts=retry, caps={field: cap})
                window = result['window']
                assert window['examined'] == _cost(1) and window['attempted'] == paid
                assert window['already_exceeded'] == ([field] if delta < 0 else [])
                assert window['blocking_next'] == [field]
                assert actionable(result) == int(delta == unit[field])
                assert result['remaining'] == _cost(5) and result['planned'] == _cost(4 + retry)
                assert result['held'] == _cost(int(not retry))
                assert result['per_candidate']['long']['held_points'] == []
                assert result['per_candidate']['court']['held_points'] == ([] if retry else ['ref'])
                assert _pairs(result)[0] == ('court', 'ref' if retry else 'minus')
                assert result['queue'][0]['needs_preparation'] is (not retry)
    assert (grids, attempts) == original
    assert 'Tentatives partielles débitées' in render(result)


def test_only_hard_failure_can_defer_even_with_explicit_retry(fixed_plans):
    grids = dict(court=_grid('court', {'plus': 'violated'}), long=_grid('long', {'plus': 'unresolved'}))
    attempts = [_attempt(), _attempt('long')]
    for retry in (False, True):
        result = estimate(nominal(fixed_plans), grids, prepared=list(grids), attempts=attempts,
                          retry_attempts=retry, policy='stop_on_violation', order='focus')
        assert result['remaining'] == _cost(4) and result['deferred'] == _cost(2)
        assert result['held'] == _cost(int(not retry)) and result['planned'] == _cost(1 + retry)
        assert result['per_candidate']['court']['held_points'] == []
        assert result['per_candidate']['court']['deferred_points'] == ['ref', 'minus']
        assert result['window']['by_order']['focus']['finished'] == (['long'] if retry else [])


def test_attempt_count_limit_and_zero_charges(fixed_plans):
    cost = nominal(fixed_plans)
    grids = {key: _grid(key) for key in fixed_plans}
    attempts = [_attempt(fits=0) for _ in range(1040)]
    result = estimate(cost, grids, attempts=attempts, caps={'points': 1040, 'steps': 72000})
    assert result['held'] == _cost(1)
    assert result['window']['attempted'] == dict(points=1040, fits=0, trajectories=0, steps=0)
    assert not actionable(result) and result['window']['blocking_next'] == ['points']
    with pytest.raises(ValueError):
        estimate(cost, grids, attempts=attempts + [_attempt()])


@pytest.mark.parametrize('bad', [
    dict(attempts=None), dict(attempts={}), dict(attempts=''), dict(retry_attempts=1),
    dict(attempts=[{}]), dict(attempts=[dict(_attempt(), status='violated')]),
    dict(attempts=[_attempt('unknown')]), dict(attempts=[_attempt(point='unknown')]),
    dict(attempts=[_attempt(point='plus')]),  # no prepared grid
    dict(attempts=[_attempt(fits=True)]), dict(attempts=[_attempt(fits=2)]),
    dict(attempts=[_attempt(steps_charged=1)]), dict(attempts=[_attempt(accepted_steps=True)]),
    dict(attempts=[_attempt(trajectories=1)]), dict(attempts=[_attempt(accepted_steps=1)]),
    dict(attempts=[_attempt(trajectories=-1)]), dict(attempts=[_attempt(steps_charged=0.)]),
    dict(attempts=[_attempt(extra=0)]), dict(attempts=[dict(_attempt(), usage={})]),
])
def test_bad_attempts_fail_closed(fixed_plans, bad):
    with pytest.raises(ValueError):
        estimate(nominal(fixed_plans), {k: _grid(k) for k in fixed_plans}, **bad)
