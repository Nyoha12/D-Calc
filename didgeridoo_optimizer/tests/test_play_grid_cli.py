"""One real workflow without running a fit or producing a player trace."""
import json
from pathlib import Path
import subprocess
import sys

from didgeridoo_optimizer.tests.test_play_grid_workflow import compare_at, ready, KEY, CENTER, LONG


def invoke(*args, expected=0):
    command = [sys.executable, '-B', '-m', 'tools.assembly_play_grid', *map(str, args)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert result.returncode == expected, result.stdout[-800:] + result.stderr[-900:]
    return result.stdout if '--text' in args else json.loads(result.stdout)


def test_cli_prepares_and_checks_whole_grid(tmp_path):
    comparison, source = compare_at(tmp_path)
    folder = tmp_path / 'grid'
    args = ['prepare', '--comparison', comparison, '--candidate', KEY, '--output-dir', folder]
    preview = invoke(*args, '--dry-run')
    assert not folder.exists() and not preview['jobs']
    created = invoke(*args)
    assert created['budget'] == preview['budget']
    assert created['jobs'][CENTER] == source['jobs'][KEY]
    common = ['--prepared', folder]
    assert invoke('check', *common) == dict(created, status='checked')
    # An offset job must never be treated as its own passive comparison.
    assert invoke('check', '--prepared', Path(created['jobs'][LONG]), expected=2)['status'] == 'refused'


def test_cli_checks_whole_grid_and_refuses_unrelated_result(ready, tmp_path):
    comparison, _, folder, created = ready
    common = ['--prepared', folder]
    report = invoke('report', *common)
    assert report['decision'] == created['decision'] and report['evidence'] == {}
    text = invoke('report', *common, '--text')
    assert KEY in text and LONG in text and '216000' in text
    assert invoke('report', *common, '--result', CENTER, comparison, expected=2)['status'] == 'refused'
    dest = tmp_path / 'output'
    assert invoke('run', *common, '--point', 'absent', '--output-dir', dest, expected=2)['status'] == 'refused'
    assert not dest.exists()
