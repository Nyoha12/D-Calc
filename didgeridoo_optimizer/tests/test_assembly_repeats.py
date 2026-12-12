"""Prescribed windows and synthetic scalar/pressure oracles, no instrument simulation."""
from copy import deepcopy
from itertools import combinations, product
import json
import math
from pathlib import Path

import numpy as np
import pytest

from didgeridoo_optimizer.nonlinear import register_target as rt
from didgeridoo_optimizer.optimization.assembly_repeats import (
    render_repeats, repeat_evidence, validate_repeats,
)
from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.optimization.played_bindings import compile_bindings
from didgeridoo_optimizer.optimization.played_search import played_rows
from didgeridoo_optimizer.pipeline import assembly_play, played_search

EXAMPLES = Path(__file__).resolve().parents[2] / 'project_specs/examples'
FIXED, PROGRAM = EXAMPLES / 'played_search', EXAMPLES / 'assembly_play'


def _declarations():
    request = read_request(FIXED / 'assembly_request.yaml')[0]
    criteria = request['projections'][0]['request']['criteria']
    bindings, registers, points, scenarios = [], [], [], []
    for key, pressure in [('a', 3500), ('b', 3750)]:
        role = 'hard' if key == 'a' else 'observe'
        target = dict(note='A2', reference_hz=440, cents=0) if key == 'a' else dict(unit='Hz', value=110)
        criteria.append(dict(id=key, role=role, observable='played_frequency', level='played', unit='Hz',
                             target=target, scope={}, tolerance=dict(value=1, unit='Hz')))
        template = read_request(PROGRAM / 'control.yaml')[0]
        template['plateaus'][0]['pressure_pa'] = pressure
        scenarios.append(dict(id='s_' + key, configuration='nominal', template=template))
        windows = ['early', 'late'] if key == 'a' else ['early']
        bindings.append(dict(id=key, projection='nominal', criterion=key, scenario='s_' + key, windows=windows))
        registers.append(dict(binding=key, register='premier'))
        points.extend(dict(binding=key, window=w) for w in windows)
    repeats = [dict(id='dispersion', role='hard', max_spread_cents=5, points=points)]
    return repeats, registers, request, scenarios, bindings


@pytest.fixture
def study():
    groups, registers, request, scenarios, bindings = _declarations()
    compiled = compile_bindings(request, scenarios, bindings, [])
    return groups, registers, dict(scenarios=compiled['scenarios']), dict(links=compiled['links'])


def _report(plan, *samples):
    """Shape of a previously checked in-memory report, no on-disk proof."""
    candidates = []
    for cid, (early, late, other) in enumerate(samples, 1):
        rows = []
        for s, values in zip(plan['scenarios'], [(early, late), (other, other)], strict=True):
            windows = dict(early=dict(frequency_hz=values[0]), late=dict(frequency_hz=values[1]))
            native = rt.evaluate_criteria(s['template'], windows)
            rows.extend(played_rows(s['template'], native['criteria'], s['configuration'], s['id']))
        candidates.append(dict(candidate=cid, verified_scenarios=['s_a', 's_b'], criteria=rows, units_complete=True))
    return dict(ok=True, status='complete', physical_validation=False, candidates=candidates)


def _one(study, samples):
    result = repeat_evidence(*study, _report(study[2], samples))
    return result['candidates'][0]['groups'][0]


