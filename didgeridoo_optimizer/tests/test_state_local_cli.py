"""Read-only admission, native product receipts and standalone command."""
import json
import shutil
import subprocess
import sys

import pytest

from didgeridoo_optimizer.acoustics import transfer_matrix
from didgeridoo_optimizer.nonlinear import passive_fit, register_target
from didgeridoo_optimizer.nonlinear.passive_state import PassiveState
from didgeridoo_optimizer.nonlinear.simultaneous_coupling import SimultaneousCoupling
from didgeridoo_optimizer.pipeline import state_local as pipeline
from didgeridoo_optimizer.reporting import register_target as native
from didgeridoo_optimizer.reporting import state_local as report
from didgeridoo_optimizer.tests.test_state_register_cli import (
    ENV, FIXTURE, ROOT, _reclose_realization, acquired, reclose, saved_plan,
)


def cli(*args):
    return subprocess.run([sys.executable, "-B", "-m", "tools.state_local", *args],
                          cwd=ROOT, env=ENV, capture_output=True, text=True, timeout=100)


@pytest.fixture
def no_simulation(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("A local diagnostic cannot advance, fit or run TMM")

    for obj, name in ((register_target.Experiment, "advance"), (PassiveState, "step"),
                      (SimultaneousCoupling, "step"), (passive_fit, "fit_passive"),
                      (transfer_matrix, "input_impedance")):
        monkeypatch.setattr(obj, name, forbidden)


def test_plan_only_active_controls_no_invented_note(tmp_path, no_simulation):
    path = tmp_path / "plan.json"
    r = saved_plan(path)
    r["criteria"].append(dict(r["criteria"][0], id="other", target=dict(value=177., unit="Hz")))
    path.write_text(json.dumps(r))
    before = path.read_bytes()
    doc = pipeline.analyze(plan=path)
    assert doc["schema"] == report.SCHEMA and doc["acquisition"] is None
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]
    assert doc["obligations"]["conformity"] is None
    assert doc["obligations"]["criteria"] is None
    assert doc["dc_coverage"] == "extrapolated"
    assert doc["checks"]["finite_fidelity"]["acquisition"]["nature"] == "simulation_tmm"
    assert doc["scenario"]["design_id"] == "six_cylinders_static"
    assert doc["scenario"]["declared"] == {}
    assert len(doc["diagnostic_sources_sha256"]) == 4
    assert doc["qualification"]["port_observability"] == "not_established"
    assert "pic de pression" in report.render(doc)
    assert doc["acoustic_context"]["model_sha256"] != doc["acoustic_context"]["model_parameters_sha256"]
    obs = doc["windows"][0]["observation"]
    assert obs["reason"] == "no_result" and obs["frequency_hz"] is obs["activity_rms_pa"] is None
    assert len(doc["plateaus"]) == 2
    for i, row in enumerate(doc["plateaus"]):
        assert row["active_lips"] == register_target.active_parameters(r, i).as_dict()
        local = row["local"]
        assert local["status"] == "stable"
        assert local["command_pa"] == r["plateaus"][i]["pressure_pa"]
        assert local["equilibrium"]["downstream_pa"] != local["command_pa"]
        assert sum(m["multiplicity"] for m in local["modes"]) == 108
        assert local["modes"][local["dominant_index"]]["discrete_frequency_hz"] is None
        assert local["modes"][local["oscillatory_index"]]["discrete_frequency_hz"] > 0
    assert "aucune fenêtre prescrite" in report.render(doc)
    a, b = r["criteria"]
    a["target"], b["target"] = b["target"], a["target"]
    path.write_text(json.dumps(r))
    changed = cli("--plan", path, "--json")
    assert changed.returncode == 0, changed.stdout + changed.stderr
    other = json.loads(changed.stdout)
    assert doc["plateaus"] == other["plateaus"] and doc["windows"] == other["windows"]
    assert doc["request_sha256"] != other["request_sha256"]
    assert doc["acoustic_context"]["acoustic_identity"] == other["acoustic_context"]["acoustic_identity"]


def test_rehashed_realization_requires_actual_admission(tmp_path, no_simulation):
    path = tmp_path / "plan.json"
    r = saved_plan(path)
    bundle = tmp_path / "bundle"
    shutil.copytree(FIXTURE / "realization-B", bundle)
    witness = native.read_json(bundle / "witness.json")
    witness["T"][0][0] += 1.
    (bundle / "witness.json").write_text(json.dumps(witness))
    _reclose_realization(bundle)
    r["case"]["realization"] = str(bundle)
    path.write_text(json.dumps(r))
    pipeline.workflow.preflight(path, tmp_path / "not-created")
    with pytest.raises(ValueError, match="representation identity"):
        pipeline.analyze(plan=path)


