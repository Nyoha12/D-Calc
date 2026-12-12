"""Linked waist coordinates must survive projection and native segment decoding."""
import copy
from itertools import product
import math
import random

import pytest

from didgeridoo_optimizer.geometry import DesignBuilder, GeometryValidator
from didgeridoo_optimizer.optimization.profile_bounds import ProfileBounds
from didgeridoo_optimizer.optimization.waist_profile import WaistProfile


BASE = dict(total_length_cm=150, inlet_diameter_cm=3.8, diameter_cm=3.1,
            start_cm=30, width_cm=0, body_exit_diameter_cm=5.)
BELL = dict(kind="conical", start_cm=120., exit_diameter_cm=7.)


def profile(config=None, **changes):
    return WaistProfile(dict(BASE, **changes), ProfileBounds(config or {}))


@pytest.mark.parametrize("start", [30, 90])
@pytest.mark.parametrize("width", [0, 10])
def test_locked_coordinates_are_made_of_native_segments(start, width):
    p = profile(start_cm=start, width_cm=width, bell=BELL)
    values = p.draw(random.Random(27))
    bodies, bell = p.segments(values)
    assert p.layout == (3 if width else 2, True)
    assert [s["kind"] for s in bodies] == ["cone"] + (["cylinder"] if width else []) + ["cone"]
    assert bodies[0]["length_cm"] == start and bodies[-1]["length_cm"] == 120 - start - width
    if width:
        assert bodies[1]["length_cm"] == width and bodies[1]["d_in_cm"] == bodies[1]["d_out_cm"]
    assert (bodies[0]["d_in_cm"], bodies[0]["d_out_cm"], bodies[-1]["d_out_cm"]) == (3.8, 3.1, 5.)
    assert bell == dict(kind="flare_conical", d_in_cm=5., d_out_cm=7., length_cm=30., profile_params={})
    assert p.read(bodies, bell) == values


def test_two_cones_without_a_bell_leave_no_unused_exit_parameter():
    p = profile()
    bodies, bell = p.segments(p.draw(random.Random(2)))
    assert bell is None
    assert [s["length_cm"] for s in bodies] == [30., 120.]
    assert p.read(bodies, None) == BASE


@pytest.mark.parametrize("kind,param", [("exponential", "flare_parameter"), ("powerlaw", "power")])
def test_conditional_ranges_at_edges_and_inside(kind, param):
    config = dict(
        geometry_constraints=dict(total_length_cm=dict(min=150.1, max=150.1),
                                  body_segments=dict(min_length_cm=6.1, max_length_cm=80.2),
                                  allow_steps=False, allow_local_constrictions=False,
                                  allow_local_expansions=False),
        bell=dict(geometry_constraints=dict(
            length_cm=dict(min=11.2, max=12.4), throat_diameter_cm=dict(min=4.2, max=5.1),
            exit_diameter_cm=dict(min=5.0, max=5.3), flare_parameter=dict(min=.5, max=2.))),
    )
    p = profile(config, start_cm=[1., 120.], width_cm=[1., 120.], total_length_cm=[100., 180.],
                diameter_cm=[3., 6.], inlet_diameter_cm=[2., 4.], body_exit_diameter_cm=[3., 6.],
                bell=dict(kind=kind, start_cm=[40., 160.], exit_diameter_cm=[4., 7.], **{param: [1., 3.]}))
    assert p.ranges["bell_start_cm"] == (137.7, 138.9)
    assert p.ranges["diameter_cm"] == (3., 3.9)
    assert p.ranges[param] == (1., 2.)
    rng = random.Random(147)
    for i in range(75):
        v = p.draw(rng, edges=i % 2 == 0)
        bodies, bell = p.segments(v)
        assert bell["kind"] == "flare_" + kind and bell["profile_params"] == {param: v[param]}
        assert 4.2 <= bell["d_in_cm"] <= 5.1 and 5. <= bell["d_out_cm"] <= 5.3
        assert bell["d_out_cm"] > bell["d_in_cm"] > bodies[0]["d_out_cm"] < bodies[0]["d_in_cm"]
        parts = bodies + [bell]
        for s in parts:
            s["material_id"] = "pvc_pressure"
        design = DesignBuilder().build(dict(segments=parts))
        assert not GeometryValidator().validate(design, config)
        assert design.total_length_cm == 150.1
        assert all(s["length_cm"] <= 80.2 for s in bodies)
        assert p.read(bodies, bell) == pytest.approx(v, abs=2 * math.ulp(150.1))


