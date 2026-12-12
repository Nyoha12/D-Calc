"""Classic search: profiles survive selection, refinement and export (synthetic scores)."""
import csv
from io import StringIO
import json
from unittest.mock import Mock, patch

import pytest
import yaml

from didgeridoo_optimizer.geometry import DesignBuilder
from didgeridoo_optimizer.optimization import FinalSelector
from didgeridoo_optimizer.pipeline import run_optimizer as cli
from didgeridoo_optimizer.reporting.ranking import rank
from .test_fixed_design_input import minimal_config
from .test_required_objectives import config


def result(name, score, position=30, *, flare=None, materials=("a", "b"), hz=70):
    def seg(kind, length, start, end, material, **params):
        return dict(kind=kind, length_cm=length, d_in_cm=start, d_out_cm=end,
                    material_id=material, profile_params=params)

    segments = [seg("cone", position, 3.8, 3.1, materials[0]),
                seg("cone", 120 - position, 3.1, 5, materials[1])]
    if flare is None:
        segments.append(seg("cone", 30, 5, 7, "a"))
    else:
        segments.append(seg("flare_powerlaw", 30, 5, 7, "a", power=flare))
    design = DesignBuilder().build(dict(id=name, segments=segments))
    return dict(design_id=name, valid=True, design=design, aggregate_score=score,
                features=dict(f0_hz=hz, peak_count=1), objective_scores=dict(material_simplicity=score))


def names(items):
    return [c["result"]["design_id"] for c in items]


@pytest.mark.parametrize("method", ["weighted_sum", "minimax", "knee"])
def test_profile_not_parent_or_f0_bin(method):
    cfg = config(final_selector=method)
    left = result("same", .95)
    right = result("same", .9, 90)
    duplicate = result("other-id", .6, 90)
    duplicate["design"] = duplicate["design"].as_dict()
    duplicate["design"]["metadata"]["source"] = "annotation"
    entries = [duplicate, left, dict(genome={"id": "same"}, result=right),
               result("ineligible", 1., hz=70.1), result("swap", .8, materials=("b", "a")),
               result("bell-2", .7, flare=2), result("bell-3", .5, flare=3)]
    both = rank(entries, cfg)
    assert len({c["report_diversity_key"] for c in both}) == 5
    for ranked in (both, FinalSelector().rank_top_n(entries, 6, method, cfg)):
        assert names(ranked) == ["same", "same", "swap", "bell-2", "bell-3"]
        assert [c["result"]["design"].segments[0].length_cm for c in ranked[:2]] == [30, 90]


def alternatives():
    return [result("first", .9), result("similar", .8, 90), result("other", .7, flare=2),
            result("last", .6, flare=3)]


@pytest.mark.parametrize("diverse,count,expected", [
    (True, 1, ["first"]), (True, 2, ["first", "other"]),
    (True, 3, ["first", "other", "similar"]),
    (True, 4, ["first", "similar", "other", "last"]), (False, 2, ["first", "similar"]),
])
def test_shortlists_select_representatives_only_when_truncated(diverse, count, expected):
    cfg = config(diversify_profiles=diverse, keep_top_n_linear=count, final_selector="weighted_sum")
    entries = alternatives() + [result("copy", .3), result("reject", 1., hz=71)]
    direct = FinalSelector().rank_top_n(entries, count, "weighted_sum", cfg)
    assert names(direct) == expected
    pareto = Mock()
    pareto.run.return_value = dict(evaluated=entries, pareto_front=[], evaluation_count=6)
    ctx = dict(search_space=Mock(), pareto=pareto, linear_pipeline=Mock(), material_db={})
    linear = cli.OptimizerRunner().run_linear_phase(cfg, ctx)
    assert names(linear["ranked"]) == expected
    assert len(linear["evaluated"]) == linear["evaluation_count"] == 6


@pytest.mark.parametrize("stage", ["robustness", "nonlinear"])
def test_refinement_consumes_only_unique_eligible_profiles(stage):
    cfg = config(diversify_profiles=True, top_n_for_robustness=2, top_n_for_nonlinear=2)
    evaluator = Mock()
    evaluator.evaluate.side_effect = lambda candidate, *_: candidate
    ctx = dict(robustness_pipeline=evaluator, nonlinear_pipeline=evaluator, material_db={}, materials_path=None)
    entries = [result("reject", 1., hz=72), result("twin", .3), *alternatives()]
    runner = cli.OptimizerRunner()
    refine = runner.run_robustness_phase if stage == "robustness" else runner.run_nonlinear_phase
    refined = refine(entries, cfg, ctx)
    assert refined["selected_count"] == evaluator.evaluate.call_count == 2
    assert [call.args[0]["design_id"] for call in evaluator.evaluate.call_args_list] == ["first", "other"]


