"""Classic optimization: scores cannot compensate for rejected or missing checks."""
import csv
from io import StringIO
import json
from unittest.mock import Mock, patch

import pytest
import yaml

from didgeridoo_optimizer.optimization import FinalSelector, ParetoOptimizer, hard_constraints_ok
from didgeridoo_optimizer.pipeline import run_optimizer as cli
from didgeridoo_optimizer.pipeline.evaluate_linear import LinearEvaluationPipeline
from didgeridoo_optimizer.reporting.ranking import deduplicate, rank
from .test_fixed_design_input import minimal_config, minimal_design


def config(**optimization):
    return {
        "objectives": {
            "drone_f0": dict(enabled=True, hard_constraint=True, weight=0, target_range_hz=[68, 70]),
            "impedance_peaks": dict(enabled=True, hard_constraint=True, weight=0),
            "material_simplicity": dict(enabled=True),
        },
        "optimization": optimization,
        "reporting": dict(save_plots=False, save_best_design_plots=False),
    }


def entry(name, score, hz=70, valid=True, topology="straight"):
    result = dict(design_id=name, valid=valid, features=dict(f0_hz=hz, peak_count=1),
                  objective_scores=dict(material_simplicity=score), aggregate_score=score)
    return dict(genome=dict(id=name, topology=topology), result=result)


@pytest.mark.parametrize("method", ["knee", "weighted_sum", "minimax"])
@pytest.mark.parametrize("normalized", [False, True])
def test_filter_before_both_collisions_and_before_quota(method, normalized):
    cfg = config(final_selector=method)
    preferred = entry("preferred", .4)
    other = entry("other", .3, hz=68)
    same_diversity = entry("excess", .9, hz=70.1)
    same_id = entry("preferred", 1, hz=69, valid=False)
    if normalized:
        for c in (preferred, other, same_diversity, same_id):
            c["normalized_objectives"] = c["result"]["objective_scores"]
    for first in (True, False):
        group = [same_id, same_diversity, preferred, other]
        if first:
            group.reverse()
        assert len(deduplicate(group, cfg)) == 2
        for ranked in (rank(group, cfg), FinalSelector().rank_top_n(group, 10, method, cfg)):
            assert [r["result"]["design_id"] for r in ranked] == ["preferred", "other"]
            assert [r["aggregate_score"] for r in ranked] == [.4, .3]
        assert FinalSelector().select_best(group, method, cfg)["aggregate_score"] == .4
        assert FinalSelector().select_best([same_diversity, same_id], method, cfg) == {}


@pytest.mark.parametrize("normalized", [False, True])
def test_only_explicit_boolean_verdict_without_conflicts(normalized):
    candidate = entry("id", .9)
    if normalized:
        candidate["normalized_objectives"] = candidate["result"]["objective_scores"]
    result = candidate["result"]
    variants = []
    for value in (False, None, "true", 1):
        variants.append(dict(candidate, valid=value))
        variants.append(dict(candidate, result=dict(result, valid=value), valid=True))
    del result["valid"]
    variants.append(candidate)
    assert not FinalSelector().rank_top_n(variants, 1, "weighted_sum", config())
    assert not rank(variants, config())
    assert not ParetoOptimizer().pareto_front(variants, config())
    assert rank([dict(candidate, valid=True)], config())
    assert rank([dict(result, valid=True)], config())


@pytest.mark.parametrize("features", [
    {}, {"peak_count": 1}, {"peak_count": 1, "f0_hz": float("nan")},
    {"peak_count": 1, "f0_hz": "70"}, {"f0_hz": 69}, {"peak_count": 0, "f0_hz": 69},
    {"peak_count": True, "f0_hz": 69}, {"peak_count": 1.1, "f0_hz": 69},
])
def test_verdict_alone_is_not_evidence_for_required_values(features):
    c = entry("unconfirmed", 1)
    c["result"]["features"] = features
    assert not hard_constraints_ok(features, None, config())
    assert not rank([c], config())


