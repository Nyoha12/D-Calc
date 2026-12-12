"""Cross the native profile, assembly and played contracts, keeping provenance explicit."""
from copy import deepcopy
import json

import numpy as np
import pytest

from didgeridoo_optimizer.nonlinear.register_target import analyze
from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.optimization.played_search import played_rows
from didgeridoo_optimizer.pipeline import assembly_play as flow, played_search
from didgeridoo_optimizer.tests.test_prepare_profile_assembly import (
    result, EXAMPLES, CONFIG, KIT, REQUEST, TOOTS, read, save,
)
from tools.prepare_profile_assembly import prepare as mount

PLANS = EXAMPLES / 'assembly_play'
FIXED = EXAMPLES / 'played_search'


@pytest.fixture
def kit(result, tmp_path):
    folder = tmp_path / 'kit'
    mount(result, KIT, CONFIG, REQUEST, folder, TOOTS)
    return CONFIG, folder / 'assembly.json', folder / 'request.json'


def test_preserve_static_catalogue_locks_controls_and_each_target(kit, tmp_path):
    before = [f.read_bytes() for f in kit]
    out = tmp_path / 'prepared'
    preview = flow.prepare(*kit, PLANS / 'search.yaml', dry_run=True, output_dir=out)
    assert not out.exists() and preview['job'] is None
    status = flow.prepare(*kit, PLANS / 'search.yaml', output_dir=out)
    assert status['budget'] == preview['budget']
    assert status['unavailable'] == []
    assert 'D3' in flow.render(status) and 'coulisse' in flow.render(status)
    assert status['budget']['per_candidate']['steps'] == 144000
    assert status['budget']['at_maximum']['steps'] == 1152000
    assert flow.check(out) == dict(status, status='checked')
    assert len(status['configurations']) == 4 and len(status['variables']) == 4
    assert len(status['links']) == 3 and len(status['comparisons']) == 1
    assert 'toot_aigu' in flow.render(status)
    assert read(out / 'original_request.json') == read(kit[2])
    assert read(out / 'assembly.json') == read(kit[1])
    static = read(out / 'static_request.json')
    expected = read(kit[2])
    for part in expected['projections']:
        part['request']['criteria'] = [c for c in part['request']['criteria']
                                       if c['observable'] != 'played_frequency']
    assert static == expected
    assert [f.read_bytes() for f in kit] == before
    control = read_request(PLANS / 'control.yaml')[0]
    plan = played_search.preflight(out / 'job.json')
    assert plan['unsupported'] == []
    for scenario in plan['scenarios']:
        template = scenario['template']
        assert dict(template, criteria=control['criteria']) == control
        assert template['criteria'][:len(control['criteria'])] == control['criteria']
    assert plan['scenarios'][0]['template']['criteria'][-1]['target']['note'] == 'D3'
    ratios = plan['scenarios'][-1]['template']['criteria'][-3:]
    assert [x['id'] for x in ratios] == ['grave', 'haut', 'evolution']
    assert [x['role'] for x in ratios] == ['hard', 'observe', 'observe']
    assert ratios[-1]['windows'] == ['early', 'late']


def test_fixed_native_single_configuration_no_delegation(tmp_path):
    data = flow.prepare(FIXED / 'config.yaml', FIXED / 'assembly.yaml',
                        FIXED / 'assembly_request.yaml', PLANS / 'fixed.yaml',
                        output_dir=tmp_path / 'one')
    assert list(data['configurations']) == ['nominal'] and data['variables'] == ['length']
    assert data['links'] == [] and data['budget']['per_candidate']['steps'] == 36000
    assert read(tmp_path / 'one/scenario_1.json') == read_request(FIXED / 'experiment.yaml')[0]


