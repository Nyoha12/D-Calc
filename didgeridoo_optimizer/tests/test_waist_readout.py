"""Workshop dimensions come from the evaluated, explicitly marked profile."""
import pytest

from didgeridoo_optimizer.geometry.models import Design, Segment
from didgeridoo_optimizer.reporting.export import export_post_run_interpretation
from didgeridoo_optimizer.reporting.summaries import profile_readout


def _design(at=30, width=0):
    parts = [Segment('cone', at, 3.8, 3.1, 'oak')]
    if width:
        parts.append(Segment('cylinder', width, 3.1, 3.1, 'birch'))
    parts.append(Segment('cone', 120 - at - width, 3.1, 5, 'birch'))
    return Design('profile', parts, {'waist_profile': True, 'start_cm': 99, 'width_cm': 50})


def test_point_positions_from_segments_in_comparison(tmp_path):
    designs = [_design(30), _design(90).as_dict()]
    ranked = [dict(result=dict(design=design, analysis_design=_design(99))) for design in designs]
    text = export_post_run_interpretation({'top_20': ranked}, {}, tmp_path / 'report.txt').read_text('utf-8')
    for at in (30, 90):
        assert f'col à partir de {at} cm, centre à {at} cm, largeur 0 cm' in text
    assert text.count('réduction du diamètre de 0.7 cm par rapport à l’entrée') == 2
    assert '99 cm' not in text and 'pavillon' not in text


def test_continuous_positions_are_rounded_only_in_comparison_prose():
    profile = profile_readout({'design': _design(76.0939793084, 5.03472177615)})
    assert 'col à partir de 76.094 cm, centre à 78.6113 cm, largeur 5.03472 cm' in profile.description
    assert '76.0939793084' not in profile.description
    assert '76.0939793084' in profile.profile_cm


def test_depth_uses_the_inlet_and_rejects_a_sloping_plateau():
    design = _design(30, 10)
    first, middle, last = design.segments
    first.d_in_cm = 4.2
    description = profile_readout({'design': design}).description
    assert 'centre à 35 cm, largeur 10 cm' in description
    assert 'réduction du diamètre de 1.1 cm par rapport à l’entrée' in description
    assert 'pavillon' not in description
    middle.d_out_cm = last.d_in_cm = 3.2
    assert 'col à partir' not in profile_readout({'design': design}).description


@pytest.mark.parametrize('kind, params, label', [
    ('flare_conical', {}, 'conique'),
    ('flare_exponential', {'flare_parameter': 3}, 'exponentiel'),
    ('flare_powerlaw', {'power': 2.5}, 'en loi de puissance'),
])
def test_plateau_and_bell(kind, params, label):
    design = _design(36.5, 11)
    design.segments.append(Segment(kind, 30, 5, 7, 'oak', params))
    profile = profile_readout({'design': design})
    assert profile == profile_readout({'design': design.as_dict()})
    assert profile.total_length_cm == 150
    assert 'col à partir de 36.5 cm, centre à 42 cm, largeur 11 cm' in profile.description
    assert f'pavillon {label} à partir de 120 cm' in profile.description


@pytest.mark.parametrize('marker', [None, False, 1, 'true', {'start_cm': 30}])
def test_only_the_design_marker_enables_the_extra_description(marker):
    design = _design(30, 10)
    marked = profile_readout({'design': design})
    design.metadata.clear()
    expected = profile_readout({'design': design})
    assert 'col à partir' not in expected.description
    assert (expected.total_length_cm, expected.profile_cm) == (marked.total_length_cm, marked.profile_cm)
    design.metadata['waist_profile'] = marker
    assert profile_readout({'design': design, 'metadata': {'waist_profile': True}}) == expected


@pytest.mark.parametrize('index, changes', [
    (0, {'d_in_cm': 3.1}),                # no reduction
    (1, {'kind': 'cone'}),                # unsupported third cone
    (1, {'d_out_cm': 3.2}),               # inconsistent plateau
    (2, {'d_in_cm': 3}),                  # discontinuity
    (2, {'d_out_cm': 3.1}),               # no expansion after the minimum
    (3, {'d_in_cm': 6}),                  # discontinuous bell
    (3, {'d_out_cm': 4.9}),               # reversed bell
    (3, {'kind': 'unknown'}),
])
def test_marker_alone_cannot_certify_geometry(index, changes):
    design = _design(30, 10)
    design.segments.append(Segment('flare_conical', 30, 5, 7, 'oak'))
    raw = design.as_dict()
    raw['segments'][index].update(changes)
    description = profile_readout({'design': raw}).description
    assert 'col à partir' not in description and 'pavillon' not in description


def test_incomplete_design_never_uses_genome():
    raw = _design(30, 10).as_dict()
    del raw['segments'][1]['length_cm']
    assert profile_readout({'design': raw, 'genome': _design(90)}) is None
