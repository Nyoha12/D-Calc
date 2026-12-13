"""Cross real passive closures, frozen geometry and checked play declarations.

No campaign frequency below is a recorded player trajectory. Synthetic
observations are kept in memory behind the native result reader boundary.
"""
from copy import deepcopy
import json
from pathlib import Path

import pytest
import yaml

from didgeridoo_optimizer.nonlinear.register_target import evaluate_criteria
from didgeridoo_optimizer.optimization import played_search as core, played_witness
from didgeridoo_optimizer.pipeline import assembly_comparison as flow, assembly_play as play
from didgeridoo_optimizer.pipeline import assembly_study as study, played_search
from didgeridoo_optimizer.reporting import assembly_performance as ledger, played_search as native
from didgeridoo_optimizer.tests.test_assembly_robust import AP, inputs
from didgeridoo_optimizer.tests.test_assembly_robust_cli import cli, read


def passive(tmp, bounds=(119.7, 120.3), *, observe=False):
    options = inputs()
    request = yaml.safe_load((AP / 'fixed_request.yaml').read_text())
    criterion = request['projections'][0]['request']['criteria'][0]
    criterion['bounds'] = [dict(value=v, unit='cm') for v in bounds]
    if observe:
        request['projections'][0]['request']['criteria'][1]['role'] = 'observe'
    options['request'] = tmp / 'request.json'
    options['request'].write_text(json.dumps(request))
    paths = [arg for key, value in options.items() for arg in ('--' + key, value)]
    prep, out = tmp / 'audits', tmp / 'results'
    cli('prepare', *paths, '--output-dir', prep)
    result = cli('run', '--prepared', prep, '--output-dir', out)
    assert result['decision']['execution_complete']
    return dict(passive_prepared=prep, passive_results=out,
                program=AP / 'fixed_stable.yaml', study=AP / 'fixed_study.yaml')


