"""One physical inventory, explicitly selected fixed parts per configuration."""
from copy import deepcopy
import json

import pytest

from didgeridoo_optimizer.geometry.assemblies import Assembly
from didgeridoo_optimizer.pipeline import assembly_path as pipeline
from didgeridoo_optimizer.reporting import assembly_path as reporting
from didgeridoo_optimizer.tests.test_assemblies import fixed, q, specimen
from didgeridoo_optimizer.tests.test_assembly_contract import fixed_inputs, geometry_request, make
from didgeridoo_optimizer.tests.test_assembly_path import files


def kit():
    """The same 20 cm prefix receives a 40 cm or a 25 cm terminal piece."""
    raw = fixed()
    end = raw['pieces']['body']['segments'].pop()
    raw['pieces']['large'] = dict(kind='fixed', material_id='pvc_pressure', segments=[end])
    raw['pieces']['small'] = dict(kind='fixed', material_id='pvc_pressure', segments=[
        dict(id='cone', kind='cone', length=q(25, 'cm'), diameter_in=q(30, 'mm'), diameter_out=q(6, 'cm'))])
    raw['blocks'].append(dict(id='outlet', kind='interchangeable', choices=['large', 'small']))
    raw['configurations'] = {'A': {'mount': {'outlet': 'large'}}, 'B': {'mount': {'outlet': 'small'}}}
    return raw


def inputs():
    context, _, request = fixed_inputs()
    request['projections'] = [dict(id=k, configuration=k, request=geometry_request(length))
                              for k, length in [('A', .6), ('B', .45)]]
    return context, kit(), request


@pytest.fixture(scope='module')
def db():
    return fixed_inputs()[0]['material_db']


def test_interchangeable_physical_selection_and_complete_inventory(db):
    raw = kit()
    snapshot = deepcopy(raw)
    assembly = Assembly(raw, db, {})
    raw['configurations']['A']['mount']['outlet'] = 'small'
    assert assembly.raw == snapshot
    a, b = assembly.generate('A'), assembly.generate('B')
    assert a['bom'] == b['bom']
    assert [row['piece_id'] for row in a['bom']] == ['body', 'large', 'small']
    for projection, name in [(a, 'large'), (b, 'small')]:
        assert projection['design'].metadata['component_ids'] == ['body', name]
        assert [span['piece_id'] for span in projection['spans']] == ['body', name]
        assert projection['positions'] == []
        assert projection['spans'][1]['start_m'] == .2
    assert a['design'].segments[1].profile_params == {'power': 2.25}
    assert (a['terminal_radius_m'], b['terminal_radius_m']) == (.04, .03)
    assert (a['deployed_length_m'], b['deployed_length_m']) == (.6, .45)
    assert a['profile_sha256'] != b['profile_sha256']
    assert a['profile_sha256'] == Assembly(fixed(), db, {}).generate('nominal')['profile_sha256']
    assert Assembly(snapshot, db, {}).generate('A')['spans'] == a['spans']


@pytest.mark.parametrize('bad', [
    None, 'small', [], ['large'], ['large', 'large'], ['large', 'body'], ['large', 'unknown'],
    ['large', ['small']], ['large', 42], ['large', False], ['large', 'small', 'small'],
])
def test_choices_require_distinct_fixed_piece_references(db, bad):
    raw = kit()
    raw['blocks'][1]['choices'] = bad
    with pytest.raises(ValueError):
        Assembly(raw, db, {})


@pytest.mark.parametrize('bad', [
    None, 'large', {}, {'wrong': 'large'}, {'outlet': ['large']}, {'outlet': 'absent'},
    {'outlet': 'body'}, {'outlet': 'small', 'body': 'body'}, {'outlet': 'small'},
])
def test_each_slot_is_explicit_and_every_choice_is_covered(db, bad):
    raw = kit()
    raw['configurations']['A']['mount'] = bad
    with pytest.raises(ValueError):
        Assembly(raw, db, {})


@pytest.mark.parametrize('mutate', [
    lambda raw: raw['blocks'][1].pop('choices'),
    lambda raw: raw['blocks'][1].update(piece='large'),
    lambda raw: raw['blocks'][0].update(choices=['large', 'small']),
    lambda raw: raw['blocks'].append(dict(id='extra', kind='fixed', piece='large')),
    lambda raw: raw['pieces'].update(small=specimen()['pieces']['outer']),
    lambda raw: raw['configurations']['A'].pop('mount'),
    lambda raw: raw.update(paths=[{'id': 'travel', 'kind': 'affine', 'from': 'A', 'to': 'B'}]),
])
def test_no_implicit_mount_tube_swap_double_use_or_path_between_kits(db, mutate):
    raw = kit()
    mutate(raw)
    with pytest.raises(ValueError):
        Assembly(raw, db, {})


def test_no_empty_mount_on_non_modular_assemblies(db):
    raw = fixed()
    raw['configurations']['nominal']['mount'] = {}
    with pytest.raises(ValueError):
        Assembly(raw, db, {})


