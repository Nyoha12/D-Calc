"""Native declarations and checked passive closures. Synthetic window data stay in memory."""
from copy import deepcopy
from pathlib import Path

import pytest

from didgeridoo_optimizer.pipeline import assembly_campaign as flow
from didgeridoo_optimizer.tests.test_play_grid_workflow import (
    KEY, CENTER, SHORT, LONG, compare_at, ready, _samples,
)


FIRST, REJECTED = 'candidate_001', 'candidate_003'
POINTS = [CENTER, SHORT, LONG]


def test_common_protocol_and_one_remaining_witness(tmp_path, monkeypatch):
    folder, source = compare_at(tmp_path)
    prepared = []
    for key in (KEY, FIRST):
        target = tmp_path / key
        flow.grid.prepare(folder, key, output_dir=target)
        prepared.append((key, target))
    monkeypatch.setattr(flow.played_search, 'run', lambda *_: pytest.fail('unexpected trajectory'))
    inputs = flow.campaign_inputs.resolve(comparison=folder, grids=prepared)
    view = flow._prepare_view(inputs)
    assert list(view['variants']) == [FIRST, KEY]
    for key, variant in view['variants'].items():
        assert variant['entries'][CENTER]['job'] == Path(source['jobs'][key])
    assert view['data']['decision']['passive_best'] == [KEY]
    variants = view['variants']
    readings = {key: {CENTER: _samples(variant, CENTER, 70., 70.)} for key, variant in variants.items()}
    readings[KEY][LONG] = _samples(variants[KEY], LONG, 70., 70.3)
    complete = flow._summary(view, readings, 'complete')
    focused = flow._summary(view, readings, 'stop_on_violation')
    assert focused['decision'] == complete['decision']
    assert complete['decision']['witnesses_nominal_play_and_passive_grid'] == [FIRST, KEY]
    assert not complete['decision']['witnesses_on_tested_grid']
    assert complete['budget']['remaining'] == complete['budget']['planned']
    assert complete['budget']['remaining']['steps'] == 216000
    assert focused['budget']['planned']['steps'] == 144000
    assert focused['budget']['deferred']['trajectories'] == 2
    assert focused['budget']['remaining'] == complete['budget']['remaining']
    assert [(v['candidate'], v['point']) for v in complete['budget']['queue']] == [
        (FIRST, SHORT), (KEY, SHORT), (FIRST, LONG)]
    assert complete['next_action']['arguments'] == ['--prepared', str(tmp_path / FIRST), '--point', SHORT]
    # The cap includes the two nominal studies and the supplied long offset.
    paused = flow._summary(view, readings, 'complete', order='focus', caps={'steps': 287999})
    assert paused['decision'] == complete['decision']
    assert paused['budget']['window']['within']['candidates'] == 0
    assert paused['budget']['remaining'] == complete['budget']['remaining']
    assert paused['next_action'] is None
    assert 'Aucun point supplémentaire' in flow.render(paused)
    assert 'Prochain point' not in flow.render(paused)
    planned = flow._summary(view, readings, 'complete', order='focus', caps={'steps': 360000})
    assert planned['decision'] == complete['decision']
    assert planned['budget']['window']['by_order']['focus']['finished'] == [FIRST]
    assert planned['budget']['window']['by_order']['interleaved']['finished'] == [KEY]
    assert planned['next_action'] == complete['next_action']
    assert [r['candidate'] for r in planned['budget']['queue']] == [FIRST, FIRST, KEY]
    for point in (LONG, SHORT):
        readings[FIRST][point] = _samples(variants[FIRST], point, 70., 70.05)
    result = flow._summary(view, readings, 'stop_on_violation')
    assert result['decision']['witnesses_on_tested_grid'] == [FIRST]
    assert result['next_action'] is None and result['budget']['remaining']['candidates'] == 1
    assert result['budget']['deferred'] == result['budget']['remaining']
    assert flow._summary(view, readings, 'complete')['next_action']['candidate'] == KEY
    assert [r['id'] for r in result['decision']['candidates']] == [FIRST, KEY, REJECTED]
    assert all(not result[k] for k in ('physical_validation', 'continuous_robustness_certified',
                                       'global_optimum_proven'))
    exhausted = flow._summary(view, readings, 'complete', order='focus', caps={'steps': 360000})
    assert exhausted['decision'] == result['decision'] and exhausted['next_action'] is None
    assert exhausted['budget']['window']['beyond']['candidates'] == 1
    assert FIRST in flow.render(result) and LONG in flow.render(result)
    with pytest.raises(ValueError, match='affectée'):
        flow._summary(view, {FIRST: {CENTER: readings[KEY][CENTER]}}, 'complete')
    with pytest.raises(ValueError, match='affectée'):
        flow._summary(view, {FIRST: {LONG: readings[FIRST][SHORT]}}, 'complete')
    altered = deepcopy(readings)
    altered[KEY][CENTER]['study_sha256'] = '0' * 64
    with pytest.raises(ValueError, match='affectée'):
        flow._summary(view, altered, 'complete')


