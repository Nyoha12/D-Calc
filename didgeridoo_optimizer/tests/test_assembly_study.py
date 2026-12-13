"""Cross the search/reading boundary without letting an observation clear a hard failure."""
from copy import deepcopy

import pytest

from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_study as study
from didgeridoo_optimizer.tests.test_assembly_play import (
    FIXED, PLANS, kit, read, result, save,
)


def load(name):
    return read_request(PLANS / (name + '.yaml'))[0]


@pytest.mark.parametrize('name', ['fixed', 'slider'])
def test_public_programmes(name, tmp_path):
    source = FIXED if name == 'fixed' else PLANS.parent / 'assembly_path'
    program = 'fixed_repeat.yaml' if name == 'fixed' else 'slider.yaml'
    folder = tmp_path / 'prep'
    play.prepare(source / 'config.yaml', source / 'assembly.yaml', PLANS / (name + '_request.yaml'),
                 PLANS / program, output_dir=folder)
    check = study.check_study(folder, PLANS / (name + '_study.yaml'))
    assert check['program']['budget']['per_candidate']['steps'] == 72000
    assert len(check['necessary_ranges']) == 4
    assert len(check['study']['repeats']) == 2
    assert 'étendue maximale' in study.render_study(check)
    assert 'Aucun calcul acoustique' in study.render_study(check)


def test_guided_kit_preflight_binds_original_program_and_native_job(kit, tmp_path):
    folder = tmp_path / 'guided'
    result = play.prepare(*kit, PLANS / 'guided.yaml', output_dir=folder)
    assert 'intervalles obligatoires inclus' in play.render(result)
    assert result['witness_policy'] == 'program'
    check = study.check_study(folder, PLANS / 'study.yaml')
    assert len(check['necessary_ranges']) == 8
    manifest, job = read(folder / 'links.json'), read(folder / 'job.json')
    assert manifest['witness_policy'] == 'program'
    assert job['metadata']['assembly_interval_stop'] == {
        key: manifest[key] for key in ('links', 'comparisons')}
    job['metadata']['assembly_interval_stop']['comparisons'][0]['role'] = 'observe'
    save(folder / 'job.json', job)
    with pytest.raises(ValueError):
        study.check_study(folder, PLANS / 'study.yaml')


@pytest.mark.parametrize('change', ['typo', 'null', 'native_stop_off', 'no_required'])
def test_program_stop_is_only_for_an_explicit_joint_obligation(kit, tmp_path, change):
    spec = load('guided')
    if change == 'typo':
        spec['witness_policy'] = 'best'
    elif change == 'null':
        spec['witness_policy'] = None
    elif change == 'native_stop_off':
        spec['search']['stop_on_witness'] = False
    else:
        spec['comparisons'][0]['role'] = 'observe'
    (tmp_path / 'control.yaml').write_bytes((PLANS / 'control.yaml').read_bytes())
    with pytest.raises(ValueError, match='witness_policy'):
        play.prepare(*kit, save(tmp_path / 'program.json', spec), output_dir=tmp_path / 'out')
    assert not (tmp_path / 'out').exists()


@pytest.fixture(scope='module')
def fixed(tmp_path_factory):
    base = tmp_path_factory.mktemp('read')
    folder = base / 'prep'
    play.prepare(FIXED / 'config.yaml', FIXED / 'assembly.yaml', PLANS / 'fixed_request.yaml',
                 PLANS / 'fixed_repeat.yaml', output_dir=folder)
    return play._checked(folder)


@pytest.mark.parametrize('change', ['register', 'duplicate', 'rename', 'empty', 'unknown',
                                    'boolean', 'schema', 'unit', 'group', 'role', 'missing'])
