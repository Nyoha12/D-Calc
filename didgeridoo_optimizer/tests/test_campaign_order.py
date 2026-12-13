"""Order and caps on the native cost contract. All point outcomes are stipulated."""
from copy import deepcopy
from itertools import product

import pytest

from didgeridoo_optimizer.optimization.campaign_budget import actionable, estimate, render
from didgeridoo_optimizer.optimization.campaign_order import ORDERS
from didgeridoo_optimizer.optimization.comparison_budget import estimate as nominal
from didgeridoo_optimizer.tests.test_campaign_budget import _cost, _grid, _pairs
from didgeridoo_optimizer.tests.test_comparison_budget import plans as fixed_plans
from tools.benchmark_campaign_order import compare


def _run(plans, a=None, b=None, **options):
    grids = {'court': _grid('court', a), 'long': _grid('long', b)}
    reviewed = [k for k, g in grids.items() if 'ref' in g['examined']]
    return estimate(nominal(plans, examined=reviewed), grids, prepared=['long', 'court'], **options)


def test_equal_cost_different_coverage_and_no_default_change(fixed_plans):
    before = _run(fixed_plans)
    assert 'window' not in before and actionable(before) == 6
    caps = dict(steps=287999, points=5, trajectories=6, fits=6)
    bounded = _run(fixed_plans, caps=caps)
    info = bounded.pop('window')
    assert bounded == before
    assert info['order'] == 'interleaved'
    assert info['examined'] == _cost(0)
    assert info['within'] == info['beyond'] == _cost(3)
    assert info['blocking_next'] == ['steps', 'trajectories']
    assert info['already_exceeded'] == []
    coverage = info['by_order']
    assert coverage['grouped'] == dict(touched=['court'], nominals=['court'], finished=['court'])
    assert coverage['focus'] == coverage['interleaved'] == dict(
        touched=['court', 'long'], nominals=['court', 'long'], finished=[])
    info['caps'].clear()
    assert caps['points'] == 5


