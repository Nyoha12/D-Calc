"""Separate attempted work from acquired studies, including across a later success."""
import json
from pathlib import Path

import pytest

from didgeridoo_optimizer.pipeline import assembly_campaign as flow
from didgeridoo_optimizer.tests.test_play_grid_workflow import (
    ready, KEY, CENTER, SHORT, LONG, _samples,
)


FIRST = 'candidate_001'


def _run(tmp_path, name, marker):
    root = tmp_path / name
    root.mkdir()
    (root / 'execution.completed.json').write_text(marker)
    return root


def _partial():
    scenario = dict(scenario='essai', configuration='nominal', reason='fit_rejected', windows=[])
    candidate = dict(candidate=1, alternative='nominal', scenarios=[scenario], reported_stop_reason=None)
    return dict(schema='dcalc.assembly_attempts.v1', ok=False, status='partial', closure_confirmed=True,
                diagnostic_only=True, physical_validation=False, candidates=[candidate], context_sha256='a'*64)


def test_partial_history_survives_later_result_and_preserves_receipts(ready, tmp_path, monkeypatch):
    folder, source, grid, _ = ready
    opts = dict(comparison=folder, grids=[(KEY, grid)])
    view = flow._prepare_view(flow.campaign_inputs.resolve(**opts))
    # Keep one real prepared comparison. Replace only expensive repeated setup and acquisition.
    monkeypatch.setattr(flow, '_prepare_view', lambda inputs: view)
    monkeypatch.setattr(flow.played_search, 'run', lambda *_: pytest.fail('unexpected trajectory'))
    old, retry, success = [_run(tmp_path, name, name) for name in ('first', 'retry', 'done')]
    job = Path(source['jobs'][FIRST])
    diag = _partial()

    def attempt(prepared, root):
        assert prepared == job and root in (old, retry)
        return diag

    def usage(root, *, context_sha256, execution_sha256, status, seen=None):
        assert execution_sha256 == flow._closure(root)
        if root == success:
            assert status == 'complete'
            return dict(fits=1, trajectories=2, steps_charged=72000, accepted_steps=72000)
        assert status == 'partial' and context_sha256 == diag['context_sha256']
        return dict(fits=1, trajectories=0, steps_charged=0, accepted_steps=0)

    monkeypatch.setattr(flow.study, 'read_attempted_program', attempt)
    monkeypatch.setattr(flow.campaign_usage, 'read_usage', usage)
    monkeypatch.setattr(flow.study, 'read_study', lambda *_: pytest.fail('unexpected study'))
    initial = flow.report(**opts)
    failed = [(FIRST, CENTER, old), (FIRST, CENTER, retry)]
    caps = dict(points=3, fits=3)
    current = flow.report(**opts, attempts=failed, caps=caps, policy='stop_on_violation')
    assert current['decision'] == initial['decision'] and not current['evidence']
    assert current['usage']['total'] == current['usage']['partial'] == dict(
        runs=2, fits=2, trajectories=0, steps_charged=0, accepted_steps=0)
    assert current['budget']['remaining'] == initial['budget']['remaining']
    assert current['budget']['held']['candidates'] == 1
    assert current['budget']['window']['within']['candidates'] == 1
    assert current['budget']['window']['examined']['candidates'] == 0
    assert current['next_action']['candidate'] == KEY
    assert all(v['diagnostic'] == diag for v in current['attempts'])
    text = flow.render(current)
    assert 'refusé' in text and '--retry-attempts' in text and str(old) not in text
    assert flow.report(**opts, attempts=failed, caps=dict(fits=2))['next_action'] is None
    again = flow.report(**opts, attempts=failed, caps=caps, retry_attempts=True)
    assert again['next_action'] == initial['next_action']
    assert again['usage'] == current['usage'] and again['budget']['held']['candidates'] == 0
    assert again['budget']['window']['within']['candidates'] == 1
    samples = _samples(view['variants'][FIRST], CENTER, 70., 70.)
    monkeypatch.setattr(flow.study, 'read_study', lambda *_: samples)
    inventory = tmp_path / 'archive.json'
    inventory.write_text(json.dumps(dict(schema='dcalc.assembly_campaign.v1', comparison=str(folder),
        grids=[dict(candidate=KEY, prepared=str(grid))],
        attempts=[dict(candidate=k, point=p, directory=root.name) for k, p, root in failed],
        results=[dict(candidate=FIRST, point=CENTER, directory=success.name)])))
    report = flow.report(inventory=inventory, caps=caps)
    assert report['decision'] == flow.report(**opts, results=[(FIRST, CENTER, success)])['decision']
    assert len(report['attempts']) == 2 and list(report['evidence']) == [FIRST]
    assert report['usage']['total'] == dict(runs=3, fits=3, trajectories=2,
                                            steps_charged=72000, accepted_steps=72000)
    assert report['budget']['held']['candidates'] == 0
    assert report['budget']['remaining']['candidates'] == 5 and report['next_action'] is None
    (retry / 'execution.completed.json').write_text('first')
    with pytest.raises(ValueError, match='répétée'):
        flow.report(**opts, attempts=failed)
    with pytest.raises(ValueError, match='Clôture'):
        flow._verify(view, flow.campaign_inputs.resolve(inventory=inventory),
                     report['evidence'], report['attempts'])


def test_no_fallback_or_unconfirmed_costs(tmp_path, monkeypatch):
    root = _run(tmp_path, 'run', '{}')
    view = dict(variants={KEY: dict(entries={SHORT: dict(job='expected')})},
                receipt=dict(paths=dict(study='study')))
    inputs = dict(results={}, attempts={KEY: {SHORT: [root]}})
    monkeypatch.setattr(flow.campaign_usage, 'read_usage', lambda *a, **k: pytest.fail('unconfirmed costs'))
    monkeypatch.setattr(flow.study, 'read_attempted_program', lambda *a: dict(
        _partial(), closure_confirmed=False, status='unconfirmed'))
    with pytest.raises(ValueError, match='confirmée'):
        flow._read(view, inputs)

    def rejected(*args):
        raise ValueError('study failed')

    monkeypatch.setattr(flow.study, 'read_study', rejected)
    monkeypatch.setattr(flow.study, 'read_attempted_program', lambda *_: pytest.fail('unexpected fallback'))
    with pytest.raises(ValueError, match='study failed'):
        flow._read(view, dict(results={KEY: {SHORT: root}}))


def test_grid_attempts_use_the_selected_job_and_do_not_create_evidence(tmp_path, monkeypatch):
    view = dict(variants={KEY: dict(entries={CENTER: dict(job='nominal'), LONG: dict(job='offset')})})
    root = _run(tmp_path, 'run', 'closure')
    calls = []

    def diagnostic(job, directory):
        calls.append((job, directory))
        return _partial()

    monkeypatch.setattr(flow.study, 'read_attempted_program', diagnostic)
    monkeypatch.setattr(flow.campaign_usage, 'read_usage', lambda *a, **k: dict(
        fits=1, trajectories=1, steps_charged=36000, accepted_steps=0))
    studies, evidence, attempts = flow._read(view, dict(results={}, attempts={KEY: {LONG: [root]}}))
    assert not studies and not evidence and calls == [('offset', root)]
    assert attempts[0]['point'] == LONG and attempts[0]['usage']['accepted_steps'] == 0
    assert flow._usage(evidence, attempts)['total']['steps_charged'] == 36000
