"""Hybrid exploration under joint constraints, with synthetic evaluations."""
from itertools import combinations, combinations_with_replacement
from pathlib import Path

import pytest

from didgeridoo_optimizer.materials import MaterialDatabase
from didgeridoo_optimizer.optimization.coverage_report import search_coverage
from didgeridoo_optimizer.optimization.pareto import ParetoOptimizer
from didgeridoo_optimizer.optimization.search_space import SearchSpace


@pytest.fixture(scope="module")
def materials():
    path = Path(__file__).resolve().parents[2] / "project_specs/materials_base_v1.yaml"
    return MaterialDatabase.from_yaml(path, auto_load_variant_rules=False)


def monotone(count=4, pop=10, generations=3):
    return dict(
        optimization=dict(search_mode="coverage", random_initial_population=pop, generations=generations),
        materials=dict(allowed_materials=["pvc_pressure"]),
        topology=dict(allow_bell=False),
        geometry_constraints=dict(
            allow_steps=False, allow_reverse_taper=False,
            body_segments=dict(min_count=count, max_count=count,
                               min_length_cm=120 / count, max_length_cm=120 / count),
            diameter_cm=dict(min=2, max=6, step=1),
        ),
    )


def test_ordered_sampling_bijection(materials, monkeypatch):
    cfg = monotone(count=3)
    space = SearchSpace(cfg, materials, rng_seed=3)
    draws = iter(combinations(range(2, 10), 4))

    def choose(nodes, size):
        assert nodes == range(2, 10) and size == 4
        return list(reversed(next(draws)))

    monkeypatch.setattr(space.rng, "sample", choose)
    expected = list(combinations_with_replacement(range(2, 7), 4))
    actual = []
    for _ in expected:
        segments = space.decode(space.sample_wide())["segments"]
        actual.append((segments[0]["d_in_cm"], *(s["d_out_cm"] for s in segments)))
    assert actual == expected


def evaluate(space):
    def judge(genome):
        design = space.decode(genome)
        assert not space.validator.validate(space.builder.build(design), space.config)
        return dict(design=design, valid=True, aggregate_score=0.5)

    return ParetoOptimizer().run(judge, space, space.config)


def test_hybrid_bores_across_generations_and_budget(materials):
    cfg = monotone()
    cfg["optimization"]["linear_budget"] = 27
    run = evaluate(SearchSpace(cfg, materials, rng_seed=109))
    assert run == evaluate(SearchSpace(cfg, materials, rng_seed=109))
    report = search_coverage(cfg, run, {}, {})
    assert report["mode"] == "hybrid" and not report["linear_domain_exhausted"]
    assert report["distinct_bores"] == report["distinct_profiles"] == report["evaluations"] == 27
    assert run["generations_completed"] == 3


def test_displaced_variant_can_return_with_population_one(materials, monkeypatch):
    cfg = monotone(count=1, pop=1, generations=5)
    space = SearchSpace(cfg, materials, rng_seed=17)

    def trial(kind, d):
        return space.repair_genome(dict(body_segments=[dict(
            length_cm=120, kind=kind, d_in_cm=d, d_out_cm=d, material_id="pvc_pressure")]))
    first, alias, fresh = trial("cylinder", 3), trial("cone", 3), trial("cylinder", 4)
    proposals = iter([first, alias, fresh])
    calls = []

    def draw(*args, **kwargs):
        calls.append(None)
        return next(proposals, alias)

    monkeypatch.setattr(space, "sample_wide", draw)
    monkeypatch.setattr(space, "mutate", draw)
    run = evaluate(space)
    assert [r["genome"] for r in run["evaluated"]] == [first, fresh, alias]
    assert len(calls) <= 8 * cfg["optimization"]["generations"]
    report = search_coverage(cfg, run, {}, {})
    assert report["distinct_bores"] == 2 and report["distinct_profiles"] == 3
    assert not report["linear_domain_exhausted"]


def test_fixed_bore_material_comparison_survives(materials, monkeypatch):
    cfg = monotone(count=1, pop=2, generations=1)
    cfg["materials"]["allowed_materials"].append("abs")
    space = SearchSpace(cfg, materials, rng_seed=13)

    def trial(mid, d):
        return space.repair_genome(dict(body_segments=[dict(
            length_cm=120, kind="cylinder", d_in_cm=d, d_out_cm=d, material_id=mid)]))

    proposals = iter([trial("pvc_pressure", 3), trial("abs", 3), trial("abs", 4)])
    monkeypatch.setattr(space, "sample_wide", lambda **kw: next(proposals))
    report = search_coverage(cfg, evaluate(space), {}, {})
    assert report["distinct_profiles"] == 2 and report["distinct_bores"] == 1
    assert report["repeated_bore_evaluations"] == 1


def test_many_equivalent_variants_do_not_trigger_duplicate_stop(materials, monkeypatch):
    cfg = monotone(count=7, pop=40, generations=1)
    cfg["geometry_constraints"]["diameter_cm"].update(min=4, max=4)
    space = SearchSpace(cfg, materials, rng_seed=3)
    calls = []

    def draw(**kwargs):
        index = len(calls) % 40
        calls.append(index)
        return space.repair_genome(dict(body_segments=[
            dict(kind="cone" if index & (1 << bit) else "cylinder", length_cm=120 / 7,
                 d_in_cm=4, d_out_cm=4, material_id="pvc_pressure") for bit in range(7)
        ]))

    monkeypatch.setattr(space, "sample_wide", draw)
    report = search_coverage(cfg, evaluate(space), {}, {})
    assert report["distinct_bores"] == 1
    assert report["distinct_profiles"] == report["evaluations"] == 40
    assert len(calls) <= 8 * 40
