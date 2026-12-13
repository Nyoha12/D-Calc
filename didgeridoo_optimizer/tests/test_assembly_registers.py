"""Prescribed frequencies on real declarations with synthetic scalar oracles."""
from copy import deepcopy
import json

import pytest

from didgeridoo_optimizer.nonlinear.register_target import evaluate_criteria
from didgeridoo_optimizer.optimization import played_search as core
from didgeridoo_optimizer.pipeline import assembly_play as flow, played_search
from didgeridoo_optimizer.reporting.assembly_registers import (
    register_evidence, render_registers, validate_registers,
)
from didgeridoo_optimizer.tests.test_assembly_play import FIXED, PLANS, kit, read, result, save
from didgeridoo_optimizer.tests.test_assembly_play_cli import fixed_job, invoke


SOLO = [dict(binding='solo', register='toot_choisi')]


@pytest.fixture(scope='module')
def two_windows(tmp_path_factory):
    folder = tmp_path_factory.mktemp('two')
    args = fixed_job(folder)[1::2]
    control = read(folder / 'control.json')
    hold = control['plateaus'][0]
    hold.update(steps=30000, duration_s=2.5)
    control['plateaus'].append(dict(hold, id='change', steps=6000, duration_s=.5, pressure_pa=3300))
    control['windows'][1].update(plateau='change', start_step=0, stop_step=6000)
    save(folder / 'control.json', control)
    program = read(folder / 'program.json')
    program['bindings'][0]['windows'].append('late')
    save(folder / 'program.json', program)
    flow.prepare(*args, output_dir=folder / 'ready')
    return flow._checked(folder / 'ready')


def synthetic(plan, manifest, pitches, *, screened=False, pressure=3500.):
    """Only mimic the relevant fields of a read result. No scientific acquisition."""
    verified = []
    geometry = {}
    if screened:
        rows = played_search._unplayed(plan)
    else:
        geometry = {cid: {k: spec[k] for k in ('profile_sha256', 'positions', 'component_ids',
                                               'deployed_length_m')}
                    for cid, spec in manifest['configurations'].items()}
        rows = []
        for s in plan['scenarios']:
            sid = s['id']
            verified.append(sid)
            values = {w: dict(frequency_hz=hz, duration_s=.5, pressure_max_pa=pressure, activity_rms_pa=200.)
                      for w, hz in zip(('early', 'late'), pitches[sid], strict=True)}
            native = evaluate_criteria(s['template'], values)['criteria']
            rows.extend(core.played_rows(s['template'], native, s['configuration'], sid))
    bindings = []
    for link in manifest['links']:
        ids = [i for i, row in enumerate(rows)
               if row['scenario'] == link['scenario'] and row['id'] == link['id']]
        status = rows[ids[0]]['status']
        bindings.append(dict(link, row_indices=ids, verified=not screened, status=status,
                             blocking=link['role'] == 'hard' and status != 'pass'))
    verdict = core.verdict(rows, units_complete=not screened)
    candidate = dict(candidate=1, alternative='nominal', units_complete=not screened,
                     verified_scenarios=verified, criteria=rows, bindings=bindings, errors=[],
                     configurations=geometry, status=verdict['status'], conforming=verdict['conforming'])
    return flow._combine(dict(ok=True, status='complete', context_sha256='1' * 64, candidates=[candidate]),
                         manifest)


def test_native_screen_rejects_before_play_and_keeps_mounted_profile(tmp_path):
    prepared, out = tmp_path / 'ready', tmp_path / 'out'
    flow.prepare(*fixed_job(tmp_path)[1::2], output_dir=prepared)
    invoke('run', '--prepared', prepared, '--output-dir', out)
    counters = read(out / 'result.json')['counters']
    assert counters['trajectories'] == counters['fits'] == 0
    report = flow.read_program(prepared, out)
    evidence = register_evidence(SOLO, *flow._checked(prepared), report)
    assert evidence['context_sha256'] == report['context_sha256']
    candidate, = evidence['candidates']
    assert candidate['native_status'] == 'violated'
    config = candidate['configurations']['nominal']
    assert config['geometry']['profile_sha256']
    assert config['scenarios']['essai']['verified'] is False
    group = config['registers']['toot_choisi']
    assert group['blocking_bindings'] == ['solo']
    window, = group['bindings'][0]['windows']
    assert window['evidence'] == 'not_acquired' and window['status'] == 'not_evaluated'
    assert window['hz'] is window['error_cents'] is window['margin'] is None
    assert 'sans acquisition' in render_registers(evidence)


