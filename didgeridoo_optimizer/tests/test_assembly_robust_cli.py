"""Real terminal receipts and CLI lifecycle on inexpensive finite assemblies."""
import hashlib
import json
import shutil
import subprocess
import sys

import yaml

from didgeridoo_optimizer.tests.test_assembly_robust import AP, inputs


def cli(*args, expected=0):
    proc = subprocess.run([sys.executable, '-B', '-m', 'tools.assembly_robust', *map(str, args)],
                          text=True, capture_output=True, timeout=40)
    assert proc.returncode == expected, (proc.stdout[-1200:], proc.stderr[-1200:])
    if '--text' in args:
        return proc.stdout
    result = json.loads(proc.stdout)
    assert result['ok'] is (expected == 0)
    return result


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(tmp_path, played=False):
    jobs = tmp_path/'jobs'
    options = inputs()
    source = AP/'fixed_request.yaml' if played else options['request']
    req = yaml.safe_load(source.read_text())
    # +/-2 mm around 1.2 m. The centre has +1.604... mm of nominal offset.
    criterion = req['projections'][0]['request']['criteria'][0]
    criterion['bounds'] = [dict(value=v, unit='cm') for v in (119.8, 120.2)]
    options['request'] = tmp_path/'request.json'
    options['request'].write_text(json.dumps(req))
    args = [arg for k, v in options.items() for arg in ('--'+k, v)]
    prepared = cli('prepare', *args, '--output-dir', jobs)
    assert prepared['projections'] == 9
    return jobs, tmp_path/'results', req


def test_resume_select_export_and_reverify(tmp_path):
    jobs, results, original = prepare(tmp_path)
    assert cli('check', '--prepared', jobs)['status'] == 'checked'
    run = ['run', '--prepared', jobs, '--output-dir', results]
    read_args = ['--prepared', jobs, '--result-dir', results]
    export = ['export', *read_args, '--output-dir', tmp_path/'chosen', '--candidate']
    partial = cli(*run, '--limit', 1, expected=1)
    assert partial['confirmed'] == 1 and partial['remaining'] == 2
    assert partial['decision']['execution_complete'] is False
    assert partial == cli('report', *read_args, expected=1)
    assert 'Provisoire' in cli('report', *read_args, '--text', expected=1)
    assert cli(*export, 'candidate_001', expected=2)['status'] == 'refused'
    first = results/'trial-001/execution.completed.json'
    old = (digest(first), first.stat().st_ino, first.stat().st_mtime_ns)
    assert cli(*run, expected=2)['status'] == 'refused'
    final = cli(*run, '--resume')
    assert final['confirmed'] == 3 and not final['remaining']
    assert old == (digest(first), first.stat().st_ino, first.stat().st_mtime_ns)
    assert final == cli(*run, '--resume')
    assert final == cli('report', *read_args)
    text = cli('report', *read_args, '--text')
    assert all(term in text for term in ('candidate_002', 'désormais respecté', 'nouvel échec'))
    decision = final['decision']
    assert decision['passive_best'] == decision['witnesses'] == ['candidate_002']
    assert [r['nominal_status'] for r in decision['candidates']] == ['satisfied', 'satisfied', 'violated']
    assert [r['passive_status'] for r in decision['candidates']] == ['violated', 'satisfied', 'violated']
    assert not decision['physical_validation'] and not decision['continuous_robustness_certified']
    changes = final['comparisons'][1]['changes']
    assert len(changes) == 1 and changes[0]['scenario'] == 'axis1_plus'
    assert changes[0]['after']['status'] == 'satisfied'
    for name in ('candidate_001', 'candidate_003', '../trial-002'):
        assert cli(*export, name, expected=2)['status'] == 'refused'
    folder = tmp_path/'chosen'
    assert not folder.exists()
    assert cli(*export, 'candidate_002')['status'] == 'exported'
    assert read(folder/'original_request.json') == original
    frozen = read(folder/'request.json')
    assert frozen['variables'] == [] and frozen['projections'] == original['projections']
    assert read(folder/'assembly.json') == read(jobs/'trial-002/assembly.json')
    metadata = read(folder/'selection.json')
    assert metadata['candidate']['id'] == 'candidate_002'
    assert metadata['decision']['status'] == 'satisfied'
    for name, value in metadata['files'].items():
        assert value == digest(folder/name)
    assert cli(*export, 'candidate_002', expected=2)['status'] == 'refused'
    first.write_bytes(b'{}')
    assert cli('report', *read_args, expected=2)['status'] == 'refused'
    assert cli(*run, '--resume', expected=2)['status'] == 'refused'


