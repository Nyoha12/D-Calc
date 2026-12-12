"""Known synthetic scalar observations. Never construct or publish a solver closure."""
from copy import deepcopy

import pytest

from didgeridoo_optimizer.nonlinear.register_target import evaluate_criteria
from didgeridoo_optimizer.optimization import played_search as core
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_study as study, played_search
from didgeridoo_optimizer.reporting import assembly_performance as performance, played_search as native
from didgeridoo_optimizer.tests.test_assembly_study import fixed, PLANS


@pytest.fixture(scope='module')
def simulation(fixed):
    plan, manifest = fixed
    contract, _ = played_search.load_inputs(plan['job_source']['path'])
    stage = dict(plan=plan, values=plan['initial'], alternative='nominal')
    static = played_search.static_unit(stage)
    raw, source, _ = study._study(PLANS / 'fixed_study.yaml', plan, manifest)

    def evaluate(first, last, soft):
        item = static['configurations']['nominal']
        folder = 'candidate-001/'
        row = dict(candidate=1, file=folder + 'candidate.json', alternative='nominal',
                   geometry_valid=True, variables_si=plan['initial'], errors=[], assembly_file=folder + 'assembly.json',
                   configurations=dict(nominal=dict(design=folder + 'design-nominal.json')),
                   units=[], units_complete=True, criteria=deepcopy(static['rows']))
        for scenario in plan['scenarios']:
            template, sid = scenario['template'], scenario['id']
            frequencies = (first, last) if sid == 'essai' else (soft, soft)
            values = {key: dict(frequency_hz=hz, activity_rms_pa=200., pressure_max_pa=2000., duration_s=.5)
                      for key, hz in zip(('early', 'late'), frequencies)}
            native_rows = evaluate_criteria(template, values)['criteria']
            row['criteria'].extend(core.played_rows(template, native_rows, 'nominal', sid))
            row['units'].append(dict(scenario=sid, configuration='nominal', verified=True))
        row.update(core.verdict(row['criteria'], units_complete=True))
        files = {row['file']: row, row['assembly_file']: static['assembly'], folder + 'static.json': static,
                 folder + 'design-nominal.json': item['design'],
                 folder + 'geometry-nominal.json': {k: v for k, v in item.items() if k != 'design'}}
        candidate = performance._candidate(contract, plan, manifest['links'], native.summary(row), files.__getitem__)
        report = dict(ok=True, status='complete', candidates=[candidate], witness=1 if row['conforming'] else None,
                      conforming=row['conforming'], physical_validation=False, unsupported=[], termination='candidate_budget',
                      request_fully_covered=False, context_sha256=plan['context_sha256'])
        return study._evaluate(plan, manifest, play._combine(report, manifest), raw, source)
    return evaluate


@pytest.mark.parametrize('last,soft,expected,secondary,native_pass', [
    (70., 70., 'satisfied', 'satisfied', True),
    (70., 72., 'satisfied', 'violated', True),
    (70., None, 'satisfied', 'unresolved', True),
    (70.3, 70.3, 'violated', 'satisfied', True),
    (72., 72., 'violated', 'satisfied', False),
    (None, 70., 'unresolved', 'unresolved', False),
])
def test_one_control_cannot_rescue_the_other(simulation, last, soft, expected, secondary, native_pass):
    evidence = simulation(70., last, soft)
    assert evidence['program']['program_conforming'] is native_pass
    assert evidence['study_witnesses'] == ([1] if expected == 'satisfied' else [])
    assert evidence['decisions'][0]['status'] == expected
    assert [g['status'] for g in evidence['repeats']['candidates'][0]['groups']] == [expected, secondary]
    assert 'drone' in study.render_study(evidence)
    assert not evidence['physical_validation'] and not evidence['continuous_robustness_certified']


@pytest.mark.parametrize('mismatch', ['mode', 'origin', 'configurations'])
def test_cannot_attach_sensitivity_to_another_instrument(monkeypatch, mismatch):
    from didgeridoo_optimizer.pipeline import assembly_tolerances

    manifest = dict(mode='selected', origin={'assembly_sha256': 'x'}, configurations={'a': {}})
    other = deepcopy(manifest)
    other[mismatch] = 'search' if mismatch == 'mode' else {}
    monkeypatch.setattr(assembly_tolerances, '_checked', lambda p: ({}, manifest))
    with pytest.raises(ValueError, match='sélection'):
        study.read_audit('prepared', 'must-not-be-read', selected=other)
