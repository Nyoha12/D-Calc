"""Native passive receipts and programmes, synthetic windows behind the acquisition boundary."""
import math
from pathlib import Path

import pytest

from didgeridoo_optimizer.geometry.assemblies import exact_quantity
from didgeridoo_optimizer.pipeline import assembly_play_grid as grid, assembly_comparison as nominal
from didgeridoo_optimizer.pipeline import played_search
from didgeridoo_optimizer.tests.test_assembly_robust_cli import read
from didgeridoo_optimizer.tests.test_comparison_workflow import passive, _scalar_study


KEY = 'candidate_002'
CENTER, SHORT, LONG = 'nominal', 'axis1_minus', 'axis1_plus'


def compare_at(tmp):
    prepared = tmp / 'comparison'
    report = nominal.prepare(**passive(tmp), output_dir=prepared)
    assert report['decision']['admitted'] == ['candidate_001', KEY]
    return prepared, report


@pytest.fixture(scope='module')
def ready(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('pressure-grid')
    prepared, source = compare_at(tmp)
    folder = tmp / 'pressures'
    summary = grid.prepare(prepared, KEY, output_dir=folder)
    return prepared, source, folder, summary


def test_reuse_nominal_without_moving_another_setting(ready):
    prepared, source, folder, summary = ready
    assert summary == dict(grid.check(folder), status='prepared')
    assert summary['jobs'][CENTER] == source['jobs'][KEY]
    assert list(summary['jobs']) == summary['decision']['pending'] == [CENTER, SHORT, LONG]
    assert summary['decision']['status'] == 'unexamined'
    assert not summary['decision']['witness_on_tested_grid']
    assert summary['budget']['remaining'] == summary['budget']['at_maximum'] == dict(
        candidates=3, scenarios=6, fits_no_cache=3, trajectories=6, steps=216000)
    assert summary['protocol_sha256'] == source['budget']['protocol_sha256']
    assert summary['variation']['windows'] == []
    jobs = {k: Path(v) for k, v in summary['jobs'].items()}
    reference = jobs[CENTER]
    original = read(reference / 'assembly.json')
    stock = original['pieces']['body']['segments'][0]['length']
    for point, expected in ((SHORT, -1), (LONG, 1)):
        job = jobs[point]
        shifted = read(job / 'assembly.json')
        bore = shifted['pieces']['body']['segments'][0]
        change = exact_quantity(bore['length'], 'length')[0] - exact_quantity(stock, 'length')[0]
        assert change * 1000 == expected
        bore['length'] = stock
        assert shifted == original
        for filename in ('original_request.json', 'static_request.json', 'scenario_1.json', 'scenario_2.json'):
            assert (job / filename).read_bytes() == (reference / filename).read_bytes()
    assert not summary['physical_validation'] and not summary['continuous_robustness_certified']


def _samples(state, point, early, late):
    job = state['entries'][point]['job']
    plan, links = grid.play._checked(job)
    return _scalar_study(plan, links, early, late)


def test_one_failing_offset_is_decisive_even_before_the_last_result(ready):
    _, _, folder, _ = ready
    state = grid._checked(folder)
    center = _samples(state, CENTER, 70., 70.)
    bad = _samples(state, LONG, 70., 70.3)
    good = _samples(state, SHORT, 70.1, 70.1)
    partial = grid._summary(state, 'report', {CENTER: center})
    assert partial['decision']['nominal_status'] == 'satisfied'
    assert partial['decision']['status'] == 'partial'
    assert partial['budget']['remaining']['steps'] == 144000
    assert partial['budget']['remaining']['trajectories'] == 4
    no_center = grid._summary(state, 'report', {LONG: bad})
    assert no_center['decision']['status'] == 'violated'
    assert no_center['decision']['pending'] == [CENTER, SHORT]
    assert all(w['compared'] == 0 for w in no_center['variation']['windows'])
    complete = grid._summary(state, 'report', {LONG: bad, SHORT: good, CENTER: center})
    verdict = complete['decision']
    assert verdict['status'] == 'violated' and not verdict['witness_on_tested_grid']
    assert [r['status'] for r in verdict['rows']] == ['satisfied', 'satisfied', 'violated']
    assert all(n == 0 for n in complete['budget']['remaining'].values())
    late, = [w for w in complete['variation']['windows'] if w['binding'] == 'nominal' and w['window'] == 'late']
    assert late['compared'] == 2 and late['maximum']['ids'] == [LONG]
    assert late['maximum']['delta_cents'] == pytest.approx(1200 * math.log2(70.3 / 70))
    assert late['minimum']['delta_hz'] == pytest.approx(.1)
    assert LONG in grid.render(complete)
    ok = _samples(state, LONG, 70., 70.15)
    all_points = grid._summary(state, 'report', {LONG: ok, CENTER: center, SHORT: good})
    assert all_points['decision']['witness_on_tested_grid']
    assert not all_points['physical_validation'] and not all_points['continuous_robustness_certified']
    with pytest.raises(ValueError, match='autre point'):
        grid._summary(state, 'report', {SHORT: bad, LONG: good})


def test_launch_is_single_explicit_and_frozen(ready, tmp_path, monkeypatch):
    _, _, folder, summary = ready
    calls = []

    def launch(job, output):
        assert isinstance(job, played_search.CheckedJob)
        plan = played_search.preflight(job)
        calls.append(plan['job_source']['path'])
        return dict(ok=False, status='partial', output=str(output))

    monkeypatch.setattr(played_search, 'run', launch)
    with pytest.raises(ValueError):
        grid.run(folder, SHORT, folder / 'output')
    assert calls == []
    result = grid.run(folder, SHORT, tmp_path / 'one')
    assert result['status'] == 'partial' and result['study_conforming'] is None
    assert 'Point à examiner' in grid.render(result) and 'avec report' not in grid.render(result)
    assert calls == [str(Path(summary['jobs'][SHORT]) / 'job.json')]


@pytest.mark.parametrize('point,filename', [
    (CENTER, 'links.json'), (LONG, 'assembly.json'), (LONG, 'scenario_1.json'),
    (LONG, 'job.json'), (None, 'grid.json')])
def test_corrupt_other_point_prevents_launch(ready, point, filename, tmp_path, monkeypatch):
    _, _, folder, summary = ready
    monkeypatch.setattr(played_search, 'run', lambda *args: pytest.fail('unexpected trajectory'))
    path = (Path(summary['jobs'][point]) if point else folder) / filename
    original = path.read_bytes()
    try:
        path.write_bytes(original + b'\n')
        with pytest.raises(ValueError):
            grid.run(folder, SHORT, tmp_path / 'never')
        assert not (tmp_path / 'never').exists()
    finally:
        path.write_bytes(original)


def test_unauthenticated_incomplete_and_duplicate_inputs_cannot_populate_points(ready, tmp_path):
    prepared, _, folder, _ = ready
    for supplies in ([(CENTER, tmp_path), (CENTER, folder)], [(LONG, tmp_path), (SHORT, tmp_path)],
                     [(LONG, tmp_path)], [('other', folder)]):
        with pytest.raises((ValueError, OSError)):
            grid.report(folder, results=supplies)
    with pytest.raises(ValueError):
        grid.prepare(prepared, 'candidate_003', output_dir=tmp_path / 'rejected')
    assert not (tmp_path / 'rejected').exists()