def test_invalid_study(fixed, tmp_path, change):
    raw = load('fixed_study')
    group = raw['repeats'][0]
    if change == 'register':
        raw['registers'][1]['register'] = 'toot'
    elif change == 'duplicate':
        raw['registers'].append(raw['registers'][0])
    elif change == 'rename':
        raw['registers'][0]['binding'] = 'wrong'
    elif change == 'empty':
        raw['registers'] = []
    elif change == 'unknown':
        raw['accept_partial'] = True
    elif change == 'boolean':
        group['max_spread_cents'] = True
    elif change == 'schema':
        raw['schema'] += '.draft'
    elif change == 'unit':
        group['max_spread_hz'] = group.pop('max_spread_cents')
    elif change == 'group':
        raw['repeats'][1]['id'] = group['id']
    elif change == 'role':
        group['role'] = 'preference'
    else:
        del raw['repeats']
    with pytest.raises(ValueError):
        study._study(save(tmp_path / 'spec.json', raw), *fixed)


def test_mandatory_spread_cannot_be_bypassed_by_native_early_stop(fixed):
    plan, manifest = deepcopy(fixed)
    plan['job']['search']['stop_on_witness'] = True
    with pytest.raises(ValueError, match='stop_on_witness'):
        study._study(PLANS / 'fixed_study.yaml', plan, manifest)


def test_preflight_dispersion_vs_mandatory_ratio(fixed):
    plan, manifest = deepcopy(fixed)
    # Both absolute pitches may be within ±10 cents. An exact 1.01 ratio
    # is nevertheless outside the six-cent stability bound.
    template = plan['scenarios'][0]['template']
    template['criteria'].append(dict(id='ratio', observable='frequency_ratio', role='hard',
                                     windows=['early', 'late'], minimum=dict(value=1.01, unit='1')))
    assert play._pitch_ranges(plan, manifest)
    repeats = load('fixed_study')['repeats']
    with pytest.raises(ValueError, match='incompatible'):
        play._pitch_ranges(plan, manifest, repeats=repeats)
    repeats[0]['role'] = 'observe'
    assert play._pitch_ranges(plan, manifest, repeats=repeats) == play._pitch_ranges(plan, manifest)


def test_observation_can_be_constrained_by_a_required_group(fixed):
    plan, manifest = fixed
    repeats = load('fixed_study')['repeats']
    repeats[1].update(role='hard', max_spread_cents=0.)
    ranges = play._pitch_ranges(plan, manifest, repeats=repeats)
    assert len(ranges) == 4
    assert ranges[2]['minimum_hz'] == 40
    assert 69 < ranges[-1]['minimum_hz'] < 70 < ranges[-1]['maximum_hz'] < 71


@pytest.mark.parametrize('native,interval,repeat,expected', [
    ('conforming', 'satisfied', 'satisfied', 'satisfied'),
    ('conforming', 'satisfied', 'unresolved', 'unresolved'),
    ('conforming', 'unresolved', 'satisfied', 'unresolved'),
    ('conforming', 'violated', 'unresolved', 'violated'),
    ('conforming', 'unresolved', 'violated', 'violated'),
    ('descriptive', 'satisfied', 'satisfied', 'unresolved'),
    ('violated', 'satisfied', 'satisfied', 'violated'),
    ('violated', 'unresolved', 'unresolved', 'violated'),
])
def test_three_way_decision(native, interval, repeat, expected):
    def group(status, role='hard'):
        return dict(status=status, role=role, id='g')
    candidate = dict(candidate=2, alternative='B', status=native, criteria=[dict(status='violated')],
                     blocking_rows=[0] if native == 'violated' else [],
                     comparisons=[group(interval)], program_conforming=(
                         native == 'conforming' and interval == 'satisfied'))
    decision = study._verdict(candidate, [group(repeat), group('violated', 'observe')])
    assert decision['status'] == expected
    assert bool(decision['violations']) is (expected == 'violated')
    if interval == 'unresolved' or repeat == 'unresolved':
        assert decision['unresolved']


@pytest.mark.parametrize('reason', ['candidate_budget', 'assembly_witness_found'])
def test_joint_stop_and_verified_witness_must_agree(reason):
    # No comparisons makes this synthetic row pass exactly when conforming.
    report = dict(termination=reason, candidates=[dict(candidate=1, criteria=[], units_complete=True,
                                                       conforming=reason == 'candidate_budget')])
    manifest = dict(witness_policy='program', links=[], comparisons=[])
    with pytest.raises(ValueError, match='Arrêt'):
        play._combine(report, manifest)
