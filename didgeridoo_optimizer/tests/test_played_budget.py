"""Public synthetic kits. Only native preflight, geometry and accounting run here."""
import copy
import json
from pathlib import Path

import pytest

from didgeridoo_optimizer.geometry.discretization import GeometryDiscretizer
from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.optimization.played_budget import estimate_played_budget
from didgeridoo_optimizer.pipeline import geometry_state, played_search as flow


EXAMPLES = Path(__file__).resolve().parents[2] / 'project_specs' / 'examples'


def example(name):
    return read_request(EXAMPLES / name)[0]


def cm(value):
    return dict(value=value, unit='cm')


@pytest.fixture
def kit():
    """Two linked slots. The two longest choices are never mounted together."""
    config = example('geometry_state/config.yaml')
    for key, name in config['materials'].items():
        config['materials'][key] = str((EXAMPLES / 'geometry_state' / name).resolve())
    raw = example('assembly_path/assembly.yaml')
    del raw['paths']
    for name, lengths in [('a', [70]), ('b', [10, 10]), ('x', [65]), ('y', [100])]:
        piece = copy.deepcopy(raw['pieces']['prefix'])
        piece['segments'] = [dict(piece['segments'][0], id=f's{i}', length=cm(length))
                             for i, length in enumerate(lengths)]
        raw['pieces'][name] = piece
    raw['blocks'].extend([dict(id='neck', kind='interchangeable', choices=['a', 'b']),
                          dict(id='bell', kind='interchangeable', choices=['x', 'y'])])
    raw['configurations'] = dict(first=dict(q=dict(slide=cm(30)), mount=dict(neck='a', bell='x')),
                                 second=dict(q=dict(slide=cm(0)), mount=dict(neck='b', bell='y')))
    request = example('played_search/assembly_request.yaml')
    static = request['projections'][0]['request']
    static['spectrum']['h_cm'] = 2
    static['criteria'][0]['bounds'] = [cm(40), cm(230)]
    field = 'pieces.b.segments.s0.length'
    request.update(
        variables=[dict(id='neck', fields=[field], unit='cm', bounds=[3, 15]),
                   dict(id='opening', fields=['configurations.second.q.slide'], unit='cm', bounds=[0, 1])],
        derived=[dict(id='linked', field='pieces.b.segments.s1.length',
                      expression=dict(field=field), unit='cm', bounds=[3, 15])],
        catalogue=[dict(id='standard', values={}),
                   dict(id='extended', values={'pieces.y.segments.s0.length': cm(140)},
                        orientations=dict(slide='inner_first'))],
        projections=[dict(id=cid, configuration=cid, request=static) for cid in raw['configurations']])
    job = example('geometry_state/job.yaml')
    job['input'] = dict(kind='assembly', assembly='kit.json', request='request.json')
    job['scenarios'] = [dict(id=cid, configuration=cid, template='control.json')
                        for cid in raw['configurations']]
    job['budgets'].update(candidates=16, scenarios=2)
    return dict(config=config, kit=raw, request=request, job=job, control=example('geometry_state/experiment.json'))


def admit(tmp_path, inputs):
    inputs['job']['config'] = 'config.json'
    for name, data in inputs.items():
        (tmp_path / (name+'.json')).write_text(json.dumps(data), encoding='utf-8')
    return flow.load_inputs(tmp_path / 'job.json')


def test_mounted_mesh_bounds_each_actual_geometry_and_excludes_spares(tmp_path, kit):
    contract, plan = admit(tmp_path, kit)
    # Includes the whole 50 cm outer tube even at q=0. The catalogue extends
    # y to 140 and the variable and its dependent can both reach 15.
    bound = plan['max_fit_mesh_segments']
    assert bound == (3 + 56 + 50 + 15 + 15 + 140)*4 + 2*6
    _, initial = flow.generated(contract, 'assembly', plan['initial'], 'standard')
    old_parts = sum(len(i['design'].segments) for i in initial.values())
    old_bound = (3 + 56 + 50 + 70 + 15 + 15 + 65 + 140)*4 + 2*old_parts
    assert old_bound == 1676
    assert bound*6528 <= 8_000_000 < old_bound*6528
    for alt in plan['alternatives']:
        for values in ([.03, 0.], [.15, .01]):
            _, items = flow.generated(contract, 'assembly', values, alt)
            for item in items.values():
                design = item['design']
                file = tmp_path / 'design.json'
                file.write_text(json.dumps(design.as_dict()), encoding='utf-8')
                native = geometry_state.preflight(plan['paths']['config'], file, plan['job']['fit'])
                fine = GeometryDiscretizer().discretize(design, max_segment_cm=.25)
                assert len(fine.segments) <= native['mesh_segments_bound'] <= bound


def test_mounted_alternative_still_subject_to_scalar_product_limit(tmp_path, kit):
    extension = kit['request']['catalogue'][1]['values']
    extension['pieces.y.segments.s0.length'] = cm(164.25)
    _, plan = admit(tmp_path, kit)
    assert plan['max_fit_mesh_segments'] == 8_000_000 // 6528
    extension['pieces.y.segments.s0.length'] = cm(164.5)
    with pytest.raises(ValueError, match='Worst fit mesh/frequency'):
        admit(tmp_path, kit)


