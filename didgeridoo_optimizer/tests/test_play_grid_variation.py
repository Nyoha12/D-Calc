"""Synthetic pitches only, including the native two-position ledger."""
from copy import deepcopy
import json
import math

import pytest

from didgeridoo_optimizer.reporting.assembly_comparison import _study
from didgeridoo_optimizer.reporting.play_grid_variation import analyze, render
from didgeridoo_optimizer.tests.test_assembly_comparison import CENTRE, grid as comparison_grid


def _row(sid, hz, *, nominal=False, acquired=True):
    evidence = 'simulated_frequency' if hz is not None else 'frequency_unavailable' if acquired else 'not_acquired'
    pitch = dict(configuration='fixed', register='drone', binding='low', projection='tube', criterion='pitch',
                 scenario='one', role='hard', target=dict(note='A2', reference_hz=440, cents=0), target_hz=110.,
                 windows=[dict(window='hold', evidence=evidence, hz=hz)])
    return dict(id=sid, nominal=nominal, game=dict(pitches=[pitch]))


def test_independent_fifths_ties_and_true_zero():
    rows = [_row('low', 80.), _row('ref', 120., nominal=True), _row('high', 180.),
            _row('same', 120.), _row('other', 80.)]
    before = deepcopy(rows)
    value = analyze(rows)
    assert rows == before
    assert value['nominal'] == 'ref' and value['total'] == 5
    assert value['examined'] == ['low', 'ref', 'high', 'same', 'other'] and value['pending'] == []
    table, = value['windows']
    assert table['nominal_hz'] == 120. and table['target_hz'] == 110. and table['compared'] == 4
    # Inverse and direct perfect fifths, not deviations from A2.
    fifth = 701.9550008653874
    assert table['minimum'] == dict(ids=['low', 'other'], delta_hz=-40., delta_cents=pytest.approx(-fifth))
    assert table['maximum'] == dict(ids=['high'], delta_hz=60., delta_cents=pytest.approx(fifth))
    assert [p['delta_hz'] for p in table['points']] == [-40., None, 60., 0., -40.]
    assert [p['delta_cents'] for p in table['points']] == pytest.approx([-fifth, None, fifth, 0., -fifth])
    text = render(value)
    assert '5/5 points' in text and '4/4 points hors nominal' in text
    assert 'Cible 110 Hz · nominal 120 Hz' in text and 'obligation' in text
    assert '-40 Hz · -701.955001 cents · low, other' in text and '+60 Hz · +701.955001 cents · high' in text
    assert json.loads(json.dumps(value, allow_nan=False)) == value
    table['points'][0].clear()
    assert rows == before


def test_native_two_configurations_change_at_fixed_window_only(comparison_grid):
    decision, evaluate = comparison_grid
    rows = []
    for sid, pitches in [('plus', (141., 140., 70., None)), ('centre', (140.6, 140., 70., 70.))]:
        _, game = _study(evaluate(CENTRE, pitches), decision['obligations'])
        rows.append(dict(id=sid, nominal=sid == 'centre', game=game))
    # Order is immaterial for this projection of already checked game ledgers.
    rows[0]['game']['pitches'].reverse()
    rows[0]['game']['pitches'][0]['windows'].reverse()
    value = analyze(rows)
    early, late, other, unknown = value['windows']
    assert [(w['configuration'], w['register'], w['scenario'], w['binding'], w['window'])
            for w in value['windows']] == [
        ('short', 'drone', 'position1', 'court', 'early'), ('short', 'drone', 'position1', 'court', 'late'),
        ('long', 'drone', 'position2', 'long', 'early'), ('long', 'drone', 'position2', 'long', 'late')]
    assert early['minimum'] == early['maximum']
    assert early['minimum']['delta_hz'] == pytest.approx(.4)
    assert early['minimum']['delta_cents'] == pytest.approx(1200 * math.log2(141 / 140.6))
    assert late['minimum'] == other['maximum'] == dict(ids=['plus'], delta_hz=0., delta_cents=0.)
    assert unknown['points'][0]['evidence'] == 'frequency_unavailable'
    assert unknown['minimum'] is unknown['maximum'] is None
    assert 'fréquence inconnue' in render(value).lower() and '+0 Hz · +0 cents' in render(value)


def test_separate_registers_despite_same_window_name_and_target():
    rows = [_row('n', 100., nominal=True), _row('d', 200.)]
    for row, hz in zip(rows, (200., 100.), strict=True):
        pitches = row['game']['pitches']
        second = dict(deepcopy(pitches[0]), binding='other', scenario='two', register='toot',
                      role='observe', criterion='pitch2')
        second['windows'][0]['hz'] = hz
        pitches.append(second)
    value = analyze(rows)
    first, second = value['windows']
    assert first['minimum']['delta_cents'] == pytest.approx(1200.)
    assert second['maximum']['delta_cents'] == pytest.approx(-1200.)
    assert second['criterion'] == 'pitch2' and second['projection'] == 'tube'
    assert second['role'] == 'observe' and 'registre toot · scénario two' in render(value)
    assert 'liaison other · fenêtre hold · observation' in render(value)