def test_sparse_failure_retires_only_evaluated_profile(tmp_path):
    runner = cli.OptimizerRunner()
    cfg = config(top_n_for_robustness=1)
    linear = dict(ranked=rank([result("same", .95), result("same", .8, 90)], cfg))
    evaluator = Mock()
    evaluator.evaluate.return_value = dict(design_id="same", valid=False, errors=["rejected"])
    ctx = dict(selector=FinalSelector(), robustness_pipeline=evaluator, material_db={}, output_dir=tmp_path)
    refined = runner.run_robustness_phase(linear["ranked"], cfg, ctx)
    summary = runner.finalize(linear, refined, {}, {}, cfg, ctx, 0)
    assert len(summary["top_20"]) == 1
    assert summary["best_design"]["result"]["design"].segments[0].length_cm == 90


def test_family_quota_keeps_winner_and_consistent_output_order(tmp_path):
    cfg = config(diversify_profiles=True, final_output_count=2, final_selector="knee")
    ctx = dict(selector=FinalSelector(), output_dir=tmp_path)
    summary = cli.OptimizerRunner().finalize(dict(ranked=rank(alternatives(), cfg)), {}, {}, {}, cfg, ctx, 0)
    saved = json.loads((tmp_path / "optimizer_summary.json").read_text())
    assert saved == yaml.safe_load((tmp_path / "optimizer_summary.yaml").read_text())
    assert saved["best_design"] == saved["top_20"][0]
    assert names(saved["top_20"]) == names(summary["top_20"]) == ["first", "other"]
    assert saved["top_20"][1]["result"]["design"]["segments"][-1]["profile_params"] == {"power": 2}
    rows = list(csv.DictReader((tmp_path / "top20_scores.csv").read_text().splitlines()))
    assert [(r["report_rank"], r["design_id"]) for r in rows] == [("1", "first"), ("2", "other")]


def test_preflight_reports_limits_without_starting_search(tmp_path):
    cfg = minimal_config()
    cfg["optimization"] = dict(random_initial_population=4, generations=3, linear_budget=7,
                               keep_top_n_linear=3, diversify_profiles=True)
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    outputs = tmp_path / "outputs"
    with patch.object(cli, "MaterialDatabase") as database, patch.object(cli, "SearchSpace") as space:
        dry = cli.OptimizerRunner().dry_run(path, output_dir_override=outputs)
        assert dry["ok"] and not outputs.exists()
        assert dry["search_plan"] == dict(population=4, generations=3, linear_evaluations=7,
                                           retained_linear=3, diversify_profiles=True)
        database.from_yaml.assert_not_called()
        space.assert_not_called()


@pytest.mark.parametrize("option", ["diversify_profiles", "linear_budget", "min_count"])
def test_preflight_rejects_bad_search_options_before_creating_output(tmp_path, option):
    cfg = minimal_config()
    if option == "min_count":
        cfg["geometry_constraints"]["body_segments"]["min_count"] = 2  # maximum 1
        error = "body_segments"
    else:
        cfg["optimization"] = {option: "true" if option == "diversify_profiles" else -1}
        error = option
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    outputs = tmp_path / "outputs"
    argv = ["--config", str(path), "--output-dir", str(outputs)]
    stdout, stderr = StringIO(), StringIO()
    with patch.object(cli, "MaterialDatabase") as database:
        assert cli.main(argv + ["--dry-run"], stdout=stdout, stderr=stderr) == 1
        dry = json.loads(stdout.getvalue())
        assert not dry["ok"] and dry["search_plan"] is None and error in " ".join(dry["errors"])
        assert cli.main(argv, stdout=StringIO(), stderr=stderr) == 1
        assert error in stderr.getvalue() and not outputs.exists()
        database.from_yaml.assert_not_called()


def test_preflight_leaves_material_lookup_to_real_search_before_output(tmp_path):
    cfg = minimal_config()
    cfg["materials"]["allowed_materials"] = ["missing_material_for_search"]
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    outputs = tmp_path / "outputs"
    runner = cli.OptimizerRunner()
    assert runner.dry_run(path, output_dir_override=outputs)["ok"]
    with pytest.raises((ValueError, KeyError), match="missing_material_for_search"):
        runner.load_context(path, output_dir_override=outputs)
    assert not outputs.exists()
