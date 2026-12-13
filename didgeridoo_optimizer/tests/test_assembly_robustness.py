"""Finite-grid decision with native geometry runs and synthetic peak observations."""
from copy import deepcopy
import json

import pytest

from didgeridoo_optimizer.optimization.assembly_robustness import decide, render_decision
from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.pipeline import tolerance_audit as audit
from didgeridoo_optimizer.pipeline.constrained_design import criterion_rows
from didgeridoo_optimizer.reporting import assembly_sensitivity as reader
from didgeridoo_optimizer.reporting import tolerance_audit as native
from didgeridoo_optimizer.tests.test_assembly_contract import fixed_inputs
from didgeridoo_optimizer.tests.test_assembly_path import files
from didgeridoo_optimizer.tests.test_assembly_sensitivity import EXAMPLES, _job, _write


def _confirmed(folder, path, ident):
    plan = audit.load_inputs(path)[1]
    out = folder / 'results'
    response = audit.run(path, out)
    assert response['ok'], response
    return dict(id=ident, plan=plan, result=reader.read_sensitivity(out, plan))


def _slider(folder, ident, mm):
    path = _job(folder)
    job = json.loads(path.read_text())
    assembly = read_request(folder / job['input']['assembly'])[0]
    assembly['pieces']['inner']['length']['value'] = (560 + mm) / 1000
    job['input']['assembly'] = _write(folder / 'assembly.json', assembly).name
    job['coverage']['kind'] = 'finite'
    # Two linked cuts move deployed length by twice the prescribed shift.
    job['scenarios'] = [dict(id=name, coefficients=dict(cut=k, stock=0))
                        for name, k in [('high', 1), ('low', -.25), ('base', 0)]]
    request = json.loads((folder / 'request.json').read_text())
    for p in request['projections']:
        criteria = p['request']['criteria']
        criteria.pop()  # No played observation in this fully covered grid.
        if p['id'] == 'short':
            criteria[0]['tolerance'] = dict(value=.25, unit='cm')
    _write(folder / 'request.json', request)
    return _confirmed(folder, _write(path, job), ident)


@pytest.fixture(scope='module')
def sliders(tmp_path_factory):
    return [_slider(tmp_path_factory.mktemp(name), name, shift)
            for name, shift in [('centre', 0), ('offset', -.75), ('dominated', .25)]]


def test_native_linked_cuts_reverse_the_winner_without_averaging(sliders):
    before = deepcopy(sliders)
    result = decide(sliders)
    assert result == decide(before) and sliders == before
    assert result['execution_complete'] and result['request_fully_covered']
    assert not result['continuous_robustness_certified'] and not result['physical_validation']
    assert not result['global_optimum_proven']
    assert result['nominal_best'] == ['centre']
    assert result['passive_best'] == ['offset']
    assert result['pareto'] == ['centre', 'offset']
    # The third projection's deliberately violated observation has no veto.
    assert result['witnesses'] == ['centre', 'offset', 'dominated']
    for c, mm in zip(result['candidates'], [0, -.75, .25], strict=True):
        # Independent length oracle in mm. Short and long share the shifts,
        # but their native tolerances differ, as do the original units.
        assert c['nominal_margin'] == pytest.approx(1 - abs(mm) / 2.5)
        assert c['worst_margin'] == pytest.approx(1 - max(abs(mm + 2), abs(mm - .5)) / 2.5)
        assert all(e['projection'] == 'short' for e in c['worst_limiting'])
    limit, = result['candidates'][0]['worst_limiting']
    assert (limit['scenario'], limit['criterion'], limit['margin_unit']) == ('high', 'len', 'm')
    assert limit['tolerance'] == .0025
    assert 'short / len / high' in render_decision(result)
    json.dumps(result, allow_nan=False)
    result['obligations'][0]['request'].clear()
    assert sliders == before


def test_counterexample_survives_unknowns_and_cannot_win_the_grid(tmp_path):
    entry = _confirmed(tmp_path, _job(tmp_path), 'slider')
    result = decide([entry])
    c, = result['candidates']
    assert result['execution_complete'] and not result['request_fully_covered']
    assert result['nominal_best'] == ['slider']
    assert result['witnesses'] == result['passive_best'] == result['pareto'] == []
    assert c['passive_status'] == c['status'] == 'violated'
    assert c['nominal_status'] == 'satisfied' and c['worst_margin'] is None
    length, overlap = c['counterexamples']
    assert (length['projection'], length['scenario'], length['criterion']) == ('short', 'both', 'len')
    assert length['normalized_margin'] == pytest.approx(-1 / 3)
    assert (overlap['projection'], overlap['scenario'], overlap['criterion']) == ('long', 'stockM', None)
    assert overlap['status'] == 'geometry_violated'
    assert c['unresolved'][0]['criterion'] == 'len'
    text = render_decision(result)
    assert 'minimum_overlap' in text and 'Contre-exemple' in text and 'marge -0.0005 m' in text


