"""Synthetic child records only. These bundles are not scientific evidence."""
from copy import deepcopy

import pytest

from didgeridoo_optimizer.pipeline import campaign_usage
from didgeridoo_optimizer.reporting import played_search as native


def _bundle(root, mode='partial', change=None):
    """Seal after mutation, so the hashes alone cannot pass the semantic tests."""
    complete = mode in ('cached', 'screened')
    status = 'complete' if complete else 'partial'
    children = []
    artifacts = {}

    def child(kind, steps=0):
        name = f'child-{len(children) + 1:04d}.log'
        (root / name).write_bytes(b'')
        row = dict(kind=kind, log=name, launched=True, reaped=True, steps_charged=steps, exit_code=0)
        children.append(row)
        return row

    child('static')
    fit = 'candidate-001/fit-nominal'
    if mode != 'screened':
        artifacts[fit + '/child.json'] = child('fit')
    segmented = mode == 'resume'
    template = dict(case=dict(kind='saved_state' if segmented else 'saved'),
                    plateaus=[dict(steps=8)], budgets=dict(chunk_steps=4))
    scenarios, units = [], []
    for sid in (['high', 'low'] if mode == 'cached' else ['high']):
        scenarios.append(dict(id=sid, template=template, configuration='nominal'))
        if mode == 'screened':
            continue
        unit = dict(fit=fit, scenario=sid, verified=complete)
        units.append(unit)
        if mode == 'rejected':
            continue
        quota = 4 if segmented else 8
        pieces = [4, 2] if segmented else [8 if complete else 3]
        before = 0
        for index, added in enumerate(pieces):
            directory = f'candidate-001/experiment-{sid}-{index}'
            receipt = child('trajectory', quota)
            unit['output'] = directory
            if segmented:
                unit.setdefault('segments', []).append(dict(
                    child=deepcopy(receipt), output=directory, accepted_before=before,
                    accepted_after=before + added, quota=quota))
            else:
                unit['child'] = deepcopy(receipt)
            artifacts[directory + '/result.json'] = dict(
                schema=native.register_report.SCHEMA, plan=dict(accepted_before=before, steps_this_run=quota),
                new_steps_this_run=added, accepted_steps=before + added)
            before += added

    plan = dict(kind='assembly', scenarios=scenarios, job=dict(budgets=dict(fits=1, trajectories=2, steps=16)))
    plan['context_sha256'] = native.digest(plan)
    accepted = dict(cached=16, partial=3, resume=6, screened=0, rejected=0)[mode]
    reserved = dict(fits=sum(c['kind'] == 'fit' for c in children),
                    trajectories=sum(c['kind'] == 'trajectory' for c in children),
                    children=len(children), steps_charged=sum(c['steps_charged'] for c in children))
    counts = dict(reserved, reserved=reserved, accepted_steps=accepted, candidates=1, reader_units=0, static_units=1)
    result = dict(plan=plan, schema=native.SCHEMA, status=status, counters=counts,
                  search=dict(history=[dict(units=units)], termination='evaluation_only'))
    execution = dict(status=status, ok=complete, cancelled=False, children=children)
    if change:
        change(result, execution, artifacts)
    artifacts.update({'plan.json': plan, 'result.json': result})
    for filename, body in artifacts.items():
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        native.write_json(path, body)
    native.prepare_completion(root, execution)
    native.publish_completion(root)
    return dict(context_sha256=plan['context_sha256'], status=status,
                execution_sha256=native.file_sha256(root / 'execution.completed.json'))


@pytest.mark.parametrize('mode, fits, calls, charged, accepted', [
    ('screened', 0, 0, 0, 0), ('rejected', 1, 0, 0, 0), ('partial', 1, 1, 8, 3),
    ('resume', 1, 2, 8, 6), ('cached', 1, 2, 16, 16),
])
def test_launched_cost_is_not_a_prescription_or_credit(tmp_path, mode, fits, calls, charged, accepted):
    pins = _bundle(tmp_path, mode)
    assert campaign_usage.read_usage(tmp_path, **pins) == dict(
        fits=fits, trajectories=calls, steps_charged=charged, accepted_steps=accepted)


@pytest.mark.parametrize('change', [
    lambda r, e, a: r['counters'].update(fits=True),
    lambda r, e, a: r['counters'].update(trajectories=0),
    lambda r, e, a: r['counters'].update(accepted_steps=2),
    lambda r, e, a: r['counters'].update(steps_charged=4),
    lambda r, e, a: r['counters']['reserved'].update(steps_charged=9),
    lambda r, e, a: e.update(cancelled=True),
    lambda r, e, a: e['children'][-1].update(reaped=False),
    lambda r, e, a: e['children'][-1].update(steps_charged=7),
    lambda r, e, a: a['candidate-001/experiment-high-0/result.json'].update(new_steps_this_run=2),
    lambda r, e, a: r['search']['history'][0]['units'][0]['child'].update(exit_code=1),
])
def test_resealed_counter_or_receipt_mismatch(tmp_path, change):
    pins = _bundle(tmp_path, change=change)
    with pytest.raises(ValueError):
        campaign_usage.read_usage(tmp_path, **pins)


def test_resume_cannot_count_the_prefix_twice(tmp_path):
    def alter(result, execution, artifacts):
        result['search']['history'][0]['units'][0]['segments'][1]['accepted_before'] = 0

    pins = _bundle(tmp_path, 'resume', alter)
    with pytest.raises(ValueError):
        campaign_usage.read_usage(tmp_path, **pins)


def test_pinned_context_closure_status_and_manifest(tmp_path):
    pins = _bundle(tmp_path)
    for change in (dict(context_sha256='0' * 64), dict(execution_sha256='0' * 64), dict(status='complete')):
        with pytest.raises(ValueError):
            campaign_usage.read_usage(tmp_path, **dict(pins, **change))
    with (tmp_path / 'result.json').open('ab') as out:
        out.write(b'\n')
    with pytest.raises(ValueError):
        campaign_usage.read_usage(tmp_path, **pins)


@pytest.mark.parametrize('name', ['execution.cancelled.json', 'execution.closed.json', 'manifest.json'])
def test_cancelled_or_changed_closure(tmp_path, name):
    pins = _bundle(tmp_path)
    (tmp_path / name).write_text('{}')
    with pytest.raises(ValueError):
        campaign_usage.read_usage(tmp_path, **pins)


def test_failed_call_without_result_still_charges_its_quota(tmp_path):
    def interrupted(result, execution, artifacts):
        del artifacts['candidate-001/experiment-high-0/result.json']
        result['counters']['accepted_steps'] = 0
        execution['children'][-1]['exit_code'] = 1
        result['search']['history'][0]['units'][0]['child']['exit_code'] = 1

    pins = _bundle(tmp_path, change=interrupted)
    assert campaign_usage.read_usage(tmp_path, **pins) == dict(
        fits=1, trajectories=1, steps_charged=8, accepted_steps=0)