def test_exclusive_modes_invalid_windows_and_pins(tmp_path, monkeypatch):
    path = tmp_path / "plan.json"
    r = saved_plan(path)
    with pytest.raises(ValueError, match="Exactly one"):
        pipeline.analyze(plan=path, read_result=tmp_path)
    assert cli("--plan", path, "--read-result", tmp_path).returncode == 2
    assert cli("--read-result", tmp_path, "--reader-producer-sha", "any").returncode == 2
    r["windows"][0]["plateau"] = "missing"
    path.write_text(json.dumps(r))
    with pytest.raises(ValueError, match="window plateau"):
        pipeline.analyze(plan=path)
    r["windows"][0]["plateau"] = "a"
    r["port_model"] = "jet-only"
    path.write_text(json.dumps(r))
    failed = cli("--plan", path, "--json")
    assert failed.returncode == 2 and json.loads(failed.stdout)["status"] == "unsupported"
    monkeypatch.setattr(report, "_LOADED_SOURCE_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="sources"):
        pipeline.analyze(plan=path)


def test_fixed_configuration_metadata_and_report_limits(tmp_path):
    design = tmp_path / "design.json"
    declared = dict(assembly_id="kit", configuration_id="slide-A", configuration_role="nominal",
                    scenario_id="player-2", scenario_role="observe")
    design.write_text(json.dumps(dict(id="kit_slide-A", metadata=declared)))
    identity = pipeline._identity(dict(request=dict(case=dict(id="case", design=str(design)))))
    assert identity["declared"] == declared
    assert identity["scope"] == "single_fixed_configuration"
    with pytest.raises(ValueError, match="8 MiB"):
        report.encode(dict(label="x" * report.MAX_BYTES))
    with pytest.raises(ValueError):
        report.encode(dict(value=float("nan")))


def _fingerprints(root):
    return {f: native.file_sha256(f) for f in root.rglob("*") if f.is_file()}


def test_complete_partial_resume_without_steps(acquired, no_simulation):
    root, path, r = acquired
    pins = _fingerprints(root)
    doc = pipeline.analyze(read_result=root / "full")
    assert doc["acquisition"]["reading"]["mode"] == "strict"
    assert doc["obligations"]["criteria"][0]["status"] == "unresolved"
    assert doc["obligations"]["conformity"] == "unresolved"
    assert doc["windows"][0]["observation"]["reason"] == "insufficient_window"
    assert doc["windows"][0]["observation"]["activity_rms_pa"] is not None
    assert doc["windows"][0]["observation"]["frequency_hz"] is None
    assert "fenêtre trop courte" in report.render(doc)
    assert "Pression efficace centrée" in report.render(doc)
    with pytest.raises(ValueError, match="partial"):
        pipeline.analyze(read_result=root / "partial")
    result = cli("--read-result", root / "resume", "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    resumed = json.loads(result.stdout)
    assert resumed["acquisition"]["accepted_before"] == 48
    assert resumed["acquisition"]["accepted_steps"] == 96
    assert resumed["acquisition"]["new_steps"] == 48
    assert resumed["acquisition"]["context_sha256"] != doc["acquisition"]["context_sha256"]
    for key in ("plateaus", "windows", "request_sha256", "acoustic_context", "obligations"):
        assert resumed[key] == doc[key]
    assert _fingerprints(root) == pins


@pytest.mark.parametrize("attack", ["window", "execution", "worker", "counter", "criteria", "after_reader"])
def test_acquired_tampering_even_rehashed(acquired, no_simulation, tmp_path, attack, monkeypatch):
    root, _, _ = acquired
    out = tmp_path / "altered"
    shutil.copytree(root / "full", out)

    def change_window():
        path = out / "window-hold.json"
        value = native.read_json(path)
        value["frequency_hz"] = 70.
        path.write_text(json.dumps(value))
        reclose(out)

    if attack == "after_reader":
        original = native.read_result

        def changed(path):
            result = original(path)
            assert result["ok"]
            change_window()
            return result

        monkeypatch.setattr(native, "read_result", changed)
    elif attack == "window":
        change_window()
    elif attack == "worker":
        path = out / "worker.log"
        value = native.read_json(path)
        value["ok"] = 1  # 1 == True, not the same JSON type
        path.write_text(json.dumps(value))
        reclose(out)
    else:
        path = out / ("execution.json" if attack == "execution" else "result.json")
        value = native.read_json(path)
        if attack == "execution":
            value["children"][0]["exit_code"] = False  # False == 0
        elif attack == "counter":
            value["new_steps_this_run"] = float(value["new_steps_this_run"])
        else:
            value["analysis"]["criteria"][0]["status"] = "pass"
        path.write_text(json.dumps(value))
        reclose(out)
    with pytest.raises(ValueError, match="differ|mismatch|changed"):
        pipeline.analyze(read_result=out)