def test_unresolved_play_cannot_be_a_global_witness(tmp_path):
    jobs, root, original = prepare(tmp_path, played=True)
    args = ['--prepared', jobs, '--result-dir', root]
    result = cli('run', '--prepared', jobs, '--output-dir', root)
    decision = result['decision']
    assert decision['passive_best'] == ['candidate_002']
    assert decision['witnesses'] == [] and not decision['request_fully_covered']
    assert result['comparisons'][1]['hard_criteria']['nominal']['unknown'] > 0
    chosen = tmp_path/'selected'
    cli('export', *args, '--candidate', 'candidate_002', '--output-dir', chosen)
    assert read(chosen/'request.json')['projections'] == original['projections']
    assert read(chosen/'selection.json')['decision']['status'] == 'unresolved'
    other = tmp_path/'mismatch'
    shutil.copytree(root, other)
    (other/'search.json').write_bytes(b'{}')
    assert cli('report', '--prepared', jobs, '--result-dir', other, expected=2)['status'] == 'refused'
    (root/'trial-002').rename(tmp_path/'old')
    shutil.copytree(root/'trial-001', root/'trial-002')
    assert cli('report', *args, expected=2)['status'] == 'refused'


def test_new_grid_may_overturn_the_choice_without_rewriting_history(tmp_path):
    from didgeridoo_optimizer.pipeline import assembly_tolerances, tolerance_audit
    from didgeridoo_optimizer.tests.test_assembly_robust import FIXED

    jobs, results, original = prepare(tmp_path)
    cli('run', '--prepared', jobs, '--output-dir', results)
    choice = ['--prepared', jobs, '--result-dir', results, '--candidate', 'candidate_002']
    folder = tmp_path/'frozen'
    cli('export', *choice, '--output-dir', folder)
    verify = ['verify', *choice, '--export-dir', folder]
    first = cli(*verify)
    assert first['status'] == 'verified' and 'additional' not in first
    assert first['decision']['passive_best'] == ['candidate_002']
    tol = yaml.safe_load((AP/'fixed_tolerances.yaml').read_text())
    tol['uncertainties'][0]['delta'] = dict(value=.3, unit='cm')
    extra = tmp_path/'extra.json'
    extra.write_text(json.dumps(tol))
    prep, out = tmp_path/'extra', tmp_path/'audit'
    opts = [FIXED/'config.yaml', folder/'assembly.json', folder/'original_request.json', extra]
    assembly_tolerances.prepare_tolerance(*opts, output_dir=prep)
    assert tolerance_audit.run(prep/'job.json', out)['ok']
    assert cli(*verify, '--audit-prepared', prep, expected=2)['status'] == 'refused'
    more = [*verify, '--audit-prepared', prep, '--audit-result-dir', out]
    report = cli(*more)
    assert report['decision'] == first['decision']
    audit = report['additional']
    assert audit['new_scenarios'] == ['axis1_minus', 'axis1_plus']
    assert audit['repeated_scenarios'] == ['nominal']
    assert audit['decision']['passive_best'] == []
    assert audit['decision']['candidates'][0]['status'] == 'violated'
    assert len(audit['decision']['candidates'][0]['counterexamples']) == 2
    alternative = tmp_path/'elsewhere'
    shutil.copytree(folder, alternative)
    other = ['verify', *choice, '--export-dir', alternative]
    assert cli(*other, '--audit-prepared', prep, '--audit-result-dir', out, expected=2)['status'] == 'refused'
    assert read(folder/'original_request.json') == original
    (folder/'selection.json').write_text('{}')
    assert cli(*verify, expected=2)['status'] == 'refused'
