"""Observed section shapes and attribution under a fixed evaluation budget."""
from collections import Counter
import json
import math
from unittest.mock import Mock

import pytest
import yaml

from didgeridoo_optimizer.geometry import DesignBuilder
from didgeridoo_optimizer.materials import MaterialDatabase
from didgeridoo_optimizer.optimization import ParetoOptimizer, SearchSpace
from didgeridoo_optimizer.optimization.bore_identity import bore_identity
from didgeridoo_optimizer.optimization.coverage_report import search_coverage
from didgeridoo_optimizer.pipeline.run_optimizer import OptimizerRunner
from didgeridoo_optimizer.reporting.summaries import summarize_post_run_interpretation
from .test_coverage_report import small_grid
from .test_profile_choice import result
from .test_required_objectives import config


def section(**changes):
    return {**dict(kind="cylinder", d_in_cm=4, d_out_cm=4, length_cm=50, material_id="a"), **changes}


def trial(*segments):
    return dict(valid=True, design={"segments": list(segments)})


def test_same_bore_different_constructions_and_explicit_junctions():
    a, b = section(), section(kind="cone", material_id="b")
    first = bore_identity(trial(a))
    assert first is not None and first == bore_identity(dict(result=trial(b)))
    assert first == bore_identity(dict(design=DesignBuilder().build(trial(b)["design"])))
    assert first != bore_identity(trial(dict(b, d_out_cm=math.nextafter(4., 5.))))
    assert first != bore_identity(trial(dict(b, kind="flare_conical")))
    assert bore_identity(trial(a, a)) != bore_identity(trial(section(length_cm=100)))
    step = section(kind="cone", d_in_cm=5)
    assert len({bore_identity(trial(*pair)) for pair in ((a, b), (a, step), (step, a))}) == 3
    assert bore_identity(result("x", .9)) != bore_identity(result("x", .9, position=90))
    assert bore_identity(result("x", .9, flare=2)) != bore_identity(result("x", .9, flare=3))


@pytest.mark.parametrize("bad", [
    None, {}, {"segments": []}, {"segments": [{"length_cm": 80}]},
    {"segments": [section(d_out_cm=False)]}, {"segments": [section(d_in_cm=math.nan)]},
    {"segments": [section(length_cm=math.inf)]}, {"segments": [section(profile_params={"power": []})]},
])
def test_no_fallback_to_mesh_or_genome(bad):
    other = trial(section())["design"]
    row = dict(genome=other, result=dict(design=bad, analysis_design=other))
    assert bore_identity(row) is None
    report = search_coverage({}, {"evaluated": [row]}, {}, {})
    assert report["unidentified_bore_evaluations"] == 1
    assert report["distinct_bores"] == report["repeated_bore_evaluations"] == 0


def test_partial_history_counts_calls_without_inventing_a_complete_profile():
    source = {"metadata": {"origin": "mutation"}}
    without_material = trial(section(material_id=None))
    rows = [None, dict(genome=source, result="missing"), without_material]
    report = search_coverage({}, {"evaluated": rows}, {"evaluated": rows}, {})
    assert report["distinct_bores"] == report["distinct_profiles"] == 0
    assert report["unidentified_bore_evaluations"] == 3
    assert report["by_origin"]["mutation"] == dict(calls=1, new_bores=0, unidentified_calls=1)
    assert report["robustness"]["unavailable_calls"] == 3


def test_first_observation_across_origins_and_incomplete_history():
    first = result("same", .8, hz=71)  # Geometric observation despite failing an obligation.
    first["design"].metadata["origin"] = "design"
    repeat = result("new", .7, materials=("b", "a"))
    other = result("same", .5, position=90)
    other["design"].metadata["origin"] = "custom"
    source = {"metadata": {"origin": "mutation"}}
    rows = [dict(genome=source, result=first), repeat, other, dict(genome=source), other]
    linear = dict(evaluated=rows, evaluation_count=7, ranked=[repeat])
    report = search_coverage(config(), linear, {}, {})
    assert report["by_origin"] == {
        "mutation": dict(calls=2, new_bores=1, unidentified_calls=1),
        "custom": dict(calls=2, new_bores=1, unidentified_calls=0),
        "unknown": dict(calls=3, new_bores=0, unidentified_calls=2),
    }
    assert report["distinct_profiles"] == 3 and report["repeated_evaluations"] == 1
    assert report["distinct_bores"] == report["repeated_bore_evaluations"] == 2
    assert report["unidentified_bore_evaluations"] == 3
    assert report["admissible_bores"] == 2 and report["retained_bores"] == 1
    # Moving the first sighting transfers credit but does not change totals.
    rows.reverse()
    reverse = search_coverage(config(), linear, {}, {})
    assert reverse["by_origin"]["unknown"]["new_bores"] == 1
    assert reverse["by_origin"]["mutation"]["new_bores"] == 0
    assert reverse["distinct_bores"] == 2


def test_refinement_data_counted_once_per_shape():
    a, b, c = trial(section()), trial(section(kind="cone")), trial(section(length_cm=60))
    robust = dict(scenario_results=[dict(robust_scenario_score=0)])
    nonlinear = dict(onset_detected=False)
    report = search_coverage(
        {}, dict(evaluated=[a, b, c]),
        dict(evaluated=[dict(a, robustness=robust), dict(b, robustness=robust), c]),
        dict(evaluated=[dict(a, nonlinear=nonlinear), dict(b, nonlinear=nonlinear),
                        dict(c, nonlinear=dict(nonlinear, enabled=False))]),
    )
    for stage in ("robustness", "nonlinear"):
        data = report[stage]
        assert data["distinct_profiles"] == 3 and data["profiles_with_data"] == 2
        assert data["distinct_bores"] == 2 and data["bores_with_data"] == 1


