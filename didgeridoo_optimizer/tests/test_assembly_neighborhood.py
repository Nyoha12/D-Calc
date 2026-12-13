"""Native geometry only, including a real geometry-only assembly selection."""
from copy import deepcopy
from fractions import Fraction
import json

import pytest

from didgeridoo_optimizer.geometry.assemblies import Assembly, digest, field_info
from didgeridoo_optimizer.optimization import assembly_neighborhood as module
from didgeridoo_optimizer.optimization.assembly_neighborhood import neighborhood
from didgeridoo_optimizer.pipeline import assembly_path
from didgeridoo_optimizer.pipeline.assembly_selection import select_assembly
from didgeridoo_optimizer.tests.test_assemblies import q, specimen
from didgeridoo_optimizer.tests.test_assembly_contract import fixed_inputs, geometry_request
from didgeridoo_optimizer.tests.test_assembly_path import files
from didgeridoo_optimizer.tests.test_assembly_selection import _kit_data, _run


FIRST = 'pieces.body.segments.first.length'
BELL = 'pieces.body.segments.bell.length'


def _fixed():
    data = fixed_inputs()
    data[1]['pieces']['body']['segments'][0]['length'] = q(200, 'mm')
    data[2]['variables'] = [dict(id='first', fields=[FIRST], unit='cm', bounds=[19, 21]),
                            dict(id='bell', fields=[BELL], unit='mm', bounds=[370, 430])]
    return data


def _inputs(folder, data):
    paths = files(folder, data)
    return assembly_path.load_inputs(*paths)[0], select_assembly(*paths)


@pytest.fixture(scope='module')
def fixed(tmp_path_factory):
    return _inputs(tmp_path_factory.mktemp('fixed'), _fixed())


def _direction(name, **offsets):
    return dict(id=name, offsets=offsets)


def _search(*directions, **options):
    default = _direction('cut', first=q(1, 'mm'))
    spec = dict(sampling='axes', directions=list(directions or [default]), levels=[-1, 1],
                max_candidates=16)
    return {**spec, **options}


def test_mixed_units_compensation_and_locked_stock_are_pure(fixed, monkeypatch):
    contract, selected = fixed
    search = _search(_direction('compensate', first=q(1, 'cm'), bell=q(-10, 'mm')),
                     _direction('outlet', bell=q(.002)), max_candidates=5)
    before = deepcopy((contract.base, contract.request, selected, search))

    def unexpected(*args, **kwargs):
        pytest.fail('A local physical grid must not start a search or a spectrum')

    monkeypatch.setattr(assembly_path, 'search', unexpected)
    monkeypatch.setattr(assembly_path.ProjectionEvaluator, 'spectrum', unexpected)
    result = neighborhood(contract, selected, search)
    assert result == neighborhood(contract, selected, search) == json.loads(json.dumps(result, allow_nan=False))
    assert not result['skipped']
    rows = result['candidates']
    assert [r['variables_si'] for r in rows] == [
        [.2, .4], [.19, .41], [.21, .39], [.2, .398], [.2, .402]]
    assert [r['levels'] for r in rows] == [
        dict(compensate=a, outlet=b) for a, b in [(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)]]
    assert rows[0]['assembly_sha256'] == selected['origin']['assembly_sha256']
    for row in rows:
        contract.check_locks(row['assembly'])
        assert row['alternative'] == 'nominal'
        assert row['assembly_sha256'] == digest(row['assembly'])
    assert rows[3]['assembly']['pieces']['body']['segments'][0]['length'] == q(200, 'mm')
    rows[0]['assembly']['pieces'].clear()
    assert rows[1]['assembly']['pieces']
    assert (contract.base, contract.request, selected, search) == before


def test_grid_counts_attempts_and_detects_cancellation_across_units(fixed):
    search = _search(_direction('add', first=q(.1, 'cm')), _direction('remove', first=q(-1, 'mm')),
                     levels=[1, -1], sampling='grid', max_candidates=9)
    result = neighborhood(*fixed, search)
    assert [(r['id'], r['variables_si'][0]) for r in result['candidates']] == [
        ('candidate_001', .2), ('candidate_002', .199), ('candidate_003', .201),
        ('candidate_006', .202), ('candidate_008', .198)]
    assert [(r['id'], r['detail']) for r in result['skipped']] == [
        ('candidate_004', 'candidate_003'), ('candidate_005', 'candidate_001'),
        ('candidate_007', 'candidate_002'), ('candidate_009', 'candidate_001')]
    assert all(r['reason'] == 'duplicate' for r in result['skipped'])
    assert result['skipped'][-1]['levels'] == {'add': -1, 'remove': -1}