def test_feasible_joint_choices_are_retained_even_if_independent_extremes_conflict():
    cfg = dict(geometry_constraints=dict(total_length_cm=dict(min=6, max=10),
                                         body_segments=dict(min_length_cm=2, max_length_cm=3),
                                         diameter_cm=dict(min=1, max=7, step=1)),
               bell=dict(geometry_constraints=dict(length_cm=dict(min=1, max=2))))
    p = profile(cfg, total_length_cm=[6, 10], start_cm=[1, 5], width_cm=[1, 5],
                diameter_cm=[3, 5], inlet_diameter_cm=[2, 5], body_exit_diameter_cm=[2, 6],
                bell=dict(kind="conical", start_cm=[5, 10], exit_diameter_cm=[4, 6]))
    rng = random.Random(201)
    for start, width, end, total in product(range(2, 4), range(2, 4), range(5, 11), range(6, 11)):
        if 2 <= end - start - width <= 3 and 1 <= total - end <= 2:
            wanted = dict(start_cm=start, width_cm=width, bell_start_cm=end, total_length_cm=total)
            assert p.draw(rng, preferred=wanted).items() >= wanted.items()
    for inlet, waist, body, exit_d in product(range(2, 6), range(3, 6), range(2, 7), range(4, 7)):
        if inlet > waist < body < exit_d:
            wanted = dict(inlet_diameter_cm=inlet, diameter_cm=waist,
                          body_exit_diameter_cm=body, bell_exit_diameter_cm=exit_d)
            assert p.draw(rng, preferred=wanted).items() >= wanted.items()
    # Resolve a partial preference before sampling an incompatible downstream value.
    for _ in range(16):
        v = p.draw(rng, preferred=dict(start_cm=3, width_cm=3, diameter_cm=99))
        assert v["start_cm"] == v["width_cm"] == 3 and v["total_length_cm"] >= 9
        assert v["diameter_cm"] == 4 and v["body_exit_diameter_cm"] == 5


def test_exact_total_survives_binary_rounding_at_multiple_lower_bounds():
    total = 108.94029941181883
    cfg = dict(geometry_constraints=dict(total_length_cm=dict(min=total, max=total),
                                         body_segments=dict(min_length_cm=6.1, max_length_cm=120.)),
               bell=dict(geometry_constraints=dict(length_cm=dict(min=11.2, max=12.4))))
    p = profile(cfg, total_length_cm=total, start_cm=[1, 120], width_cm=[1, 120],
                bell=dict(BELL, start_cm=[30, 190]))
    v = p.draw(random.Random(3), preferred={"start_cm": 6.1, "width_cm": 100.})
    bodies, bell = p.segments(v)
    assert sum(s["length_cm"] for s in bodies + [bell]) == total
    assert min(s["length_cm"] for s in bodies) >= 6.1 and bell["length_cm"] >= 11.2


