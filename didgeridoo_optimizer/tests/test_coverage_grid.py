"""Closed grids are compared against integer enumeration, never acoustic scores."""
from itertools import product
import json
from random import Random

import pytest
import yaml

from didgeridoo_optimizer.optimization import coverage_search
from didgeridoo_optimizer.optimization.coverage_grid import indexed_codes
from didgeridoo_optimizer.optimization.coverage_report import search_coverage
from didgeridoo_optimizer.optimization.coverage_search import coverage_plan, iter_exact_profiles
from didgeridoo_optimizer.optimization.profile_bounds import ProfileBounds

from .test_coverage_search import config, db, run, shape


def grid(count, ticks, budget, population=1):
    cfg = config(count, population, generations=budget, budget=budget)
    cfg["geometry_constraints"]["diameter_cm"]["max"] = ticks + 1
    return cfg


def joints(profile):
    return profile[0][1], *(s[2] for s in profile)


@pytest.mark.parametrize("count,ticks", [(3, 5), (4, 2), (5, 1)])
def test_exact_constructions_follow_distinct_bores(count, ticks, db):
    # Derive all legal types from adjacent joint diameters, independently
    # of the production rank mapping, sampler and exhaustion check.
    expected = set()
    for diameters in product(range(2, ticks + 2), repeat=count + 1):
        choices = [("cylinder", "cone") if a == b else ("cone",)
                   for a, b in zip(diameters, diameters[1:])]
        for kinds in product(*choices):
            expected.add(tuple(zip(kinds, diameters, diameters[1:])))

    cfg = grid(count, ticks, len(expected) + 10, population=17)
    assert coverage_plan(cfg) == dict(mode="exact", domain_size=len(expected),
                                      linear_evaluations=len(expected))
    visits, linear = run(cfg, db)
    bores = ticks ** (count + 1)
    assert len(visits) == len(expected)
    assert set(visits) == expected == {shape(p) for p in iter_exact_profiles(cfg)}
    assert len({joints(v) for v in visits[:bores]}) == bores
    assert all(all((a == b) == (kind == "cylinder") for kind, a, b in v)
               for v in visits[:bores])
    assert all(any(kind == "cone" and a == b for kind, a, b in v)
               for v in visits[bores:])
    assert search_coverage(cfg, linear, {}, {})["linear_domain_exhausted"]
    assert {row["genome"]["metadata"]["origin"] for row in linear["evaluated"][bores:]} == {
        "coverage_grid_variant"
    }


@pytest.mark.parametrize("count,ticks", [(3, 5), (6, 3), (4, 6), (2, 101), (1, 150)])
def test_partial_grid_is_reproducible_across_batch_sizes(count, ticks, db):
    cfg = grid(count, ticks, 30)
    assert coverage_plan(cfg)["mode"] == "hybrid"
    visits, linear = run(cfg, db)
    assert linear["generations_completed"] == len(visits) == 30
    assert not search_coverage(cfg, linear, {}, {})["linear_domain_exhausted"]
    assert visits == run(grid(count, ticks, 31, population=11), db)[0][:30]
    assert visits != run(cfg, db, seed=5)[0]
    bores = [joints(v) for v in visits]
    assert len(set(bores)) == 30
    assert len(set(bores[0])) == 1 and abs(bores[0][0] - (ticks + 3) / 2) <= .5
    for i, (bore, row) in enumerate(zip(bores, linear["evaluated"]), 1):
        corner = set(bore) <= {2, ticks + 1}
        assert corner == (i % 4 == 0 and i // 4 <= 2 ** (count + 1))
        origin = "coverage_grid_corner" if corner else "coverage_grid_other"
        assert row["genome"]["metadata"]["origin"] == origin


@pytest.mark.parametrize("count,ticks", [(3, 8), (1, 70), (13, 1)])
def test_large_domain_keeps_variants_without_certifying_exhaustion(count, ticks):
    size = ticks * (ticks + 1) ** count
    cfg = grid(count, ticks, size + 1)
    assert coverage_plan(cfg) == dict(mode="hybrid", domain_size=size, linear_evaluations=size)
    with pytest.raises(ValueError):
        list(iter_exact_profiles(cfg))
    # A test-only enumeration just above the exact threshold.
    diameters = tuple(range(2, ticks + 2))
    remaining = set(product(diameters, *([(*diameters, None)] * count)))
    for code, _ in indexed_codes(ProfileBounds(cfg), Random(47)):
        remaining.remove(tuple(code))
    assert not remaining


def test_extreme_count_and_grid_are_lazy_and_serializable(db, monkeypatch):
    cfg = grid(2048, 401, 2)
    cfg["geometry_constraints"]["diameter_cm"].update(max=6, step=.01)
    plan = coverage_plan(cfg)
    assert plan["mode"] == "hybrid" and plan["linear_evaluations"] == 2
    assert json.loads(json.dumps(plan)) == yaml.safe_load(yaml.safe_dump(plan)) == plan
    try:
        str(401 * 402 ** 2048)
    except ValueError:
        assert plan["domain_size"] is None
    else:
        assert plan["domain_size"] == 401 * 402 ** 2048

    def unexpected(*args):
        pytest.fail("large closed grid must use index sampling")

    monkeypatch.setattr(coverage_search, "_codes", unexpected)
    monkeypatch.setattr(coverage_search, "_hybrid_trials", unexpected)
    visits, _ = run(cfg, db)
    assert len({joints(v) for v in visits}) == 2


@pytest.mark.parametrize("constraint", ["reverse", "steps", "bell", "length", "count", "material"])
def test_open_or_unrecognized_space_never_gets_a_grid_claim(constraint):
    cfg = grid(3, 3, 400)
    g = cfg["geometry_constraints"]
    if constraint == "reverse":
        g["allow_reverse_taper"] = False
    elif constraint == "steps":
        g["allow_steps"] = True
    elif constraint == "bell":
        cfg["topology"]["allow_bell"] = True
    elif constraint == "length":
        g["body_segments"]["max_length_cm"] = 40
    elif constraint == "count":
        g["body_segments"]["max_count"] = 4
    else:
        cfg["materials"]["allowed_materials"] = []
    assert coverage_plan(cfg) == dict(mode="hybrid", domain_size=None, linear_evaluations=400)
