"""Finite sensitivity, real native assembly receipt and independent length arithmetic."""
import copy
import json
import os
from pathlib import Path
import shutil

import pytest

from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.pipeline import tolerance_audit as audit
from didgeridoo_optimizer.reporting import assembly_sensitivity as reader
from didgeridoo_optimizer.reporting import tolerance_audit as native


EXAMPLES = Path(__file__).resolve().parents[2] / 'project_specs' / 'examples'


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    return path


def _job(folder):
    # The prefix and inner tube are deliberately shifted together. The stock
    # changes overlap but not deployed length. Axis cuts are fractional, so
    # the largest movement is at a joint corner, outside the isolated cuts.
    job = json.loads((EXAMPLES / 'tolerance_audit/assembly_job.json').read_text())
    linked = job['uncertainties'][0]
    linked['fields'].append('pieces.prefix.segments.bore.length')
    linked['origin'] = 'Hypothèse commune\nà calibrer'
    job['coverage']['kind'] = 'continuous'
    job['scenarios'] = [
        dict(id=name, coefficients=dict(cut=x, stock=y))
        for name, x, y in [('cutP', .25, 0), ('cutM', -.5, 0), ('stockP', 0, 1),
                           ('stockM', 0, -1), ('both', 1, 1), ('base', 0, 0)]
    ]
    reference = EXAMPLES / 'assembly_path'
    for name in ('config', 'assembly'):
        job['input'][name] = os.path.relpath(reference / (name + '.yaml'), folder)
    request = read_request(reference / 'request.yaml')[0]
    for projection, length, tolerance in zip(request['projections'], [.6, .99], [1.5, 4], strict=True):
        projection['request']['criteria'] = [
            dict(id='len', observable='geometry', expression={'total_length': True}, unit='m',
                 target={'value': length, 'unit': 'm'}, tolerance={'value': tolerance, 'unit': 'mm'},
                 level='geometry', role='hard', scope={}),
            dict(id='note', observable='played_frequency', unit='Hz', level='played', role='observe',
                 target={'value': 70, 'unit': 'Hz'}, tolerance={'value': 1, 'unit': 'Hz'}, scope={}),
        ]
    extra = copy.deepcopy(request['projections'][0])
    extra['id'] = 'observe'
    extra['request']['criteria'][0].update(role='observe', target=dict(value=.5, unit='m'))
    request['projections'].append(extra)
    job['input']['assembly_request'] = _write(folder / 'request.json', request).name
    return _write(folder / 'job.json', job)


@pytest.fixture(scope='module')
def bundle(tmp_path_factory):
    folder = tmp_path_factory.mktemp('assembly_tolerances')
    job = _job(folder)
    plan = audit.load_inputs(job)[1]
    out = folder / 'results'
    response = audit.run(job, out)
    assert response['ok'], response
    return out, plan


def _rows(criterion):
    return {obs['scenario']: obs for obs in criterion['observations']}


def test_read_native_grid_without_acoustics_or_writes(bundle, monkeypatch):
    out, plan = bundle
    original = copy.deepcopy(plan)
    inventory = {file.name: native.file_sha256(file) for file in out.iterdir()}
    monkeypatch.setattr(audit.ProjectionEvaluator, 'evaluate_design',
                        lambda *a, **k: pytest.fail('lecture sans évaluation'))
    result = reader.read_sensitivity(out, plan)
    assert result['ok'] and result['status'] == 'counterexample'
    assert result['execution_complete'] and result['counterexample_found']
    assert not result['sampled_hard_conforming'] and not result['request_fully_covered']
    assert not result['continuous_robustness_certified'] and not result['physical_validation']
    assert result['plan_sha256'] == native.fingerprint(native.identity_plan(plan))
    assert result['manifest_sha256'] == inventory['manifest.json']
    assert result['nominal'] == 'base'
    assert [s['kind'] for s in result['scenarios']] == ['isolated'] * 4 + ['joint', 'nominal']
    cut, stock = result['uncertainties']
    assert cut['minus'] == ['cutM'] and cut['plus'] == ['cutP']
    assert stock['minus'] == ['stockM'] and stock['plus'] == ['stockP']
    assert cut['fields'] == ['pieces.inner.length', 'pieces.prefix.segments.bore.length']
    assert result['scenarios'][0]['changes'] == [dict(uncertainty='cut', coefficient=.25, shift_m=.00025)]
    text = reader.render_sensitivity(result)
    assert 'Montage short · projection observe' in text
    assert 'cut seul' in text and 'sur cutM' in text
    assert 'both · conjoint' in text and 'cutM · isolé' in text
    assert 'minimum_overlap' in text and 'non pris en charge' in text
    assert 'Hypothèse commune\\nà calibrer' in text
    assert 'Aucune garantie entre les points' in text
    json.dumps(result, allow_nan=False)
    assert original == plan
    assert {file.name: native.file_sha256(file) for file in out.iterdir()} == inventory


