"""Exercise the requested landmarks through the actual optimizer and its CLI path."""
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from didgeridoo_optimizer.geometry import GeometryDiscretizer
from didgeridoo_optimizer.materials import MaterialDatabase
from didgeridoo_optimizer.optimization.bore_identity import bore_identity
from didgeridoo_optimizer.optimization.coverage_report import search_coverage
from didgeridoo_optimizer.optimization.coverage_search import coverage_plan, iter_exact_profiles
from didgeridoo_optimizer.optimization.pareto import ParetoOptimizer
from didgeridoo_optimizer.optimization.search_space import SearchSpace, search_space_errors
from didgeridoo_optimizer.pipeline.evaluate_linear import LinearEvaluationPipeline
from didgeridoo_optimizer.pipeline.run_optimizer import OptimizerRunner


SPECS = Path(__file__).resolve().parents[2] / "project_specs"
EXAMPLE = SPECS / "CONFIG_WAIST_EXAMPLE.yaml"


@pytest.fixture(scope="module")
def db():
    return MaterialDatabase.from_yaml(SPECS / "materials_base_v1.yaml", auto_load_variant_rules=False)


@pytest.fixture
def config():
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))


def point(position, **overrides):
    raw = dict(total_length_cm=150, inlet_diameter_cm=3.8, start_cm=position, width_cm=0,
               diameter_cm=3.1, body_exit_diameter_cm=5,
               bell=dict(start_cm=120, kind="conical", exit_diameter_cm=7))
    return {**raw, **overrides}


def test_two_minima_reach_the_passive_solver_at_the_requested_positions(config, db):
    responses = []
    for pos in (30, 90):
        config["geometry_constraints"]["waist_profile"] = point(pos)
        space = SearchSpace(config, db)
        design = space.decode(space.sample_random())
        result = LinearEvaluationPipeline().evaluate(design, config, db)
        assert not result["errors"]
        physical = result["design"].segments
        assert [(s.position_end_cm, s.d_in_cm, s.d_out_cm) for s in physical] == [
            (pos, 3.8, 3.1), (120, 3.1, 5.), (150, 5., 7.)]
        assert np.isfinite(result["zin"]).all() and len(result["zin"]) == 512
        responses.append(result["zin"])
    # No assumption about which instrument sounds better or which peak is higher.
    assert not np.allclose(*responses)


@pytest.mark.parametrize("change", [
    {"total_length_cm": 155}, {"inlet_diameter_cm": 4.1}, {"start_cm": 45},
    {"width_cm": 8}, {"diameter_cm": 3.2}, {"body_exit_diameter_cm": 5.3},
    {"bell": {"start_cm": 110}}, {"bell": {"exit_diameter_cm": 7.5}},
    {"bell": {"power": 3.5}},
])
def test_one_control_at_a_time_reaches_the_mesh(config, db, change):
    def mesh(update):
        raw = point(30, width_cm=6)
        raw["bell"].update(kind="powerlaw", power=1.5)
        if "bell" in update:
            raw["bell"].update(update["bell"])
        else:
            raw.update(update)
        config["geometry_constraints"]["waist_profile"] = raw
        space = SearchSpace(config, db)
        design = space.builder.build(space.decode(space.sample_wide()))
        return [(s.length_cm, s.d_in_cm) for s in GeometryDiscretizer().discretize(design).segments]

    assert mesh({}) != mesh(change)


def test_exponential_flare_reaches_the_mesh(config, db):
    meshes = []
    for value in (1, 4):
        raw = point(30)
        raw["bell"].update(kind="exponential", flare_parameter=value)
        config["geometry_constraints"]["waist_profile"] = raw
        space = SearchSpace(config, db)
        design = space.builder.build(space.decode(space.sample_random()))
        meshes.append([s.d_in_cm for s in GeometryDiscretizer().discretize(design).segments])
    assert meshes[0][:120] == meshes[1][:120] and meshes[0][120:] != meshes[1][120:]


def test_offspring_preserve_locks_continuity_material_limit_and_seed(config, db):
    config["geometry_constraints"]["total_length_cm"] = dict(min=150, max=150)
    config["materials"]["allowed_materials"].append("oak")

    def trials():
        space = SearchSpace(config, db)
        assert space.bounds.layouts == [(3, True)]
        for _ in range(12):
            a, b = space.sample_random(), space.sample_wide(edges=True)
            original = deepcopy([a, b])
            mutation, cross = space.mutate(a), space.crossover(a, b)
            assert [a, b] == original
            assert mutation["metadata"]["parent_ids"] == [a["id"]]
            assert cross["metadata"]["parent_ids"] == [a["id"], b["id"]]
            for genome in (a, b, mutation, cross):
                state = space.rng.getstate()
                assert space.repair_genome(genome) == genome
                design = space.decode(genome)
                assert design == space.decode(genome) and state == space.rng.getstate()
                assert design["metadata"]["waist_profile"] is True
                assert not space.validator.validate(space.builder.build(design), config)
                segments = design["segments"]
                assert segments == genome["body_segments"] + [genome["bell"]]
                assert len({s["material_id"] for s in segments}) == 1
                assert all(x["d_out_cm"] == y["d_in_cm"] for x, y in zip(segments, segments[1:]))
                first, neck, last, bell = segments
                assert first["d_in_cm"] == 3.8 and 30 <= first["length_cm"] <= 90
                assert neck["kind"] == "cylinder" and 4 <= neck["length_cm"] <= 12
                assert 3.0 <= neck["d_in_cm"] == neck["d_out_cm"] <= 3.4
                assert last["d_out_cm"] == 5 and bell["d_out_cm"] == 7
                assert 25 <= bell["length_cm"] <= 35
                assert 1.2 <= bell["profile_params"]["power"] <= 3.0
                assert sum(s["length_cm"] for s in segments) == 150
                yield bore_identity({"design": design})

    observed = list(trials())
    assert len(set(observed)) > 12 and observed == list(trials())