def test_full_sixteen_point_grid(fixed):
    result = neighborhood(*fixed, _search(_direction('x', first=q(2, 'mm')),
                                         _direction('y', bell=q(2, 'mm')),
                                         levels=[-1, 1, 2], sampling='grid'))
    assert [r['variables_si'] for r in result['candidates']] == [
        [x, y] for x in [.2, .198, .202, .204] for y in [.4, .398, .402, .404]]


@pytest.mark.parametrize('mode,budget', [('axes', 4), ('grid', 8)])
def test_budget_before_expansion_or_generation_even_for_duplicates(fixed, monkeypatch, mode, budget):
    def unexpected(*args, **kwargs):
        pytest.fail('budget checked too late')

    monkeypatch.setattr(module, 'product', unexpected)
    monkeypatch.setattr(Assembly, 'generate', unexpected)
    with pytest.raises(ValueError, match='budget'):
        neighborhood(*fixed, _search(_direction('x', first=q(.1)), _direction('y', first=q(.1)),
                                     sampling=mode, max_candidates=budget))


def test_decimal_bounds_no_clamping_or_rounding(fixed):
    plan = _search(_direction('cut', first=q(1, 'cm')), levels=[-2, -1, 1, 2])
    result = neighborhood(*fixed, plan)
    assert [r['variables_si'][0] for r in result['candidates']] == [.2, .19, .21]
    assert [(r['reason'], r['detail'], r['levels']['cut']) for r in result['skipped']] == [
        ('outside_bounds', 'first', -2), ('outside_bounds', 'first', 2)]
    tiny = neighborhood(*fixed, _search(_direction('tiny', first=q(1e-20))))
    assert len(tiny['candidates']) == 1
    assert [r['reason'] for r in tiny['skipped']] == ['unrepresentable'] * 2


def test_linked_quantities_and_reverse_order_derived_chain(tmp_path):
    data = _fixed()
    body = data[1]['pieces']['body']['segments']
    body.extend([dict(deepcopy(body[0]), id='other', length=q(.2)),
                 dict(deepcopy(body[0]), id='end', length=q(10, 'cm'))])
    other, end = [f'pieces.body.segments.{name}.length' for name in ('other', 'end')]
    request = data[2]
    request['variables'] = [dict(id='shared', fields=[FIRST, other], unit='cm', bounds=[19, 21])]
    request['derived'] = [
        dict(id='last', field=end, unit='mm', bounds=[100, 105], expression={
            'affine': [dict(coefficient=.5, expression={'field': BELL})], 'offset': q(-.1)}),
        dict(id='second', field=BELL, unit='m', bounds=[.38, .42], expression={
            'affine': [dict(coefficient=1, expression={'field': FIRST})], 'offset': q(.2)})]
    inputs = _inputs(tmp_path, data)
    search = _search(_direction('adjust', shared=q(10, 'mm')))
    result = neighborhood(*inputs, search)
    assert len(result['skipped']) == 1
    assert result['skipped'][0]['reason'] == 'invalid_relation'
    assert 'last' in result['skipped'][0]['detail']
    assert result['skipped'][0]['levels'] == {'adjust': -1}
    raw = result['candidates'][1]['assembly']
    assert [field_info(raw, path, exact=True)[0] for path in (FIRST, other, BELL, end)] == [
        Fraction(21, 100), Fraction(21, 100), Fraction(41, 100), Fraction(105, 1000)]
    with pytest.raises(ValueError, match='offsets'):
        neighborhood(*inputs, _search(_direction('illegal', last=q(.001))))


def test_fixed_stock_is_checked_before_admission(tmp_path):
    data = _fixed()
    data[1]['pieces']['body']['stock'] = dict(length=q(.6), outer_diameter=q(.09))
    result = neighborhood(*_inputs(tmp_path, data), _search())
    assert len(result['candidates']) == 2
    assert result['skipped'][0]['reason'] == 'invalid_geometry'
    assert 'stock' in result['skipped'][0]['detail']


