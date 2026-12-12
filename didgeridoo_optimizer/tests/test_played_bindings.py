"""Native input contracts and synthetic scalar observations. No simulation."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from didgeridoo_optimizer.nonlinear import register_target as rt
from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.optimization.played_bindings import compile_bindings
from didgeridoo_optimizer.pipeline import assembly_path, played_search
from tools.prepare_profile_assembly import _projections

EXAMPLES = Path(__file__).resolve().parents[2] / "project_specs/examples"


def example(name):
    return read_request(EXAMPLES / name)[0]


def pitch(name="toot", hz=70):
    return dict(id=name, observable="played_frequency", level="played", role="hard", scope={},
                unit="Hz", target=dict(value=hz, unit="Hz"), tolerance=dict(value=5, unit="cent"))


@pytest.fixture
def data():
    request = example("played_search/assembly_request.yaml")
    request["projections"][0]["request"]["criteria"].append(pitch())
    scenario = dict(id="hold", configuration="nominal", template=example("played_search/experiment.yaml"))
    link = dict(id="one", projection="nominal", criterion="toot", scenario="hold", windows=["early"])
    interval = dict(id="rise", scenario="hold", denominator="early", numerator="late", role="observe",
                    target=dict(value=2, unit="1"), tolerance=dict(value=0.01, unit="1"))
    return request, [scenario], [link], [interval]


def test_both_native_preflights_and_detached_inputs(data, tmp_path):
    request, scenarios, bindings, intervals = data
    other = dict(pitch("access"), observable="toot_accessibility")
    request["projections"][0]["request"]["criteria"].insert(1, other)
    original = deepcopy(data)
    compiled = compile_bindings(*data)
    assert data == original
    assert json.loads(json.dumps(compiled, allow_nan=False)) == compiled
    assert compile_bindings(*data) == compiled
    expected = deepcopy(request)
    source = expected["projections"][0]["request"]["criteria"].pop()
    assert compiled["request"] == expected
    assert compiled["links"] == [dict(bindings[0], configuration="nominal", role="hard",
                                      target=source["target"], tolerance=source["tolerance"])]
    assert compiled["intervals"] == [dict(intervals[0], configuration="nominal")]
    template = compiled["scenarios"][0]["template"]
    assert template["criteria"][-2:] == [
        dict(id="one", role="hard", observable="played_frequency", windows=["early"],
             target=source["target"], tolerance=source["tolerance"]),
        dict(id="rise", role="observe", observable="frequency_ratio", windows=["early", "late"],
             target=intervals[0]["target"], tolerance=intervals[0]["tolerance"]),
    ]
    assert dict(template, criteria=template["criteria"][:-2]) == scenarios[0]["template"]

    def save(name, value):
        path = tmp_path / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    config = example("played_search/config.yaml")
    for key, path in config["materials"].items():
        config["materials"][key] = str((EXAMPLES / "played_search" / path).resolve())
    cfg = save("config.json", config)
    assembly = save("assembly.json", example("played_search/assembly.yaml"))
    before, _ = assembly_path.load_inputs(cfg, assembly, save("source.json", request))
    assert [c["id"] for c in before.criteria] == ["nominal:length", "nominal:access", "nominal:toot"]
    job = example("played_search/request.yaml")
    job.update(
        config=cfg.name,
        input=dict(kind="assembly", assembly=assembly.name, request=save("static.json", compiled["request"]).name),
        scenarios=[dict(scenarios[0], template=save("experiment.json", template).name)],
    )
    after, plan = played_search.load_inputs(save("job.json", job))
    assert [c["id"] for c in after.criteria] == ["nominal:length", "nominal:access"]
    assert after.criteria[1]["unsupported_reason"]
    assert plan["scenarios"][0]["template"] == template

    # Links, native criteria and callers must not share mutable targets.
    compiled["links"][0]["target"]["value"] = 123
    compiled["intervals"][0]["target"]["value"] = 42
    assert template["criteria"][-2]["target"]["value"] == 70
    assert template["criteria"][-1]["target"]["value"] == 2
    assert data == original


def test_native_profile_kit_all_positions_real_toot_declarations_and_shared_template():
    request = example("profile_assembly/request.yaml")
    _projections(request, example("profile_assembly/toots.yaml"))
    template = example("played_search/experiment.yaml")
    template["criteria"] = template["criteria"][1:]  # Only pressure, activity and duration.
    scenarios = [dict(id=p["id"], configuration=p["configuration"], template=template)
                 for p in request["projections"]]
    bindings = [
        dict(id="a", projection="court_compact", criterion="toot_aigu",
             scenario="court_compact", windows=["early", "late"]),
        dict(id="b", projection="long_large", criterion="toot_premier",
             scenario="long_large", windows=["early"]),
        dict(id="c", projection="long_large", criterion="toot_second",
             scenario="long_large", windows=["late"]),
    ]
    result = compile_bindings(request, scenarios, bindings, [])
    assert [len(s["template"]["criteria"]) for s in result["scenarios"]] == [4, 3, 3, 5]
    assert len(template["criteria"]) == 3
    assert [link["role"] for link in result["links"]] == ["hard", "hard", "observe"]
    a, b, c = result["links"]
    assert a["target"] == dict(note="D3", reference_hz=440, cents=0)
    assert a["windows"] == ["early", "late"]
    assert b["tolerance"] == dict(value=1, unit="Hz")
    assert c["target"] == dict(value=210, unit="Hz")
    for p in result["request"]["projections"]:
        assert [x["id"] for x in p["request"]["criteria"]] == ["premier_pic"]
    assert result["request"]["variables"] == request["variables"]


def test_projection_and_configuration_are_distinct_with_repeated_local_ids(data):
    request, scenarios, bindings, _ = data
    extra = deepcopy(request["projections"][0])
    extra["id"] = "other"
    extra["request"]["criteria"][-1]["role"] = "observe"
    request["projections"].append(extra)
    bindings.append(dict(bindings[0], id="two", projection="other", windows=["late"]))
    links = compile_bindings(*data)["links"]
    assert [(x["criterion"], x["projection"], x["configuration"], x["role"]) for x in links] == [
        ("toot", "nominal", "nominal", "hard"), ("toot", "other", "nominal", "observe")]
    extra["configuration"] = "other"
    scenarios.append(dict(scenarios[0], id="second", configuration="other"))
    with pytest.raises(ValueError, match="configuration"):
        compile_bindings(*data)


@pytest.mark.parametrize("descending", [False, True])
def test_native_ratio_order_and_unavailable_frequency(data, descending):
    data[1][0]["template"]["criteria"][0]["windows"] = ["early"]
    interval = data[3][0]
    if descending:
        interval.update(denominator="late", numerator="early", target=dict(value=0.5, unit="1"), role="hard")
    interval["tolerance"]["value"] = 0
    template = compile_bindings(*data)["scenarios"][0]["template"]
    observations = dict(early=dict(frequency_hz=70), late=dict(frequency_hz=140))
    row = rt.evaluate_criteria(template, observations)["criteria"][-1]
    assert row["values_si"] == [interval["target"]["value"]]
    assert row["role"] == interval["role"] and row["status"] == "pass"
    observations.pop("late")
    row = rt.evaluate_criteria(template, observations)["criteria"][-1]
    assert row["status"] == "unresolved" and row["values_si"] == [None]


@pytest.mark.parametrize("patch", [
    dict(unit="1"), dict(role="preference"), dict(level="passive"), dict(scope={"registers": ["played"]}),
    dict(scope=None), dict(priority=0), dict(mode="m1"), dict(bounds=[]), dict(target={"ratio": [3, 2]}),
    dict(target=dict(value=70, unit="%")), dict(target=dict(value=70, unit="1")),
    dict(target=dict(value=0, unit="Hz")), dict(target=dict(value=401, unit="Hz")),
    dict(target=dict(value=39, unit="Hz")), dict(target=dict(value=float("nan"), unit="Hz")),
    dict(target=dict(note="A4", reference_hz=440, cents=0)),
    dict(target=dict(note="A3", reference_hz=440, cents=1e10)),
    dict(tolerance=dict(value=0, unit="Hz")), dict(tolerance=dict(value=1, unit="1")),
])
def test_never_reinterpret_a_non_delegable_source(data, patch):
    data[1][0]["template"]["criteria"][0]["role"] = "observe"
    data[0]["projections"][0]["request"]["criteria"][-1].update(patch)
    with pytest.raises(ValueError):
        compile_bindings(*data)


def test_scope_parent_missing_local_and_nonempty_static_request(data):
    local = data[0]["projections"][0]["request"]
    local["criteria"][-1].pop("scope")
    assert compile_bindings(*data)["links"][0]["criterion"] == "toot"
    local["scope"] = {"configurations": ["nominal"]}
    with pytest.raises(ValueError, match="portée"):
        compile_bindings(*data)
    local["scope"] = {}
    local["criteria"].pop(0)
    with pytest.raises(ValueError, match="statique"):
        compile_bindings(*data)


@pytest.mark.parametrize("patch", [
    dict(id="pitch"), dict(projection="missing"), dict(criterion="length"), dict(scenario="other"),
    dict(windows=[]), dict(windows=["early", "early"]), dict(windows=["unknown"]),
    dict(windows="early"), dict(role="observe"), dict(target=dict(value=90, unit="Hz")),
])
def test_reject_bad_binding_or_template_collision_without_mutation(data, patch):
    data[2][0].update(patch)
    before = deepcopy(data)
    with pytest.raises(ValueError):
        compile_bindings(*data)
    assert data == before


@pytest.mark.parametrize("patch", [
    dict(id="one"), dict(id="pressure"), dict(denominator="late"), dict(numerator="unknown"),
    dict(scenario="missing"), dict(role="preference"), dict(target=dict(value=0, unit="1")),
    dict(target=dict(value=11, unit="1")), dict(target=dict(value=2, unit="Hz")),
    dict(tolerance=dict(value=5, unit="cent")), dict(tolerance=dict(value=-0.1, unit="1")),
])
def test_native_ratio_rejections(data, patch):
    data[3][0].update(patch)
    with pytest.raises(ValueError):
        compile_bindings(*data)


def test_overlap_between_denominator_and_numerator_is_not_independent(data):
    data[1][0]["template"]["windows"][1]["start_step"] -= 1
    with pytest.raises(ValueError, match="overlap"):
        compile_bindings(*data)


def test_duplicates_omissions_and_static_only_scenario(data):
    request, scenarios, bindings, intervals = data
    with pytest.raises(ValueError, match="sans liaison"):
        compile_bindings(request, scenarios, [], [])
    with pytest.raises(ValueError, match="déjà liée"):
        compile_bindings(request, scenarios, bindings + [dict(bindings[0], id="other")], [])
    for collection in (request["projections"], request["projections"][0]["request"]["criteria"],
                       scenarios, bindings, intervals):
        collection.append(collection[0])
        with pytest.raises(ValueError, match="duplicate"):
            compile_bindings(*data)
        collection.pop()
    request["projections"][0]["request"]["criteria"].pop()
    scenarios[0].update(template=example("geometry_state/experiment.json"), steps_per_call=48)
    assert compile_bindings(request, scenarios, [], []) == dict(
        request=request, scenarios=scenarios, links=[], intervals=[])
    scenarios[0]["steps_per_call"] = 49
    with pytest.raises(ValueError, match="steps_per_call"):
        compile_bindings(request, scenarios, [], [])
    scenarios[0]["steps_per_call"] = 48
    scenarios[0]["configuration"] = "extra"
    with pytest.raises(ValueError, match="configurations"):
        compile_bindings(request, scenarios, [], [])


def test_insufficient_frame_and_missing_scenario_for_an_unbound_configuration(data):
    request, scenarios, _, _ = data
    window = scenarios[0]["template"]["windows"][0]
    window["start_step"] = window["stop_step"] - 3999
    with pytest.raises(ValueError, match="trame"):
        compile_bindings(*data)
    window["start_step"] -= 1
    assert compile_bindings(*data)["links"]
    extra = example("played_search/assembly_request.yaml")["projections"][0]
    request["projections"].append(dict(extra, id="p2", configuration="second"))
    with pytest.raises(ValueError, match="configurations"):
        compile_bindings(*data)


def test_same_window_any_alias_or_single_step_overlap_cannot_verify_two_targets(data):
    request, scenarios, bindings, intervals = data
    intervals.clear()
    scenarios[0]["template"]["criteria"][0]["windows"] = ["early"]
    request["projections"][0]["request"]["criteria"].append(pitch("toot2", 140))
    bindings.append(dict(bindings[0], id="two", criterion="toot2"))
    with pytest.raises(ValueError, match="superposées"):
        compile_bindings(*data)
    bindings[1]["windows"] = ["late"]
    assert len(compile_bindings(*data)["links"]) == 2  # touching endpoints
    scenarios[0]["template"]["windows"][1]["start_step"] -= 1
    with pytest.raises(ValueError, match="superposées"):
        compile_bindings(*data)


def test_cloned_control_history_despite_renaming_plateau_split_and_future_changes(data):
    request, scenarios, bindings, _ = data
    request["projections"][0]["request"]["criteria"].append(pitch("toot2", 140))
    bindings.append(dict(bindings[0], id="two", criterion="toot2", scenario="clone", windows=["alias"]))
    template = deepcopy(scenarios[0]["template"])
    scenarios.append(dict(id="clone", configuration="nominal", template=template))
    template["case"]["id"] = "other"
    template["reference_lips"]["resonance_hz"] = 110  # overridden by the plateaus
    template["observation"]["max_drift_cents"] = 10
    plateau = template["plateaus"][0]
    template["plateaus"] = [
        dict(plateau, id="before", steps=24000, duration_s=2),
        dict(plateau, id="during", steps=6000, duration_s=0.5),
        dict(plateau, id="after", steps=6000, duration_s=0.5, pressure_pa=2000),
    ]
    template["windows"] = [dict(id="alias", plateau="during", start_step=0, stop_step=6000)]
    template["criteria"] = []
    with pytest.raises(ValueError, match="superposées"):
        compile_bindings(*data)
    # A different control history before the window changes the trajectory.
    template["plateaus"][0]["pressure_pa"] = 2200
    assert len(compile_bindings(*data)["links"]) == 2


@pytest.mark.parametrize("old", [
    dict(minimum=dict(value=74, unit="Hz")),
    dict(maximum=dict(value=70, unit="Hz")),
    dict(target=dict(value=70, unit="Hz"), tolerance=dict(value=0, unit="Hz")),
    dict(target=dict(note="A3", reference_hz=296, cents=0), tolerance=dict(value=1200, unit="cent")),
])
def test_closed_hard_pitch_intersections_exactly_touching_and_disjoint(data, old):
    template = data[1][0]["template"]
    template["windows"].append(dict(template["windows"][0], id="alias"))
    template["criteria"][0] = dict(id="old", role="hard", observable="played_frequency",
                                   windows=["alias"], **old)
    source = data[0]["projections"][0]["request"]["criteria"][-1]
    source.update(target=dict(value=72, unit="Hz"), tolerance=dict(value=2, unit="Hz"))
    assert compile_bindings(*data)["links"][0]["tolerance"] == source["tolerance"]
    source["tolerance"]["value"] = 1.99
    with pytest.raises(ValueError, match="hauteurs incompatibles"):
        compile_bindings(*data)
    source["role"] = "observe"
    assert compile_bindings(*data)["links"][0]["role"] == "observe"
    source["role"] = "hard"
    template["criteria"][0]["role"] = "observe"
    assert compile_bindings(*data)["scenarios"][0]["template"]["criteria"][0]["role"] == "observe"


def test_interval_rounding_cannot_reject_a_native_inclusive_residual(data):
    high = 49.999999999999986
    data[0]['projections'][0]['request']['criteria'][-1].update(
        target=dict(value=400, unit='Hz'), tolerance=dict(value=350, unit='Hz'))
    template = data[1][0]['template']
    template['criteria'][0] = dict(id='cap', role='hard', observable='played_frequency',
                                   windows=['early'], maximum=dict(value=high, unit='Hz'))
    compiled = compile_bindings(*data)['scenarios'][0]['template']
    checked = rt.evaluate_criteria(compiled, {'early': dict(frequency_hz=high)})
    assert [r['status'] for r in checked['criteria'] if r['id'] in ('cap', 'one')] == ['pass', 'pass']


def test_other_windows_observables_and_very_large_cents_are_not_proof_of_a_conflict(data):
    template = data[1][0]["template"]
    template["criteria"][0].update(target=dict(value=200, unit="Hz"), windows=["late"])
    assert compile_bindings(*data)["links"]
    template["criteria"][0].update(windows=["early"], observable="spectral_peak")
    assert compile_bindings(*data)["links"]
    template["criteria"][0].update(observable="played_frequency", tolerance=dict(value=1e10, unit="cent"))
    assert compile_bindings(*data)["links"]
