"""Protocol and cost checks on admitted frozen plans, with no simulation."""
from copy import deepcopy
import json

import pytest

from didgeridoo_optimizer.nonlinear.passive_resonator import digest
from didgeridoo_optimizer.optimization.comparison_budget import estimate, render_budget
from didgeridoo_optimizer.optimization.played_budget import estimate_played_budget
from didgeridoo_optimizer.pipeline import assembly_play as play, played_search
from didgeridoo_optimizer.tests.test_assembly_play import FIXED, PLANS, save
from didgeridoo_optimizer.tests.test_assembly_study import load
from didgeridoo_optimizer.tests.test_played_budget import admit, example, kit


def _fixed(folder, length, *, program='fixed_stable', target=70):
    folder.mkdir()
    assembly = example('played_search/assembly.yaml')
    assembly['pieces']['body']['segments'][0]['length']['value'] = length
    request = load('fixed_request')
    request['variables'] = []
    for c in request['projections'][0]['request']['criteria'][1:]:
        c['target']['value'] = target
    paths = play._inputs(FIXED / 'config.yaml', save(folder / 'assembly.json', assembly),
                         save(folder / 'request.json', request), PLANS / (program + '.yaml'), None)
    prepared = folder / 'prepared'
    prepared.mkdir()
    files, _ = play._compile(paths, prepared)
    play._write(prepared, files)
    return played_search.load_inputs(prepared / 'job.json')[1]


@pytest.fixture(scope='module')
def plans(tmp_path_factory):
    root = tmp_path_factory.mktemp('costs')
    return {key: _fixed(root / key, length) for key, length in [('court', 119), ('long', 122)]}


def test_frozen_protocol_accepts_different_geometry_and_counts_per_job(plans):
    before = deepcopy(plans)
    assert plans['court']['max_fit_mesh_segments'] != plans['long']['max_fit_mesh_segments']
    result = estimate(plans, examined=('long',))
    assert plans == before
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result['examined'] == ['long'] and result['pending'] == ['court']
    assert result['insufficient_for_one'] == {}
    # Two pressures on one instrument require only one fit in a given pass.
    one = dict(candidates=1, scenarios=2, fits_no_cache=1, trajectories=2, steps=72000)
    assert result['remaining'] == one
    assert result['at_maximum'] == {k: 2 * v for k, v in one.items()}
    for key, plan in plans.items():
        assert result['per_candidate'][key] == estimate_played_budget(plan)
        assert result['per_candidate'][key]['at_maximum'] == one
    assert result['limits_per_job'] == plans['court']['job']['budgets']
    assert result['limits_per_job']['memory_mib'] == 768
    assert result['limits_per_job']['candidates'] == 8
    assert result['totals_of_limits'] == dict(seconds=7200, output_mib=1300)
    assert result['remaining_limits'] == dict(seconds=3600, output_mib=650)
    text = render_budget(result)
    assert 'long · résultat relu' in text and 'court · à examiner' in text
    assert '144000 pas prescrits' in text and '768 Mio' in text and '1536 Mio' not in text
    result['limits_per_job']['fits'] = 1
    assert plans == before and result['per_candidate']['long']['limits']['fits'] == 16


def test_remainder_depends_only_on_the_verified_ids(plans):
    first = estimate(plans)
    assert first['at_maximum'] == first['remaining']
    assert first['totals_of_limits'] == first['remaining_limits']
    assert first['examined'] == [] and first['pending'] == list(plans)
    assert not {'executed', 'consumed', 'elapsed_seconds'} & first.keys()
    done = estimate(plans, examined=reversed(plans))
    assert done['protocol_sha256'] == first['protocol_sha256']
    assert done['examined'] == list(plans) and done['pending'] == []
    assert set(done['remaining'].values()) == {0}
    assert done['remaining_limits'] == dict(seconds=0, output_mib=0)
    assert done['at_maximum'] == first['at_maximum']
    assert estimate({'other': plans['court']})['protocol_sha256'] == first['protocol_sha256']


def test_legacy_program_and_distinct_real_targets(tmp_path, plans):
    legacy = _fixed(tmp_path / 'old', 119, program='fixed_repeat')
    other = _fixed(tmp_path / 'other', 122, target=71)
    assert estimate(dict(old=legacy))['at_maximum']['steps'] == 72000
    for new in (legacy, other):
        with pytest.raises(ValueError, match='Protocole'):
            estimate(dict(reference=plans['court'], new=new))


def test_position_changes_are_allowed_but_the_required_octave_must_match(tmp_path):
    source = PLANS.parent / 'assembly_path'
    request = load('slider_request')
    request['variables'] = []
    request.pop('catalogue')
    req = save(tmp_path / 'request.json', request)
    plans = {}
    for key, position in [('a', .39), ('b', .40)]:
        assembly = example('assembly_path/assembly.yaml')
        assembly['configurations']['long']['q']['slide']['value'] = position
        args = source / 'config.yaml', save(tmp_path / (key + '.json'), assembly), req
        folder = tmp_path / key
        folder.mkdir()
        files, _ = play._compile(play._inputs(*args, PLANS / 'slider_stable.yaml', None), folder)
        play._write(folder, files)
        plans[key] = played_search.load_inputs(folder / 'job.json')[1]
    result = estimate(plans)
    assert result['at_maximum'] == dict(candidates=2, scenarios=4, fits_no_cache=4,
                                        trajectories=4, steps=144000)
    plans['b']['job']['metadata']['assembly_study_stop']['comparisons'][0]['tolerance_cents'] = 12
    _rehash(plans['b'])
    with pytest.raises(ValueError, match='Protocole'):
        estimate(plans)