def test_pending_screened_unknown_and_partial_coverage_do_not_pad_extremes():
    rows = [dict(id='waiting', nominal=False, game=None), _row('screened', None, acquired=False),
            _row('ref', 120., nominal=True), _row('unknown', None), _row('changed', 130.)]
    value = analyze(rows)
    assert value['pending'] == ['waiting'] and len(value['examined']) == 4
    table, = value['windows']
    assert [p['evidence'] for p in table['points']] == [
        'unexamined', 'not_acquired', 'simulated_frequency', 'frequency_unavailable', 'simulated_frequency']
    assert table['compared'] == 1 and table['minimum'] == table['maximum']
    assert table['minimum']['ids'] == ['changed'] and table['minimum']['delta_hz'] == 10.
    text = render(value)
    assert '4/5 points' in text and '1/4 points' in text and 'non examinés · waiting' in text
    assert 'Sans acquisition · screened' in text and 'Fréquence inconnue · unknown' in text


@pytest.mark.parametrize('nominal,evidence,display', [
    (dict(id='ref', nominal=True, game=None), 'unexamined', 'non examiné'),
    (_row('ref', None, nominal=True, acquired=False), 'not_acquired', 'sans acquisition'),
    (_row('ref', None, nominal=True), 'frequency_unavailable', 'fréquence inconnue'),
])
def test_no_nominal_frequency_never_substitutes_a_target_or_neighbor(nominal, evidence, display):
    value = analyze([_row('left', 110.), nominal, _row('right', 120.)])
    table, = value['windows']
    assert table['nominal_evidence'] == evidence and table['nominal_hz'] is None
    assert all(p['delta_hz'] is p['delta_cents'] is None for p in table['points'])
    assert table['points'][-1]['hz'] == 120.
    assert table['minimum'] is table['maximum'] is None and table['compared'] == 0
    assert 'nominal ' + display in render(value) and 'Aucun écart' in render(value)


def test_no_ledger_no_pitch_and_no_other_point():
    value = analyze([dict(id='centre', nominal=True, game=None)])
    assert value['windows'] == [] and value['examined'] == [] and '0/1' in render(value)
    value = analyze([dict(id='centre', nominal=True, game=dict(pitches=[]))])
    assert value['windows'] == [] and '1/1' in render(value)
    value = analyze([_row('centre', 110., nominal=True)])
    assert value['windows'][0]['maximum'] is None and 'Aucun écart' in render(value)
    assert 'aucun point hors nominal' in render(value) and '0/0' not in render(value)


def test_extreme_selection_precedes_rounding_and_numeric_range_is_finite():
    upper = math.nextafter(120., math.inf)
    value = analyze([_row('ref', 120., nominal=True), _row('one', 120.), _row('two', upper)])
    table, = value['windows']
    assert table['maximum']['ids'] == ['two'] and table['maximum']['delta_cents'] > 0
    rows = [_row('ref', 1e-300, nominal=True), _row('huge', 1e300)]
    assert analyze(rows)['windows'][0]['minimum']['delta_cents'] == pytest.approx(2391788.228318901)
    json.dumps(analyze(rows), allow_nan=False)


@pytest.mark.parametrize('change', [
    lambda a: a.clear(),
    lambda a: a[0].update(nominal=False),
    lambda a: a[1].update(nominal=True),
    lambda a: a[1].update(nominal=0),
    lambda a: a[1].update(id='ref'),
    lambda a: a[1].update(id=' '),
    lambda a: a[0].pop('game'),
    lambda a: a[1].update(game={'pitches': []}),
    lambda a: a[0]['game']['pitches'].append(a[0]['game']['pitches'][0]),
])
def test_invalid_grid(change):
    rows = [_row('ref', 120., nominal=True), _row('other', 130.)]
    change(rows)
    with pytest.raises(ValueError):
        analyze(rows)


@pytest.mark.parametrize('change', [
    lambda p: p.update(configuration='different'),
    lambda p: p.update(binding='different'),
    lambda p: p.update(projection='different'),
    lambda p: p.update(criterion='different'),
    lambda p: p.update(register='different'),
    lambda p: p.update(scenario='different'),
    lambda p: p.update(role='observe'),
    lambda p: p.update(role='invalid'),
    lambda p: p.update(target_hz=True),
    lambda p: p.update(target_hz=math.inf),
    lambda p: p.update(target_hz=120., target=dict(value=120., unit='Hz')),
    lambda p: p.update(target=dict(value=120., unit='Hz')),
    lambda p: p['windows'].clear(),
    lambda p: p['windows'].append(p['windows'][0]),
    lambda p: p['windows'][0].update(window='other'),
    lambda p: p['windows'][0].update(hz=None),
    lambda p: p['windows'][0].update(hz=0),
    lambda p: p['windows'][0].update(hz=-1),
    lambda p: p['windows'][0].update(hz=True),
    lambda p: p['windows'][0].update(hz=math.nan),
    lambda p: p['windows'][0].update(hz=math.inf),
    lambda p: p['windows'][0].update(evidence='not_acquired'),
    lambda p: p['windows'][0].update(evidence='frequency_unavailable'),
    lambda p: p['windows'][0].update(evidence='absent', hz=None),
    lambda p: p['windows'].append(dict(window='other', hz=None, evidence='not_acquired')),
])
def test_mismatched_declarations_and_incoherent_values(change):
    rows = [_row('ref', 120., nominal=True), _row('other', 130.)]
    change(rows[1]['game']['pitches'][0])
    with pytest.raises(ValueError):
        analyze(rows)
