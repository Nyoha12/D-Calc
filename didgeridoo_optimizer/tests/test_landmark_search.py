"""User-facing landmark profile behavior across search, evaluation and reports."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest
import yaml

from didgeridoo_optimizer.geometry.profile_waists import profile_waists
from didgeridoo_optimizer.materials import MaterialDatabase
from didgeridoo_optimizer.optimization.bore_identity import bore_identity
from didgeridoo_optimizer.optimization.coverage_report import search_plan
from didgeridoo_optimizer.optimization.coverage_search import coverage_plan
from didgeridoo_optimizer.optimization.pareto import ParetoOptimizer
from didgeridoo_optimizer.optimization.search_space import SearchSpace, search_space_errors
from didgeridoo_optimizer.pipeline.evaluate_linear import LinearEvaluationPipeline
from didgeridoo_optimizer.pipeline.run_optimizer import OptimizerRunner
from didgeridoo_optimizer.pipeline.tolerance_audit import load_inputs
from didgeridoo_optimizer.reporting.summaries import profile_readout


ROOT = Path(__file__).resolve().parents[2]
SPECS = ROOT / "project_specs"
EXAMPLE = SPECS / "CONFIG_LANDMARK_EXAMPLE.yaml"
REQUEST = SPECS / "examples/tolerance_audit/landmark_request.json"


@pytest.fixture(scope="module")
def db():
    return MaterialDatabase.from_yaml(SPECS / "materials_base_v1.yaml", auto_load_variant_rules=False)


@pytest.fixture
def config():
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))


def fixed(config, first=30, second=90, diameter=3.1):
    cfg = deepcopy(config)
    sections = cfg["geometry_constraints"]["landmark_profile"]["sections"]
    sections[1].update(end_cm=first, diameter_cm=3.1)
    sections[4].update(end_cm=second, diameter_cm=diameter)
    return cfg


@pytest.mark.parametrize("first,second", [(30, 90), (42, 90), (30, 100)])
def test_separate_minima_even_at_equal_diameters(config, db, first, second):
    space = SearchSpace(fixed(config, first, second), db)
    design = space.decode(space.sample_wide())
    assert design["metadata"]["landmark_profile"] is True
    assert "waist_profile" not in design["metadata"]
    necks = profile_waists(design["segments"])
    assert [(n["start_cm"], n["width_cm"], n["diameter_cm"]) for n in necks] == [
        (first, 5, 3.1), (second, 8, 3.1)]
    label = profile_readout({"design": design}).description
    assert f"col 1 de {first} à {first+5} cm" in label
    assert f"col 2 de {second} à {second+8} cm" in label
    assert profile_readout({"design": space.builder.build(design)}).description == label


def test_local_motion_changes_only_the_expected_mesh_and_reaches_solver(config, db):
    responses = []
    meshes = []
    for cfg in [fixed(config), fixed(config, first=42), fixed(config, second=100)]:
        space = SearchSpace(cfg, db)
        result = LinearEvaluationPipeline().evaluate(space.decode(space.sample_random()), cfg, db)
        assert not result["errors"] and np.isfinite(result["zin"]).all()
        responses.append(result["zin"])
        physical = result["design"].segments
        assert [physical[i].position_end_cm for i in [0, 3, 6, 7]] == [10, 65, 120, 150]
        meshes.append([s.d_in_cm for s in result["analysis_design"].segments])
    a, b, c = meshes
    assert len(a) == len(b) == len(c) == 150
    assert a[:10] == b[:10] and a[10:65] != b[10:65] and a[65:] == b[65:]
    assert a[:65] == c[:65] and a[65:120] != c[65:120] and a[120:] == c[120:]
    for response in responses[1:]:
        assert not np.allclose(responses[0], response)


@pytest.mark.parametrize("mode", ["classic", "coverage"])
def test_lineage_and_locks_survive_mixed_offspring(config, db, mode):
    config["optimization"].update(search_mode=mode, random_initial_population=10, linear_budget=30)
    # Count distinct bores only when the material is fixed.
    config["geometry_constraints"]["total_length_cm"] = dict(min=150, max=150)

    def simulate():
        space = SearchSpace(config, db)
        assert space.bounds.layouts == [(7, True)]

        def evaluate(genome):
            before = deepcopy(genome)
            state = space.rng.getstate()
            design = space.decode(genome)
            assert genome == before and genome == space.repair_genome(genome)
            assert space.rng.getstate() == state
            assert not space.validator.validate(space.builder.build(design), config)
            segments = design["segments"]
            assert segments == genome["body_segments"] + [genome["bell"]]
            assert len({s["material_id"] for s in segments}) == 1
            assert sum(s["length_cm"] for s in segments) == 150
            assert sum(s["length_cm"] for s in segments[:4]) == 65
            assert segments[-1]["length_cm"] == 30
            first, second = profile_waists(segments)
            assert 25 <= first["start_cm"] <= 45 and first["width_cm"] == 5
            assert 80 <= second["start_cm"] <= 105 and second["width_cm"] == 8
            return dict(design=design, valid=True, aggregate_score=1)

        results = ParetoOptimizer().run(evaluate, space, config)
        assert results["evaluation_count"] == 30
        return [bore_identity(row) for row in results["evaluated"]]

    observed = simulate()
    assert observed == simulate()
    assert len(set(observed)) >= (30 if mode == "coverage" else 10)


def test_same_shape_in_two_materials_remains_two_constructions(config, db):
    cfg = fixed(config)
    cfg["materials"]["allowed_materials"].append("oak")
    space = SearchSpace(cfg, db)

    def evaluate(genome):
        design = space.decode(genome)
        assert len({s["material_id"] for s in design["segments"]}) == 1
        return dict(design=design, valid=True, aggregate_score=1)

    rows = ParetoOptimizer().run(evaluate, space, cfg)["evaluated"]
    assert len(rows) == 2 and len({bore_identity(row) for row in rows}) == 1
    assert {row["result"]["design"]["segments"][0]["material_id"]
            for row in rows} == {"oak", "pvc_pressure"}


def test_mixed_material_sampling_counts_constructions_separately(config, db):
    config["optimization"].update(random_initial_population=10, linear_budget=30)
    config["materials"]["allowed_materials"].append("oak")
    space = SearchSpace(config, db)

    def evaluate(genome):
        design = space.decode(genome)
        assert len({s["material_id"] for s in design["segments"]}) == 1
        return dict(design=design, valid=True, aggregate_score=1)

    rows = ParetoOptimizer().run(evaluate, space, config)["evaluated"]
    keys = [(bore_identity(row), row["result"]["design"]["segments"][0]["material_id"])
            for row in rows]
    assert len(set(keys)) == len(keys) == 30
    assert len({bore for bore, _ in keys}) >= 27


def test_mutating_an_explicit_length_can_move_a_free_joint(config, db, monkeypatch):
    cfg = fixed(config)
    sections = cfg["geometry_constraints"]["landmark_profile"]["sections"]
    sections[1]["end_cm"] = [25, 45]
    sections[3]["length_cm"] = [20, 35]
    space = SearchSpace(cfg, db)
    profile = space.bounds.linked_profile
    parent = space.sample_random()
    old = parent["body_segments"][3]["length_cm"]
    target = 20 if old != 20 else 35
    key = "sections.3.length_cm"
    draw = profile.draw
    donor = draw(space.rng, preferred={key: target})
    monkeypatch.setattr(profile, "draw", lambda rng, **kw: draw(rng, **kw) if kw.get("preferred") else donor)
    choose = space.rng.choice
    monkeypatch.setattr(space.rng, "choice", lambda options: key if key in options else choose(options))
    child = space.mutate(parent)
    body = child["body_segments"]
    assert body[3]["length_cm"] == target
    assert sum(s["length_cm"] for s in body[:4]) == 65
    assert body[4:] == parent["body_segments"][4:]


def test_invalid_local_move_does_not_get_silently_refitted(config, db):
    space = SearchSpace(fixed(config), db)
    g = space.sample_random()
    for i, j in [(1, 3), (2, 1), (3, 4), (4, 6), (5, 4)]:
        bad = deepcopy(g)
        bad["body_segments"][i]["length_cm"] += 1
        bad["body_segments"][j]["length_cm"] -= 1
        assert not space.is_valid_genome(bad)
        with pytest.raises(ValueError):
            space.decode(bad)


def test_preview_propagates_a_later_lock_and_preserves_input(config):
    raw = config["geometry_constraints"]["landmark_profile"]
    raw["sections"][3]["length_cm"] = [20, 25]
    before = deepcopy(config)
    plan = search_plan(config)["landmark_profile"]
    assert plan["locked"]["sections.3.end_cm"] == 65
    assert plan["ranges"]["sections.1.end_cm"] == [35, 40]
    assert plan["axial_step_cm"] == .1 and plan["body_segments"] == 7
    assert plan["bell_kind"] == "conical"
    assert config == before


def test_small_closed_free_grid_must_not_replace_a_landmark(config, db):
    geometry = config["geometry_constraints"]
    geometry["body_segments"] = dict(min_count=2, max_count=2, min_length_cm=75, max_length_cm=75)
    geometry["diameter_cm"] = dict(min=3, max=4, step=1)
    geometry["landmark_profile"] = dict(inlet_diameter_cm=4, sections=[
        dict(kind="narrow", length_cm=75, diameter_cm=3),
        dict(kind="expand", length_cm=75, diameter_cm=4)])
    config["topology"]["allow_bell"] = False
    config["optimization"].update(random_initial_population=10, linear_budget=25)
    assert coverage_plan(config)["mode"] == "hybrid"
    space = SearchSpace(config, db)
    assert space.is_valid_genome(space.sample_random())
    del geometry["landmark_profile"]
    assert coverage_plan(config)["mode"] == "exact"


@pytest.mark.parametrize("error", ["mixed", "misplaced", "infeasible", "step", "unknown", "null"])
def test_errors_before_output_creation(config, tmp_path, error):
    geometry = config["geometry_constraints"]
    if error == "mixed":
        geometry["waist_profile"] = {}
    elif error == "misplaced":
        config["landmark_profile"] = geometry.pop("landmark_profile")
    elif error == "infeasible":
        geometry["landmark_profile"]["sections"][3]["end_cm"] = 20
    elif error == "step":
        geometry["landmark_profile"]["sections"][1]["end_cm"] = 31.05
    elif error == "unknown":
        geometry["landmark_profile"]["sections"][1]["width_mm"] = 15
    else:
        geometry["landmark_profile"] = None
    assert search_space_errors(config)
    config["materials"]["database_file"] = str(SPECS / "materials_base_v1.yaml")
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(config))
    out = tmp_path / "out"
    runner = OptimizerRunner()
    preview = runner.dry_run(path, output_dir_override=out)
    assert not preview["ok"] and preview["errors"] and preview["search_plan"] is None
    with pytest.raises(ValueError):
        runner.load_context(path, output_dir_override=out)
    assert not out.exists()


@pytest.mark.parametrize("kind,key", [("powerlaw", "power"), ("exponential", "flare_parameter")])
def test_bell_curvature_can_vary_with_both_waists_locked(config, db, kind, key):
    cfg = fixed(config)
    bell = cfg["geometry_constraints"]["landmark_profile"]["sections"][-1]
    bell.update(kind=kind, **{key: [1.1, 2.8]})
    space = SearchSpace(cfg, db)
    a, b = [space.decode(space.sample_random()) for _ in range(2)]
    assert a["segments"][:-1] == b["segments"][:-1]
    assert bore_identity({"design": a}) != bore_identity({"design": b})
    for d in (a, b):
        assert len(profile_waists(d["segments"])) == 2
        tail = d["segments"][-1]
        assert tail["kind"] == "flare_" + kind
        assert 1.1 <= tail["profile_params"][key] <= 2.8


def test_point_plateau_and_intermediate_slope_changes(config, db):
    cfg = fixed(config)
    rows = cfg["geometry_constraints"]["landmark_profile"]["sections"]
    rows[2:3] = []  # Point at 30 cm.
    rows.insert(1, dict(kind="narrow", end_cm=20, diameter_cm=3.6))
    rows[5:6] = [dict(kind="straight", length_cm=3), dict(kind="straight", length_cm=5)]
    space = SearchSpace(cfg, db)
    design = space.decode(space.sample_random())
    necks = profile_waists(design["segments"])
    assert [n["width_cm"] for n in necks] == [0, 8]
    label = profile_readout({"design": design}).description
    assert "col 1 à 30 cm" in label and "col 2 de 90 à 98 cm" in label
    assert len(necks[0]["fields"]) == 2 and len(necks[1]["fields"]) == 6


def test_from_example_to_native_tolerance_job(tmp_path):
    runner = OptimizerRunner()
    out = tmp_path / "results"
    plan = runner.dry_run(EXAMPLE, output_dir_override=out)
    assert plan["ok"] and not out.exists()
    assert plan["search_plan"]["landmark_profile"]["sections"][2] == "straight"
    run = runner.run(EXAMPLE, output_dir_override=out)
    assert run["search_coverage"]["distinct_bores"] == run["search_coverage"]["evaluations"] == 12
    exports = run["exports"]
    label = Path(exports["interpretation_txt"]).read_text(encoding="utf-8")
    assert label.count("col 1 de ") == label.count("col 2 de ") == 3
    result = Path(exports["best_design_bundle"]["result_json"])
    folder = tmp_path / "prepared"
    child = subprocess.run([
        sys.executable, "-B", "-m", "tools.prepare_profile_audit", "--result", str(result),
        "--config", str(EXAMPLE), "--request", str(REQUEST), "--waist", "2",
        "--diameter-delta-mm", "0.2", "--origin", "synthetic example",
        "--output-dir", str(folder)], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert child.returncode == 0, child.stderr
    load_inputs(folder / "job.json")
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    assert job["coverage"] == {"kind": "finite"} and len(job["scenarios"]) == 3
    assert len(job["uncertainties"]) == 1
    assert set(job["uncertainties"][0]["fields"]) == {
        "segments.4.d_out_cm", "segments.5.d_in_cm", "segments.5.d_out_cm", "segments.6.d_in_cm"}