@pytest.fixture(scope='module')
def prepared(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('comparison')
    paths = passive(tmp)
    folder = tmp / 'prepared'
    summary = flow.prepare(**paths, output_dir=folder)
    return paths, folder, summary


def test_admit_all_variants_and_replay_every_export(prepared):
    paths, folder, summary = prepared
    assert summary == dict(flow.check(folder), status='prepared')
    decision = summary['decision']
    assert decision['admitted'] == decision['pending'] == ['candidate_001', 'candidate_002']
    assert decision['examined'] == decision['witnesses_nominal_play_and_passive_grid'] == []
    assert [r['status'] for r in decision['candidates']] == ['unexamined', 'unexamined', 'not_admitted']
    assert summary['budget']['remaining'] == summary['budget']['at_maximum'] == dict(
        candidates=2, fits_no_cache=2, scenarios=4, trajectories=4, steps=144000)
    assert list(summary['jobs']) == decision['admitted']
    assert [r['dimensions'][0]['change_mm'] for r in summary['settings']] == pytest.approx([0., -1.6, 1.6])
    assert 'length' in flow.render(summary) and '-1.6 mm' in flow.render(summary)
    requests = []
    for key, path in summary['jobs'].items():
        job = Path(path)
        root = job.parent / 'stock'
        answer = flow.robust.verify(paths['passive_prepared'], paths['passive_results'], key, root)
        assert answer['selected'] == key and answer['decision']['passive_best'] == ['candidate_002']
        assert answer['decision']['witnesses'] == []
        assert (root / 'assembly.json').read_bytes() == (job / 'assembly.json').read_bytes()
        plan, manifest = play._checked(job)
        assert not plan['variables'] and len(plan['alternatives']) == 1
        assert manifest['witness_policy'] == 'study'
        assert (root / 'request.json').read_bytes() == (job / 'original_request.json').read_bytes()
        requests.append(read(root / 'request.json'))
    assert requests[0] == requests[1]
    assert requests[0]['projections'] == read(paths['passive_prepared'].parent / 'request.json')['projections']
    assert 'Aucun ajustement' in flow.render(summary)


def test_one_launch_by_id_only_and_no_unasked_for_calculations(prepared, tmp_path, monkeypatch):
    _, folder, summary = prepared
    calls = []

    def launch(job, output):
        assert isinstance(job, played_search.CheckedJob)
        plan = played_search.preflight(job)
        calls.append(plan['job_source']['path'])
        return dict(ok=False, status='partial', output=str(output))

    monkeypatch.setattr(played_search, 'run', launch)
    assert not flow.report(folder)['evidence']
    for key in ('candidate_003', '../variant_001'):
        with pytest.raises(ValueError):
            flow.run(folder, key, tmp_path / 'unused')
    with pytest.raises(ValueError):
        flow.run(folder, 'candidate_001', folder / 'nested')
    assert not calls and not (folder / 'nested').exists()
    receipt = flow.run(folder, 'candidate_002', tmp_path / 'single')
    assert receipt['study_conforming'] is None and not receipt['ok']
    assert calls == [str(Path(summary['jobs']['candidate_002']) / 'job.json')]


def _scalar_study(plan, manifest, first, last, *, separate_study=None):
    """Real static verification on this stock, synthetic frequency windows only."""
    from didgeridoo_optimizer.optimization.played_budget import estimate_played_budget

    contract, _ = played_search.load_inputs(plan['job_source']['path'])
    stage = dict(plan=plan, values=plan['initial'], alternative='nominal')
    static = played_search.static_unit(stage)
    item = static['configurations']['nominal']
    prefix = 'candidate-001/'
    row = dict(candidate=1, file=prefix + 'candidate.json', alternative='nominal', geometry_valid=True,
               variables_si=plan['initial'], errors=[], assembly_file=prefix + 'assembly.json',
               configurations=dict(nominal=dict(design=prefix + 'design-nominal.json')),
               units=[], units_complete=True, criteria=deepcopy(static['rows']))
    for s in plan['scenarios']:
        target = (first, last) if s['id'] == 'essai' else (70., 70.)
        windows = {key: dict(frequency_hz=hz, pressure_max_pa=2000., activity_rms_pa=200., duration_s=.5)
                   for key, hz in zip(('early', 'late'), target, strict=True)}
        criteria = evaluate_criteria(s['template'], windows)['criteria']
        row['criteria'].extend(core.played_rows(s['template'], criteria, 'nominal', s['id']))
        row['units'].append(dict(scenario=s['id'], configuration='nominal', verified=True))
    row.update(core.verdict(row['criteria'], units_complete=True))
    assert row['conforming']
    trial = core.poll(plan['variables'], plan['initial'], plan['alternatives'], plan['job']['search'],
                      plan['job']['budgets']['candidates'], lambda *args: row,
                      study_check=played_witness.study_check(plan) if not separate_study else None)
    files = {row['file']: row, row['assembly_file']: static['assembly'], prefix + 'static.json': static,
             prefix + 'design-nominal.json': item['design'],
             prefix + 'geometry-nominal.json': {k: v for k, v in item.items() if k != 'design'}}
    candidate = ledger._candidate(contract, plan, manifest['links'], native.summary(row), files.__getitem__)
    report = dict(ok=True, status='complete', candidates=[candidate], witness=1, conforming=True,
                  physical_validation=False, unsupported=[], termination=trial['termination'],
                  request_fully_covered=True, context_sha256=plan['context_sha256'])
    combined = play._combine(report, manifest, plan=plan)
    if separate_study:
        raw, source, _ = study._study(separate_study, plan, manifest)
    else:
        raw, source = manifest['study'], manifest['study_source']
    result = study._evaluate(plan, manifest, combined, raw, source)
    result['progress'] = study.progress(result, estimate_played_budget(plan))
    return result


def test_no_play_witness_from_a_length_alone(tmp_path):
    opts = passive(tmp_path, observe=True)
    spec = yaml.safe_load((AP / 'fixed_repeat.yaml').read_text())
    for item in spec['scenarios']:
        template = yaml.safe_load((AP / item['template']).read_text())
        for criterion in template['criteria']:
            criterion['role'] = 'observe'
        (tmp_path / item['template']).write_text(yaml.safe_dump(template, sort_keys=False))
    study_spec = yaml.safe_load(opts['study'].read_text())
    for group in study_spec['repeats']:
        group['role'] = 'observe'
    opts.update(program=tmp_path / 'program.json', study=tmp_path / 'study.json')
    opts['program'].write_text(json.dumps(spec))
    opts['study'].write_text(json.dumps(study_spec))
    folder = tmp_path / 'prepared'
    summary = flow.prepare(**opts, output_dir=folder)
    data, receipt, plans, _ = flow._checked(folder)
    key = 'candidate_001'
    links = read(Path(summary['jobs'][key]) / 'links.json')
    result = _scalar_study(plans[key], links, None, None, separate_study=opts['study'])
    assert result['study_conforming']
    budget = flow.comparison_budget.estimate(plans, examined=[key])
    report = flow._summary('report', folder, data, receipt, budget, {key: result})
    assert report['decision']['witnesses_nominal_play_and_passive_grid'] == []
    first = report['decision']['candidates'][0]
    assert first['status'] == 'descriptive' and first['nominal_play']['mandatory_play'] is False
    assert 'Jeu en observation seule' in flow.render(report)


def test_passive_best_can_miss_the_played_hold(prepared):
    _, folder, _ = prepared
    data, receipt, plans, _ = flow._checked(folder)
    assert data['decision']['passive_best'] == ['candidate_002']
    one, two = plans
    studies = {}
    locations = flow._locations(folder, receipt)
    for key, last in ((two, 70.3), (one, 70.)):
        studies[key] = _scalar_study(plans[key], read(locations[key] / 'links.json'), 70., last)
        current = [k for k in plans if k in studies]
        budget = flow.comparison_budget.estimate(plans, examined=current)
        result = flow._summary('report', folder, data, receipt, budget, studies)
        assert result['decision']['examined'] == current
        assert result['budget']['remaining']['steps'] == 72000 * (2 - len(current))
        assert not result['physical_validation'] and not result['global_optimum_proven']
        if key == two:
            assert result['decision']['pending'] == [one]
            assert not result['decision']['witnesses_nominal_play_and_passive_grid']
    assert result['decision']['witnesses_nominal_play_and_passive_grid'] == [one]
    assert [r['status'] for r in result['decision']['candidates']] == ['satisfied', 'violated', 'not_admitted']
    assert data['decision']['witnesses'] == []
    assert one in flow.render(result) and two in flow.render(result)
    with pytest.raises(ValueError, match='autre variante'):
        flow._summary('report', folder, data, receipt, budget, {one: studies[two], two: studies[one]})


@pytest.mark.parametrize('name', [
    'variant_002/stock/selection.json', 'variant_002/stock/assembly.json',
    'variant_002/play/scenario_1.json', 'variant_002/play/job.json', 'comparison.json'])
def test_tampering_with_other_variant_blocks_before_launch(prepared, name, tmp_path, monkeypatch):
    _, folder, _ = prepared
    monkeypatch.setattr(played_search, 'run', lambda *args: pytest.fail('unexpected launch'))
    path = folder / name
    original = path.read_bytes()
    try:
        path.write_bytes(original + b'\n')
        with pytest.raises(ValueError):
            flow.run(folder, 'candidate_001', tmp_path / 'unused')
        assert not (tmp_path / 'unused').exists()
    finally:
        path.write_bytes(original)


def test_result_links_are_explicit_and_unique(prepared, tmp_path):
    _, folder, _ = prepared
    one, two = 'candidate_001', 'candidate_002'
    summary = tmp_path / 'summary'
    summary.mkdir()
    (summary / 'result.json').write_text('{}')
    for paths in [[(one, summary), (one, tmp_path)], [(one, summary), (two, summary)],
                  [('candidate_003', summary)], [(one, summary)]]:
        with pytest.raises((OSError, ValueError)):
            flow.report(folder, results=paths)


def test_no_admissible_geometry_has_no_play_budget(tmp_path):
    args = passive(tmp_path, bounds=(119.99, 120.01))
    dest = tmp_path / 'none'
    result = flow.prepare(**args, output_dir=dest)
    assert not result['ok'] and result['status'] == 'no_admissible'
    assert not dest.exists() and not result['jobs'] and result['budget'] is None
    assert result['decision']['admitted'] == result['decision']['pending'] == []