@pytest.mark.parametrize("bounds", [
    [70, 68], [68], "69", None, [True, 70], [68, float("inf")], [float("nan"), 70],
])
def test_malformed_required_range_is_not_a_supported_check(bounds):
    cfg = config()
    cfg["objectives"]["drone_f0"]["target_range_hz"] = bounds
    with pytest.raises(ValueError, match="drone_f0"):
        rank([], cfg)


@pytest.mark.parametrize("name,options", [
    ("toot", {}), ("unknown", {}), ("drone_f0", {"enabled": "false"}),
    ("impedance_peaks", {"hard_constraint": "false"}), ("drone_f0", {"target_range_hz": [70, 65]}),
])
def test_unsupported_requirements_block_dry_and_real_execution_before_outputs(tmp_path, name, options):
    cfg = minimal_config()
    cfg["objectives"] = {name: {**dict(enabled=True, hard_constraint=True, weight=0), **options}}
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    outputs = tmp_path / "outputs"
    argv = ["--config", str(path), "--output-dir", str(outputs)]
    stdout, stderr = StringIO(), StringIO()
    assert cli.main(argv + ["--dry-run"], stdout=stdout, stderr=stderr) == 1
    dry = json.loads(stdout.getvalue())
    assert not dry["ok"] and name in " ".join(dry["errors"]) and not stderr.getvalue()
    with patch.object(cli, "MaterialDatabase") as database:
        assert cli.main(argv, stdout=StringIO(), stderr=stderr) == 1
        database.from_yaml.assert_not_called()
    assert name in stderr.getvalue() and not outputs.exists()
    with pytest.raises(ValueError, match=name):
        FinalSelector().select_best([entry("unverified", 1)], "weighted_sum", cfg)
    assert not hard_constraints_ok({"f0_hz": 70, "peak_count": 1}, None, cfg)


def test_soft_unknown_warns_and_disabled_obligation_does_not_apply(tmp_path):
    cfg = minimal_config()
    cfg["objectives"] = {"unknown": {"enabled": True}, "toot": {"enabled": False, "hard_constraint": True}}
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    dry = cli.OptimizerRunner().dry_run(path)
    assert dry["ok"] and "unknown_enabled_objective:unknown" in dry["warnings"]
    assert rank([entry("candidate", .4)], cfg)


def test_linear_rejections_remain_in_history_but_not_in_pareto_or_refinements():
    cfg = config(random_initial_population=2, linear_budget=2, keep_top_n_linear=1)
    space, pipeline = Mock(), Mock()
    bad = entry("bad", 1, hz=72, valid=False)
    space.sample_random.side_effect = [bad["genome"], bad["genome"]]
    pipeline.evaluate.return_value = bad["result"]
    ctx = dict(search_space=space, pareto=ParetoOptimizer(), linear_pipeline=pipeline, material_db={})
    linear = cli.OptimizerRunner().run_linear_phase(cfg, ctx)
    assert len(linear["evaluated"]) == linear["evaluation_count"] == 2
    assert not linear["ranked"] and not linear["pareto_front"]


@pytest.mark.parametrize("phase", ["robustness", "nonlinear"])
def test_failed_refinement_retires_earlier_result_not_other_topology(phase, tmp_path):
    runner = cli.OptimizerRunner()
    cfg = config(top_n_for_robustness=1, top_n_for_nonlinear=1)
    evaluator = Mock()
    ctx = dict(robustness_pipeline=evaluator, nonlinear_pipeline=evaluator, material_db={},
               materials_path=None, selector=FinalSelector(), output_dir=tmp_path)
    earlier = entry("same", .9)
    separate = entry("same", .1, topology="bell")
    evaluator.evaluate.return_value = dict(earlier["result"], valid=False)
    phase_fn = runner.run_robustness_phase if phase == "robustness" else runner.run_nonlinear_phase
    refined = phase_fn([entry("bad", 1, valid=False), earlier, separate], cfg, ctx)
    assert refined["selected_count"] == 1 and not refined["ranked"]
    assert evaluator.evaluate.call_args.args[0] == earlier["result"]
    assert not refined["evaluated"][0]["valid"]
    linear = {"ranked": [earlier, separate]}
    later = (refined, {}) if phase == "robustness" else ({}, refined)
    summary = runner.finalize(linear, *later, {}, cfg, ctx, 0)
    assert summary["best_design"]["genome"]["topology"] == "bell"
    assert len(summary["top_20"]) == 1