@pytest.mark.parametrize('values,aggregate,local', [
    ((125., 125.), 'pass', ['pass', 'pass']),
    ((125., 130.), 'fail', ['pass', 'fail']),
    ((124., None), 'unresolved', ['fail', 'unresolved']),
    ((None, 125.), 'unresolved', ['unresolved', 'pass']),
    ((None, None), 'unresolved', ['unresolved', 'unresolved']),
])
def test_local_status_never_replaces_native_aggregate(two_windows, values, aggregate, local):
    plan, manifest = two_windows
    report = synthetic(plan, manifest, {'essai': values})
    before = deepcopy((plan, manifest, report))
    evidence = register_evidence(SOLO, plan, manifest, report)
    assert evidence['physical_validation'] is False and evidence['accessibility'] is None
    assert evidence['context_sha256'] != plan['context_sha256']
    scenario = evidence['scenarios']['essai']
    assert scenario['windows']['late'] == dict(plateau='change', start_s=2.5, stop_s=3.)
    assert scenario['plateaus'][1]['pressure_pa'] == 3300
    config = evidence['candidates'][0]['configurations']['nominal']
    group = config['registers']['toot_choisi']
    assert group['windows'] == 2 and group['simulated_frequencies'] == 2 - values.count(None)
    binding, = group['bindings']
    assert binding['target_hz'] == 125. and binding['tolerance'] == dict(value=10, unit='cent')
    assert binding['status'] == aggregate and binding['blocking'] is (aggregate != 'pass')
    assert [w['status'] for w in binding['windows']] == local
    assert [w['hz'] for w in binding['windows']] == list(values)
    for row in binding['windows']:
        native = report['candidates'][0]['criteria'][row['row_index']]
        assert native['status'] == aggregate and native['window'] == row['window']
        if row['hz'] is None:
            assert row['evidence'] == 'frequency_unavailable'
            assert row['reason'] == 'requested_observable_unavailable'
        else:
            assert row['evidence'] == 'simulated_frequency'
            assert row['reason'] is None and row['margin_unit'] == 'cent'
            assert (row['margin'] >= 0) is (row['status'] == 'pass')
    text = render_registers(evidence)
    assert 'accessibilité' in text and '3300 Pa' in text and 'change · 2.5–3 s' in text
    assert ('fréquence indisponible' in text) is (None in values)
    json.dumps(evidence, allow_nan=False)
    binding['tolerance']['value'] = 999
    scenario['plateaus'].clear()
    config['geometry'].clear()
    assert before == (plan, manifest, report)


def test_kit_groups_label_only_within_configuration_and_candidate(kit, tmp_path):
    folder = tmp_path / 'kit_ready'
    flow.prepare(*kit, PLANS / 'search.yaml', output_dir=folder)
    plan, manifest = flow._checked(folder)
    labels = [dict(binding=k, register='libre') for k in ('haut', 'aigu', 'grave')]
    report = synthetic(plan, manifest, dict(courtA=(146.83, 200.), courtB=(140., 210.),
                                            longA=(125., 210.), longB=(126., 225.)))
    other = synthetic(plan, manifest, dict(courtA=(149., 210.), courtB=(140., 210.),
                                           longA=(125., 210.), longB=(124., 217.)))['candidates'][0]
    other.update(candidate=2, alternative='other')
    other['configurations']['long_large']['profile_sha256'] = '8' * 64
    report['candidates'].append(other)
    flow._combine(report, manifest)
    evidence = register_evidence(labels, plan, manifest, report)
    first, second = [candidate['configurations'] for candidate in evidence['candidates']]
    assert first['long_large']['geometry'] != second['long_large']['geometry']
    for config, low_hz in ((first, 126.), (second, 124.)):
        assert config['long_compact']['registers'] == config['court_large']['registers'] == {}
        assert config['court_large']['scenarios']['courtB']['verified']
        high, = config['court_compact']['registers']['libre']['bindings']
        assert high['target']['note'] == 'D3'
        group = config['long_large']['registers']['libre']
        low, top = group['bindings']
        assert group['blocking_bindings'] == []
        assert low['role'] == 'hard' and low['status'] == 'pass'
        assert low['windows'][0]['hz'] == low_hz
        assert low['windows'][0]['margin'] == 0. and low['windows'][0]['margin_unit'] == 'Hz'
        assert top['role'] == 'observe' and top['status'] == 'fail' and not top['blocking']
    assert 'D3' in render_registers(evidence)