def test_linked_dimension_changes_and_worst_margin_with_duplicate_criterion_ids(bundle):
    result = reader.read_sensitivity(*bundle)
    short, long, other = result['projections']
    assert short['configuration'] == other['configuration'] == 'short'
    assert short['id'] != other['id'] and long['configuration'] == 'long'
    assert other['criteria'][0]['role'] == 'observe'
    for projection, length in [(short, .6), (long, .99)]:
        c = projection['criteria'][0]
        rows = _rows(c)
        assert rows['base']['value_si'] == pytest.approx(length)
        assert rows['base']['delta_si'] is None
        # Both dimensions in the group move by the same prescribed shift.
        assert rows['cutP']['delta_si'] == pytest.approx(.0005)
        assert rows['cutM']['delta_si'] == pytest.approx(-.001)
        assert rows['stockP']['delta_si'] == 0
        assert rows['both']['delta_si'] == pytest.approx(.002)
        assert rows['both']['delta_margin'] == pytest.approx(-.002)
        assert rows['both']['unit_si'] == rows['both']['margin_unit'] == 'm'
        assert c['worst_margin']['scenario'] == c['largest_change']['scenario'] == 'both'
        assert c['largest_isolated_changes']['cut']['scenario'] == 'cutM'
    assert _rows(short['criteria'][0])['both']['status'] == 'violated'
    assert _rows(long['criteria'][0])['both']['status'] == 'satisfied'
    assert short['criteria'][0]['worst_margin']['margin'] == pytest.approx(-.0005)
    assert long['criteria'][0]['worst_margin']['margin'] == pytest.approx(.002)


def test_geometry_failure_is_local_and_no_observation_becomes_zero(bundle):
    result = reader.read_sensitivity(*bundle)
    configs = {c['id']: c for c in result['configurations']}
    assert configs['short']['projections'] == ['short', 'observe']
    assert configs['short']['counterexamples'] == [
        dict(projection='short', scenario='both', kind='criterion', criterion='len')]
    assert configs['long']['counterexamples'] == [
        dict(projection='long', scenario='stockM', kind='geometry', criterion=None)]
    assert configs['long']['unresolved'] == [
        dict(projection='long', scenario='stockM', kind='criterion', criterion='len')]
    short, long, _ = result['projections']
    assert _rows(short['criteria'][0])['stockM']['delta_si'] == 0
    missing = _rows(long['criteria'][0])['stockM']
    assert missing['value_si'] is missing['margin'] is missing['delta_si'] is None
    assert long['criteria'][0]['resolved_count'] == 5
    for p in (short, long):
        played = p['criteria'][1]
        assert played['resolved_count'] == 0
        assert played['worst_margin'] is played['largest_change'] is None
        assert played['largest_isolated_changes'] == {'cut': None, 'stock': None}
        assert {o['status'] for o in played['observations']} == {'unsupported'}


