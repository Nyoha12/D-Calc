"""Intervalles T34 sur fenêtres synthétiques et verdicts scalaires natifs."""
from copy import deepcopy
import json
import math
from pathlib import Path

import numpy as np
import pytest
import yaml

from didgeridoo_optimizer.nonlinear import register_target
from didgeridoo_optimizer.optimization import played_search
from didgeridoo_optimizer.optimization.played_intervals import (
    compare_intervals, render_intervals, validate_intervals,
)
from tools import position_intervals


def links():
    return [dict(id=name, projection=config, configuration=config, scenario='s_' + name,
                 criterion='ton', role='hard', windows=['tenue'],
                 target=dict(unit='Hz', value=target), tolerance=dict(unit='Hz', value=1))
            for name, config, target in [('a', 'long', 70), ('b', 'court', 105)]]


def fifth():
    return {'id': 'quinte', 'from': dict(binding='a', window='tenue'),
            'to': dict(binding='b', window='tenue'), 'ratio': [3, 2],
            'tolerance_cents': 5, 'role': 'hard'}


def candidate(bindings, *frequencies, cid=1):
    rows = []
    for link, values in zip(bindings, frequencies, strict=True):
        criterion = {k: link[k] for k in ('id', 'windows', 'role', 'target', 'tolerance')}
        plan = dict(criteria=[dict(criterion, observable='played_frequency')])
        windows = {w: dict(frequency_hz=v) for w, v in zip(link['windows'], values, strict=True)}
        native = register_target.evaluate_criteria(plan, windows)
        rows.extend(played_search.played_rows(plan, native['criteria'], link['configuration'], link['scenario']))
    return dict(candidate=cid, verified_scenarios=[link['scenario'] for link in bindings],
                criteria=rows, units_complete=True, **played_search.verdict(rows, units_complete=True))