@pytest.mark.parametrize('counter,unit', [('steps', 72000), ('trajectories', 2), ('fits', 1), ('points', 1)])
def test_cap_is_cumulative_even_out_of_order(fixed_plans, counter, unit):
    for limit in [0, unit, 2 * unit - 1, 2 * unit, 3 * unit, 6 * unit, 7 * unit]:
        value = _run(fixed_plans, {'plus': 'unresolved'}, {'ref': 'satisfied'},
                     order='focus', caps={counter: limit})
        view = value['window']
        count = min(max(0, limit // unit - 2), 4)
        assert _pairs(value) == [('court', 'ref'), ('long', 'minus'), ('long', 'plus'), ('court', 'minus')]
        assert view['examined'] == _cost(2) and value['remaining'] == value['planned'] == _cost(4)
        assert view['within'] == _cost(count) and view['beyond'] == _cost(4 - count)
        assert view['already_exceeded'] == ([counter] if limit < 2 * unit else [])
        assert view['blocking_next'] == ([counter] if count < 4 else [])
        assert actionable(value) == count
        assert ('Prochain point' in render(value)) == (count > 0)


def test_order_alone_cannot_shrink_work_or_hide_preparation(fixed_plans):
    grids = {k: _grid(k, {'ref': 'satisfied'}) for k in fixed_plans}
    cost = nominal(fixed_plans, examined=list(fixed_plans))
    reference = estimate(cost, grids)
    for mode in ORDERS:
        report = estimate(cost, grids, order=mode)
        assert report['window']['within'] == report['planned'] == reference['planned']
        assert actionable(report) == 4 and all(r['needs_preparation'] for r in report['queue'])
        assert not report['window']['caps'] and not report['window']['blocking_next']
        assert report['per_candidate'] == reference['per_candidate']
        assert report['window']['by_order'][mode]['finished'] == list(fixed_plans)


def test_focus_uses_only_observed_hard_evidence(fixed_plans):
    options = dict(order='focus', caps={'points': 5})
    first = {'ref': 'satisfied', 'minus': 'satisfied'}
    other = {'ref': 'satisfied'}
    assert _pairs(_run(fixed_plans, other, first, **options))[0] == ('long', 'plus')
    for status in ('violated', 'unresolved'):
        observed = dict(first, minus=status)
        value = _run(fixed_plans, observed, other, **options)
        assert _pairs(value) == [('long', 'minus'), ('long', 'plus'), ('court', 'plus')]
        assert value['window']['by_order']['focus']['finished'] == ['long']
        stopped = _run(fixed_plans, observed, other, policy='stop_on_violation', **options)
        deferred = int(status == 'violated')
        assert stopped['deferred'] == _cost(deferred)
        assert stopped['window']['beyond'] == _cost(1 - deferred)
        assert stopped['remaining'] == _cost(3)
        assert stopped['per_candidate']['court']['deferred_points'] == (['plus'] if deferred else [])
    observations = _run(fixed_plans, {'ref': 'descriptive'}, {'ref': 'descriptive'},
                        policy='stop_on_violation', **options)
    assert observations['planned'] == _cost(4) and observations['deferred'] == _cost(0)


def test_failure_before_nominal_and_complete_inventory(fixed_plans):
    opts = dict(policy='stop_on_violation', order='focus', caps={'points': 6})
    view = _run(fixed_plans, {'plus': 'violated'}, {'ref': 'unresolved'}, **opts)
    assert view['per_candidate']['court']['deferred_points'] == ['ref', 'minus']
    assert _pairs(view) == [('long', 'minus'), ('long', 'plus')]
    assert view['window']['within'] == _cost(2)
    assert view['window']['by_order']['focus']['finished'] == ['long']
    done = dict(ref='unresolved', minus='satisfied', plus='satisfied')
    report = _run(fixed_plans, done, done, **opts)
    assert actionable(report) == 0 and not report['window']['blocking_next']
    assert report['window']['by_order']['focus']['finished'] == ['court', 'long']


def test_every_partial_inventory_preserves_the_complement(fixed_plans):
    # Include holes and a nominal in the middle of the native grid order.
    expected = [(k, p) for p in ('ref', 'minus', 'plus') for k in fixed_plans]
    budgets = {flags: nominal(fixed_plans, examined=[k for k, f in zip(fixed_plans, flags) if f])
               for flags in product((False, True), repeat=2)}
    for mask in product((False, True), repeat=6):
        read = {pair for pair, present in zip(expected, mask) if present}
        grids = {k: _grid(k, {p: 'satisfied' for c, p in read if k == c}) for k in fixed_plans}
        original = deepcopy(grids)
        for order in ORDERS:
            value = estimate(budgets[mask[:2]], grids, prepared=list(grids), order=order, caps={'points': 4})
            pairs = _pairs(value)
            assert len(pairs) == 6 - len(read) and set(pairs) == set(expected) - read
            assert actionable(value) == max(4 - len(read), 0)
            prefix = read | set(pairs[:actionable(value)])
            assert value['window']['by_order'][order]['finished'] == [
                k for k in fixed_plans if sum(c == k for c, _ in prefix) == 3]
            assert grids == original


@pytest.mark.parametrize('opts', [
    dict(order='fast'), dict(order=False), dict(order=['focus']), dict(caps=[]), dict(caps={}),
    dict(caps={'fits_no_cache': 1}), dict(caps={'points': False}), dict(caps={'points': -1}),
    dict(caps={'steps': 1.5}), dict(caps={'steps': 2**53}), dict(caps={'trajectories': '3'}),
])
def test_bad_projections_are_refused(fixed_plans, opts):
    with pytest.raises(ValueError):
        _run(fixed_plans, **opts)


def test_exhaustive_binary_benchmark_counts_witnesses_and_position_bias():
    data = compare(3, 3, 'SV')
    assert data['tables_with_witness'] == 8**3 - 7**3
    assert data['truth_witnesses'] == 3 * 8**2
    assert data['sole_witness_by_position'] == [49, 49, 49]
    complete, early = data['totals']['complete'], data['totals']['stop_on_violation']
    assert [complete[k][5]['detected_tables'] for k in ORDERS] == [0, 64, 112]
    assert [early[k][5]['detected_tables'] for k in ORDERS] == [48, 128, 112]
    assert [r['first_detection'] for r in complete['focus']] == [0, 0, 0, 0, 0, 112, 32, 20, 4, 1]
    assert complete['focus'][5]['sole_witness_found_by_position'] == [49, 28, 16]
    for order in ORDERS:
        assert complete[order][5]['read_points'] == 5 * 512
        assert complete[order][9]['missed_witnesses'] == early[order][9]['missed_witnesses'] == 0
        assert early[order][9]['unread_points'] == 1920
        assert complete[order][9]['fully_read_variants'] == 3 * 512