@pytest.mark.parametrize('status', ['unresolved', 'out_of_domain'])
def test_ignore_uncertain_estimates_in_extrema_and_preserve_units(status):
    definition = dict(id='f', role='hard', observable='resonance_frequency')

    def sample(state, hz, margin):
        return dict(status=state, value_si=hz, unit_si='Hz', margin=margin, margin_unit='cent')

    data = dict(n=sample('satisfied', 70, 5), x=sample('violated', 71, -3), y=sample(status, 90, -50))
    c = reader._criterion(definition, data, 'n', [dict(id='cut', minus=['y'], plus=[])])
    assert c['largest_change']['scenario'] == c['worst_margin']['scenario'] == 'x'
    assert c['largest_change']['delta_si'] == 1
    assert c['largest_change']['delta_margin'] == -8
    assert c['largest_isolated_changes']['cut'] is None
    assert _rows(c)['y']['delta_si'] is None
    # An unavailable nominal prevents *all* contrasts but leaves raw evidence.
    d = reader._criterion(definition, data, 'y', [])
    assert d['largest_change'] is None and d['worst_margin']['scenario'] == 'x'


@pytest.mark.parametrize('change', ['source', 'coefficient', 'kind'])
def test_bind_to_expected_plan_and_json_types(bundle, change):
    out, plan = bundle
    altered = copy.deepcopy(plan)
    if change == 'source':
        altered['input_files']['job']['sha256'] = '1' * 64
    elif change == 'coefficient':
        # Python considers these equal under ordinary dict comparison.
        altered['parsed']['scenarios'][-1]['coefficients']['cut'] = False
        assert altered == plan
    else:
        altered['job']['input']['kind'] = 'fixed'
    with pytest.raises(ValueError):
        reader.read_sensitivity(out, altered)


@pytest.mark.parametrize('tamper', ['marker', 'artefact', 'verdict', 'order'])
def test_refuse_tamper_missing_receipt_and_resealed_contradiction(bundle, tmp_path, tamper):
    source, plan = bundle
    out = shutil.copytree(source, tmp_path / 'copy')
    if tamper == 'marker':
        (out / 'execution.completed.json').rename(out / 'unconfirmed.json')
    elif tamper == 'artefact':
        _write(out / 'observation_0001.json', {})
    else:
        receipt = native.read_json(out / 'execution.json')
        if tamper == 'verdict':
            receipt['counterexample_found'] = False
        else:
            # Even consistent sets of scalar observations must retain their
            # original numbering, since spectral traces use that numbering.
            result = native.read_json(out / 'result.json')
            result['observations'].reverse()
            result.update(native.summarize(result['observations'], result['plan'], True))
            _write(out / 'result.json', result)
            for i, observation in enumerate(result['observations'], 1):
                _write(out / f'observation_{i:04d}.json', observation)
            manifest = native.read_json(out / 'manifest.json')
            _write(out / 'manifest.json', {k: native.file_sha256(out / k) for k in manifest})
            receipt['manifest_sha256'] = native.file_sha256(out / 'manifest.json')
        _write(out / 'execution.json', receipt)
        _write(out / 'execution.closed.json',
               dict(execution_sha256=native.file_sha256(out / 'execution.json'), cancelled=False))
        _write(out / 'execution.completed.json', native.completion_record(out))
        assert native.read_execution(out)['ok']
    with pytest.raises(ValueError, match='Observation différente' if tamper == 'order' else None):
        reader.read_sensitivity(out, plan)