@pytest.mark.parametrize('bad', [
    'schema', 'bad_mode', 'unknown', 'template_path', 'template_fit', 'missing_binding',
    'wrong_projection', 'short_circuit', 'wrong_window', 'missing_scenario',
    'wrong_mount', 'unavailable_interval', 'wrong_units', 'wrong_scope',
])
def test_refuse_before_output(kit, tmp_path, bad):
    spec = read_request(PLANS / 'search.yaml')[0]
    dest = tmp_path / 'blocked'
    save(tmp_path / 'control.json', read_request(PLANS / 'control.yaml')[0])
    for x in spec['scenarios']:
        x['template'] = 'control.json'
    if bad == 'schema':
        spec['schema'] = 'future'
    elif bad == 'bad_mode':
        spec['mode'] = 'selected'
    elif bad == 'unknown':
        spec['ignore_hard'] = True
    elif bad == 'template_path':
        spec['scenarios'][0]['template'] = str(tmp_path / 'control.json')
    elif bad == 'template_fit':
        spec['fit']['h_cm'] = 1.0
    elif bad == 'missing_binding':
        spec['bindings'].pop()
    elif bad == 'wrong_projection':
        spec['bindings'][0]['projection'] = 'long_large'
    elif bad == 'short_circuit':
        spec['search']['stop_on_witness'] = True
    elif bad == 'wrong_window':
        spec['bindings'][2]['windows'] = ['early']
    elif bad == 'missing_scenario':
        spec['scenarios'].pop(1)
    elif bad == 'wrong_mount':
        spec['scenarios'][0]['configuration'] = 'long_compact'
    elif bad == 'unavailable_interval':
        spec['comparisons'][0]['from']['window'] = 'late'
    elif bad == 'wrong_units':
        spec['intervals'][0]['target']['unit'] = 'Hz'
    else:
        spec['scope']['coverage'] = 'continuous'
    with pytest.raises(ValueError):
        flow.prepare(*kit, save(tmp_path / 'program.json', spec), output_dir=dest)
    assert not dest.exists()


@pytest.mark.parametrize('second', [210, 125, None])
def test_compiled_windows_on_synthetic_pressures_only(kit, tmp_path, second):
    folder = tmp_path / 'prep'
    flow.prepare(*kit, PLANS / 'search.yaml', output_dir=folder)
    template = read(folder / 'scenario_4.json')
    n = 30000 if second is None else 36000
    fs = 12000
    t = (np.arange(n) + .5) / fs
    y = 200 * np.sin(2 * np.pi * 125 * t)
    if second is not None:
        y[30000:] = 200 * np.sin(2 * np.pi * second * t[30000:])
    observed = analyze(template, times=np.arange(n+1) / fs, states=np.zeros((n+1, 2)),
                       midpoint_times=t, pressure=y,
                       source=dict(kind='synthetic', description='Pure sine windows, no instrument'))
    rows = played_rows(template, observed['criteria'], 'long_large', 'longB')
    items = {x['id']: x for x in rows if x['id'] in ('grave', 'haut', 'evolution')}
    assert items['grave']['status'] == 'pass'
    assert items['grave']['value_si'] == pytest.approx(125, abs=.2)
    if second is None:
        assert items['evolution']['status'] == items['haut']['status'] == 'unresolved'
        assert items['haut']['value_si'] is items['evolution']['value_si'] is None
    else:
        assert items['evolution']['status'] == items['haut']['status'] == (
            'pass' if second == 210 else 'fail')
        assert items['evolution']['value_si'] == pytest.approx(second / 125, abs=.005)
        assert observed['hard_conforming'] is True


def modified_program(tmp_path):
    spec = read_request(PLANS / 'search.yaml')[0]
    save(tmp_path / 'control.json', read_request(PLANS / 'control.yaml')[0])
    for scenario in spec['scenarios']:
        scenario['template'] = 'control.json'
    return spec


def test_before_science_required_interval_propagates_even_to_observed_pitch(kit, tmp_path):
    spec = modified_program(tmp_path)
    spec['intervals'][0].update(role='hard', target=dict(value=2, unit='1'),
                                tolerance=dict(value=0, unit='1'))
    result = flow.prepare(*kit, save(tmp_path / 'p.json', spec), dry_run=True)
    by_key = {(x['scenario'], x['window']): x for x in result['necessary_ranges']}
    # 125 ± 1 Hz with a required double, while the independent 210 Hz target
    # remains merely an observation, never waived or promoted.
    high = by_key['longB', 'late']
    assert high['minimum_hz'] == pytest.approx(248.)
    assert high['maximum_hz'] == pytest.approx(252.)
    assert result['links'][-1]['target']['value'] == 210


