"""Linked grid coordinates must survive variation, decoding and physical validation."""
from copy import deepcopy
from itertools import product
import math
from random import Random

import pytest

from didgeridoo_optimizer.geometry import DesignBuilder, GeometryValidator
from didgeridoo_optimizer.optimization.landmark_profile import LandmarkProfile
from didgeridoo_optimizer.optimization.profile_bounds import ProfileBounds


SECTIONS = [
    dict(kind="narrow", end_cm=[20, 45], diameter_cm=3.1),
    dict(kind="straight", length_cm=[5, 10]),
    dict(kind="expand", end_cm=65, diameter_cm=4.5),
    dict(kind="narrow", end_cm=90, length_cm=25, diameter_cm=3.2),
    dict(kind="expand", end_cm=120, diameter_cm=5),
]
BELL = dict(kind="conical", end_cm=150, diameter_cm=7)


def profile(sections=SECTIONS, config=None, **options):
    raw = {"sections": sections, "inlet_diameter_cm": 3.8, **options}
    return LandmarkProfile(raw, ProfileBounds(config or {}))


def test_two_minima_are_independent_and_only_requested_dimensions_are_exposed():
    p = profile(SECTIONS + [BELL])
    assert p.layout == (5, True) and p.axial_step_cm == .1
    assert p.kinds == ("narrow", "straight", "expand", "narrow", "expand", "conical")
    assert "sections.1.diameter_cm" not in p.ranges
    for start, width in product([20, 45], [5, 10]):
        wishes = {"sections.0.end_cm": start, "sections.1.length_cm": width}
        values = p.draw(Random(70), preferred=wishes)
        bodies, bell = p.segments(values)
        assert values.keys() == p.ranges.keys()
        assert p.read(bodies, bell) == values
        assert [s["length_cm"] for s in bodies] == [start, width, 65-start-width, 25, 30]
        assert [s["d_out_cm"] for s in bodies] == [3.1, 3.1, 4.5, 3.2, 5]
        assert [s["kind"] for s in bodies] == ["cone", "cylinder", "cone", "cone", "cone"]
        assert bell == dict(kind="flare_conical", d_in_cm=5, d_out_cm=7, length_cm=30,
                            profile_params={})


def test_projected_ranges_match_small_integer_domain_and_every_point_survives():
    cfg = dict(geometry_constraints=dict(total_length_cm=dict(min=7, max=9),
                                         body_segments=dict(min_length_cm=1, max_length_cm=4),
                                         diameter_cm=dict(min=1, max=7, step=1)))
    p = profile([dict(kind="narrow", end_cm=[1, 4], diameter_cm=[1, 5]),
                 dict(kind="straight", end_cm=[3, 5], length_cm=[2, 4]),
                 dict(kind="expand", length_cm=[1, 2], diameter_cm=[2, 4]),
                 dict(kind="conical", end_cm=[7, 9], length_cm=2, diameter_cm=[2, 4])],
                cfg, inlet_diameter_cm=[2, 4], axial_step_cm=1)
    rng = Random(501)
    axial = [(a, b, b-a, c-b, c+2, 2) for a, b, c in product(range(1, 5), range(3, 6), range(5, 8))
             if 2 <= b-a <= 4 and 1 <= c-b <= 2]
    bore = [(a, b, c, d) for a, b, c, d in product(range(2, 5), range(1, 6), range(2, 5), range(2, 5))
            if a > b < c < d]
    for fields, rows in [
        (["sections.0.end_cm", "sections.1.end_cm", "sections.1.length_cm",
          "sections.2.length_cm", "sections.3.end_cm", "sections.3.length_cm"], axial),
        (["inlet_diameter_cm", "sections.0.diameter_cm", "sections.2.diameter_cm",
          "sections.3.diameter_cm"], bore),
    ]:
        for key, column in zip(fields, zip(*rows)):
            assert p.ranges[key] == (min(column), max(column))
            # Each individual target is feasible. Other coordinates inherited
            # from an arbitrary parent may have to move to preserve it.
            for target in sorted(set(column)):
                inherited = p.draw(rng)
                inherited[key] = target
                actual = p.draw(rng, preferred=inherited, priority=key)
                assert actual[key] == target
                assert tuple(actual[k] for k in fields) in rows
                assert p.read(*p.segments(actual)) == actual
        for row in rows:
            wanted = dict(zip(fields, row))
            values = p.draw(rng, preferred=wanted)
            assert values.items() >= wanted.items()
            assert p.read(*p.segments(values)) == values