@pytest.mark.parametrize('kit', [False, True])
def test_native_fixed_and_kit_keep_shared_and_unmounted_dimensions(tmp_path, kit):
    from didgeridoo_optimizer.tests.test_assembly_contract import fixed_inputs
    from didgeridoo_optimizer.tests.test_assembly_path import files
    from didgeridoo_optimizer.tests.test_interchangeable import inputs

    config, assembly, request = files(tmp_path, inputs() if kit else fixed_inputs())
    job = json.loads((EXAMPLES / 'tolerance_audit/assembly_job.json').read_text())
    job['input'].update(config=config.name, assembly=assembly.name, assembly_request=request.name)
    body = 'pieces.body.segments.first.length'
    fields = [body, 'pieces.large.segments.bell.length'] if kit else [body]
    job['uncertainties'] = [dict(id='cut', fields=fields, origin='essai', delta=dict(value=.2, unit='mm'))]
    job['scenarios'] = [dict(id='only', coefficients={'cut': 1}), dict(id='ref', coefficients={'cut': 0})]
    path = _write(tmp_path / 'job.json', job)
    plan = audit.load_inputs(path)[1]
    out = tmp_path / 'kit'
    assert audit.run(path, out)['ok']
    r = reader.read_sensitivity(out, plan)
    assert r['status'] == 'sampled_conforming' and r['request_fully_covered']
    assert not r['continuous_robustness_certified']
    assert 'Aucun écart isolé négatif prescrit' in reader.render_sensitivity(r)
    for c, p in zip(r['configurations'], r['projections'], strict=True):
        assert p['configuration'] == c['id']
        mounted = fields if c['id'] == 'A' else [body]
        assert c['mounted_fields'] == dict(cut=mounted)
        assert ('large' in c['component_ids']) == (c['id'] == 'A')
        assert ('small' in c['component_ids']) == (c['id'] == 'B')
        row = _rows(p['criteria'][0])['only']
        assert row['delta_si'] == pytest.approx(.0002 * len(mounted))


def _passive():
    # Synthetic acquisitions, not played frequencies or new passive solves.
    peaks = [dict(order=i, frequency_hz=f, basin_hz=[f-1, f+1], status='resolved', reason=None)
             for i, f in enumerate([70, 180], start=1)]
    modes = [dict(id='first', order=1, window_hz=[60, 90]), dict(id='next', order=2, window_hz=[170, 190])]
    assigned = {m['id']: dict(status='resolved', reason=None, peak=p) for m, p in zip(modes, peaks)}
    traces = {}
    levels = []
    for i, (h, step) in enumerate([(2, 1), (2, .5), (1., .5)], start=1):
        trace = dict(peaks=peaks, h_cm=h, subdivision_uniform=i == 3, segment_count=1, mesh_sha256='a' * 64)
        traces[f'spectrum_0004_{i}.json'] = copy.deepcopy(dict(trace, step_hz=step))
        if i > 1:
            levels.append(copy.deepcopy(dict(trace, selected_modes=assigned)))
    return traces, dict(
        effective_request=dict(modes=modes, spectrum=dict(step_hz=1, final_step_hz=.5, h_cm=2),
                               criteria=[dict(observable='resonance_frequency', mode='first'),
                                         dict(observable='resonance_ratio', numerator='next', denominator='first')]),
        criteria=[dict(status='satisfied', value_si=70.), dict(status='violated', value_si=180/70)],
        acoustics=dict(peaks=peaks, refinement_levels=levels, selected_modes=assigned))


@pytest.mark.parametrize('wrong', ['initial', 'refinement', 'assignment', 'frequency', 'ratio', 'protocol'])
def test_reassign_passive_acquisitions_and_reject_mismatch(wrong):
    traces, obs = _passive()
    reader._check_passive(traces.__getitem__, 4, obs)
    if wrong == 'initial':
        traces['spectrum_0004_1.json']['peaks'][0]['frequency_hz'] += 2
    elif wrong == 'refinement':
        traces['spectrum_0004_3.json']['mesh_sha256'] = 'b' * 64
    elif wrong == 'assignment':
        obs['acoustics']['refinement_levels'][0]['selected_modes']['first']['status'] = 'unresolved'
    elif wrong == 'frequency':
        obs['criteria'][0]['value_si'] += 1
    elif wrong == 'ratio':
        obs['criteria'][1]['value_si'] = 70/180
    else:
        traces['spectrum_0004_2.json']['step_hz'] = 1
    with pytest.raises(ValueError):
        reader._check_passive(traces.__getitem__, 4, obs)


def test_nonzero_coefficient_never_displayed_as_an_exact_zero():
    parsed = dict(uncertainties=[dict(id='x', delta_si=1e-200)], scenarios=[
        dict(id='tiny', coefficients={'x': 1e-200}, nominal=False)])
    axes, scenarios = reader._grid(parsed)
    assert axes[0]['plus'] == ['tiny']
    assert scenarios[0]['changes'][0]['shift_m'] is None