def test_native_template_pitch_without_a_binding_is_not_assigned(tmp_path):
    folder = tmp_path / 'unassigned'
    flow.prepare(FIXED / 'config.yaml', FIXED / 'assembly.yaml', FIXED / 'assembly_request.yaml',
                 PLANS / 'fixed.yaml', output_dir=folder)
    plan, manifest = flow._checked(folder)
    report = synthetic(plan, manifest, dict(essai=(70., 70.)))
    evidence = register_evidence([], plan, manifest, report)
    config = evidence['candidates'][0]['configurations']['nominal']
    assert config['registers'] == {}
    assert len(config['scenarios']['essai']['unassigned_pitch_rows']) == 2
    assert 'sans attribution' in render_registers(evidence)


def test_pressure_obligation_kept_separate_from_pitch(two_windows):
    plan, manifest = two_windows
    report = synthetic(plan, manifest, dict(essai=(125., 125.)), pressure=4400.)
    evidence = register_evidence(SOLO, plan, manifest, report)
    candidate, = evidence['candidates']
    assert not candidate['program_conforming']
    config = candidate['configurations']['nominal']
    assert config['registers']['toot_choisi']['blocking_bindings'] == []
    assert config['scenarios']['essai']['blocking_criteria'] == {'pressure': 'fail'}
    assert 'pressure · en échec' in render_registers(evidence)


def test_no_nominal_substitution_on_mechanical_rejection(two_windows):
    plan, manifest = two_windows
    report = synthetic(plan, manifest, {}, screened=True)
    evidence = register_evidence(SOLO, plan, manifest, report)
    assert evidence['candidates'][0]['configurations']['nominal']['geometry'] is None
    assert 'profil indisponible' in render_registers(evidence)


@pytest.mark.parametrize('labels', [
    None, [], {}, SOLO * 2, [dict(binding='solo')], [dict(SOLO[0], infer=True)],
    [dict(SOLO[0], register='')], [dict(SOLO[0], register='z' * 65)],
    [dict(SOLO[0], binding='other')], [dict(SOLO[0], binding=True)],
])
def test_invalid_register_map(labels):
    with pytest.raises(ValueError):
        validate_registers(labels, [dict(id='solo')])


def test_duplicate_binding_cannot_replace_another():
    with pytest.raises(ValueError):
        validate_registers(SOLO * 2, [dict(id='solo'), dict(id='autre')])


@pytest.mark.parametrize('change', [
    lambda c: c.update(units_complete=False),
    lambda c: c.update(candidate=True),
    lambda c: c.update(program_conforming=True),
    lambda c: c['verified_scenarios'].clear(),
    lambda c: c['configurations'].clear(),
    lambda c: c['bindings'].clear(),
    lambda c: c['bindings'][0]['row_indices'].reverse(),
    lambda c: c['bindings'][0].update(projection='elsewhere'),
    lambda c: c['bindings'][0].update(verified=1),
    lambda c: c['criteria'][-1].update(status='pass'),
    lambda c: c['criteria'][-1].update(value_si=0),
    lambda c: c['criteria'][-1].update(value_si=True),
    lambda c: c['criteria'][-1].update(value_si=float('inf')),
    lambda c: c['criteria'][-1].update(window='early'),
    lambda c: c['criteria'][-1].update(observable='spectral_peak'),
    lambda c: c['criteria'][-1].update(unit_si='m'),
    lambda c: c['criteria'][-1].update(target_si=124.),
    lambda c: c['criteria'][-1].update(margin=0),
    lambda c: c['criteria'].append(c['criteria'][-1]),
])
def test_reject_incoherent_joins(two_windows, change):
    plan, manifest = two_windows
    report = synthetic(plan, manifest, dict(essai=(125., 126.)))
    change(report['candidates'][0])
    with pytest.raises(ValueError):
        register_evidence(SOLO, plan, manifest, report)


@pytest.mark.parametrize('change', [
    lambda p, m, r: r.update(ok=1),
    lambda p, m, r: r.update(context_sha256=None),
    lambda p, m, r: r.update(status='partial'),
    lambda p, m, r: r.update(physical_validation=True),
    lambda p, m, r: p['scenarios'][0]['template']['plateaus'][0].update(pressure_pa=3400.),
    lambda p, m, r: m['links'][0].update(criterion='other'),
])
def test_reject_unconfirmed_program_or_changed_plan(two_windows, change):
    plan, manifest = deepcopy(two_windows)
    report = synthetic(plan, manifest, dict(essai=(125., 126.)))
    change(plan, manifest, report)
    with pytest.raises(ValueError):
        register_evidence(SOLO, plan, manifest, report)
