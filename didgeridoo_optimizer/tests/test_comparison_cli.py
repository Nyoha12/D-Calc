"""CLI on a real geometric campaign. All costly launches are refused before play."""
import json
from pathlib import Path
import subprocess
import sys

from didgeridoo_optimizer.tests.test_comparison_workflow import passive


def invoke(*args, expected=0):
    proc = subprocess.run([sys.executable, '-B', '-m', 'tools.assembly_comparison', *map(str, args)],
                          text=True, capture_output=True, timeout=60)
    assert proc.returncode == expected, proc.stdout[-1500:] + proc.stderr[-1500:]
    return proc.stdout if '--text' in args else json.loads(proc.stdout)


def test_comparison_lifecycle_without_fitting(tmp_path):
    opts = passive(tmp_path)
    folder = tmp_path / 'jobs'
    args = ['prepare', *[a for k, v in opts.items() for a in ('--' + k.replace('_', '-'), v)],
            '--output-dir', folder]
    preview = invoke(*args, '--dry-run')
    assert not folder.exists() and not preview['jobs']
    assert preview['status'] == 'preview'
    result = invoke(*args)
    assert result['status'] == 'prepared' and result['budget'] == preview['budget']
    assert result['decision'] == preview['decision']
    assert invoke(*args, expected=2)['status'] == 'refused'
    common = ['--prepared', folder]
    checked = invoke('check', *common)
    assert checked == dict(result, status='checked')
    report = invoke('report', *common)
    assert report['decision'] == result['decision'] and report['evidence'] == {}
    text = invoke('report', *common, '--text')
    assert 'candidate_001' in text and 'candidate_002' in text
    assert '144000' in text.replace(' ', '').replace('\u202f', '')
    # An audit folder or a user-supplied JSON summary cannot authenticate a played result.
    assert invoke('report', *common, '--result', 'candidate_001', opts['passive_results'],
                  expected=2)['status'] == 'refused'
    out = tmp_path / 'unused'
    assert invoke('run', *common, '--candidate', 'candidate_003', '--output-dir', out,
                  expected=2)['status'] == 'refused'
    assert not out.exists()
    # The final candidate's source also protects the first.
    path = Path(result['jobs']['candidate_002']) / 'links.json'
    path.write_bytes(path.read_bytes() + b'\n')
    assert invoke('check', *common, expected=2)['status'] == 'refused'
