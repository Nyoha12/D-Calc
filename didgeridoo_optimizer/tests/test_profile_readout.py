"""Cross-check the workshop readout against the actual ranked designs."""
import csv
from dataclasses import asdict

import pytest

from didgeridoo_optimizer.geometry.models import Design, Segment
from didgeridoo_optimizer.reporting.export import export_csv_scores, export_post_run_interpretation


def _render(tmp_path, ranked):
    path = export_csv_scores(ranked, tmp_path / 'top20_scores.csv')
    report = export_post_run_interpretation(
        {'top_20': ranked, 'best_design': ranked[0] if ranked else {}},
        {'top20_csv': str(path)}, tmp_path / 'post_run_interpretation.txt',
    )
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream)), report.read_text(encoding='utf-8')


def test_same_passive_peak_different_inner_profiles_and_history(tmp_path):
    ranked = []
    for i, at in enumerate((30, 90, 50, 60), 1):
        design = Design(f'variant-{i}', [
            Segment('cone', at, 3.8, 3.1, 'oak'),
            Segment('cone', 120 - at, 3.1, 5, 'birch'),
            Segment('cone', 30, 5, 7, 'oak'),
        ])
        result = dict(design_id=design.id, design=asdict(design) if i % 2 == 0 else design,
                      features={'f0_hz': 70.0}, aggregate_score=0.25, valid=True)
        ranked.append(dict(report_rank=i, result=result))
    ranked[0]['result']['robustness'] = {'scenario_results': [{'robust_scenario_score': 0.0}]}
    ranked[0]['result']['nonlinear'] = {'enabled': True, 'onset_detected': False}
    ranked[1]['result']['nonlinear'] = {'enabled': False, 'status': 'disabled'}
    ranked[2]['result']['robustness'] = {'scenario_results': []}
    ranked[2]['result']['nonlinear'] = {'enabled': True}
    rows, text = _render(tmp_path, ranked)
    assert [row['design_id'] for row in rows] == [f'variant-{n}' for n in range(1, 5)]
    assert [row['report_rank'] for row in rows] == ['1', '2', '3', '4']
    assert all(float(row['total_length_cm']) == 150 and float(row['f0_hz']) == 70 for row in rows)
    for row, at in zip(rows, (30, 90, 50, 60)):
        assert f'0–{at} cm : Ø 3.8→3.1 cm' in row['profile_cm']
        assert f'{at}–120 cm : Ø 3.1→5 cm' in row['profile_cm']
    assert rows[0]['nonlinear_data'] == rows[0]['robustness_data'] == 'present'
    assert rows[1]['nonlinear_data'] == 'disabled'
    assert rows[2]['robustness_data'] == rows[2]['nonlinear_data'] == 'unavailable'
    assert '3 tronçons ; Ø entrée/sortie 3.8/7 cm' in text
    assert '3.1 cm à 30 cm' in text and '3.1 cm à 90 cm' in text
    assert text.index('3.1 cm à 30 cm') < text.index('3.1 cm à 90 cm')
    assert text.count('résonance : 70 Hz') == 3 and 'variant-4' not in text
    assert 'résonance passive' in text and 'note jouée' in text


def test_steps_materials_and_flare_are_ordered(tmp_path):
    design = Design('bell', [
        Segment('cylinder', 100, 4, 4, 'bamboo_raw'),
        Segment('flare_powerlaw', 20, 5, 11, 'oak', {'power': 2.5}),
    ])
    rows, text = _render(tmp_path, [dict(design=design, design_id='bell')])
    assert 'Ø entrée/sortie 4/11 cm' in text and 'Ø min. 4 cm à 0 cm' in text
    assert 'résonance : non renseignée' in text
    profile = rows[0]['profile_cm']
    assert '0–100 cm : Ø 4→4 cm' in profile and '100–120 cm : Ø 5→11 cm' in profile
    assert profile.index('bamboo_raw') < profile.index('flare_powerlaw power=2.5') < profile.index('oak')


@pytest.mark.parametrize('bad', [None, {}, {'segments': []}, {'segments': [{'length_cm': 3}]}])
def test_never_replace_missing_profile_by_mesh_or_genome(tmp_path, bad):
    mesh = Design('unrelated', [Segment('cylinder', 99, 4, 4, 'oak')])
    rows, text = _render(tmp_path, [dict(genome=mesh, result=dict(design=bad, analysis_design=mesh))])
    assert not rows[0]['profile_cm'] and not rows[0]['total_length_cm']
    assert 'profil non renseigné' in text and '99 cm' not in text


def test_empty_batch(tmp_path):
    rows, text = _render(tmp_path, [])
    assert not rows and 'Aucun candidat' in text and 'Ø min.' not in text