def test_two_independent_mounts_keep_order_along_the_bore(db):
    raw = kit()
    raw['pieces']['extra'] = deepcopy(raw['pieces']['body'])
    raw['pieces']['extra']['segments'][0]['length'] = q(.1)
    raw['blocks'][0] = dict(id='inlet', kind='interchangeable', choices=['body', 'extra'])
    raw['configurations']['A']['mount']['inlet'] = 'body'
    raw['configurations']['B']['mount']['inlet'] = 'extra'
    assembly = Assembly(raw, db, {})
    b = assembly.generate('B')
    assert assembly.component_ids('B') == ['small', 'extra']  # inventory order
    assert [row['piece_id'] for row in b['spans']] == ['extra', 'small']  # axial order
    assert b['deployed_length_m'] == .35
    raw['configurations']['B']['mount']['inlet'] = 'small'
    with pytest.raises(ValueError):
        Assembly(raw, db, {})


def test_telescope_at_zero_exposure_is_mounted_and_same_mount_path_is_supported(db):
    raw = specimen()
    bell = kit()
    for pid in ('large', 'small'):
        raw['pieces'][pid] = bell['pieces'][pid]
    raw['blocks'].append(bell['blocks'][-1])
    for cfg in raw['configurations'].values():
        cfg['mount'] = {'outlet': 'large'}
    raw['configurations']['short']['q']['slide'] = q(0)
    raw['configurations']['other'] = dict(q={'slide': q(0)}, mount={'outlet': 'small'})
    assembly = Assembly(raw, db, {})
    assert assembly.certify_paths()[0]['geometry_certified']
    result = assembly.generate('other')
    assert result['design'].metadata['component_ids'] == ['prefix', 'inner', 'outer', 'small']
    assert [s['piece_id'] for s in result['spans']] == ['prefix', 'inner', 'small']
    assert len(result['bom']) == 5
    assert result['positions'][0]['overlap_m'] == .5
    raw['blocks'][1]['choices'] = ['outer', 'inner']
    with pytest.raises(ValueError):
        Assembly(raw, db, {})


def test_kit_assignments_are_locked_while_one_shared_dimension_varies():
    data = inputs()
    data[2]['variables'] = [dict(id='length', unit='cm', bounds=[15, 25],
                                 fields=['pieces.body.segments.first.length'])]
    contract = make(data)
    assembly = contract.generate([.23], contract.catalogue[0])
    assert [assembly.generate(cid)['deployed_length_m'] for cid in ('A', 'B')] == [.63, .48]
    changed = assembly.raw
    changed['configurations']['A']['mount']['outlet'] = 'small'
    with pytest.raises(ValueError, match='verrous'):
        contract.check_locks(changed)


def test_dimension_specific_to_one_choice_has_no_effect_on_the_other_bore():
    data = inputs()
    data[2]['variables'] = [dict(id='length', unit='cm', bounds=[23, 30],
                                 fields=['pieces.small.segments.cone.length'])]
    contract = make(data)
    assemblies = [contract.generate([x], contract.catalogue[0]) for x in (.25, .3)]
    for cfg, count in [('A', 1), ('B', 2)]:
        assert len({a.generate(cfg)['profile_sha256'] for a in assemblies}) == count
    assert assemblies[0].sha256 != assemblies[1].sha256


def test_mesh_budget_uses_selected_parts_and_limits_each_projection(tmp_path):
    data = inputs()
    a, b = data[2]['projections']
    # Mesh limit for the longer of the two bores, short of the entire inventory.
    for projection in (a, b):
        projection['request']['budgets']['segments'] = 64
    _, plan = pipeline.load_inputs(*files(tmp_path, data))
    assert plan['max_mesh_segments'] == 64
    b['request']['budgets']['segments'] = 48
    with pytest.raises(ValueError, match='maillage'):
        pipeline.load_inputs(*files(tmp_path, data))


def test_real_projection_replay_rejects_rehashed_spare_in_mounted_components(tmp_path):
    paths = files(tmp_path, inputs())
    output = tmp_path / 'out'
    assert pipeline.run(*paths, output)['hard_conforming']
    contract, _ = pipeline.load_inputs(*paths)
    result = reporting.read_result(output, contract)['result']
    best = result['best']
    assert len(best['bom']) == 3
    assert [p['component_ids'] for p in best['projections']] == [['body', 'large'], ['body', 'small']]
    assert [p['physical_design']['metadata']['component_ids'] for p in best['projections']] == [
        ['body', 'large'], ['body', 'small']]
    checkpoint = json.loads(sorted(output.glob('checkpoint_*.json'))[-1].read_text())
    checkpoint['candidate']['projections'][0]['component_ids'].append('small')
    checkpoint['checkpoint_sha256'] = reporting.fingerprint(
        {k: v for k, v in checkpoint.items() if k != 'checkpoint_sha256'})
    forged = tmp_path / 'forged'
    forged.mkdir()
    reporting.write_json(forged / 'checkpoint_0001.json', checkpoint)
    with pytest.raises(ValueError, match='provenance géométrique'):
        reporting.read_checkpoint(forged, contract)
