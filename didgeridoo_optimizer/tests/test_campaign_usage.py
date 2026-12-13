"""Synthetic child records only. These bundles are not scientific evidence."""
from copy import deepcopy
import shutil

import pytest

from didgeridoo_optimizer.pipeline import assembly_campaign, campaign_usage, played_search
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


def test_copy_with_reformatted_marker_is_one_attempt(tmp_path, monkeypatch):
    first, copy, retry = [tmp_path / name for name in ('first', 'copy', 'retry')]
    first.mkdir()
    pins = _bundle(first, 'rejected')
    shutil.copytree(first, copy)
    with (copy / 'execution.completed.json').open('ab') as out:
        out.write(b'\n')
    assert assembly_campaign._closure(copy) != pins['execution_sha256']
    retry.mkdir()
    _bundle(retry, 'rejected', lambda r, e, a: e['children'][1].update(pid=981))
    view = dict(variants={'v': dict(entries={'p': dict(job='job')})})
    diagnostic = dict(status='partial', closure_confirmed=True, diagnostic_only=True, ok=False,
                      context_sha256=pins['context_sha256'])
    monkeypatch.setattr(assembly_campaign.study, 'read_attempted_program', lambda *_: diagnostic)

    def history(second):
        inputs = dict(results={}, attempts={'v': {'p': [first, second]}})
        return assembly_campaign._read(view, inputs)[2]

    with pytest.raises(ValueError, match='répétée'):
        history(copy)
    assert sum(a['usage']['fits'] for a in history(retry)) == 2


def test_screened_complete_cannot_charge_an_orphan_fit(tmp_path):
    def orphan(result, execution, artifacts):
        log = 'child-0002.log'
        (tmp_path / log).write_bytes(b'')
        execution['children'].append(dict(execution['children'][0], kind='fit', log=log))
        result['counters'].update(fits=1, children=2)
        result['counters']['reserved'].update(fits=1, children=2)

    pins = _bundle(tmp_path, 'screened', orphan)
    with pytest.raises(ValueError, match='ajustement'):
        campaign_usage.read_usage(tmp_path, **pins)


def test_one_fit_receipt_cannot_back_two_directories(tmp_path):
    def alias(result, execution, artifacts):
        name = 'candidate-001/fit-other'
        result['search']['history'][0]['units'][1]['fit'] = name
        artifacts[name + '/child.json'] = artifacts['candidate-001/fit-nominal/child.json']

    pins = _bundle(tmp_path, 'cached', alias)
    with pytest.raises(ValueError, match='ajustement'):
        campaign_usage.read_usage(tmp_path, **pins)


def _timeout(root, resumed, damage=None):
    """Legacy state_trajectory appends a segment only *after* reading a result."""
    def interrupt(result, execution, artifacts):
        plan = result['plan']
        spec = plan['scenarios'][0]
        plan.update(paths=dict(config=str(root / 'config.json')))
        plan['job'].update(fit=dict(backend='state'), scenarios=[dict(id='high')])
        plan.pop('context_sha256')
        plan['context_sha256'] = native.digest(plan)
        row = result['search']['history'][0]
        design = 'candidate-001/design-nominal.json'
        artifacts[design] = {}
        row.update(candidate=1, configurations={'nominal': dict(design=design)})
        unit = row['units'][0]
        unit.update(configuration='nominal', status='partial')
        unit['segments'].pop()
        del artifacts['candidate-001/experiment-high-1/result.json']
        if resumed:
            unit['output'] = unit['segments'][0]['output'] = 'candidate-001/experiment-high'
            artifacts[unit['output'] + '/result.json'] = artifacts.pop('candidate-001/experiment-high-0/result.json')
        else:
            del unit['output'], unit['segments'], artifacts['candidate-001/experiment-high-0/result.json']
            execution['children'].pop()
            (root / 'child-0004.log').unlink()
            for counts in (result['counters'], result['counters']['reserved']):
                counts.update(steps_charged=4, trajectories=1, children=3)
        before = result['counters']['accepted_steps'] = 4 if resumed else 0
        request = played_search.instantiate(spec['template'], plan['paths']['config'],
                                            root / design, root / unit['fit'] / 'model.json')
        source = root / 'candidate-001/plan-high.json'
        source.parent.mkdir()
        native.write_json(source, request)
        folder = 'candidate-001/experiment-high' + ('-resume-001' if resumed else '')
        rp = dict(request=request, output=str(root / folder), accepted_before=before, steps_this_run=4,
                  request_source=dict(path=str(source), sha256=native.file_sha256(source)))
        receipt = execution['children'][-1]
        receipt.update(exit_code=-15, timeout_or_error='child_timeout',
                       input_bytes=sum(map(len, played_search._input_chunks(dict(plan=rp)))))
        if damage == 'quota':
            rp['steps_this_run'] = 3
        if damage == 'source':
            rp['request_source']['sha256'] = '0' * 64
        if damage == 'receipt':
            receipt['input_bytes'] += 1
        if damage != 'missing':
            artifacts[folder + '/plan.json'] = rp

    return _bundle(root, 'resume', interrupt)


@pytest.mark.parametrize('resumed', [False, True])
def test_legacy_timeout_without_appended_segment(tmp_path, resumed):
    pins = _timeout(tmp_path, resumed)
    assert campaign_usage.read_usage(tmp_path, **pins) == dict(
        fits=1, trajectories=2 if resumed else 1, steps_charged=8 if resumed else 4,
        accepted_steps=4 if resumed else 0)


@pytest.mark.parametrize('damage', ['missing', 'quota', 'source', 'receipt'])
def test_unmatched_trajectory_is_not_a_timeout(tmp_path, damage):
    pins = _timeout(tmp_path, False, damage)
    with pytest.raises(ValueError):
        campaign_usage.read_usage(tmp_path, **pins)


@pytest.mark.parametrize('mode, status', [
    ('rejected', 'fit_rejected'), ('rejected', 'fit_reader_unconfirmed'),
    ('partial', 'partial'), ('cached', 'complete'),
])
def test_reserved_fit_is_not_launched_work(tmp_path, mode, status):
    def interrupted(result, execution, artifacts):
        receipt = execution['children'][1]
        receipt.update(launched=False, exit_code=None, timeout_or_error='child_timeout')
        counts = result['counters']
        counts.update(fits=0, children=counts['children'] - 1)
        result['search']['history'][0]['units'][0]['status'] = status

    pins = _bundle(tmp_path, mode, interrupted)
    if status == 'fit_rejected':
        assert campaign_usage.read_usage(tmp_path, **pins) == dict(
            fits=0, trajectories=0, steps_charged=0, accepted_steps=0)
    else:
        with pytest.raises(ValueError, match='ajustement'):
            campaign_usage.read_usage(tmp_path, **pins)