def test_partial_results_never_grant_a_missing_candidate_a_margin(sliders):
    missing = dict(sliders[1], result=None)
    result = decide([sliders[0], missing])
    assert not result['execution_complete'] and not result['request_fully_covered']
    assert result['passive_best'] == result['witnesses'] == ['centre']
    assert result['candidates'][1]['status'] == 'unexamined'
    assert result['candidates'][1]['worst_margin'] is None
    assert 'provisoire' in render_decision(result) and 'offset · non examiné' in render_decision(result)
    assert decide([missing])['nominal_best'] == []


def _synthetic(folder, *, played=False, observe=False, uncertainty=0., cents=6.25,
               frequency=71.5, continuous=False, outside=False):
    """Native request, plan, criterion arithmetic and summary. No acoustic solve."""
    data = fixed_inputs()
    request = data[2]['projections'][0]['request']
    request['modes'] = [dict(id=key, order=i, window_hz=[f - 30, f + 30])
                        for i, (key, f) in enumerate([('a', 70), ('b', 210), ('c', 350)], 1)]
    if outside:
        request['models']['radiation_model'] = 'silva_unflanged'
    common = dict(unit='Hz', level='passive', scope={}, role='observe' if observe else 'hard')
    criteria = request['criteria'] = [
        dict(id='frequency', observable='resonance_frequency', mode='a', target=dict(value=70, unit='Hz'),
             tolerance=dict(value=3, unit='Hz'), **common),
        dict(id='ratio', observable='resonance_ratio', numerator='b', denominator='a',
             target=dict(value=3, unit='1'), tolerance=dict(value=.5, unit='1'), **dict(common, unit='1')),
        dict(id='note', observable='resonance_frequency', mode='c', target=dict(value=350, unit='Hz'),
             tolerance=dict(value=10, unit='cent'), **common),
    ]
    if played:
        criteria.append(dict(id='toot', observable='toot_accessibility', level='played', role='hard',
                             unit='1', target=dict(value=1, unit='1'), tolerance=dict(value=.1, unit='1'),
                             scope={}))
    config, assembly, req = files(folder, data)
    job = json.loads((EXAMPLES / 'tolerance_audit/assembly_job.json').read_text())
    job['input'].update(config=config.name, assembly=assembly.name, assembly_request=req.name)
    if continuous:
        job['coverage']['kind'] = 'continuous'
    job['uncertainties'] = [dict(id='cut', fields=['pieces.body.segments.first.length'],
                                 origin='essai', delta=dict(value=.2, unit='mm'))]
    job['scenarios'] = [dict(id='cut', coefficients={'cut': 1}), dict(id='ref', coefficients={'cut': 0})]
    prepared, plan = audit.load_inputs(_write(folder / 'job.json', job))
    p, = prepared['projections']
    observations = []
    for sid, shift, error in [('cut', cents, uncertainty), ('ref', 0., 0.)]:
        frequencies = dict(a=frequency, b=3.25 * frequency, c=350 * 2 ** (shift / 1200))
        peaks = {k: dict(status='resolved', peak=dict(frequency_hz=v)) for k, v in frequencies.items()}
        rows = criterion_rows(p['template'], None, peaks, dict(a=0., b=0., c=error))
        if outside:
            for row in rows:
                row.update(status='out_of_domain', reason='radiation Silva: domaine déclaré dépasse |ka|=2')
        observations.append(dict(scenario=sid, projection=p['id'], geometry_status='valid',
                                 geometry={}, criteria=rows, reason=None))
    flags = native.summarize(observations, plan, True)
    flags.pop('margins')
    flags.pop('continuous_robustness_certified')
    flags.update(plan_sha256=native.fingerprint(native.identity_plan(plan)), manifest_sha256='0' * 64)
    result = reader._summarize(dict(plan=plan, observations=observations), flags, dict(nominal=['body']))
    return dict(id='synthetic', plan=plan, result=result)


def test_native_units_ties_and_unsupported_toot_stay_separate(tmp_path):
    entry = _synthetic(tmp_path, played=True)
    # Copy a synthetic record to test exact ties between distinct labels.
    result = decide([entry, dict(entry, id='tie')])
    assert result['passive_best'] == result['pareto'] == result['nominal_best'] == ['synthetic', 'tie']
    assert result['witnesses'] == [] and not result['request_fully_covered']
    assert not result['obligations'][-1]['passive_scope']
    c = result['candidates'][0]
    assert c['status'] == 'unresolved' and c['passive_status'] == 'satisfied'
    assert c['nominal_margin'] == .5 and c['worst_margin'] == pytest.approx(.375)
    assert [r['criterion'] for r in c['nominal_limiting']] == ['frequency', 'ratio']
    assert [r['margin_unit'] for r in c['worst_limiting']] == ['cent']
    assert 'toot_accessibility' in render_decision(result)


