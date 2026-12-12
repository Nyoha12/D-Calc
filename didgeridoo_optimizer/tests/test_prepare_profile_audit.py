"""An audit follows a local minimum of the selected physical instrument."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from didgeridoo_optimizer.geometry import Design, GeometryDiscretizer, Segment
from didgeridoo_optimizer.geometry.profile_waists import profile_waists
from didgeridoo_optimizer.geometry.tolerance_scenarios import perturb
from didgeridoo_optimizer.pipeline import tolerance_audit
from didgeridoo_optimizer.reporting.export import export_best_design_bundle
from tools.prepare_profile_audit import prepare


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "project_specs/examples"
CONFIG = EXAMPLES / "constrained_design/config.yaml"
REQUEST = EXAMPLES / "tolerance_audit/fixed_request.json"
ORIGIN = "Essai synthétique de diamètre local"
FIELDS = ["segments.2.d_out_cm", "segments.3.d_in_cm", "segments.3.d_out_cm",
          "segments.4.d_in_cm", "segments.4.d_out_cm", "segments.5.d_in_cm"]


def _design():
    def segment(kind, length, inlet, outlet):
        return Segment(kind, length, inlet, outlet, "pvc_pressure")

    return Design("two", [
        segment("cone", 30, 3.8, 3.1), segment("cone", 20, 3.1, 4.2),
        segment("cone", 30, 4.2, 3.1), segment("cylinder", 4, 3.1, 3.1),
        segment("cylinder", 6, 3.1, 3.1), segment("cone", 30, 3.1, 5),
        segment("flare_conical", 30, 5, 7),
    ])


@pytest.fixture
def result(tmp_path):
    design = _design()
    payload = dict(design_id=design.id, design=design, valid=True, errors=[],
                   analysis_design=GeometryDiscretizer().discretize(design, max_segment_cm=10),
                   genome={"segments": []})
    bundle = export_best_design_bundle(payload, tmp_path / "best", save_plots=False)
    return Path(bundle["result_json"])


def test_same_diameter_two_independent_minima():
    design = _design()
    expected = [
        dict(start_cm=30, width_cm=0, diameter_cm=3.1,
             fields=["segments.0.d_out_cm", "segments.1.d_in_cm"]),
        dict(start_cm=80, width_cm=10, diameter_cm=3.1, fields=FIELDS),
    ]
    assert profile_waists(design.segments) == expected
    assert profile_waists(design.as_dict()["segments"]) == expected


def test_plateau_keeps_its_physical_width_after_a_fractional_start():
    parts = _design().segments
    parts[0].length_cm = 29.8
    parts.insert(1, Segment("cylinder", 5., 3.1, 3.1, "pvc_pressure"))
    assert profile_waists(parts)[0]["width_cm"] == 5.


def test_only_interior_minima_and_only_last_fall_before_a_rise():
    parts = _design().segments
    assert not profile_waists(parts[:1])
    assert not profile_waists(parts[1:5])
    parts[1].d_out_cm = parts[2].d_in_cm = 3.0
    parts[2].d_out_cm = parts[3].d_in_cm = parts[3].d_out_cm = 2.8
    parts[4].d_in_cm = parts[4].d_out_cm = parts[5].d_in_cm = 2.8
    assert profile_waists(parts) == [dict(start_cm=80, width_cm=10, diameter_cm=2.8, fields=FIELDS)]


@pytest.mark.parametrize("kind", ["flare_conical", "flare_exponential", "flare_powerlaw"])
def test_terminal_bell_can_reopen_a_waist(kind):
    parts = _design().segments
    parts[5].kind = kind
    assert profile_waists(parts[:-1])[1]["fields"] == FIELDS


@pytest.mark.parametrize("changes", [
    {"d_in_cm": 3.11}, {"kind": "branch"}, {"kind": "flare_powerlaw"},
    {"length_cm": 10**400}, {"material_id": ""}, {"length_cm": True}, {"length_cm": float("inf")},
    {"d_in_cm": float("nan")}, {"position_end_cm": 24}, {"profile_params": {"slice_index": 1}},
])
def test_bad_physical_segments_rejected(changes):
    parts = _design().as_dict()["segments"]
    parts[1].update(changes)
    with pytest.raises(ValueError):
        profile_waists(parts)


@pytest.mark.parametrize("kind, params", [
    ("flare_exponential", {"flare_parameter": 800}),
    ("flare_powerlaw", {"power": .01}),
    ("flare_powerlaw", {"power": 2, "flare_parameter": 3}),
])
def test_bad_bell_profile_rejected(kind, params):
    parts = _design().segments
    parts[-1].kind = kind
    parts[-1].profile_params = params
    with pytest.raises(ValueError):
        profile_waists(parts)


def test_reject_mesh_and_incomplete_or_ambiguous_plateau():
    design = _design()
    mesh = GeometryDiscretizer().discretize(design)
    raw = design.as_dict()["segments"]
    del raw[0]["d_out_cm"]
    design.segments[3].d_out_cm = design.segments[4].d_in_cm = 3.2
    for parts in (mesh.segments, None, [], [{}], raw, design.segments):
        with pytest.raises(ValueError):
            profile_waists(parts)


def test_native_preflight_only_then_compare_all_three_physical_designs(result, tmp_path, monkeypatch):
    def no_calculation(*args, **kwargs):
        pytest.fail("Preparation must not perform an acoustic calculation")

    monkeypatch.setattr(tolerance_audit.ProjectionEvaluator, "evaluate_design", no_calculation)
    monkeypatch.setattr(GeometryDiscretizer, "discretize", no_calculation)
    original = result.read_bytes()
    target = tmp_path / "prepared"
    response = prepare(result, CONFIG, REQUEST, 2, .2, ORIGIN, target)
    assert response["ok"] and not response["audit_executed"]
    assert response["all_geometries_valid"]
    assert response["selected"]["fields"] == FIELDS
    assert result.read_bytes() == original
    assert {p.name for p in target.iterdir()} == {"design.json", "job.json"}
    assert json.loads((target / "design.json").read_text()) == json.loads(original)["design"]
    _, plan = tolerance_audit.load_inputs(target / "job.json")
    assert plan["native_request"] == json.loads(REQUEST.read_text())
    assert plan["job"]["coverage"] == {"kind": "finite"}
    assert not plan["continuous_robustness_certified"]
    assert plan["job"]["uncertainties"] == [
        dict(id="waist_2", fields=FIELDS, delta=dict(value=.2, unit="mm"), origin=ORIGIN)]
    assert [s["id"] for s in plan["parsed"]["scenarios"]] == ["nominal", "minus", "plus"]
    for scenario, diameter in zip(plan["parsed"]["scenarios"], [3.1, 3.08, 3.12]):
        actual = perturb(plan["nominal"], plan["parsed"], scenario, "fixed")
        expected = deepcopy(plan["nominal"])
        for path in FIELDS:
            _, i, field = path.split(".")
            expected["segments"][int(i)][field] = pytest.approx(diameter)
        assert actual == expected
        assert profile_waists(actual["segments"])[0]["diameter_cm"] == 3.1


@pytest.mark.parametrize("waist, delta, origin", [
    (True, .2, ORIGIN), (0, .2, ORIGIN), (3, .2, ORIGIN), (1, 0, ORIGIN),
    (1, float("nan"), ORIGIN), (1, True, ORIGIN), (1, .2, " "), (1, 1e-40, ORIGIN),
])
def test_invalid_arguments_leave_no_job(result, tmp_path, waist, delta, origin):
    target = tmp_path / "invalid"
    with pytest.raises(ValueError):
        prepare(result, CONFIG, REQUEST, waist, delta, origin, target)
    assert not target.exists()


@pytest.mark.parametrize("bad", ["no_design", "mesh", "wrong_id", "invalid", "unknown_material", "duplicate"])
def test_never_fall_back_to_another_representation(result, tmp_path, bad):
    target = tmp_path / "invalid"
    payload = json.loads(result.read_text())
    if bad == "no_design":
        payload["genome"] = payload.pop("design")
    elif bad == "mesh":
        payload["design"]["metadata"]["is_discretized"] = True
    elif bad == "wrong_id":
        payload["design_id"] = "other"
    elif bad == "invalid":
        payload["valid"] = False
    elif bad == "unknown_material":
        payload["design"]["segments"][1]["material_id"] = "absent_material"
    text = json.dumps(payload)
    result.write_text('{"valid":true,' + text[1:] if bad == "duplicate" else text)
    with pytest.raises(ValueError):
        prepare(result, CONFIG, REQUEST, 1, .2, ORIGIN, target)
    assert not target.exists()


def test_job_readiness_is_distinct_from_scenario_feasibility(result, tmp_path):
    response = prepare(result, CONFIG, REQUEST, 2, 40., ORIGIN, tmp_path / "job")
    assert response["ok"] and not response["audit_executed"]
    assert not response["all_geometries_valid"]
    assert any(g["issue"] for g in response["geometry"])


def test_real_cli_and_existing_directory_refusal(tmp_path, result):
    target = tmp_path / "audit input"
    command = [sys.executable, "-B", "-m", "tools.prepare_profile_audit",
               "--result", str(result), "--config", str(CONFIG), "--request", str(REQUEST),
               "--waist", "1", "--diameter-delta-mm", "0.2", "--origin", ORIGIN, "--output-dir", str(target)]
    child = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert child.returncode == 0, child.stderr
    response = json.loads(child.stdout)
    assert Path(response["job"]) == target / "job.json"
    assert response["selected"]["fields"] == ["segments.0.d_out_cm", "segments.1.d_in_cm"]
    before = {f.name: f.read_bytes() for f in target.iterdir()}
    with pytest.raises(ValueError):
        prepare(result, CONFIG, REQUEST, 2, .2, ORIGIN, target)
    assert {f.name: f.read_bytes() for f in target.iterdir()} == before
