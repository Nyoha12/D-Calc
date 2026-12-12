"""Public synthetic documents and protocol checks, no acoustic calculation."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools.configuration_evidence import digest, evaluate, main

PREFIX = "dcalc.configuration_evidence."
RT = "dcalc.register_target."
PRODUCER = "3" * 40
COMMON = dict(control_policy_id="controls", model_id="model", protocol_id="protocol",
              evidence_level="documentary")


def scope(candidate="A", config="x", scenario="s"):
    return dict(candidate_or_assembly_id=candidate, configuration_id=config, scenario_id=scenario, **COMMON)


def req(name="pitch", **kw):
    r = dict(requirement_id=name, role="played_frequency", unit="Hz", target=70, tolerance=1,
             tolerance_unit="Hz", hard=True, register_id="drone", window_or_path_id="d",
             reference_window_id=None, **COMMON)
    return dict(r, **kw)


def ratio(name, offset):
    return req(name, role="frequency_ratio", unit="1", target=2.5 * 2**(offset/1200),
               tolerance_unit="cent", tolerance=15, register_id="toot", window_or_path_id=None,
               reference_window_id="d")


def request(*requirements, candidates=("A",), configs=("x",), scenarios=("s",), design="fixed"):
    return dict(schema=PREFIX+"request.v1", base_sha="1"*40, base_tree="2"*40, design=design,
                candidates=[dict(candidate_or_assembly_id=c, configurations=list(configs)) for c in candidates],
                scenarios=list(scenarios), quantifier="per_scenario", requirements=list(requirements))


def observed(value=70, window="d", start=0, **kw):
    row = dict(kind="played_frequency", unit="Hz", value=value, status="observed",
               register_id="drone" if window == "d" else "toot", window_or_path_id=window,
               signal_id=digest("signal"), start=start, stop=start+100,
               artifact_sha256=digest([window, repr(value)]), provenance="sourced-data")
    return dict(row, **kw)


def toot(cents, w="t", start=100, **kw):
    return observed(175 * 2**(cents/1200), w, start, **kw)


def write(path, data):
    raw = data if type(data) is bytes else json.dumps(data).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def table(folder, *rows, binding=None):
    binding = binding or scope()
    path = folder / (digest([binding, repr(rows)]) + ".json")
    pin = write(path, dict(schema=PREFIX+"table.v1", producer_sha=PRODUCER, scope=binding,
                           observations=rows))
    return dict(kind="table", path=str(path), sha256=pin, scope=binding, producer_sha=PRODUCER)


def anchors(r, *sources):
    return dict(schema=PREFIX+"anchors.v1", request_sha256=digest(r), sources=list(sources))


def rows(report):
    return report["candidates"][0]["cells"][0]["rows"]


def test_injective_global_not_greedy_and_common_drone(tmp_path):
    r = request(req(), ratio("low", 0), ratio("high", 25))
    for observations in ([observed(), toot(12), toot(-8, "u", 200)],
                         [toot(-8, "u", 200), toot(12), observed()]):
        sources = anchors(r, table(tmp_path, *observations))
        report = evaluate(r, sources)
        assert report["selection"] == "A" and report["status"] == "pass"
        drone, low, high = [row["selected"] for row in rows(report)]
        assert low["reference"] == high["reference"] == drone["observation"]
        assert low["margin"] == pytest.approx(7)
        assert high["margin"] == pytest.approx(2)
        assert report["observations"][low["observation"]]["window_or_path_id"] == "u"
        assert report["anchors"] == sources
    r["requirements"][0]["target"] = 80
    assert report["request"]["requirements"][0]["target"] == 70
    with pytest.raises(ValueError):
        evaluate(r, sources)


@pytest.mark.parametrize("second", [
    toot(13, "u", 200), toot(12), toot(12, "copy", 100), toot(-8, "u", 200, kind="spectral_peak"),
    toot(-8, "u", 200, kind="state_local"), toot(-8, "u", 200, kind="passive_peak"),
    toot(-8, "u", 200, signal_id=digest("other")), toot(-8, "u", 50), toot(-8, "u", 150),
])
def test_ambiguous_copy_harmonic_mode_wrong_signal_or_overlapping(tmp_path, second):
    r = request(ratio("low", 0), ratio("high", 25))
    source = table(tmp_path, observed(), toot(12), second)
    report = evaluate(r, anchors(r, source, source))
    assert report["status"] == "unresolved" and report["selection"] is None
    assert [row["status"] for row in rows(report)] == ["unresolved"] * 2


def test_missing_target_is_not_a_demonstrated_failure(tmp_path):
    r = request(ratio("low", 0))
    report = evaluate(r, anchors(r, table(tmp_path, observed(), toot(500))))
    assert rows(report)[0]["status"] == "unresolved"
    assert rows(report)[0]["options"][0]["margin"] < 0


@pytest.mark.parametrize("status", ["unsupported", "out_of_domain", "unresolved", "budget"])
def test_access_and_frequency_are_independent(tmp_path, status):
    r = request(ratio("low", 0), req("access", role="accessibility", unit="1",
                                   target=1, tolerance=0, tolerance_unit="1"))
    access = observed(None, kind="accessibility", unit="1", status=status, provenance="to_calibrate")
    a = anchors(r, table(tmp_path, observed(), toot(5), access))
    report = evaluate(r, a)
    assert report["status"] == "unresolved"
    assert [x["status"] for x in rows(report)] == ["pass", "unresolved" if status == "budget" else status]
    assert report["observations"][-1]["provenance"] == "to_calibrate"


def test_hard_fail_before_preferences_and_separate_relaxations(tmp_path):
    r = request(req(), req("missing", role="passive_peak"),
                req("optional", role="spectral_peak", hard=False, target=210))
    a = anchors(r, table(tmp_path, observed(72), observed(210, kind="spectral_peak")))
    original = deepcopy(r)
    proposals = [dict(requirement_id="pitch", proposed_tolerance=10)]
    report = evaluate(r, a, relaxations=proposals)
    assert [x["status"] for x in rows(report)] == ["fail", "unresolved", "pass"]
    assert report["status"] == "fail" and report["selection"] is None
    assert r == original == report["request"] and report["relaxations"] == proposals
    assert rows(report)[0]["selected"]["margin"] == -1
    r["requirements"][1]["hard"] = False
    report = evaluate(r, anchors(r, table(tmp_path, observed())))
    assert report["status"] == "pass" and len(rows(report)) == 3


def test_scenarios_disagree_about_setting_and_obligations_cannot_mix(tmp_path):
    r = request(req(), configs=("x", "y"), scenarios=("s", "t"), design="adjustable")
    sources = []
    for c, s, hz in [("x", "s", 70), ("x", "t", 80), ("y", "s", 80), ("y", "t", 70)]:
        key = scope(config=c, scenario=s)
        sources.append(table(tmp_path, observed(hz, signal_id=digest(key), artifact_sha256=digest([key, hz])),
                             binding=key))
    report = evaluate(r, anchors(r, *sources))
    assert report["status"] == "pass" and report["candidates"][0]["common"] == []
    r["quantifier"] = "shared"
    assert evaluate(r, anchors(r, *sources))["status"] == "fail"
    assert evaluate(r, anchors(r, *sources[:2]))["status"] == "unresolved"
    r = request(req(), ratio("a", 0), configs=("x", "y"), design="adjustable")
    a = anchors(r, table(tmp_path, observed()), table(tmp_path, toot(0), binding=scope(config="y")))
    assert evaluate(r, a)["status"] == "unresolved"


def test_kit_no_cross_candidate_selection_and_unknown_competitor(tmp_path):
    r = request(req(), candidates=("A", "B"), scenarios=("s", "t"), design="kit")

    def evidence(c, s, hz=70):
        key = scope(c, "x", s)
        obs = observed(hz, signal_id=digest(key), artifact_sha256=digest([key, hz]))
        return table(tmp_path, obs, binding=key)

    a, b = evidence("A", "s"), evidence("B", "t")
    assert evaluate(r, anchors(r, a, b))["status"] == "unresolved"
    c = evidence("A", "t")
    report = evaluate(r, anchors(r, a, b, c))
    assert report["status"] == "pass" and report["selection"] is None
    assert report["unknown_competitors"] == ["B"]
    assert evaluate(r, anchors(r, a, b, c, evidence("B", "s", 80)))["selection"] == "A"


@pytest.mark.parametrize("bad", [req(tolerance=-1), req(hard=1), req(target=True), req(weight=2),
                                 req(control_policy_id="other"), req(unit="Pa"), req(reference_window_id="d")])
def test_contradiction_precedes_ranking_or_file_access(bad):
    r = request(req("other", window_or_path_id="a"), bad)
    report = evaluate(r, {})
    assert report["status"] == "contradictory_request" and not report["candidates"]
    assert evaluate(request(req(), configs=("x", "y")), {})["status"] == "contradictory_request"


@pytest.mark.parametrize("bad", [observed(0), observed(False), observed(float("nan")), observed(None),
                                 observed(70, status="pass"), observed(70, kind="control"),
                                 observed(70, start=True), observed(70, unit="Pa")])
def test_never_admit_missing_nonfinite_zero_frequency_or_control(tmp_path, bad):
    r = request(req())
    with pytest.raises(ValueError):
        evaluate(r, anchors(r, table(tmp_path, bad)))


def test_typed_axes_cannot_be_substituted(tmp_path):
    axes = {"timbre": "1", "transition": "s", "maintenance": "s", "materials": "1",
            "fabrication": "mm", "acoustic_interval": "Hz", "cycle_stability": "1"}
    r = request(*[req(k, role=k, unit=u, target=1, tolerance_unit=u) for k, u in axes.items()])
    a = anchors(r, table(tmp_path, observed(1, kind="state_local"), observed(1, kind="acoustic_sample"),
                         observed(1, kind="geometry_interval", unit="mm"), observed(1, kind="timbre", unit="1")))
    report = evaluate(r, a)
    assert [x["status"] for x in rows(report)] == ["pass"] + ["unresolved"] * 6
    assert report["status"] == "unresolved"


def test_target_overlaps_another_obligations_drone(tmp_path):
    r = request(ratio("low", 0), req("elsewhere", register_id="toot", target=250, window_or_path_id="z"))
    a = anchors(r, table(tmp_path, observed(), toot(0, start=200), observed(250, "z", 50)))
    assert evaluate(r, a)["status"] == "unresolved"


def test_scope_and_integrity_are_not_optional(tmp_path):
    r = request(req())
    s = table(tmp_path, observed())
    with pytest.raises(ValueError):
        evaluate(r, anchors(r, dict(s, producer_sha="a"*40)))
    with pytest.raises(ValueError):
        evaluate(r, anchors(r, dict(s, scope=dict(s["scope"], protocol_id="other"))))
    bad = b'{"a":1,"a":2}'
    s["sha256"] = write(Path(s["path"]), bad)
    with pytest.raises(ValueError, match="dupliquée"):
        evaluate(r, anchors(r, s))


def envelope(payload):
    return dict(payload=payload, sha256=digest(payload))


def put(path, data):
    return dict(path=str(path), sha256=write(path, data))


def close(folder):
    names = ("manifest.json", "execution.json", "execution.closed.json", "execution.completed.json")
    manifest = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()
                if p.name not in names}
    h = write(folder/names[0], manifest)
    child = dict(reaped=True, exit_code=0)
    execution = write(folder/names[1], dict(status="complete", ok=True, children=[child], manifest_sha256=h))
    closure = write(folder/names[2], dict(execution_sha256=execution))
    return write(folder/names[3], dict(schema=RT+"completion.v1", execution_sha256=execution,
                                       closure_sha256=closure))


def mini(root, resume=False, wrong_parent=False, bad_lag=False, unavailable=False):
    """Opaque series bytes by design: this is a documentary reader test."""
    sources = {f"{folder}/register_target.py": digest(folder) for folder in
               ("tools", "didgeridoo_optimizer/pipeline", "didgeridoo_optimizer/reporting",
                "didgeridoo_optimizer/nonlinear")}
    producer = dict(software=dict(sha=PRODUCER, working_tree_dirty=True), versions={"python": "3"},
                    loaded_sources_sha256=sources)
    inputs = {k: dict(sha256=digest(k)) for k in ("config", "design", "materials", "variant_rules")}
    protocol = dict(band_hz=[40, 300], frame_steps=100, hop_steps=100, min_rms_pa=1,
                    max_drift_cents=5, max_dispersion_cents=2, phase=None)
    plan = dict(schema=RT+"plan.v1", case=dict(kind="saved", recipe=dict(sample_rate_hz=7000)),
                plateaus=[dict(id="p", steps=200, pressure_pa=2000)],
                windows=[dict(id="d", plateau="p", start_step=0, stop_step=200)],
                observation=protocol, budgets=dict(chunk_steps=200), reference_lips={}, rho_kg_m3=1.2,
                source="ideal", port_model="conjugate", initial=dict(kind="native"), criteria=[])

    def segment(folder, start, stop, parent):
        folder.mkdir()
        ctx = dict(schema=RT+"execution_plan.v1", producer=producer, request=plan, output=str(folder),
                   metadata=dict(model_sha256=digest("model")), input_files=inputs,
                   request_source=dict(sha256=digest("raw")), steps_this_run=stop-start,
                   accepted_before=start, resume=parent)
        ctx["context_sha256"] = digest(ctx)
        write(folder/"plan.json", ctx)
        previous = parent
        for seq, n in enumerate((start, stop)):
            series = None
            if seq:
                ref = put(folder/"samples-000001.npz", b"opaque bytes; no arrays")
                series = dict(file=ref, start_step=start, stop_step=stop)
            exp = dict(schema=RT+"checkpoint.v1", request=plan, request_sha256=digest(plan),
                       accepted_steps=n, sums={}, events=[])
            if wrong_parent and start and not seq:
                exp["events"] = ["forged"]
            c = dict(schema=RT+"saved_checkpoint.v1", context=ctx, context_sha256=ctx["context_sha256"],
                     sequence=seq, previous=previous, series=series, experiment=envelope(exp))
            previous = put(folder/f"checkpoint-{seq:06d}.json", envelope(c))
        return ctx, previous

    parent = segment(root/"partial", 0, 100, None)[1] if resume else None
    folder = root/("resumed" if resume else "full")
    ctx, tip = segment(folder, 100 if resume else 0, 200, parent)
    for name in ("criteria.csv", "controls.csv", "events.csv", "summary.txt"):
        write(folder/name, b"example")
    lag = None if bad_lag else 100.0
    cand = dict(competitive=True, frequency_hz=70, lag_samples=lag)
    estimate = dict(status="observed", reason=None, frequency_hz=70, selected_lag_samples=lag, candidates=[cand])
    frames = [dict(start_sample=i, stop_sample=i+100, central=estimate, sensitivities=[estimate]*2)
              for i in (0, 100)]
    row = dict(status="observed", reason=None, frequency_hz=70, frames=frames, activity_rms_pa=10,
               duration_s=200/7000, pressure_max_pa=2000, drift_cents=0, dispersion_cents=0, band_hz=[40, 300])
    if unavailable:
        row.update(status="unresolved", reason="low_ac", frequency_hz=None, activity_rms_pa=0, frames=[])
    write(folder/"window-d.json", row)
    analysis = dict(schema=RT+"analysis.v1", windows={"d": "window-d.json"}, phase_file=None,
                    source=dict(kind="verified_bundle", checkpoint=tip))
    result = dict(schema=RT+"result.v1", plan=ctx, status="complete", accepted_steps=200,
                  new_steps_this_run=ctx["steps_this_run"], checkpoint=tip, events=[], sums={}, analysis=analysis)
    write(folder/"result.json", result)
    return dict(kind="register_target", path=str(folder), producer_sha=PRODUCER, scope=scope(),
                registers={"d": "drone"}, sha256=close(folder), context_sha256=ctx["context_sha256"])


def test_native_full_plus_resume_equal_support_no_mutation(tmp_path):
    full, resumed = mini(tmp_path), mini(tmp_path, resume=True)
    r = request(req())
    a = anchors(r, full, resumed)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    report = evaluate(r, a)
    assert report["status"] == "pass"
    assert len({obs["observation_id"] for obs in report["observations"]}) == 1
    assert len(rows(report)[0]["options"]) == 1
    assert report["receipts"][0]["producer"]["working_tree_dirty"] is True
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    write(tmp_path/"partial"/"samples-000001.npz", b"changed")
    with pytest.raises(ValueError):
        evaluate(r, a)


@pytest.mark.parametrize("filename", ["execution.completed.json", "execution.closed.json", "execution.json",
                                      "manifest.json", "plan.json", "result.json", "window-d.json",
                                      "checkpoint-000000.json", "samples-000001.npz"])
def test_corrupt_native_receipt(tmp_path, filename):
    source = mini(tmp_path)
    write(tmp_path/"full"/filename, {})
    r = request(req())
    with pytest.raises(ValueError):
        evaluate(r, anchors(r, source))


@pytest.mark.parametrize("defect", ["wrong_parent", "lag", "binding", "context", "window", "counter", "child"])
def test_resealed_but_incoherent_documents(tmp_path, defect):
    source = mini(tmp_path, resume=True, wrong_parent=defect == "wrong_parent", bad_lag=defect == "lag")
    folder = Path(source["path"])
    result = json.loads((folder/"result.json").read_text())
    if defect == "binding":
        source["producer_sha"] = "0"*40
    if defect == "context":
        source["context_sha256"] = "0"*64
    if defect == "window":
        result["analysis"]["windows"]["d"] = "summary.txt"
    if defect == "counter":
        result["accepted_steps"] = 199
    write(folder/"result.json", result)
    source["sha256"] = close(folder)
    if defect == "child":
        execution = json.loads((folder/"execution.json").read_text())
        execution["children"][0]["exit_code"] = False
        h = write(folder/"execution.json", execution)
        c = write(folder/"execution.closed.json", dict(execution_sha256=h))
        source["sha256"] = write(folder/"execution.completed.json",
                                 dict(schema=RT+"completion.v1", execution_sha256=h, closure_sha256=c))
    r = request(req())
    with pytest.raises(ValueError):
        evaluate(r, anchors(r, source))


def test_unresolved_native_and_cli_in_stdlib_only_process(tmp_path, capsys):
    source = mini(tmp_path, unavailable=True)
    r = request(req())
    write(tmp_path/"request.json", r)
    write(tmp_path/"anchors.json", anchors(r, source))
    args = ["--request", str(tmp_path/"request.json"), "--anchors", str(tmp_path/"anchors.json")]
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.configuration_evidence", *args],
                           cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=5)
    assert child.returncode == 1 and json.loads(child.stdout)["status"] == "unresolved", child.stderr
    assert main(args + ["--text"]) == 1
    assert "indéterminé" in capsys.readouterr().out
    write(tmp_path/"anchors.json", {})
    assert main(args) == 3
    write(tmp_path/"request.json", request(req(target=-1)))
    assert main(args) == 2


def test_zero_cent_tolerance_keeps_one_ulp_deviation(tmp_path):
    r = request(req(target=128, tolerance=0, tolerance_unit="cent"))
    report = evaluate(r, anchors(r, table(tmp_path, observed(128.00000000000003))))
    assert report["status"] == "fail"
    assert rows(report)[0]["selected"]["margin"] < 0