def test_legacy_segments_ceiling_still_applies_with_small_frequency_grids(tmp_path, kit):
    fit = example('played_search/request.yaml')['fit']
    fit.update(h_cm=.1, fit_points=1024, audit_points=1024)
    kit['job']['fit'] = fit
    kit['control'] = example('played_search/experiment.yaml')
    kit['control']['case']['recipe'] = flow.core.recipe(fit)
    kit['job']['budgets']['steps'] = 72000
    with pytest.raises(ValueError, match='Worst fit mesh/frequency'):
        admit(tmp_path, kit)


def test_non_kit_plan_keeps_legacy_multiconfiguration_margin(tmp_path, kit):
    kit['kit'] = example('assembly_path/assembly.yaml')
    kit['kit']['configurations']['short']['q']['slide'] = cm(0)
    for target, scenario, cid in zip(kit['request']['projections'], kit['job']['scenarios'], ['short', 'long']):
        target['configuration'] = scenario['configuration'] = cid
    kit['request'].update(variables=[], derived=[], catalogue=[dict(id='locked', values={})])
    _, plan = admit(tmp_path, kit)
    assert plan['max_fit_mesh_segments'] == (3 + 56 + 50)*4 + 2*(2+3)
    assert estimate_played_budget(plan)['at_maximum']['candidates'] == 1


def test_prescribed_cost_matches_native_counters_for_two_configurations_and_three_scenarios(tmp_path, kit):
    control = kit['control']
    control['plateaus'].append(dict(control['plateaus'][0], id='tail', steps=24, duration_s=.002))
    control['budgets'].update(new_steps=120, new_seconds=.01)
    job = kit['job']
    job['scenarios'][1]['steps_per_call'] = 96
    job['scenarios'].append(dict(job['scenarios'][1], id='other', steps_per_call=192))
    job['budgets'].update(steps=360, trajectories=6, scenarios=3)
    _, plan = admit(tmp_path, kit)
    before = copy.deepcopy(plan)
    estimate = estimate_played_budget(plan)
    assert plan == before and json.loads(json.dumps(estimate, allow_nan=False)) == estimate
    assert [s['last_call_steps'] for s in estimate['scenario_details']] == [24, 24, 120]
    assert [s['trajectories'] for s in estimate['scenario_details']] == [3, 2, 1]
    budget = flow.Budget(job['budgets'], tmp_path)
    for _ in range(2):
        budget.reserve('fit', 175, 0)
        budget.launched('fit', 0)
    for quota in [48, 48, 24, 96, 24, 120]:
        budget.reserve('trajectory', 175, 0, quota)
        budget.launched('trajectory', quota)
    counts = budget.snapshot()
    assert estimate['per_candidate'] == dict(
        candidates=1, scenarios=3, fits_no_cache=counts['fits'],
        trajectories=counts['trajectories'], steps=counts['steps_charged'])
    assert estimate['insufficient_for_one'] == []
    assert estimate['full_candidates_by_counts'] == 1
    assert estimate['insufficient_for_maximum'] == ['fits', 'trajectories', 'steps']
    # Two alternatives, each with its initial point and two axes in both directions.
    assert estimate['at_maximum'] == dict(candidates=10, scenarios=30, fits_no_cache=20,
                                          trajectories=60, steps=3600)
    with pytest.raises(flow.BudgetStop, match='total_trajectories'):
        budget.reserve('trajectory', 175, 0, 48)


def test_incomplete_budget_identified_before_running_any_child(tmp_path, kit, monkeypatch):
    monkeypatch.setattr(flow, 'launch', lambda *a, **k: pytest.fail('child launched'))
    kit['job']['budgets'].update(fits=1, steps=191, trajectories=3)
    kit['control']['criteria'][0]['role'] = 'observe'
    for projection in kit['request']['projections']:
        projection['request']['criteria'][0]['role'] = 'observe'
    _, plan = admit(tmp_path, kit)
    estimate = estimate_played_budget(plan)
    assert estimate['insufficient_for_one'] == ['fits', 'trajectories', 'steps']
    assert estimate['full_candidates_by_counts'] == 0
    assert estimate['at_maximum']['candidates'] == 2  # Descriptive, no coordinate poll.


@pytest.mark.parametrize('path, candidates, calls, steps', [
    ('played_search/request.yaml', 8, 1, 36000),  # saved runs in one call despite chunk_steps
    ('geometry_state/job.yaml', 2, 2, 96),
    ('seeded_search/job-short.yaml', 2, 2, 96),  # evaluate_only excludes initial
    ('coupled_poll/job-filter.yaml', 3, 2, 96),
])
def test_native_fixed_and_seeded_plans(path, candidates, calls, steps):
    plan = flow.preflight(EXAMPLES / path)
    estimate = estimate_played_budget(plan)
    assert estimate['per_candidate'] == dict(candidates=1, scenarios=1, fits_no_cache=1,
                                              trajectories=calls, steps=steps)
    assert estimate['at_maximum']['candidates'] == candidates
    assert estimate['limits'] == plan['job']['budgets']
    assert estimate['insufficient_for_maximum'] == (
        ['fits', 'trajectories', 'steps'] if 'coupled_poll' in path else [])
