"""Read a prepared campaign on disk without launching any play simulation."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from didgeridoo_optimizer.tests.test_play_grid_workflow import ready, KEY, SHORT, CENTER


def invoke(*args, expected=0):
    command = [sys.executable, '-B', '-m', 'tools.assembly_campaign', *map(str, args)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=70)
    assert result.returncode == expected, result.stdout[-800:] + result.stderr[-900:]
    return result.stdout if '--text' in args else json.loads(result.stdout)


def test_cli_unprepared_points_still_count(ready):
    folder, source, grid, _ = ready
    inventory = folder.parent / 'dossiers.yaml'
    inventory.write_text(f"""schema: dcalc.assembly_campaign.v1
comparison: {folder.name}
grids:
  - candidate: {KEY}
    prepared: {grid.name}
""")
    result = invoke('--inventory', inventory)
    assert result['ok'] and result['status'] == 'report'
    assert result['inventory']['path'] == str(inventory)
    assert result['grids'][KEY]['path'] == str(grid)
    assert result['protocol_sha256'] == source['budget']['protocol_sha256']
    assert result['budget']['at_maximum'] == result['budget']['remaining'] == dict(
        candidates=6, scenarios=12, fits_no_cache=6, trajectories=12, steps=432000)
    assert [v['needs_preparation'] for v in result['budget']['queue']] == [False, False, True, False, True, False]
    assert result['next_action']['arguments'] == ['--prepared', str(folder), '--candidate', 'candidate_001']
    assert not result['decision']['witnesses_on_tested_grid'] and not result['evidence']
    text = invoke('--comparison', folder, '--grid', KEY, grid, '--policy', 'stop_on_violation', '--text')
    assert '432000' in text and KEY in text and 'candidate_003' in text
    assert 'Aucun calcul de jeu lancé' in text
    assert 'window' not in result['budget']
    limited = invoke('--inventory', inventory, '--order', 'grouped', '--max-points', '5',
                     '--max-steps', '216000', '--max-fits', '4', '--max-trajectories', '8')
    assert limited['decision'] == result['decision']
    assert limited['next_action'] == result['next_action']
    assert [r['candidate'] for r in limited['budget']['queue']] == ['candidate_001'] * 3 + [KEY] * 3
    window = limited['budget']['window']
    assert window['order'] == 'grouped'
    assert window['within']['candidates'] == 3 and window['blocking_next'] == ['steps']
    assert window['by_order']['grouped']['finished'] == ['candidate_001']
    assert window['by_order']['focus']['finished'] == []
    assert window['by_order']['interleaved']['nominals'] == ['candidate_001', KEY]
    assert 'didgeridoo_optimizer/optimization/campaign_order.py' in limited['modules']


def test_reject_foreign_summary_and_changed_unexamined_point(ready, tmp_path):
    folder, source, grid, summary = ready
    (tmp_path / 'execution.completed.json').write_text('{}')
    (tmp_path / 'report.json').write_text(json.dumps(source))
    args = ['--comparison', folder]
    assert invoke(*args, '--result', KEY, CENTER, tmp_path, expected=2)['status'] == 'refused'
    assert invoke(*args, '--attempt', KEY, CENTER, tmp_path, expected=2)['status'] == 'refused'
    assert invoke(*args, '--attempt', KEY, SHORT, tmp_path, expected=2)['status'] == 'refused'
    path = Path(summary['jobs'][SHORT]) / 'scenario_1.json'
    original = path.read_bytes()
    try:
        path.write_bytes(original + b'\n')
        assert invoke(*args, '--grid', KEY, grid, expected=2)['status'] == 'refused'
    finally:
        path.write_bytes(original)


@pytest.mark.parametrize('args', [
    ('--comparison', 'one', '--comparison', 'two'),
    ('--inventory', 'one', '--inventory', 'two'),
    ('--inventory', 'one', '--max-points', '0', '--max-points', '1'),
    ('--comparison', 'one', '--order', 'focus', '--order', 'grouped'),
    ('--comparison', 'one', '--retry-attempts', '--retry-attempts'),
    ('--comparison', 'one', '--policy', 'complete', '--policy', 'stop_on_violation'),
])
def test_no_silent_replacement(args):
    assert 'répétée' in invoke(*args, expected=2)['error']