def test_missing_topology_on_failed_refinement_and_no_revival_via_fallback(tmp_path):
    runner = cli.OptimizerRunner()
    original = entry("lost", .9)
    failure = dict(original["result"], valid=False)
    ctx = dict(selector=FinalSelector(), config=config(), output_dir=tmp_path, linear_pipeline=None)
    with patch.object(runner, "load_context", return_value=ctx), \
         patch.object(runner, "estimate_runtime", return_value={}), \
         patch.object(runner, "run_linear_phase", return_value=dict(ranked=[original])), \
         patch.object(runner, "run_robustness_phase", return_value=dict(ranked=[], evaluated=[failure])), \
         patch.object(runner, "run_nonlinear_phase", return_value={}) as nonlinear:
        summary = runner.run("unused")
    assert nonlinear.call_args.args[0] == []
    assert not summary["best_design"] and not summary["top_20"]


def test_rejected_batch_keeps_history_not_stale_exports(tmp_path):
    old = tmp_path / "best_design" / "best_design_summary.txt"
    old.parent.mkdir()
    old.write_text("before")
    cfg = minimal_config()
    design = minimal_design()
    design["segments"][0]["length_cm"] = 180.0  # exceeds the 150 cm maximum
    result = LinearEvaluationPipeline().evaluate(design, cfg, {})
    assert result["valid"] is False and result["errors"] and result["objective_scores"] == {}
    bad, = ParetoOptimizer().evaluate_population([design], lambda _: result, config())
    assert bad["aggregate_score"] == result["aggregate_score"] == float("-inf")
    linear = dict(ranked=[], evaluated=[bad], evaluation_count=1)
    ctx = dict(selector=FinalSelector(), output_dir=tmp_path)
    summary = cli.OptimizerRunner().finalize(linear, {}, {}, {}, config(), ctx, 0)
    payload = cli._run_cli_payload(summary)
    assert payload["ok"] and payload["best_design_id"] is None
    assert "no_admissible_candidate_in_batch" in payload["warnings"]
    assert old.read_text() == "before" and list(old.parent.iterdir()) == [old]
    assert summary["linear_results"]["evaluated"][0]["aggregate_score"] == float("-inf")
    report = json.loads((tmp_path / "optimizer_summary.json").read_text(), parse_constant=pytest.fail)
    assert report == yaml.safe_load((tmp_path / "optimizer_summary.yaml").read_text())
    rejected, = report["linear_results"]["evaluated"]
    assert rejected["aggregate_score"] is None and rejected["result"]["aggregate_score"] is None
    assert report["warnings"] == summary["warnings"] == payload["warnings"]
    assert report["best_design"] == {} and report["top_20"] == []
    assert "best_design_bundle" not in report["exports"]
    assert not list(csv.DictReader((tmp_path / "top20_scores.csv").read_text().splitlines()))
    note = (tmp_path / "post_run_interpretation.txt").read_text(encoding="utf-8")
    assert "Aucun candidat admissible" in note and "budget" in note
    assert "compromis calculé" not in note and old.name not in note


def test_zero_quotas_have_distinct_meanings(tmp_path):
    runner = cli.OptimizerRunner()
    ctx = dict(selector=FinalSelector(), output_dir=tmp_path)
    candidate = entry("eligible", .4)
    empty = runner.finalize(dict(ranked=[], evaluated=[candidate]), {}, {}, {},
                            config(keep_top_n_linear=0), ctx, 0)
    assert empty["warnings"] == ["linear_retention_disabled"]
    assert "keep_top_n_linear" in (tmp_path / "post_run_interpretation.txt").read_text(encoding="utf-8")
    kept = runner.finalize(dict(ranked=[candidate]), {}, {}, {}, config(final_output_count=0), ctx, 0)
    assert kept["best_design"] and not kept["top_20"] and not kept["warnings"]
