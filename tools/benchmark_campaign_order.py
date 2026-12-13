"""Finite, synthetic comparison of check orders. No solver or file inputs.

Run with python -m tools.benchmark_campaign_order. The 3 x 3 table has
the dimensions of the fixed and slider examples. In the 1 x 9 control
(kit) there is no allocation choice. S, V and U are stipulated outcomes
of a mandatory check, not measurements or simulated frequencies.
"""
from __future__ import annotations

from itertools import product
import json

from didgeridoo_optimizer.optimization.campaign_order import ORDERS, pairs


POLICIES = ('complete', 'stop_on_violation')


def _totals(n, size):
    return [dict(budget=b, read_points=0, unread_points=0, touched_variants=0,
                 fully_read_variants=0, unresolved_read=0, detected_tables=0,
                 missed_witnesses=0, sole_witness_found_by_position=[0] * n)
            for b in range(size + 1)]


def _replay(table, policy, order, totals, truth):
    """Walk a single table. Reveal exactly one cell after each choice."""
    points = range(len(table[0]))
    pending = {k: set(points) for k in range(len(table))}
    failed, unresolved, found, touched = set(), set(), set(), set()
    read = unknown = finished = 0
    for counts in totals:
        counts['read_points'] += read
        counts['unread_points'] += len(totals) - 1 - read
        counts['touched_variants'] += len(touched)
        counts['fully_read_variants'] += finished
        counts['unresolved_read'] += unknown
        counts['detected_tables'] += bool(found)
        counts['missed_witnesses'] += len(truth) - len(found)
        if found and len(truth) == 1:
            counts['sole_witness_found_by_position'][truth[0]] += 1
        queue = pairs(points, pending, failed, unresolved, policy, order)
        if not queue:
            # Even unused budgets keep the actual coverage reached at the end.
            continue
        key, point = queue[0]
        pending[key].remove(point)
        touched.add(key)
        read += 1
        outcome = table[key][point]
        if outcome == 'V':
            failed.add(key)
        elif outcome == 'U':
            unresolved.add(key)
            unknown += 1
        if not pending[key]:
            finished += 1
            if key not in failed and key not in unresolved:
                found.add(key)
    if found != set(truth):
        raise AssertionError('Lost witness at full budget')


def compare(n, width, alphabet):
    size = n * width
    runs = {policy: {order: _totals(n, size) for order in ORDERS} for policy in POLICIES}
    witnesses = possible = 0
    sole = [0] * n
    for table in product(product(alphabet, repeat=width), repeat=n):
        truth = [k for k, row in enumerate(table) if row == ('S',) * width]
        possible += bool(truth)
        witnesses += len(truth)
        if len(truth) == 1:
            sole[truth[0]] += 1
        for policy, orders in runs.items():
            for order, totals in orders.items():
                _replay(table, policy, order, totals, truth)
    for orders in runs.values():
        for totals in orders.values():
            previous = 0
            for counts in totals:
                counts['first_detection'] = counts['detected_tables'] - previous
                previous = counts['detected_tables']
    return dict(variants=n, points_per_variant=width, alphabet=alphabet, tables=len(alphabet)**size,
                tables_with_witness=possible, truth_witnesses=witnesses, sole_witness_by_position=sole,
                totals=runs)


if __name__ == '__main__':
    print(json.dumps(dict(synthetic=True, equal_table_weights=True, trajectories_run=0,
                          binary=compare(3, 3, 'SV'), ternary=compare(3, 3, 'SVU'),
                          single=compare(1, 9, 'SVU')), indent=2))