@pytest.mark.parametrize('options', [dict(uncertainty=1.), dict(observe=True),
                                     dict(observe=True, played=True), dict(outside=True)])
def test_no_passive_ranking_on_unknown_or_absent_obligations(tmp_path, options):
    entry = _synthetic(tmp_path, **options)
    result = decide([entry])
    c, = result['candidates']
    assert c['status'] == c['passive_status'] == 'unresolved' and c['worst_margin'] is None
    assert result['witnesses'] == result['passive_best'] == result['pareto'] == []
    if 'uncertainty' in options:
        # A positive point estimate does not override the native convergence check.
        row = entry['result']['projections'][0]['criteria'][2]['observations'][0]
        assert row['margin'] > 0 and row['status'] == 'unresolved'
        assert c['unresolved'][0]['scenario'] == 'cut'
    else:
        assert result['nominal_best'] == []


@pytest.mark.parametrize('index', [0, 1, 2])
def test_resolved_passive_requires_a_convergence_estimate(tmp_path, index):
    entry = _synthetic(tmp_path)
    row = entry['result']['projections'][0]['criteria'][index]['observations'][0]
    row['convergence_estimate'] = None
    with pytest.raises(ValueError, match='tolérance'):
        decide([entry])


def test_zero_margin_is_a_finite_witness_but_no_continuum_proof(tmp_path):
    result = decide([_synthetic(tmp_path, frequency=73., continuous=True)])
    assert result['candidates'][0]['worst_margin'] == 0.
    assert result['witnesses'] == result['passive_best'] == ['synthetic']
    assert not result['request_fully_covered'] and not result['continuous_robustness_certified']


def test_negative_margin_is_evidence_but_never_a_solution(tmp_path):
    result = decide([_synthetic(tmp_path, cents=13)])
    c, = result['candidates']
    assert c['worst_margin'] == pytest.approx(-.3)
    assert c['status'] == 'violated' and c['counterexamples'] == c['worst_limiting']
    assert result['nominal_best'] == ['synthetic']
    assert result['passive_best'] == result['witnesses'] == []


@pytest.mark.parametrize('tamper', [
    lambda r: r.update(ok=1),
    lambda r: r.update(status='unresolved'),
    lambda r: r.update(execution_complete=False),
    lambda r: r.update(plan_sha256='0' * 64),
    lambda r: r.update(nominal='high'),
    lambda r: r.update(sampled_hard_conforming=False),
    lambda r: r['scenarios'].reverse(),
    lambda r: r['uncertainties'][0]['fields'].pop(),
    lambda r: r['projections'].reverse(),
    lambda r: r['configurations'][0]['projections'].pop(),
    lambda r: r['projections'][0].update(configuration='long'),
    lambda r: r['projections'][0]['geometry'].pop(),
    lambda r: r['projections'][0]['criteria'][0].update(role='observe'),
    lambda r: r['projections'][0]['criteria'][0]['request']['target'].update(value=.61),
    lambda r: r['projections'][0]['criteria'][0]['observations'].reverse(),
    lambda r: r['projections'][0]['criteria'][0]['observations'][0].update(margin_unit='mm'),
    lambda r: r['projections'][0]['criteria'][0]['observations'][0].update(value_si=None),
    lambda r: r['projections'][0]['criteria'][0]['observations'][0].update(unit_si='Hz'),
    lambda r: r['projections'][0]['criteria'][0]['observations'][0].update(margin=True),
    lambda r: r['projections'][0]['criteria'][0]['observations'][0].update(margin=float('nan')),
])
def test_reject_incomplete_or_reassigned_observations(sliders, tamper):
    entry = deepcopy(sliders[0])
    tamper(entry['result'])
    with pytest.raises(ValueError):
        decide([entry])


@pytest.mark.parametrize('tamper', [
    lambda p: p['parsed']['scenarios'].reverse(),
    lambda p: p['job']['coverage'].update(kind='continuous'),
    lambda p: p['native_request']['projections'][0]['request']['modes'][0].update(order=2),
    lambda p: p['input_files']['materials'].update(sha256='0' * 64),
    lambda p: p['original_config']['environment'].update(sound_speed_m_s=344),
])
def test_comparison_key_pins_even_missing_candidates(sliders, tamper):
    other = deepcopy(dict(sliders[1], result=None))
    tamper(other['plan'])
    with pytest.raises(ValueError, match='plans non comparables'):
        decide([sliders[0], other])


def test_candidate_order_and_bounds(sliders):
    assert [c['id'] for c in decide(sliders[::-1])['candidates']] == [e['id'] for e in sliders[::-1]]
    for entries in [[], [sliders[0], sliders[0]], [dict(sliders[0], id=str(i)) for i in range(17)]]:
        with pytest.raises(ValueError):
            decide(entries)