def test_same_stock_in_another_folder_does_not_buy_an_extra_trial(tmp_path, plans):
    second = _fixed(tmp_path / 'copy', 119)
    assert second['context_sha256'] != plans['court']['context_sha256']
    with pytest.raises(ValueError, match='Même assemblage'):
        estimate(dict(first=plans['court'], other=second))


def test_chunk_counts_and_insufficient_quotas_per_job(tmp_path, kit, monkeypatch):
    monkeypatch.setattr(played_search, 'launch', lambda *args: pytest.fail('calcul inattendu'))
    kit['request'].update(variables=[], derived=[])
    kit['request'].pop('catalogue')
    # Two independent configurations. One 96-step scenario takes 2 calls
    # of 48 steps and the other takes 1 call of 96 steps.
    kit['job']['scenarios'][1]['steps_per_call'] = 96
    kit['job']['budgets'].update(fits=1, trajectories=2, steps=191)
    _, plan = admit(tmp_path, kit)
    value = estimate(dict(kit=plan))
    assert value['remaining'] == dict(candidates=1, scenarios=2, fits_no_cache=2,
                                      trajectories=3, steps=192)
    assert value['insufficient_for_one'] == {'kit': ['fits', 'trajectories', 'steps']}
    assert 'Quotas insuffisants' in render_budget(value)
    assert [s['trajectories'] for s in value['per_candidate']['kit']['scenario_details']] == [2, 1]


def _rehash(plan):
    plan['context_sha256'] = digest({k: v for k, v in plan.items() if k != 'context_sha256'})
    return plan


@pytest.mark.parametrize('bad', [
    lambda p: p.update(kind='fixed'),
    lambda p: p.update(unsupported=['unavailable']),
    lambda p: p.update(variables=[dict(id='free')]),
    lambda p: p.update(initial=[0]),
    lambda p: p.update(alternatives=['a', 'b']),
    lambda p: p.update(starts={}),
    lambda p: p['native_plan'].update(degrees_of_freedom=1),
    lambda p: p['native_plan'].update(derived_count=1),
    lambda p: p['native_plan']['lock_mask'].update(id='other'),
    lambda p: p['native_plan']['parent_request'].update(catalogue=[dict(id='nominal', values={'x': 1})]),
    lambda p: p['native_plan']['parent_request'].update(variables=[{}]),
    lambda p: p['native_plan']['calculation_context'].update(derived=[{}]),
    lambda p: p.update(configurations=['nominal', 'uncovered']),
    lambda p: p['scenarios'][0].update(configuration='absent'),
    lambda p: p['job']['budgets'].update(steps=True),
])
def test_one_frozen_plan_required_even_with_a_recomputed_digest(plans, bad):
    plan = deepcopy(plans['court'])
    bad(plan)
    with pytest.raises(ValueError):
        estimate(dict(a=_rehash(plan)))


@pytest.mark.parametrize('change', [
    lambda p: p['job']['fit'].update(max_passes=9),
    lambda p: p['job']['budgets'].update(seconds=3000),
    lambda p: p['job']['search'].update(directions=[1, -1]),
    lambda p: p['fit_effective'].update(loss_model='legacy'),
    lambda p: p['native_plan']['criteria'][0].update(role='observe'),
    lambda p: p['native_plan']['effective_models'][0].update(loss_model='other'),
    lambda p: p['inputs']['native_materials'].update(sha256='0' * 64),
    lambda p: p['inputs']['config'].update(sha256='1' * 64),
    lambda p: p['scenarios'][0]['template']['plateaus'][0].update(pressure_pa=3400.),
    lambda p: p['scenarios'][0]['template']['windows'][0].update(stop_step=29000),
    lambda p: p['scenarios'][0]['template']['criteria'][0].update(role='observe'),
    lambda p: p['job']['metadata']['assembly_study_stop']['study']['repeats'][0].update(max_spread_cents=5),
    lambda p: p['job']['metadata']['assembly_study_stop']['links'][0].update(role='observe'),
])
def test_equal_cost_does_not_make_different_protocols_comparable(plans, change):
    other = deepcopy(plans['long'])
    change(other)
    with pytest.raises(ValueError, match='Protocole'):
        estimate(dict(first=plans['court'], other=_rehash(other)))


@pytest.mark.parametrize('examined', ['court', ['absent'], ['court', 'court'], [None], None])
def test_unknown_or_ambiguous_examined_ids(plans, examined):
    with pytest.raises(ValueError):
        estimate(plans, examined=examined)


def test_refuse_plan_reuse_changed_context_and_invalid_counts(plans):
    plan = plans['court']
    for group in ({}, [], {'': plan}, {'a': plan, 'b': plan}, {f'c{i}': plan for i in range(17)},
                  {'a': dict(plan, context_sha256='0' * 64)}, {'a': {}}):
        with pytest.raises(ValueError):
            estimate(group)