def test_locked_total_with_sequential_rounding(monkeypatch):
    from functools import reduce
    from operator import add
    from didgeridoo_optimizer.optimization import waist_profile

    # Simulate the left-to-right summation used on older interpreters.
    monkeypatch.setattr(waist_profile, "sum", lambda xs: reduce(add, xs, 0.), raising=False)
    cfg = dict(geometry_constraints=dict(total_length_cm=dict(min=127.35, max=127.35),
                                         body_segments=dict(min_length_cm=5.75, max_length_cm=149.95)),
               bell=dict(geometry_constraints=dict(length_cm=dict(min=11.2, max=12.4))))
    p = profile(cfg, start_cm=29.747593772131218, width_cm=[5.75, 149.95], total_length_cm=127.35,
                bell=dict(BELL, start_cm=[.01, 190.]))
    v = p.draw(random.Random(2), preferred=dict(width_cm=5.75, bell_start_cm=116.15))
    parts, bell = p.segments(v)
    assert parts[0]["length_cm"] == v["start_cm"]
    assert reduce(add, (s["length_cm"] for s in parts + [bell])) == 127.35

    # A compulsory bell must stay positive even when its start is within
    # one representable step of the locked total.
    cfg = dict(geometry_constraints=dict(total_length_cm=dict(min=120.5, max=120.5),
                                         body_segments=dict(min_length_cm=2.1, max_length_cm=149.95)))
    p = profile(cfg, start_cm=[2.1, 149.95], width_cm=18.764449519879733, total_length_cm=120.5,
                bell=dict(BELL, start_cm=[1.2, 175.43]))
    v = p.draw(random.Random(2), preferred=dict(start_cm=2.1, bell_start_cm=120.5))
    parts, bell = p.segments(v)
    assert bell["length_cm"] > 0
    assert reduce(add, (s["length_cm"] for s in parts + [bell])) == 120.5


@pytest.mark.parametrize("change", [
    {"bogus": 1}, {"width_cm": [0, 2]}, {"start_cm": [30, 20]}, {"diameter_cm": [3.]},
    {"diameter_cm": [3., 3.15]}, {"diameter_cm": 3.8}, {"body_exit_diameter_cm": 3.1},
    {"start_cm": True}, {"width_cm": .2}, {"start_cm": math.nan}, {"start_cm": 10},
    {"total_length_cm": math.inf}, {"total_length_cm": 78}, {"bell": None},
    {"bell": dict(BELL, kind="powerlaw")}, {"bell": dict(BELL, kind="unknown")},
    {"bell": dict(BELL, flare_parameter=2.)}, {"bell": dict(BELL, start_cm=31)},
    {"bell": dict(BELL, start_cm=150)}, {"bell": dict(BELL, exit_diameter_cm=5)},
    {"bell": dict(BELL, kind="powerlaw", power=.03)},
])
def test_invalid_or_infeasible_at_construction(change):
    with pytest.raises(ValueError, match="waist_profile"):
        profile(**change)


@pytest.mark.parametrize("cfg", [
    dict(topology=dict(allow_bell=False)), dict(topology=dict(allow_bell_types=["powerlaw"])),
    dict(geometry_constraints=dict(allow_reverse_taper=False)),
    dict(geometry_constraints=dict(body_segments=dict(min_count=3))),
    dict(bell=dict(geometry_constraints=dict(throat_diameter_cm=dict(min=6)))),
])
def test_global_restrictions_cannot_be_overridden(cfg):
    with pytest.raises(ValueError, match="waist_profile"):
        profile(cfg, bell=BELL)


def test_native_read_rejects_tampered_segments_without_repair():
    p = profile(start_cm=[25, 30], width_cm=10, diameter_cm=[3., 3.2],
                bell=dict(BELL, kind="powerlaw", power=1.5))
    bodies, bell = p.segments(p.draw(random.Random(19)))
    parts = bodies + [bell]
    for index, field, value in [(0, "length_cm", 31), (0, "d_out_cm", 3.05),
                                (1, "d_out_cm", 3.15), (1, "kind", "cone"),
                                (2, "d_in_cm", 4.), (3, "d_out_cm", 5.),
                                (3, "profile_params", {"power": 2}), (3, "profile_params", {})]:
        bad = copy.deepcopy(parts)
        bad[index][field] = value
        before = copy.deepcopy(bad)
        with pytest.raises(ValueError, match="waist_profile"):
            p.read(bad[:-1], bad[-1])
        assert bad == before