def test_nominal_reuse_without_grid_and_fresh_closure_check(ready, tmp_path, monkeypatch):
    folder, _, _, _ = ready
    roots = {}
    for key in (KEY, FIRST):
        roots[key] = tmp_path / key
        roots[key].mkdir()
        (roots[key] / 'execution.completed.json').write_text('{}')
    opts = dict(comparison=folder, results=[(key, CENTER, root) for key, root in roots.items()])
    calls = []

    def fixture(job, study, root):
        calls.append(root)
        state = dict(entries={CENTER: dict(job=job)})
        return _samples(state, CENTER, 70., 70.)

    # Exercise the report pipeline behind a controlled acquisition boundary.
    # An empty marker alone is refused by the real reader in the CLI tests.
    monkeypatch.setattr(flow.study, 'read_study', fixture)
    monkeypatch.setattr(flow.campaign_usage, 'read_usage', lambda root, **kwargs: dict(
        fits=1, trajectories=2, steps_charged=72000, accepted_steps=72000))
    result = flow.report(**opts)
    assert calls == [roots[FIRST], roots[KEY]]
    assert result['usage']['complete'] == result['usage']['total'] == dict(
        runs=2, fits=2, trajectories=4, steps_charged=144000, accepted_steps=144000)
    assert result['usage']['partial']['runs'] == 0 and result['attempts'] == []
    assert result['evidence'][KEY][CENTER]['path'] == str(roots[KEY])
    assert result['budget']['remaining']['steps'] == 288000
    assert result['next_action']['operation'] == 'prepare'
    assert result['next_action']['arguments'] == ['--comparison', str(folder), '--candidate', FIRST]
    assert not result['decision']['witnesses_on_tested_grid']
    assert not result['grids']
    assert result['decision']['witnesses_nominal_play_and_passive_grid'] == [FIRST, KEY]
    inputs = flow.campaign_inputs.resolve(**opts)
    view = flow._prepare_view(inputs)
    (roots[FIRST] / 'execution.completed.json').write_text('{}\n')
    with pytest.raises(ValueError, match='Clôture'):
        flow._verify(view, inputs, result['evidence'])


def test_wrong_grid_and_unprepared_offset_refused(ready, tmp_path, monkeypatch):
    folder, _, grid, _ = ready
    monkeypatch.setattr(flow.study, 'read_study', lambda *_: pytest.fail('unexpected read'))
    with pytest.raises(ValueError):
        flow.report(comparison=folder, grids=[(FIRST, grid)])
    with pytest.raises(ValueError, match='non admise'):
        flow.report(comparison=folder, grids=[(REJECTED, grid)])
    with pytest.raises(ValueError, match='manquante'):
        flow.report(comparison=folder, results=[(FIRST, SHORT, tmp_path)])
    with pytest.raises(ValueError, match='non admise'):
        flow.report(comparison=folder, results=[(REJECTED, CENTER, tmp_path)])
