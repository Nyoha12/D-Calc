"""CLI linkage tests. Only static geometry, no fits or player simulation."""
import pytest

from didgeridoo_optimizer.tests.test_assembly_play import read, save
from didgeridoo_optimizer.tests.test_assembly_play_cli import invoke, fixed_job
from didgeridoo_optimizer.tests.test_assembly_study import load
from tools import assembly_study


def cli(*args, code=0):
    return invoke(*args, module='tools.assembly_study', code=code)


def test_same_selected_stock_two_independent_readers(tmp_path):
    args = fixed_job(tmp_path)
    program = read(tmp_path / 'program.json')
    program['mode'] = 'selected'
    program['bindings'][0]['windows'] = ['early', 'late']
    save(tmp_path / 'program.json', program)
    request = read(tmp_path / 'request.json')
    request['variables'] = []
    save(tmp_path / 'request.json', request)
    selection, folder, out, prepared, audit = [tmp_path / d for d in ('choice', 'prep', 'out', 'tol', 'audit')]
    invoke(*args[:6], '--output-dir', selection, module='tools.assembly_path')
    invoke('prepare', *args, '--selected-dir', selection, '--output-dir', folder)
    spec = load('fixed_study')
    spec['registers'] = [dict(binding='solo', register='toot1')]
    spec['repeats'] = spec['repeats'][:1]
    for point in spec['repeats'][0]['points']:
        point['binding'] = 'solo'
    source = save(tmp_path / 'study.json', spec)
    common = ['--prepared', folder, '--study', source]
    check = cli('check', *common)
    assert check['status'] == 'checked' and check['physical_validation'] is False
    assert 'toot1' in cli('check', *common, '--text')
    counters = invoke('run', '--prepared', folder, '--output-dir', out)['native']['counters']
    assert counters['trajectories'] == counters['fits'] == 0
    common += ['--result-dir', out]
    assert cli('attempts', '--prepared', folder, '--result-dir', out, code=2)['status'] == 'refused'
    tolerance = load('tolerances')
    tolerance['uncertainties'] = [dict(id='corps', fields=['pieces.body.segments.bore.length'],
                                        delta=dict(value=1, unit='mm'), origin='Cas synthétique')]
    params = ['tolerances', *args[:6], '--tolerances', save(tmp_path / 'tol.json', tolerance),
              '--selected-dir', selection, '--output-dir', prepared]
    assert len(cli(*params, '--dry-run')['scenarios']) == 3 and not prepared.exists()
    job = cli(*params)
    assert job['selection'] == check['program']['selection']
    assert cli('check-tolerances', '--prepared', prepared)['status'] == 'checked'
    invoke('--job', job['job'], '--output-dir', audit, module='tools.tolerance_audit')
    own = cli('sensitivity', '--prepared', prepared, '--result-dir', audit)
    assert own['counterexample_found'] and own['continuous_robustness_certified'] is False
    assert cli('report', *common, '--tolerance-prepared', prepared, code=2)['status'] == 'refused'
    common += ['--tolerance-prepared', prepared, '--tolerance-result-dir', audit]
    report = cli('report', *common)
    assert report['study_sha256'] == check['study_sha256']
    assert report['manufacturing'] == own
    from didgeridoo_optimizer.reporting.tolerance_audit import fingerprint, identity_plan
    assert own['plan_sha256'] == fingerprint(identity_plan(read(audit / 'plan.json')))
    assert report['study_witnesses'] == [] and report['study_conforming'] is False
    assert report['decisions'][0]['status'] == 'violated'
    assert report['decisions'][0]['unresolved']
    group, = report['repeats']['candidates'][0]['groups']
    assert group['status'] == 'unresolved'
    text = cli('report', *common, '--text')
    assert 'aucun' in text and 'toot1' in text and 'audit de fabrication séparé' in text
    # A changed preparation cannot be attached to a valid played report.
    (prepared / 'job.json').write_text('{}')
    assert cli('report', *common, code=2)['status'] == 'refused'


def test_budget_interruption_is_diagnostic_only(tmp_path):
    args = fixed_job(tmp_path)
    p = read(tmp_path / 'program.json')
    p['budgets']['seconds'] = 100
    save(tmp_path / 'program.json', p)
    folder, out = tmp_path / 'prepared', tmp_path / 'out'
    invoke('prepare', *args, '--output-dir', folder)
    receipt = invoke('run', '--prepared', folder, '--output-dir', out, code=1)
    assert not receipt['ok'] and receipt['native']['counters']['fits'] == 0
    args = ['attempts', '--prepared', folder, '--result-dir', out]
    diag = cli(*args, code=1)
    assert diag['diagnostic_only'] and diag['closure_confirmed']
    assert 'conforming' not in diag and 'witness' not in diag
    assert cli(*args, '--text', code=1)
    (out / 'execution.completed.json').write_text('{}')
    assert cli(*args, code=2)['status'] == 'refused'


@pytest.mark.parametrize('command', ['sensitivity', 'report', 'attempts'])
def test_scientific_reads_require_supervision(command, capsys):
    extra = ['--study', 'S'] if command == 'report' else []
    assert assembly_study.main([command, '--prepared', 'P', '--result-dir', 'R', *extra]) == 2
    assert 'python -m tools.assembly_study' in capsys.readouterr().out
