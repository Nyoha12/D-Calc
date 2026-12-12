"""Owned CLI supervision, with a real statically screened candidate and no fitting."""
import json
import subprocess
import sys

from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.tests.test_assembly_play import FIXED, PLANS, read, save


def invoke(*args, module='tools.assembly_play', code=0):
    run = subprocess.run([sys.executable, '-B', '-m', module, *map(str, args)],
                         cwd=PLANS.parents[2], capture_output=True, text=True, timeout=40)
    assert run.returncode == code, run.stdout[-1200:] + run.stderr[-1200:]
    return run.stdout.strip() if '--text' in args else json.loads(run.stdout)


def fixed_job(tmp_path):
    spec = read_request(PLANS / 'fixed.yaml')[0]
    spec['scenarios'][0]['template'] = 'control.json'
    save(tmp_path / 'control.json', read_request(PLANS / 'control.yaml')[0])
    spec['budgets']['candidates'] = 1
    spec['bindings'] = [dict(id='solo', projection='nominal', criterion='explicit',
                             scenario='essai', windows=['early'])]
    request = read_request(FIXED / 'assembly_request.yaml')[0]
    criteria = request['projections'][0]['request']['criteria']
    criteria[0].pop('bounds')
    criteria[0]['target'] = dict(value=118., unit='cm')
    criteria.append(dict(id='explicit', observable='played_frequency', level='played',
                         target=dict(value=125, unit='Hz'), tolerance=dict(value=10, unit='cent'),
                         role='hard', unit='Hz', scope={}))
    return ['--config', FIXED / 'config.yaml', '--assembly', FIXED / 'assembly.yaml',
            '--request', save(tmp_path / 'request.json', request),
            '--program', save(tmp_path / 'program.json', spec)]


def test_one_frozen_candidate_closed_and_read_without_inventing_a_toot(tmp_path):
    args = fixed_job(tmp_path)
    program = read(tmp_path / 'program.json')
    program['mode'] = 'selected'
    save(tmp_path / 'program.json', program)
    request = read(tmp_path / 'request.json')
    request['variables'] = []
    save(tmp_path / 'request.json', request)
    selected, folder, out = [tmp_path / d for d in ('selection', 'prep', 'out')]
    invoke(*args[:6], '--output-dir', selected, module='tools.assembly_path')
    prepare = ['prepare', *args, '--selected-dir', selected, '--output-dir', folder]
    assert invoke(*prepare, '--dry-run')['status'] == 'preview' and not folder.exists()
    status = invoke(*prepare)
    assert status['selection'] and not status['variables']
    assert 'figée' in invoke('check', '--prepared', folder, '--text')
    assert invoke(*prepare, code=2)['status'] == 'refused'
    assert not invoke('run', '--prepared', folder, '--output-dir', folder / 'nested', code=2)['ok']
    native = invoke('run', '--prepared', folder, '--output-dir', out)
    assert native['ok'] and not native['native']['conforming'] and native['program_conforming'] is None
    assert read(out / 'result.json')['counters']['fits'] == 0
    report = ['report', '--prepared', folder, '--result-dir', out]
    summary = invoke(*report)
    assert summary['ok'] and not summary['program_conforming'] and not summary['program_witnesses']
    assert len(summary['candidates']) == 1
    candidate = summary['candidates'][0]
    assert candidate['verified_scenarios'] == [] and not candidate['program_conforming']
    assert candidate['criteria'][0]['status'] == 'violated'
    row = next(x for x in candidate['criteria'] if x['id'] == 'solo')
    assert row['status'] == 'not_evaluated' and row['value_si'] is None
    assert 'Aucun candidat confirmé' in invoke(*report, '--text')
    copy = tmp_path / 'another'
    invoke(*prepare[:-1], copy)
    assert invoke('report', '--prepared', copy, '--result-dir', out, code=2)['status'] == 'refused'
    (out / 'execution.completed.json').write_text('{}')
    assert invoke(*report, code=2)['status'] == 'refused'
    (selected / 'result.json').write_text('{}')
    assert invoke('check', '--prepared', folder, code=2)['status'] == 'refused'


def test_copied_cli_cannot_claim_project_provenance(tmp_path):
    cli = PLANS.parents[2] / 'tools/assembly_play.py'
    other = tmp_path / 'moved.py'
    other.write_bytes(cli.read_bytes())
    # Import the real package while executing a foreign copy of the entry point.
    script = "import runpy,sys; runpy.run_path(sys.argv.pop(1), run_name='__main__')"
    run = subprocess.run([sys.executable, '-B', '-c', script, str(other), 'prepare',
                          *map(str, fixed_job(tmp_path)), '--dry-run'],
                         cwd=PLANS.parents[2], capture_output=True, text=True, timeout=30)
    assert run.returncode == 2 and 'copié' in json.loads(run.stdout)['error']


def test_cli_no_side_effect_on_invalid_source_or_mode(tmp_path):
    args = fixed_job(tmp_path)
    out = tmp_path / 'untouched'
    assert invoke('prepare', *args, '--dry-run')['mode'] == 'search'
    assert not invoke('prepare', *args, code=2)['ok']
    assert not invoke('prepare', *args, '--selected-dir', tmp_path,
                      '--output-dir', out, code=2)['ok']
    assert not out.exists()
    program = tmp_path / 'program.json'
    program.write_text('{"schema":"dcalc.assembly_play.v1",' + program.read_text()[1:])
    assert not invoke('prepare', *args, '--output-dir', out, code=2)['ok']
    assert not out.exists()