@pytest.mark.parametrize('frequency, expected', [(105, 'satisfied'), (104.5, 'violated'), (0, 'unresolved')])
def test_synthetic_signals_through_native_window_observer(frequency, expected):
    path = Path(__file__).resolve().parents[2] / 'project_specs/examples/played_search/experiment.yaml'
    template = yaml.safe_load(path.read_text(encoding='utf-8'))
    fs = template['case']['recipe']['sample_rate_hz']

    def observe(hz):
        signal = np.sin(2 * np.pi * hz * np.arange(fs // 2) / fs)
        return register_target.observe_pressure(signal, fs, template['observation'])['frequency_hz']

    refs, specs = links(), [fifth()]
    current = candidate(refs, [observe(70)], [observe(frequency)])
    original = deepcopy((refs, specs, current))
    row, = compare_intervals(specs, refs, current)
    assert row['status'] == expected
    assert (refs, specs, current) == original
    if frequency:
        assert current['conforming'] is True  # Les deux hauteurs sont dans leurs tolérances absolues.
        assert row['ratio'] == pytest.approx(frequency / 70)
        assert row['error_cents'] == pytest.approx(1200 * math.log2(frequency / 105), abs=1e-3)
    else:
        assert row['to']['hz'] is row['ratio'] is row['error_cents'] is row['margin_cents'] is None
        assert 'fréquence indisponible' in render_intervals([row])


def test_orientation_non_octave_interval_and_observation_do_not_replace_native_verdict():
    refs, up = links(), fifth()
    up.update(ratio=[5, 2], tolerance_cents=0)
    down = dict(up, id='retour', role='observe', ratio=[2, 5])
    down['from'], down['to'] = up['to'], up['from']
    current = candidate(refs, [70], [175], cid=2)
    assert current['status'] == 'violated'
    direct, inverse = compare_intervals([up, down], refs, current)
    assert direct['status'] == inverse['status'] == 'satisfied'
    assert direct['target_fraction'] == [5, 2]
    assert direct['ratio'] == 2.5 and inverse['ratio'] == .4
    assert current['status'] == 'violated' and direct['to']['status'] == 'fail'
    other = candidate(refs, [70], [176], cid=3)
    direct, inverse = compare_intervals([up, down], refs, other)
    assert direct['candidate'] == inverse['candidate'] == 3
    assert direct['error_cents'] > 0 > inverse['error_cents']
    assert direct['margin_cents'] < 0 and inverse['role'] == 'observe'
    text = render_intervals([direct, inverse])
    assert 'long' in text and 'court' in text and 'observation' in text and 'hors tolérance' in text


def test_only_named_window_and_scenario_and_no_substitution_between_candidates():
    refs, spec = links(), fifth()
    refs[0]['windows'].append('attaque')
    first = candidate(refs, [None, 70], [105])
    second = candidate(refs, [70, None], [None], cid=2)
    first['criteria'].append(dict(first['criteria'][1], window='tenue', scenario='autre'))
    first['criteria'].insert(0, dict(first['criteria'][1], window='tenue', kind='static'))
    for data in [first, second]:
        row, = compare_intervals([spec], refs, data)
        assert row['status'] == 'unresolved' and row['ratio'] is None
    spec['from']['window'] = 'attaque'
    row, = compare_intervals([spec], refs, first)
    assert row['from']['status'] == 'unresolved'  # L'autre fenêtre de cette liaison reste inconnue.
    assert row['status'] == 'satisfied' and row['from']['hz'] == 70


@pytest.mark.parametrize('change', [
    lambda c: c['criteria'].pop(), lambda c: c['verified_scenarios'].pop(),
    lambda c: c.update(units_complete=False), lambda c: c.pop('verified_scenarios'),
    lambda c: c['criteria'][0].update(status='not_evaluated'),
    lambda c: c['criteria'][0].update(status='unresolved', reason='requested_observable_unavailable'),
])
def test_incomplete_or_unverified_is_not_an_interval(change):
    refs = links()
    current = candidate(refs, [70], [105])
    change(current)
    row, = compare_intervals([fifth()], refs, current)
    assert row['status'] == 'unresolved' and row['error_cents'] is None
    assert 'indéterminé' in render_intervals([row])


@pytest.mark.parametrize('change', [
    lambda c: c['criteria'].append(c['criteria'][0]),
    lambda c: c['verified_scenarios'].append('s_a'),
    lambda c: c['criteria'][0].update(candidate=2),
    lambda c: c['criteria'][0].update(configuration='court'),
    lambda c: c['criteria'][0].update(unit_si='1'),
    lambda c: c['criteria'][0].update(observable='spectral_peak'),
    lambda c: c['criteria'][0].update(role='observe'),
    lambda c: c['criteria'][1].update(value_si=False),
    lambda c: c['criteria'][1].update(value_si=0),
    lambda c: c['criteria'][1].update(value_si=math.inf),
    lambda c: c['criteria'][1].update(value_si=math.nan),
])
def test_ambiguous_or_malformed_native_lines_are_refused(change):
    refs = links()
    current = candidate(refs, [70], [105])
    change(current)
    with pytest.raises(ValueError):
        compare_intervals([fifth()], refs, current)


@pytest.mark.parametrize('change', [
    lambda s, r: s.append(dict(s[0], id='copie')),
    lambda s, r: s.append(s[0]),
    lambda s, r: s[0].update(role='optional'),
    lambda s, r: s[0].update(typo=True),
    lambda s, r: s[0].update(ratio=[1, 0]),
    lambda s, r: s[0].update(ratio=[-1, 2]),
    lambda s, r: s[0].update(ratio=[1.5, 1]),
    lambda s, r: s[0].update(ratio=[True, 1]),
    lambda s, r: s[0].update(ratio=[2]),
    lambda s, r: s[0].update(tolerance_cents=False),
    lambda s, r: s[0].update(tolerance_cents=-1),
    lambda s, r: s[0].update(tolerance_cents=math.inf),
    lambda s, r: s[0]['to'].update(binding='inconnu'),
    lambda s, r: s[0]['from'].update(window='inconnue'),
    lambda s, r: s[0]['from'].update(binding='b'),
    lambda s, r: r[1].update(configuration='long'),
    lambda s, r: r[1].update(scenario='s_a'),
    lambda s, r: r[1].update(id='a'),
    lambda s, r: r[1].update(windows=['tenue', 'tenue']),
])
def test_relation_must_be_unambiguous_before_search(change):
    refs, specs = links(), [fifth()]
    change(specs, refs)
    with pytest.raises(ValueError):
        validate_intervals(specs, refs)


@pytest.mark.parametrize('tol', [0., 5., 1200.])
def test_t17_inclusive_bounds_no_epsilon(tol):
    refs, spec = links(), dict(fifth(), tolerance_cents=tol)
    low = 1.5 * 2**(-tol / 1200)
    high = 1.5 * 2**(tol / 1200)
    for end, inside in [(low, True), (high, True),
                        (math.nextafter(low, 0), False), (math.nextafter(high, math.inf), False)]:
        row, = compare_intervals([spec], refs, candidate(refs, [1.], [end]))
        assert row['status'] == ('satisfied' if inside else 'violated')
        assert row['margin_cents'] == 0 if inside else row['margin_cents'] < 0
        reference = position_intervals._measure(dict(lower_ratio=low, upper_ratio=high,
                    tolerance_unit='cent', tolerance=tol, target=1.5), end)
        assert (row['error_cents'], row['margin_cents']) == (reference['error'], reference['margin'])


def test_large_ratios_and_explicit_empty_comparison_set():
    refs, spec = links(), dict(fifth(), tolerance_cents=1e100, ratio=[1, 10**100])
    current = candidate(refs, [1e-100], [1e100])
    row, = compare_intervals([spec], refs, current)
    assert row['status'] == 'satisfied' and row['error_cents'] == pytest.approx(1200 * math.log2(1e300))
    json.dumps(row, allow_nan=False)
    assert validate_intervals([], []) == compare_intervals([], refs, current) == []
    assert render_intervals([]) == ''