@pytest.fixture(scope='module')
def prepared(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp('prepared')
    groups, registers, request, scenarios, bindings = _declarations()
    spec = read_request(PROGRAM / 'fixed.yaml')[0]
    spec.update(bindings=bindings, scenarios=[])
    spec['budgets'].update(scenarios=2, trajectories=16, steps=576000)
    for scenario in scenarios:
        name = scenario['id'] + '.json'
        (tmp_path / name).write_text(json.dumps(scenario['template']), encoding='utf-8')
        spec['scenarios'].append(dict(scenario, template=name))
    path, source, out = tmp_path / 'program.json', tmp_path / 'request.json', tmp_path / 'out'
    source.write_text(json.dumps(request), encoding='utf-8')
    path.write_text(json.dumps(spec), encoding='utf-8')
    assembly_play.prepare(FIXED / 'config.yaml', FIXED / 'assembly.yaml', source, path, output_dir=out)
    plan, manifest = assembly_play._checked(out)
    groups[0]['points'].pop()
    assert validate_repeats(groups, registers, plan, manifest) == groups
    return groups, registers, plan, manifest


@pytest.mark.parametrize('late, expected', [(110, 'satisfied'), (220, 'violated'), (None, 'unresolved')])
def test_prepared_fixed_program_synthetic_native_pressure_windows(prepared, late, expected):
    groups, registers, plan, manifest = prepared
    template = plan['scenarios'][0]['template']
    fs, n = rt.sample_rate(template), 30000 if late is None else 36000
    t = (np.arange(n) + .5) / fs
    y = 200 * np.sin(2 * np.pi * 110 * t)
    if late:
        y[30000:] = 200 * np.sin(2 * np.pi * late * t[30000:])
    observation = rt.analyze(template, times=np.arange(n+1) / fs, states=np.zeros((n+1, 2)),
                             midpoint_times=t, pressure=y, source=dict(kind='synthetic', description='sine'))
    report = _report(plan, (110, late, 110))
    candidate = report['candidates'][0]
    candidate['criteria'] = played_rows(template, observation['criteria'], 'nominal', 's_a') + [
        r for r in candidate['criteria'] if r['scenario'] == 's_b']
    row, = repeat_evidence(groups, registers, plan, manifest, report)['candidates'][0]['groups']
    assert row['basis'] == 'within_trajectory' and row['status'] == expected
    assert row['points'][0]['hz'] == pytest.approx(110, abs=.2)
    if late is None:
        assert row['observed_spread_cents'] is row['extremes'] is None
    else:
        assert row['observed_spread_cents'] == pytest.approx(1200 * math.log2(late / 110), abs=1.)


def test_each_candidate_independent_observation_and_obligation(study):
    groups, _, plan, _ = study
    groups.append(dict(groups[0], id='tenue', role='observe', points=groups[0]['points'][:2]))
    report = _report(plan, (110, 110, 110.5), (125, 125, 125), (None, 110, 110))
    before = deepcopy((study, report))
    result = repeat_evidence(*study, report)
    assert (study, report) == before
    assert not result['physical_validation'] and not result['independence_established']
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    first, second, third = result['candidates']
    cross, stable = first['groups']
    assert cross['basis'] == 'across_controls' and cross['status'] == 'violated'
    assert all(p['status'] == 'pass' for p in cross['points'])  # Absolute targets both met.
    assert cross['observed_spread_cents'] == pytest.approx(1200 * math.log2(110.5/110))
    assert cross['margin_cents'] < 0 and cross['extremes']['high'] == dict(binding='b', window='early')
    assert [h['observed_spread_cents'] for h in cross['histories']] == [0, None]
    assert stable['role'] == 'observe' and stable['status'] == 'satisfied'
    assert second['groups'][0]['status'] == 'satisfied'  # Repeatable, off target.
    assert all(p['status'] == 'fail' for p in second['groups'][0]['points'])
    assert third['groups'][0]['status'] == 'unresolved'
    assert third['groups'][1]['observed_count'] == 1
    text = render_repeats(result)
    for label in ('obligation', 'observation', 'H1', 'H2', 's_b/b/early', 'tenue', 'fréquence indisponible'):
        assert label in text
    cross['points'][0]['binding'] = 'edited'
    assert (study, report) == before and stable['points'][0]['binding'] == 'a'


@pytest.mark.parametrize('other, expected', [(110, 'unresolved'), (220, 'violated')])
def test_partial_is_a_lower_bound_with_witnesses(study, other, expected):
    result = repeat_evidence(*study, _report(study[2], (110, None, other)))
    row, = result['candidates'][0]['groups']
    assert row['points'][0]['status'] == 'unresolved' and row['points'][0]['hz'] == 110
    assert row['missing_count'] == 1 and row['margin_cents'] is None
    assert row['status'] == expected and row['extremes']['low']['window'] == 'early'
    assert row['observed_spread_cents'] == (1200 if other == 220 else 0)
    assert 'au moins' in render_repeats(result)


def test_discrete_oracle_checks_every_pair_including_all_missing_patterns(study):
    values = (None, 55, 109.9, 110, 110.2, 110.4, 220)
    for samples in product(values, repeat=3):
        known = [v for v in samples if v is not None]
        distances = [abs(1200 * math.log2(a/b)) for a, b in combinations(known, 2)]
        if any(d > 5 for d in distances):
            expected = 'violated'
        else:
            expected = 'satisfied' if len(known) == 3 else 'unresolved'
        row = _one(study, samples)
        assert row['status'] == expected, samples
        assert row['observed_count'] == len(known)
        if distances:
            assert row['observed_spread_cents'] == pytest.approx(max(distances), abs=1e-10)
        else:
            assert row['observed_spread_cents'] is None


@pytest.mark.parametrize('limit', [0., 5., 1200.])
def test_inclusive_no_octave_fold(study, limit):
    study[0][0]['max_spread_cents'] = limit
    boundary = 110 * 2**(limit/1200)
    row = _one(study, (110, boundary, 110))
    assert row['status'] == 'satisfied' and row['margin_cents'] == 0
    outside = _one(study, (110, math.nextafter(boundary, math.inf), 110))
    assert outside['status'] == 'violated' and outside['margin_cents'] < 0


def test_identical_commands_split_and_renamed_share_one_history():
    groups, registers, request, scenarios, bindings = _declarations()
    second = scenarios[1]['template']
    hold = scenarios[0]['template']['plateaus'][0]
    second['plateaus'] = [dict(hold, steps=30000, duration_s=2.5),
                          dict(hold, id='more', steps=6000, duration_s=.5)]
    second['windows'][1].update(plateau='more', start_step=0, stop_step=6000)
    bindings[0]['windows'] = ['early']
    bindings[1]['windows'] = ['late']
    groups[0]['points'] = [dict(binding='a', window='early'), dict(binding='b', window='late')]
    compiled = compile_bindings(request, scenarios, bindings, [])
    plan = dict(scenarios=compiled['scenarios'])
    report = _report(plan, (110, 110, 110))
    row, = repeat_evidence(groups, registers, plan, compiled, report)['candidates'][0]['groups']
    assert row['basis'] == 'shared_history' and len(row['histories']) == 1
    assert [p['start_step'] for p in row['points']] == [24000, 30000]
    assert row['histories'][0]['scenarios'] == ['s_a', 's_b']


def test_control_change_inside_one_trajectory(study):
    study[0][0]['points'].pop()
    template = study[2]['scenarios'][0]['template']
    hold, = template['plateaus']
    template['plateaus'] = [dict(hold, steps=30000, duration_s=2.5),
                            dict(hold, id='change', pressure_pa=3300., steps=6000, duration_s=.5)]
    template['windows'][1].update(plateau='change', start_step=0, stop_step=6000)
    rt.validate_request(template)
    row = _one(study, (110, 110, 110))
    assert row['basis'] == 'trajectory_control_change' and row['status'] == 'satisfied'
    assert [p['history'] for p in row['points']] == [1, 2]
    assert [p['start_step'] for p in row['points']] == [24000, 30000]


def test_cloned_control_with_renamed_window_cannot_supply_a_repetition(study):
    groups, _, plan, manifest = study
    clone = plan['scenarios'][1]['template']
    clone['plateaus'][0]['pressure_pa'] = 3500
    clone['windows'][0]['id'] = 'another'
    for criterion in clone['criteria']:
        criterion['windows'][0] = 'another'
    rt.validate_request(clone)
    manifest['links'][1]['windows'] = ['another']
    groups[0]['points'][-1]['window'] = 'another'
    with pytest.raises(ValueError, match='réutilisés'):
        validate_repeats(*study)


def test_overlap_refused_even_inside_one_binding(study):
    study[2]['scenarios'][0]['template']['windows'][1]['start_step'] -= 1
    with pytest.raises(ValueError, match='réutilisés'):
        validate_repeats(*study)


@pytest.mark.parametrize('absent', [True, False])
def test_unverified_values_are_excluded(study, absent):
    report = _report(study[2], (110, 110, 220))
    candidate, = report['candidates']
    if absent:
        candidate['criteria'].pop()
    else:
        candidate['verified_scenarios'].remove('s_b')
    row, = repeat_evidence(*study, report)['candidates'][0]['groups']
    assert row['observed_count'] == 2 and row['status'] == 'unresolved'
    assert row['points'][-1]['reason'] == ('missing_row' if absent else 'unverified_scenario')
    assert row['points'][-1]['hz'] is None and row['observed_spread_cents'] == 0


def test_screened_rejection_and_empty_groups(study):
    plan = study[2]
    report = _report(plan, (110, 220, 110))
    report['candidates'][0].update(criteria=played_search._unplayed(plan), units_complete=False,
                                   verified_scenarios=[])
    row, = repeat_evidence(*study, report)['candidates'][0]['groups']
    assert row['status'] == 'unresolved' and row['missing_count'] == 3
    assert row['observed_spread_cents'] is None and not any(p['hz'] for p in row['points'])
    empty = repeat_evidence([], *study[1:], report)
    assert empty['candidates'] == [dict(candidate=1, groups=[])] and render_repeats(empty) == ''


@pytest.mark.parametrize('bad', [
    lambda g, r, p, m: g[0].update(role='prefer'),
    lambda g, r, p, m: g[0].update(enabled=True),
    lambda g, r, p, m: g.append(g[0]),
    lambda g, r, p, m: g.append(dict(g[0], id='clone', points=g[0]['points'][::-1])),
    lambda g, r, p, m: g[0].update(max_spread_cents=True),
    lambda g, r, p, m: g[0].update(max_spread_cents=-1),
    lambda g, r, p, m: g[0].update(max_spread_cents=math.inf),
    lambda g, r, p, m: g[0].update(max_spread_cents=math.nan),
    lambda g, r, p, m: g[0].update(points=g[0]['points'][:1]),
    lambda g, r, p, m: g[0].update(points=g[0]['points']*171),
    lambda g, r, p, m: g[0]['points'].append(g[0]['points'][0]),
    lambda g, r, p, m: g[0]['points'][0].update(binding='missing'),
    lambda g, r, p, m: g[0]['points'][-1].update(window='late'),
    lambda g, r, p, m: g[0]['points'][0].update(transfer=True),
    lambda g, r, p, m: r[1].update(register='other'),
    lambda g, r, p, m: r[1].update(binding='a'),
    lambda g, r, p, m: r.pop(),
    lambda g, r, p, m: p['scenarios'][1]['template']['observation'].update(hop_steps=1000),
    lambda g, r, p, m: m['links'][1].update(target=dict(value=220, unit='Hz')),
    lambda g, r, p, m: m['links'][1].update(configuration='different'),
])
def test_invalid_before_evaluation(study, bad):
    bad(*study)
    with pytest.raises(ValueError):
        validate_repeats(*study)


@pytest.mark.parametrize('bad', [
    lambda r, c, p: r.update(ok=False),
    lambda r, c, p: r.update(status='partial'),
    lambda r, c, p: r.update(physical_validation=True),
    lambda r, c, p: r['candidates'].append(c),
    lambda r, c, p: c.update(candidate=True),
    lambda r, c, p: c['verified_scenarios'].append('s_a'),
    lambda r, c, p: c['criteria'].append(p),
    lambda r, c, p: p.update(observable='spectral_peak'),
    lambda r, c, p: p.update(target_si=220),
    lambda r, c, p: p.update(candidate=2),
    lambda r, c, p: p.update(value_si=False),
    lambda r, c, p: p.update(value_si=math.inf),
])
def test_inconsistent_reports_are_never_evidence(study, bad):
    report = _report(study[2], (110, 110, 110))
    candidate = report['candidates'][0]
    bad(report, candidate, candidate['criteria'][-1])
    with pytest.raises(ValueError):
        repeat_evidence(*study, report)