@pytest.mark.parametrize("mode", ["classic", "coverage"])
def test_nested_ranges_shrink_before_the_first_trial(config, db, tmp_path, mode):
    config["optimization"]["search_mode"] = mode
    # From 120 cm subtract a 10 cm waist and at least 2 cm of expanding body.
    raw = point([90, 130], width_cm=10)
    config["geometry_constraints"]["waist_profile"] = raw
    config["materials"]["database_file"] = str(SPECS / "materials_base_v1.yaml")
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(config))
    preview = OptimizerRunner().dry_run(path)
    assert preview["search_plan"]["waist_profile"]["ranges"]["start_cm"] == [90, 108]
    space = SearchSpace(config, db)

    def evaluate(genome):
        design = space.decode(genome)
        assert not space.validator.validate(space.builder.build(design), config)
        assert 90 <= design["segments"][0]["length_cm"] <= 108
        return dict(design=design, valid=True, aggregate_score=1)

    run = ParetoOptimizer().run(evaluate, space, config)
    assert run["evaluation_count"] == 12
    assert len({bore_identity(row) for row in run["evaluated"]}) > 1


def test_forbidden_profile_cannot_be_repaired_around_a_lock(config, db):
    config["geometry_constraints"]["waist_profile"] = point(30)
    space = SearchSpace(config, db)
    proposal = space.sample_random()
    proposal["body_segments"][0]["length_cm"] += 1
    proposal["body_segments"][1]["length_cm"] -= 1
    assert not space.is_valid_genome(proposal)
    with pytest.raises(ValueError):
        space.decode(proposal)


def test_locked_waist_prevents_free_grid_enumeration_and_false_exhaustion(config, db):
    geometry = config["geometry_constraints"]
    geometry["body_segments"] = dict(min_count=2, max_count=2, min_length_cm=75, max_length_cm=75)
    geometry["diameter_cm"] = dict(min=3, max=4, step=1)
    geometry["waist_profile"] = point(75, diameter_cm=3, inlet_diameter_cm=4, body_exit_diameter_cm=4)
    del geometry["waist_profile"]["bell"]
    config["topology"]["allow_bell"] = False
    config["optimization"].update(random_initial_population=10, linear_budget=25)
    assert coverage_plan(config)["mode"] == "hybrid"
    with pytest.raises(ValueError):
        list(iter_exact_profiles(config))
    space = SearchSpace(config, db)

    def evaluate(genome):
        return dict(design=space.decode(genome), valid=True, aggregate_score=1)

    run = ParetoOptimizer().run(evaluate, space, config)
    report = search_coverage(config, run, {}, {})
    assert report["evaluations"] == report["distinct_bores"] == 1
    assert report["domain_size"] is None and not report["linear_domain_exhausted"]
    del geometry["waist_profile"]
    assert coverage_plan(config)["mode"] == "exact"


@pytest.mark.parametrize("bad", [
    None, point(119), point(30, width_cm=[0, 5]), point(30, diameter_cm=3.15),
    point(30, width_mm=5), point(30, bell=dict(kind="conical", start_cm=160, exit_diameter_cm=7)),
])
def test_invalid_or_misplaced_controls_fail_before_outputs(config, tmp_path, bad):
    config["geometry_constraints"]["waist_profile"] = bad
    config["materials"]["database_file"] = str(SPECS / "materials_base_v1.yaml")
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(config))
    out = tmp_path / "results"
    runner = OptimizerRunner()
    preview = runner.dry_run(path, output_dir_override=out)
    assert not preview["ok"] and preview["errors"] and preview["search_plan"] is None
    with pytest.raises(ValueError):
        runner.load_context(path, output_dir_override=out)
    assert not out.exists()
    config["waist_profile"] = config["geometry_constraints"].pop("waist_profile")
    assert search_space_errors(config)


def test_documented_search_from_preview_to_saved_profiles(tmp_path):
    runner = OptimizerRunner()
    out = tmp_path / "run"
    preview = runner.dry_run(EXAMPLE, output_dir_override=out)
    assert preview["ok"] and not out.exists()
    plan = preview["search_plan"]["waist_profile"]
    assert plan["locked"]["total_length_cm"] == 150 and plan["body_segments"] == 3
    assert plan["ranges"]["bell.start_cm"] == [115, 125]
    assert plan["bell_kind"] == "powerlaw"
    payload = runner.run(EXAMPLE, output_dir_override=out)
    saved = json.loads(Path(payload["exports"]["summary_json"]).read_text(encoding="utf-8"))
    report = saved["search_coverage"]
    assert report["mode"] == "hybrid" and report["distinct_bores"] == report["evaluations"] == 12
    assert len(saved["top_20"]) == 3
    assert saved["best_design"]["result"]["design"]["metadata"]["waist_profile"] is True
    explanation = Path(payload["exports"]["interpretation_txt"]).read_text(encoding="utf-8")
    assert "centre" in explanation and "largeur" in explanation and "pavillon" in explanation
