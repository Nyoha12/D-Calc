"""Coverage accounts for tried profiles and later evidence, not acoustic quality."""
import json
from unittest.mock import patch

import pytest
import yaml

from didgeridoo_optimizer.optimization.coverage_report import search_coverage
from didgeridoo_optimizer.pipeline import run_optimizer as cli
from .test_fixed_design_input import minimal_config
from .test_profile_choice import result
from .test_required_objectives import config


def test_coverage_counts_observations_not_ids_or_successes(tmp_path):
    cfg = config()
    first = result("same", .8)
    other = result("same", .7, position=90)
    duplicate = result("copy", .8)
    duplicate["design"] = duplicate["design"].as_dict()
    rejected = result("reject", .99, flare=2, hz=71)
    missing = dict(valid=False, design_id="unknown")
    linear = dict(evaluated=[first, other, duplicate, rejected, missing], ranked=[first, other])
    robustness = dict(evaluated=[
        dict(first, robustness=dict(scenario_results=[dict(robust_scenario_score=0)])),
        dict(other, robustness={}),
    ])
    nonlinear = dict(evaluated=[
        dict(first, nonlinear=dict(onset_detected=False)),
        dict(other, nonlinear=dict(enabled=False, onset_detected=True)),
    ])
    payload = cli.OptimizerRunner().finalize(linear, robustness, nonlinear, {}, cfg, {"output_dir": tmp_path}, 0)
    report = payload["search_coverage"]
    assert report == json.loads((tmp_path / "optimizer_summary.json").read_text())["search_coverage"]
    assert report == yaml.safe_load((tmp_path / "optimizer_summary.yaml").read_text())["search_coverage"]
    assert report["mode"] == "classic" and report["domain_size"] is None
    assert not report["linear_domain_exhausted"]
    assert report["evaluations"] == 5 and report["distinct_profiles"] == 3
    assert report["repeated_evaluations"] == report["unidentified_evaluations"] == 1
    assert report["admissible_profiles"] == report["retained_profiles"] == 2
    assert report["observed_families"] == 2 and report["families_without_refinement"] == 1
    for stage in ("robustness", "nonlinear"):
        assert report[stage]["calls"] == report[stage]["distinct_profiles"] == 2
        assert report[stage]["profiles_with_data"] == report[stage]["families_without_data"] == 1
    assert report["robustness"]["unavailable_calls"] == report["nonlinear"]["disabled_calls"] == 1
    note = (tmp_path / "post_run_interpretation.txt").read_text(encoding="utf-8")
    assert "3 constructions distinctes" in note and "1 sans appel" in note and "non établie" in note


@pytest.mark.parametrize("bad", [True, None, "Coverage", "exact", {}])
def test_bad_mode_before_materials_and_output(tmp_path, bad):
    cfg = minimal_config()
    cfg["optimization"] = {"search_mode": bad}
    path, dest = tmp_path / "in.yaml", tmp_path / "out"
    path.write_text(yaml.safe_dump(cfg))
    runner = cli.OptimizerRunner()
    with patch.object(cli, "MaterialDatabase") as database:
        preview = runner.dry_run(path, output_dir_override=dest)
        assert not preview["ok"] and preview["search_plan"] is None
        assert "search_mode" in " ".join(preview["errors"])
        with pytest.raises(ValueError, match="search_mode"):
            runner.load_context(path, output_dir_override=dest)
        database.from_yaml.assert_not_called()
        assert not dest.exists()


def test_missing_trial_history_and_disabled_control():
    report = search_coverage(
        {"nonlinear_simulation": {"enabled": False}}, {"evaluation_count": 4}, {}, {},
    )
    assert report["evaluations"] == report["unidentified_evaluations"] == 4
    assert report["repeated_evaluations"] == report["distinct_profiles"] == 0
    assert not report["nonlinear_enabled"] and report["nonlinear"]["calls"] == 0


def test_invalid_geometry_before_coverage_preview():
    cfg = minimal_config()
    cfg["optimization"] = {"search_mode": "coverage"}
    cfg["geometry_constraints"]["diameter_cm"]["step"] = 0
    errors, plan = cli._preflight(cfg)
    assert plan is None and "diameter_cm" in " ".join(errors)


def small_grid():
    cfg = minimal_config()
    cfg["materials"]["allowed_materials"] = ["pvc_pressure"]
    cfg["geometry_constraints"].update(
        allow_steps=False, diameter_cm=dict(min=2, max=6, step=1),
        body_segments=dict(min_count=1, max_count=1, min_length_cm=100, max_length_cm=100),
    )
    cfg["optimization"] = dict(search_mode="coverage", random_initial_population=10, generations=4)
    return cfg


@pytest.mark.parametrize("budget, mode, limit", [(40, "exact", 30), (29, "hybrid", 29)])
def test_grid_budget_preview_without_sampling(tmp_path, budget, mode, limit):
    cfg = small_grid()
    cfg["optimization"]["linear_budget"] = budget
    path, dest = tmp_path / "in.yaml", tmp_path / "out"
    path.write_text(yaml.safe_dump(cfg))
    with patch.object(cli, "MaterialDatabase") as database, patch.object(cli, "SearchSpace") as space:
        plan = cli.OptimizerRunner().dry_run(path, output_dir_override=dest)["search_plan"]
        database.from_yaml.assert_not_called()
        space.assert_not_called()
    assert not dest.exists()
    assert plan["mode"] == mode and plan["domain_size"] == 30
    assert plan["linear_evaluations"] == plan["retained_linear"] == limit
    assert plan["budget_sufficient"] == (limit == 30)


def test_same_number_of_unique_profiles_does_not_prove_exhaustion():
    def row(kind, a, b):
        segment = dict(kind=kind, d_in_cm=a, d_out_cm=b, length_cm=100, material_id="pvc_pressure")
        return dict(valid=True, design=dict(segments=[segment]))

    ticks = range(2, 7)
    rows = [row("cylinder", a, a) for a in ticks] + [row("cone", a, b) for a in ticks for b in ticks]
    report = search_coverage(small_grid(), {"evaluated": rows}, {}, {})
    assert report["linear_domain_exhausted"] and report["families_without_refinement"] == 2
    rows[-1] = row("cone", 6, 7)  # 30 distinct constructions, one outside the grid
    report = search_coverage(small_grid(), {"evaluated": rows}, {}, {})
    assert report["distinct_profiles"] == 30 and not report["linear_domain_exhausted"]