@pytest.mark.parametrize('which', ['direct', 'window', 'combined'])
def test_impossible_ratios_stopped_before_destination_even_when_linked_indirectly(kit, tmp_path, which):
    spec = modified_program(tmp_path)
    path, out = tmp_path / 'p.json', tmp_path / 'out'
    if which == 'direct':
        spec['comparisons'][0].update(ratio=[3, 2])
    elif which == 'window':
        spec['intervals'][0].update(role='hard', target=dict(value=4, unit='1'))
    else:
        # A/B and B/C are individually possible. Add a contradictory A/C with
        # only an observation on C's pitch.
        spec['intervals'][0].update(role='hard')
        link = dict(spec['comparisons'][0], id='extra', to=dict(binding='haut', window='late'))
        spec['comparisons'].append(link)
    with pytest.raises(ValueError, match='intervalle incompatible'):
        flow.prepare(*kit, save(path, spec), output_dir=out)
    assert not out.exists()
    for item in spec['comparisons'] + spec['intervals']:
        item['role'] = 'observe'
    assert flow.prepare(*kit, save(path, spec), dry_run=True)['ok']


def test_inclusive_bounds_shared_frequency_no_epsilon(kit, tmp_path):
    request = read(kit[2])
    goal = request['projections'][0]['request']['criteria'][-1]
    goal.update(target=dict(value=127, unit='Hz'), tolerance=dict(value=1, unit='Hz'))
    save(kit[2], request)
    spec = modified_program(tmp_path)
    spec['comparisons'][0].update(ratio=[1, 1], tolerance_cents=0)
    # [126,128] and [124,126] intersect at exactly 126 Hz.
    assert flow.prepare(*kit, save(tmp_path / 'p.json', spec), dry_run=True)['ok']
    goal['target']['value'] = 127.001
    save(kit[2], request)
    with pytest.raises(ValueError, match='intervalle incompatible'):
        flow.prepare(*kit, tmp_path / 'p.json', dry_run=True)


def test_closed_cycle_of_mandatory_ratios_without_strict_absolute_pitches(kit, tmp_path):
    request = read(kit[2])
    for p in request['projections']:
        for c in p['request']['criteria']:
            if c['observable'] == 'played_frequency':
                c['role'] = 'observe'
    save(kit[2], request)
    spec = modified_program(tmp_path)
    relation, = spec['comparisons']
    relation.update(ratio=[1001, 1000], tolerance_cents=0)
    reverse = dict(relation, id='return_trip')
    reverse['from'], reverse['to'] = relation['to'], relation['from']
    spec['comparisons'].append(reverse)
    with pytest.raises(ValueError, match='cycle'):
        flow.prepare(*kit, save(tmp_path / 'p.json', spec), dry_run=True)
    reverse['ratio'] = [1000, 1001]
    assert flow.prepare(*kit, save(tmp_path / 'p.json', spec), dry_run=True)['ok']


@pytest.mark.parametrize('bound', [dict(minimum=dict(value=1.5, unit='1')),
                                   dict(maximum=dict(value=.9, unit='1')),
                                   dict(target=dict(value=2, unit='1'), tolerance=dict(value=.1, unit='1'))])
def test_native_template_ratio_can_conflict_with_native_pitches(tmp_path, bound):
    spec = read_request(PLANS / 'fixed.yaml')[0]
    spec['scenarios'][0]['template'] = 'test.json'
    template = read_request(FIXED / 'experiment.yaml')[0]
    template['criteria'].append(dict(id='ratio', observable='frequency_ratio',
                                     role='hard', windows=['early', 'late'], **bound))
    save(tmp_path / 'test.json', template)
    dest = tmp_path / 'rejected'
    with pytest.raises(ValueError, match='intervalle incompatible'):
        flow.prepare(FIXED / 'config.yaml', FIXED / 'assembly.yaml', FIXED / 'assembly_request.yaml',
                     save(tmp_path / 'p.json', spec), output_dir=dest)
    assert not dest.exists()


