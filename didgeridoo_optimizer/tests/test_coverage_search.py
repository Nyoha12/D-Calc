"""Synthetic evaluators only: compare constructions, not physical predictions."""
from itertools import product
from pathlib import Path

import pytest

from didgeridoo_optimizer.materials import MaterialDatabase
from didgeridoo_optimizer.optimization.coverage_search import coverage_plan, iter_exact_profiles
from didgeridoo_optimizer.optimization.pareto import ParetoOptimizer
from didgeridoo_optimizer.optimization.search_space import SearchSpace


@pytest.fixture(scope="module")
def db():
    path = Path(__file__).resolve().parents[2] / "project_specs/materials_base_v1.yaml"
    return MaterialDatabase.from_yaml(path, auto_load_variant_rules=False)


def config(count=1, population=13, generations=20, budget=200):
    return dict(
        optimization=dict(search_mode="coverage", random_initial_population=population,
                          generations=generations, linear_budget=budget),
        topology=dict(allow_bell=False),
        materials=dict(allowed_materials=["pvc_pressure"]),
        geometry_constraints=dict(
            allow_steps=False, allow_reverse_taper=True,
            body_segments=dict(min_count=count, max_count=count,
                               min_length_cm=100 / count, max_length_cm=100 / count),
            diameter_cm=dict(min=2, max=6, step=1),
        ),
    )


def shape(segments):
    return tuple((s["kind"], s["d_in_cm"], s["d_out_cm"]) for s in segments)


def run(cfg, db, seed=20):
    space = SearchSpace(cfg, db, rng_seed=seed)
    visits = []

    def evaluate(genome):
        design = space.decode(genome)
        assert not space.validator.validate(space.builder.build(design), cfg)
        profile = shape(design["segments"])
        visits.append(profile)
        # One isolated optimum behind a misleading maximum at the grid centre.
        head = profile[0]
        score = 1 if head == ("cone", 6, 2) else .85 - .1 * (abs(head[1] - 4) + abs(head[2] - 4))
        return dict(design=design, valid=True, aggregate_score=score)

    result = ParetoOptimizer().run(evaluate, space, cfg)
    assert result["evaluation_count"] == len(visits)
    return visits, result


@pytest.mark.parametrize("count,size", [(1, 30), (2, 180)])
def test_exact_set_by_independent_joint_enumeration(count, size, db):
    cfg = config(count)
    expected = set()
    for diameters in product(range(2, 7), repeat=count + 1):
        for kinds in product(("cylinder", "cone"), repeat=count):
            joints = tuple(zip(kinds, diameters, diameters[1:]))
            if all(kind != "cylinder" or a == b for kind, a, b in joints):
                expected.add(joints)

    assert coverage_plan(cfg) == dict(mode="exact", domain_size=size, linear_evaluations=size)
    visits, result = run(cfg, db)
    assert len(visits) == len(expected) == size
    assert set(visits) == expected == {shape(p) for p in iter_exact_profiles(cfg)}
    assert result["generations_completed"] == (size + 12) // 13
    assert max(r["aggregate_score"] for r in result["pareto_front"]) == 1


@pytest.mark.parametrize("population,generations,budget,expected", [(1, 20, 9, 9), (7, 2, 0, 14), (3, 5, 14, 14)])
def test_thin_budgets_move_without_replacement(population, generations, budget, expected, db):
    cfg = config(2, population, generations, budget)
    assert coverage_plan(cfg) == dict(mode="hybrid", domain_size=180, linear_evaluations=expected)
    visits, result = run(cfg, db)
    assert len(set(visits)) == len(visits) == expected
    assert result["generations_completed"] == (expected + population - 1) // population
    assert visits == run(cfg, db)[0] and visits != run(cfg, db, seed=71)[0]
    assert len({tuple(s[0] for s in v) for v in visits[:4]}) == 4
    assert {d for v in visits[:4] for _, a, b in v for d in (a, b)} == {2, 6}
    with pytest.raises(ValueError):
        list(iter_exact_profiles(cfg))


@pytest.mark.parametrize("count,ticks,budget", [(1, 5, 25), (2, 5, 30), (2, 5, 180), (2, 1, 3), (2, 2, 18)])
def test_unique_bores_before_equivalent_constructions(count, ticks, budget, db):
    cfg = config(count, population=1, generations=budget, budget=budget)
    cfg["geometry_constraints"]["diameter_cm"]["max"] = ticks + 1
    visits, _ = run(cfg, db)
    n = min(budget, ticks ** (count + 1))
    bores = [(v[0][1], *(s[2] for s in v)) for v in visits]
    assert len(set(bores[:n])) == n
    assert len(set(bores)) == n
    assert len(visits) == len(set(visits)) == budget


def test_large_grid_is_not_materialized(db):
    cfg = config(2, population=1, generations=12)
    cfg["geometry_constraints"]["diameter_cm"]["step"] = 1e-8
    n = 400_000_001
    assert coverage_plan(cfg) == dict(mode="hybrid", domain_size=n * (n + 1)**2, linear_evaluations=12)
    visits, result = run(cfg, db)
    assert len(set(visits)) == 12
    assert result["generations_completed"] == 12


def test_free_lengths_mix_extremes_and_variation(db):
    cfg = config(1, population=14, generations=3, budget=37)
    g = cfg["geometry_constraints"]
    g["body_segments"].update(min_length_cm=80, max_length_cm=119, max_count=2)
    assert coverage_plan(cfg)["domain_size"] is None
    visits, result = run(cfg, db)
    origins = {c["genome"]["metadata"]["origin"] for c in result["evaluated"]}
    assert {"coverage_wide", "coverage_edge", "mutation"} <= origins
    assert len(visits) == 37 and result["generations_completed"] == 3
    assert visits == run(cfg, db)[0]
    assert {v[0][1] for v in visits} >= {2, 6}


def test_saturation_is_not_a_certificate(db):
    cfg = config()
    cfg["geometry_constraints"].update(allow_steps=True, diameter_cm=dict(min=4, max=4, step=.1))
    assert coverage_plan(cfg)["mode"] == "hybrid"
    visits, _ = run(cfg, db)
    assert len(visits) == len(set(visits)) == 2


def test_classic_default_and_opt_in_diverge_with_single_parent(db):
    cfg = config(population=1, generations=8)
    visits, _ = run(cfg, db)
    assert len(set(visits)) == 8
    del cfg["optimization"]["search_mode"]
    legacy = run(cfg, db)
    assert len(set(legacy[0])) == 1
    cfg["optimization"]["search_mode"] = "classic"
    assert run(cfg, db) == legacy


def test_refuse_exact_if_decode_moves_a_grid_point(db, monkeypatch):
    cfg = config()
    space = SearchSpace(cfg, db)
    monkeypatch.setattr(space, "decode", lambda genome: dict(segments=[]))
    with pytest.raises(ValueError, match="decoded construction"):
        ParetoOptimizer().run(lambda g: pytest.fail("unexpected evaluation"), space, cfg)