def test_late_preferences_influence_earlier_coordinates_without_overriding_locks():
    p = profile([dict(kind="narrow", end_cm=[30, 80], diameter_cm=[2.5, 3.4]),
                 dict(kind="expand", length_cm=[20, 70], end_cm=100, diameter_cm=[2.7, 5])])
    rng = Random(70)
    for _ in range(8):
        v = p.draw(rng, preferred={"sections.1.length_cm": 20, "sections.1.diameter_cm": 2.7})
        assert v["sections.0.end_cm"] == 80 and v["sections.0.diameter_cm"] < 2.7
        incompatible = dict(v, **{"sections.0.end_cm": 30, "sections.1.end_cm": 130})
        projected = p.draw(rng, preferred=incompatible)
        assert projected["sections.1.end_cm"] == 100
        assert projected["sections.0.end_cm"] + projected["sections.1.length_cm"] == 100
        assert p.read(*p.segments(projected)) == projected
        with pytest.raises(ValueError):
            p.segments(incompatible)


@pytest.mark.parametrize("kind,param", [("powerlaw", "power"), ("exponential", "flare_parameter")])
def test_bell_bounds_propagate_across_straight_sections(kind, param):
    cfg = dict(geometry_constraints=dict(total_length_cm=dict(min=128.1, max=128.1),
                                         allow_steps=False, allow_local_constrictions=False,
                                         allow_local_expansions=False),
               bell=dict(geometry_constraints=dict(throat_diameter_cm=dict(min=4.3, max=5.1),
                                                    exit_diameter_cm=dict(min=4.5, max=4.9),
                                                    flare_parameter=dict(min=.5, max=2.),
                                                    length_cm=dict(min=10.05, max=18.45))))
    p = profile([dict(kind="narrow", end_cm=[20.1, 50.3], diameter_cm=[2., 3.8]),
                 dict(kind="expand", end_cm=[90., 110.], diameter_cm=[2.1, 5.3]),
                 dict(kind="straight", length_cm=10.1),
                 dict(kind=kind, length_cm=[3, 40], diameter_cm=[4.2, 7], **{param: [1, 4]})], cfg)
    assert p.ranges["sections.1.diameter_cm"] == (4.3, 4.8)
    assert p.ranges["sections.3.length_cm"] == (10.1, 18.4)
    assert p.ranges["sections.1.end_cm"] == (99.6, 107.9)
    assert p.ranges["sections.3." + param] == (1, 2)
    rng = Random(618)
    for i in range(50):
        values = p.draw(rng, edges=i % 2 == 0)
        bodies, bell = p.segments(values)
        assert bell["kind"] == "flare_" + kind
        assert bell["profile_params"] == {param: values["sections.3." + param]}
        assert p.read(bodies, bell) == values
        design = DesignBuilder().build(dict(segments=[dict(s, material_id="pvc_pressure")
                                                      for s in bodies + [bell]]))
        assert not GeometryValidator().validate(design, cfg)
        assert design.total_length_cm == 128.1


def test_locked_total_with_sequential_rounding(monkeypatch):
    from functools import reduce
    from operator import add
    from didgeridoo_optimizer.optimization import landmark_profile

    # A sequential float sum reaches 180.09999999999997 here. The last
    # section is at its upper bound, so it cannot absorb the entire error.
    monkeypatch.setattr(landmark_profile, "sum", lambda xs: reduce(add, xs, 0), raising=False)
    cfg = dict(geometry_constraints=dict(total_length_cm=dict(min=180.1, max=180.1),
                                         body_segments=dict(min_length_cm=.2, max_length_cm=40.2)))
    lengths = [39.3, 20.4, 16.5, 32.6, 31.1, 40.2]
    p = profile([dict(kind="straight", length_cm=[.2, 40.2]) for _ in lengths], cfg)
    wanted = {f"sections.{i}.length_cm": v for i, v in enumerate(lengths)}
    values = p.draw(Random(5), preferred=wanted)
    parts, bell = p.segments(values)
    assert p.read(parts, bell) == values and values.items() >= wanted.items()
    assert reduce(add, (s["length_cm"] for s in parts)) == 180.1
    assert all(.2 <= s["length_cm"] <= 40.2 for s in parts)