def test_refuse_unexportable_observation_before_creating_job(kit, tmp_path):
    spec = modified_program(tmp_path)
    control = read(tmp_path / 'control.json')
    control['criteria'].append(dict(id='unknown', role='observe', windows=['early'],
                                     observable='physiological_accessibility',
                                     target=dict(value=100, unit='Hz'), tolerance=dict(value=1, unit='Hz')))
    save(tmp_path / 'control.json', control)
    with pytest.raises(ValueError):
        flow.prepare(*kit, save(tmp_path / 'p.json', spec), output_dir=tmp_path / 'blocked')
    assert not (tmp_path / 'blocked').exists()


def test_unavailable_access_and_regime_visible_before_computation(kit, tmp_path):
    request = read(kit[2])
    criteria = request['projections'][0]['request']['criteria']
    criteria.append(dict(criteria[-1], id='cannot_infer', observable='toot_accessibility'))
    save(kit[2], request)
    spec = modified_program(tmp_path)
    control = read(tmp_path / 'control.json')
    control['criteria'].append(dict(id='cannot_observe', role='observe',
                                    observable='physiological_accessibility', windows=['early']))
    save(tmp_path / 'control.json', control)
    result = flow.prepare(*kit, save(tmp_path / 'p.json', spec), dry_run=True)
    unknown = result['unavailable']
    assert len(unknown) == 5
    assert unknown[0]['role'] == 'hard' and unknown[0]['id'] == 'court_compact:cannot_infer'
    assert all(r['role'] == 'observe' for r in unknown[1:])
    assert 'Non vérifiable' in flow.render(result)


def test_native_short_template_diagnosed_on_assembly(tmp_path):
    profile = EXAMPLES / 'geometry_state'
    spec = read_request(profile / 'job.yaml')[0]
    for key in ('config', 'input'):
        del spec[key]
    spec.update(schema=flow.SCHEMA, mode='search', bindings=[], intervals=[], comparisons=[])
    save(tmp_path / 'experiment.json', read_request(profile / 'experiment.json')[0])
    result = flow.prepare(profile / 'config.yaml', FIXED / 'assembly.yaml',
                          FIXED / 'assembly_request.yaml', save(tmp_path / 'state.json', spec), dry_run=True)
    assert result['unavailable'][0]['reason'] == 'insufficient_window'
    assert result['budget']['per_candidate']['trajectories'] == 2


def test_assembly_play_saved_backend_also_pins_native_passive_evidence(kit, tmp_path, monkeypatch):
    folder = tmp_path / 'prep'
    flow.prepare(*kit, PLANS / 'search.yaml', output_dir=folder)
    contract, plan = played_search.load_inputs(folder / 'job.json')
    assert 'backend' not in plan['job']['fit']
    static = played_search.static_unit(dict(plan=plan, values=plan['initial'],
                                            alternative=plan['alternatives'][0]))
    assert len(static['details']) == 4
    _, items = played_search.generated(contract, 'assembly', plan['initial'], plan['alternatives'][0])

    def fail(*a, **kwargs):
        pytest.fail('verification must not generate a spectrum')

    monkeypatch.setattr(played_search.assembly.ProjectionEvaluator, 'spectrum', fail)
    for projection in contract.projections:
        record = static['details'][projection['id']]
        assert len(record['geometry_state_acquisition']['spectra']) == 3
        design = items[projection['configuration']]['design']
        native = played_search.native_contract(projection['request'], dict(contract.context, design=design))
        played_search.verify_static_detail(record, native, design, 'assembly')
        tampered = deepcopy(record)
        tampered['peaks'] = []
        with pytest.raises(ValueError, match='initial peaks'):
            played_search.verify_static_detail(tampered, native, design, 'assembly')
        interrupted = deepcopy(record)
        interrupted['refinement_levels'].pop()
        interrupted['geometry_state_acquisition']['spectra'].pop()
        for status in ('pass', 'satisfied', 'unresolved'):
            interrupted['criteria'][0]['status'] = status
            with pytest.raises(ValueError, match='without complete acquisition'):
                played_search.verify_static_detail(interrupted, native, design, 'assembly')
        record['criteria'][0]['value_si'] += .125
        with pytest.raises(ValueError, match='criterion arithmetic'):
            played_search.verify_static_detail(record, native, design, 'assembly')