def test_slider_both_configurations_nominal_is_not_first_catalogue_entry(tmp_path):
    context, _, request = fixed_inputs()
    raw = specimen()
    raw['configurations']['long']['q']['slide'] = q(419, 'mm')
    request.update(
        variables=[dict(id='longer', fields=['configurations.long.q.slide'], unit='m', bounds=[.4, .43])],
        catalogue=[dict(id='collision', values={'pieces.outer.inner_diameter': q(31, 'mm')})],
        projections=[dict(id=cid, configuration=cid, request=geometry_request(length))
                     for cid, length in [('short', .59), ('long', 1.)]])
    result = neighborhood(*_inputs(tmp_path, (context, raw, request)),
                          _search(_direction('q', longer=q(.1, 'cm')), levels=[1, 2]))
    assert [r['variables_si'] for r in result['candidates']] == [[.419], [.42]]
    assert all(r['assembly']['pieces'] == raw['pieces'] and r['alternative'] == 'nominal'
               for r in result['candidates'])
    assert result['skipped'][0]['reason'] == 'invalid_geometry'
    assert 'long/slide' in result['skipped'][0]['detail']


def test_verified_kit_uses_selected_positions_orientation_and_alternative(tmp_path):
    paths, out = _run(tmp_path, _kit_data())
    selected = select_assembly(*paths, result_dir=out)
    contract = assembly_path.load_inputs(*paths)[0]
    assert selected['request']['variables'] == []
    plan = _search(_direction('slide', extension=q(1, 'mm')))
    result = neighborhood(contract, selected, plan)
    centre = selected['origin']['selection']['variables_si'][0]
    assert centre != contract.initial[0]
    assert not result['skipped']
    assert result['candidates'][0]['assembly'] == selected['assembly']
    for row, step in zip(result['candidates'], [0, -1, 1], strict=True):
        assert row['alternative'] == 'selected'
        raw = row['assembly']
        assert raw['blocks'][1]['orientation'] == 'inner_first'
        assert raw['configurations']['other']['mount'] == {'outlet': 'small'}
        assert raw['pieces']['large'] == selected['assembly']['pieces']['large']
        expected = Fraction(str(centre)) + Fraction(step, 1000)
        assert row['variables_si'] == [float(expected)]
        for field in ('configurations.long.q.slide', 'configurations.other.q.slide',
                      'pieces.small.segments.cone.length'):
            assert field_info(raw, field, exact=True)[0] == expected
        contract.check_locks(raw, contract.catalogue[1])
    for key, changed in [('alternative', 'missing'), ('variables_si', contract.initial)]:
        other = deepcopy(selected)
        other['origin']['selection'][key] = changed
        with pytest.raises(ValueError, match='centre'):
            neighborhood(contract, other, plan)


@pytest.mark.parametrize('mutation', [
    lambda s: s['origin'].update(mode='selected'),
    lambda s: s['origin'].update(assembly_sha256='0'*64),
    lambda s: s['origin'].update(parent_sha256='0'*64),
    lambda s: s['origin']['inputs']['config'].update(sha256='0'*64),
    lambda s: s['assembly']['pieces']['body']['segments'][0].update(length=q(.209)),
])
def test_bad_centre_aborts_the_whole_search(fixed, mutation):
    contract, selected = fixed
    changed = deepcopy(selected)
    mutation(changed)
    with pytest.raises(ValueError, match='centre'):
        neighborhood(contract, changed, _search())


@pytest.mark.parametrize('options', [
    dict(extra=True), dict(sampling='corners'), dict(max_candidates=17), dict(max_candidates=True),
    dict(max_candidates=0), dict(levels=[]), dict(levels=[0]), dict(levels=[1, 1]), dict(levels=[True]),
    dict(levels=[-1.0]), dict(levels='1'), dict(directions=[]), dict(directions={}),
    dict(directions=[dict(id='step', offsets={'first': q(1)}, extra=1)]),
    dict(directions=[_direction('a', first=q(1)), _direction('a', bell=q(1))]),
    dict(directions=[_direction('1x', first=q(1))]), dict(directions=[_direction('a')]),
    dict(directions=[_direction('a', first=q(0))]), dict(directions=[_direction('a', locked=q(1))]),
    dict(directions=[_direction('a', first=q(True))]), dict(directions=[_direction('a', first=q('1'))]),
    dict(directions=[_direction('a', first=q(float('nan')))]),
    dict(directions=[_direction('a', first=q(float('inf')))]),
    dict(directions=[_direction('a', first=q(1, 'Hz'))]), dict(directions=[_direction('a', first=1)]),
])
def test_invalid_search_declarations(fixed, options):
    with pytest.raises(ValueError):
        neighborhood(*fixed, {**_search(), **options})