@pytest.mark.parametrize("mode", ["classic", "coverage"])
def test_real_sampler_and_runner_with_synthetic_scores(tmp_path, mode):
    cfg = small_grid()
    cfg.update(reporting=dict(save_plots=False, save_best_design_plots=False))
    cfg["optimization"].update(search_mode=mode, keep_top_n_linear=7)
    db = MaterialDatabase.from_yaml(cfg["materials"]["database_file"], auto_load_variant_rules=False)
    space = SearchSpace(cfg, db, rng_seed=9)
    pipeline = Mock()
    pipeline.evaluate.side_effect = lambda design, *_: dict(
        design=space.builder.build(design), design_id=design["id"], valid=True, aggregate_score=.8)
    ctx = dict(search_space=space, pareto=ParetoOptimizer(), linear_pipeline=pipeline,
               material_db=db, output_dir=tmp_path)
    runner = OptimizerRunner()
    linear = runner.run_linear_phase(cfg, ctx)
    summary = runner.finalize(linear, {}, {}, {}, cfg, ctx, 0)
    report = summary["search_coverage"]
    assert report == json.loads((tmp_path / "optimizer_summary.json").read_text())["search_coverage"]
    assert report == yaml.safe_load((tmp_path / "optimizer_summary.yaml").read_text())["search_coverage"]

    observed, calls, new = set(), Counter(), Counter()
    for call in pipeline.evaluate.call_args_list:
        design = call.args[0]
        origin = design["metadata"]["origin"]
        calls[origin] += 1
        seg, = design["segments"]
        shape = (seg["d_in_cm"], seg["d_out_cm"])
        if shape not in observed:
            new[origin] += 1
            observed.add(shape)
    assert report["by_origin"] == {
        origin: dict(calls=count, new_bores=new[origin], unidentified_calls=0)
        for origin, count in calls.items()
    }
    assert report["distinct_bores"] == len(observed)
    if mode == "coverage":
        assert report["linear_domain_exhausted"]
        assert report["distinct_profiles"] == 30 and report["distinct_bores"] == 25
        assert report["repeated_bore_evaluations"] == 5 and not report["repeated_evaluations"]
    else:
        assert not report["linear_domain_exhausted"]
        assert report["evaluations"] == 40
    text = (tmp_path / "post_run_interpretation.txt").read_text(encoding="utf-8")
    assert "Formes intérieures distinctes" in text
    assert "première fois" in text and "avec données" in text


def test_legacy_report_can_still_be_rendered():
    report = search_coverage({}, {}, {}, {})
    for stage in (report, report["nonlinear"], report["robustness"]):
        for key in list(stage):
            if "bore" in key or key == "by_origin":
                del stage[key]
    text = summarize_post_run_interpretation({"search_coverage": report})
    assert "0 constructions distinctes" in text and "Formes intérieures" not in text


def test_linear_progress_distinguishes_ties_failures_and_new_shapes():
    def row(score, length, hz=70):
        return dict(trial(section(length_cm=length)), aggregate_score=score, features=dict(f0_hz=hz))

    rows = [row(-.2, 90), row(.99, 91, hz=90), row(.0, 92), row(.0, 92),
            row(float("nan"), 93), row(-.1, 95), row(.3, 95), row(.3, 96)]
    cfg = {"objectives": {"drone_f0": dict(enabled=True, hard_constraint=True, target_range_hz=[65, 75])}}
    report = search_coverage(cfg, dict(evaluated=rows), {}, {})
    assert report["linear_progress"] == dict(
        history_complete=True, scored_admissible_evaluations=6, best_aggregate_score=.3,
        best_at_evaluation=7, evaluations_since_best=1, strict_improvements=2,
        recent_evaluations=2, recent_new_bores=1, recent_gain=.3,
    )
    text = summarize_post_run_interpretation({"search_coverage": report})
    assert "à l’essai 7" in text and "+0.3" in text
    unknown = search_coverage(cfg, dict(evaluation_count=9, evaluated=rows), {}, {})["linear_progress"]
    assert not unknown["history_complete"] and unknown["best_at_evaluation"] is None
    assert unknown["recent_gain"] is None and unknown["evaluations_since_best"] is None
    plateau = search_coverage(cfg, dict(evaluated=rows + [rows[-1]] * 5), {}, {})["linear_progress"]
    assert plateau["recent_gain"] == 0 and plateau["evaluations_since_best"] == 6
    assert plateau["recent_new_bores"] == 0


@pytest.mark.parametrize("rows", [[], [dict(valid=False)], [trial(section())],
                                  [dict(trial(section()), aggregate_score=float("inf"))],
                                  [dict(trial(section()), aggregate_score=10**400)]])
def test_progress_missing_finite_admissible_score(rows):
    progress = search_coverage({}, {"evaluated": rows}, {}, {})["linear_progress"]
    assert progress["scored_admissible_evaluations"] == 0
    assert progress["best_aggregate_score"] is None and progress["recent_gain"] is None
    assert progress["evaluations_since_best"] is None