def test_long_chains_do_not_enumerate_coordinates():
    cfg = dict(geometry_constraints=dict(body_segments=dict(max_count=2048, min_length_cm=.01)))
    p = profile([dict(kind="straight", length_cm=[.01, 1])] * 2048, cfg, axial_step_cm=.000001)
    values = p.draw(Random(8))
    bodies, bell = p.segments(values)
    assert len(bodies) == 2048 and bell is None
    assert 80 <= sum(s["length_cm"] for s in bodies) <= 250
    assert p.read(bodies, bell) == values


@pytest.mark.parametrize("options", [
    {"axial_step_cm": True}, {"axial_step_cm": 0}, {"axial_step_cm": 1e-20},
    {"inlet_diameter_cm": 3.15}, {"inlet_diameter_cm": 3.1},
    {"inlet_diameter_cm": [3.8, 3.7]}, {"inlet_diameter_cm": math.nan},
    {"inlet_diameter_cm": [3.1]}, {"unknown": 1}, {"sections": None}, {"sections": []},
    {"sections": [42]}, {"sections": [BELL]}, {"sections": [*SECTIONS, BELL, BELL]},
    {"sections": [dict(kind="straight", end_cm=90, diameter_cm=4)]},
    {"sections": [dict(kind="straight", end_cm=90, bogus=1)]},
    {"sections": [dict(kind="straight", end_cm=90.05)]},
    {"sections": [dict(kind="straight", length_cm=[20, 100.05])]},
    {"sections": [dict(kind="straight")]}, {"sections": [dict(kind="expand", end_cm=100)]},
    {"sections": [dict(kind="unknown", end_cm=100)]},
    {"sections": [dict(kind="straight", end_cm=100, length_cm=90)]},
    {"sections": [dict(kind="straight", end_cm=75)]},
    {"sections": [dict(kind="straight", end_cm=85), dict(kind="straight", end_cm=80)]},
    {"sections": [*SECTIONS, dict(BELL, diameter_cm=5)]},
    {"sections": [*SECTIONS, dict(BELL, kind="powerlaw")]},
    {"sections": [*SECTIONS, dict(BELL, kind="powerlaw", power=.03)]},
    {"sections": [*SECTIONS, dict(BELL, kind="exponential", power=1)]},
    {"sections": [*SECTIONS, dict(BELL, flare_parameter=1)]},
])
def test_invalid_or_infeasible_rejected_before_sampling(options):
    with pytest.raises(ValueError, match="landmark_profile"):
        profile(**options)


@pytest.mark.parametrize("cfg", [
    dict(topology=dict(allow_bell=False)),
    dict(topology=dict(allow_bell_types=["powerlaw"])),
    dict(geometry_constraints=dict(allow_reverse_taper=False)),
    dict(geometry_constraints=dict(body_segments=dict(max_count=4))),
    dict(geometry_constraints=dict(body_segments=dict(min_length_cm=12))),
    dict(geometry_constraints=dict(total_length_cm=dict(max=140))),
    dict(bell=dict(geometry_constraints=dict(throat_diameter_cm=dict(min=6)))),
])
def test_global_restrictions_cannot_be_overridden(cfg):
    with pytest.raises(ValueError, match="landmark_profile"):
        profile(SECTIONS + [BELL], cfg)


def test_native_read_does_not_fit_changed_dimensions():
    p = profile(SECTIONS + [BELL])
    parts, bell = p.segments(p.draw(Random(1)))
    for index, field, value in [(0, "length_cm", 25.11), (0, "d_out_cm", 3.3), (1, "kind", "cone"),
                                (2, "d_in_cm", 4.), (3, "d_out_cm", 5.), (4, "length_cm", 29),
                                (5, "profile_params", {"power": 2}), (5, "kind", "flare_exponential")]:
        bad = deepcopy(parts + [bell])
        bad[index][field] = value
        before = deepcopy(bad)
        with pytest.raises(ValueError, match="landmark_profile"):
            p.read(bad[:-1], bad[-1])
        assert bad == before
