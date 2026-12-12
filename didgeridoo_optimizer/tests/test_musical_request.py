"""Préparation seule ou lecture de documents synthétiques, sans acoustique."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools import musical_request as music
from tools.configuration_diagnostic import render_diagnostic
from tools.configuration_evidence import digest, evaluate
from .test_configuration_evidence import anchors, observed, req, request, rows, scope, table, toot

ROOT = Path(__file__).resolve().parents[2]
PITCH = ("pitch", "drone", "d", "70Hz", "1Hz", "hard")
LOW = ("bas", "toot", "*", "5/2@d", "15c", "hard")
HIGH = ("haut", "toot", "*", "1611c@d", "15c", "hard")
BASE = dict(design="fixed", candidates=[("A", "x")], scenarios=["s"], quantifier="per_scenario",
            policy="controls", model="model", protocol="protocol", level="documentary",
            base_sha="1" * 40, base_tree="2" * 40, targets=[PITCH])
ARGS = ["--design", "fixed", "--candidate", "A", "x", "--scenario", "s",
        "--quantifier", "per_scenario", "--policy", "controls", "--model", "model",
        "--protocol", "protocol", "--level", "documentary", "--base-sha", "1" * 40,
        "--base-tree", "2" * 40, "--target", *PITCH]


def prepare(**changes):
    return music.prepare(**dict(BASE, **changes))


def pitch(value, tolerance="1Hz"):
    return "pitch", "drone", "d", value, tolerance, "hard"


def test_whole_request_and_old_anchor_match_without_scientific_imports(tmp_path):
    previous = request(req())
    pinned = anchors(previous, table(tmp_path, observed()))
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.musical_request", *ARGS],
                           cwd=ROOT, text=True, capture_output=True, timeout=5)
    assert child.returncode == 0 and not child.stderr
    submitted = json.loads(child.stdout)
    assert submitted == previous
    assert evaluate(submitted, pinned)["selection"] == "A"
    assert prepare()["request_sha256"] == digest(previous)
    # Les empreintes distinguent les types JSON même à valeur musicale égale.
    assert prepare(targets=[pitch("70.0Hz")])["request_sha256"] != digest(previous)
    assert prepare(targets=[pitch("70Hz", "1.0Hz")])["request_sha256"] != digest(previous)
    cent = prepare(targets=[pitch("70Hz", "5c")])
    assert cent["request_sha256"] == digest(request(req(tolerance=5, tolerance_unit="cent")))


@pytest.mark.parametrize("spelling, canonical, hz", [
    ("Do4", "C4", 261.6255653005986), ("do♯4", "C#4", 277.1826309768721),
    ("Réb4", "Db4", 277.1826309768721), ("Re\u0301♭4", "Db4", 277.1826309768721),
    ("mi4", "E4", 329.6275569128699), ("Fa4", "F4", 349.2282314330039),
    ("Sol4", "G4", 391.99543598174927), ("la4", "A4", 440), ("Si#3", "B#3", 261.6255653005986),
    ("C-1", "C-1", 8.175798915643707), ("Bb3", "Bb3", 233.08188075904496),
])
def test_scientific_octaves_and_spelling(spelling, canonical, hz):
    french = prepare(targets=[pitch(spelling)], a4_hz=440)
    english = prepare(targets=[pitch(canonical)], a4_hz="440")
    assert french["request"] == english["request"]
    assert french["request"]["requirements"][0]["target"] == pytest.approx(hz)
    assert french["inputs"][0]["value"] == spelling
    assert french["inputs"][0]["note"] == canonical


def test_tuning_shift_tolerance_and_receipt_are_separate(capsys):
    args = [*ARGS[:-6], *pitch("Réb2+5.25c", "12c"), "--a4-hz", "440",
            "--target", "opt", "toot", "t", "La3-100c", "0Hz", "optional"]
    assert music.main(args + ["--receipt"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    first, second = receipt["request"]["requirements"]
    assert first["target"] == 69.50611708673479
    assert first["tolerance"] == 12 and first["tolerance_unit"] == "cent"
    assert receipt["inputs"][0]["cents"] == 5.25 and receipt["a4_hz"] == "440"
    assert second["target"] == pytest.approx(207.65234878997256) and not second["hard"]
    assert second["tolerance"] == 0 and second["tolerance_unit"] == "Hz"
    assert music.main(args) == 0
    assert json.loads(capsys.readouterr().out) == receipt["request"]
    assert music.main(args + ["--preview"]) == 0
    text = capsys.readouterr().out
    for part in ("Réb2+5.25c", "± 12 cent", "La3-100c", "facultatif", "440 Hz", receipt["request_sha256"]):
        assert part in text
    assert prepare(targets=[pitch("A3")], a4_hz=432)["request"]["requirements"][0]["target"] == 216


def test_intervals_share_the_observed_drone_not_the_requested_pitch(tmp_path):
    # La cible de 71 Hz est admise, mais le drone observé vaut 70 Hz.
    targets = [pitch("71Hz"), LOW, HIGH, ("bonus", "toot", "z", "1200c@d", "0.01r", "optional")]
    receipt = prepare(targets=targets)
    case = receipt["request"]
    low, high, extra = case["requirements"][1:]
    assert low["target"] == 2.5 and low["unit"] == "1" and low["window_or_path_id"] is None
    assert high["role"] == "frequency_ratio" and high["reference_window_id"] == "d"
    assert extra["target"] == 2 and extra["tolerance"] == 0.01 and extra["tolerance_unit"] == "1"
    points = [toot(12), toot(-8, "u", 200)]
    for drone in ([], [observed(None, status="unresolved")]):
        partial = evaluate(case, anchors(case, table(tmp_path, *drone, *points)))
        assert partial["status"] == "unresolved" and partial["selection"] is None
        assert all(row["selected"] is None for row in rows(partial))
    report = evaluate(case, anchors(case, table(tmp_path, observed(), *points)))
    assert report["selection"] == "A" and report["request_sha256"] == receipt["request_sha256"]
    base, one, two, pref = rows(report)
    assert one["selected"]["reference"] == two["selected"]["reference"] == base["selected"]["observation"]
    assert [report["observations"][row["selected"]["observation"]]["window_or_path_id"]
            for row in (one, two)] == ["u", "t"]
    assert pref["status"] == "unresolved"
    text = render_diagnostic(report)
    assert text.count("drone : 70 Hz") == 2 and "Facultatif, non bloquant" in text


@pytest.mark.parametrize("design", ["adjustable", "kit"])
def test_scopes_and_order_in_cli_and_api(design, capsys, tmp_path):
    args = ["--design", design, "--candidate", "Z", "y", "x", "--candidate", "A", "z",
            "--scenario", "t", *ARGS[5:]]
    assert music.main(args) == 0
    case = json.loads(capsys.readouterr().out)
    candidates = [("Z", "y", "x"), ("A", "z")]
    scenarios = ["t", "s"]
    receipt = prepare(design=design, candidates=candidates, scenarios=scenarios)
    scenarios.reverse()
    assert case == receipt["request"]
    assert case["scenarios"] == ["t", "s"]
    assert [c["candidate_or_assembly_id"] for c in case["candidates"]] == ["Z", "A"]
    assert case["candidates"][0]["configurations"] == ["y", "x"]
    sources = []
    for name, scenario in (("x", "s"), ("y", "t")):
        binding = scope("Z", name, scenario)
        point = observed(signal_id=digest(binding), artifact_sha256=digest([binding, 70]))
        sources.append(table(tmp_path, point, binding=binding))
    report = evaluate(case, anchors(case, *sources))
    assert report["status"] == "pass" and report["selection"] is None
    common = prepare(design=design, candidates=candidates, scenarios=["t", "s"],
                     quantifier="shared")["request"]
    assert evaluate(common, anchors(common, *sources))["status"] == "unresolved"


@pytest.mark.parametrize("changes", [
    dict(base_sha=None), dict(base_tree=None), dict(base_sha="x" * 40), dict(base_tree="a" * 39),
    dict(candidates=[]), dict(candidates=[("A",)]), dict(candidates=[("A", "x", "y")]),
    dict(candidates=[("A", "x"), ("A", "y")]), dict(design="kit", candidates=[("A", "x", "x")]),
    dict(scenarios="s"), dict(scenarios=["x", "x"]), dict(scenarios=[str(i) for i in range(33)]),
    dict(quantifier="any"), dict(model=""), dict(protocol=" p"), dict(level=None),
    dict(policy="a\nb"), dict(targets=[]), dict(targets=[PITCH[:-1]]), dict(targets=[PITCH, PITCH]),
    dict(targets=[PITCH, ("autre", *PITCH[1:])]),
    dict(targets=[(*PITCH[:-1], "optional")]), dict(targets=[(*PITCH[:-1], True)]),
    dict(targets=[(*PITCH[:-1], "soft")]), dict(targets=[("a", "mode", *PITCH[2:])]),
    dict(targets=[pitch("la4")]), dict(a4_hz=440),
    dict(targets=[pitch("A4")], a4_hz=0), dict(targets=[pitch("A4")], a4_hz=True),
    dict(targets=[pitch("A4")], a4_hz=float("nan")), dict(targets=[pitch("A4")], a4_hz=float("inf")),
    dict(targets=[pitch("A4")], a4_hz="1e-500"), dict(targets=[pitch("A4")], a4_hz="440Hz"),
    dict(targets=[pitch("5/2@d")]), dict(targets=[("a", "toot", "d", "5/2@d", "1c", "hard")]),
    dict(targets=[LOW, ("b", "toot", "d", "170Hz", "0c", "hard")]),
    dict(targets=[PITCH, ("b", "toot", "d", "170Hz", "0c", "optional")]),
    dict(targets=[pitch("70Hz", "1r")]), dict(targets=[(*LOW[:4], "1Hz", "hard")]),
    dict(targets=[pitch("70Hz", "1e-500c")]), dict(targets=[pitch("70Hz", "-1Hz")]),
    dict(targets=[pitch("70Hz", "2")]), dict(targets=[pitch("70Hz", "NaNc")]),
    dict(candidates=[(str(i), "x") for i in range(32)], scenarios=[str(i) for i in range(32)],
         targets=[PITCH, LOW, HIGH]),
])
def test_bad_structure_or_contradiction(changes):
    with pytest.raises(ValueError):
        prepare(**changes)


@pytest.mark.parametrize("value", [
    "70", "70hz", "70 Hz", "0Hz", "-70Hz", "NaNHz", "InfHz", "1e500Hz", "1e-500Hz", "1e-101Hz",
    "70Hz@d", "5/2", "5/2@", "5/2@*", "5/2@d@t", "5/2@d ", "0/2@d", "5/0@d", "-2/1@d",
    "1200c", "1e100c@d", "1e-500c@d", "5.5/2@d", "5/2/1@d", "3@d",
])
def test_bad_values_and_ratios(value):
    with pytest.raises(ValueError):
        prepare(targets=[("a", "toot", "*", value, "1c", "hard")])


@pytest.mark.parametrize("value", [
    "A", "do", "H4", "A10", "F##3", "A4+2", "F4+3c5c", "a4", "sib", "A4@d",
    "A4+1e100c", "A4-1e100c", "A3+1e-500c", "G4+NaNc", "Bb2 ", "A4\n",
])
def test_bad_notes_and_shifts(value):
    with pytest.raises(ValueError):
        prepare(targets=[pitch(value)], a4_hz=440)


@pytest.mark.parametrize("extra", [
    ["--preview", "--receipt"], ["--preview", "--preview"], ["--model", "m2"],
    ["--base-tree", "1" * 40], ["--rece"], ["--target", *LOW[:-1]], ["--score", "1"],
])
def test_no_implicit_overrides_or_partial_cli(extra, capsys):
    with pytest.raises(SystemExit) as exc:
        music.main(ARGS + extra)
    output = capsys.readouterr()
    assert exc.value.code == 2 and not output.out and output.err


def test_invalid_last_target_never_leaves_partial_json(capsys):
    assert music.main([*ARGS, "--target", "second", "toot", "*", "5/0@d", "0c", "hard"]) == 2
    output = capsys.readouterr()
    assert not output.out and "second" in output.err and "refusée" in output.err


def test_git_pair_is_read_only_consistent_and_bound_to_module(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    root, status, changed = ROOT, b"", False
    sha, tree = "a" * 40, "b" * 40
    calls = []

    def read(command, **kwargs):
        assert kwargs["cwd"] == ROOT and "--no-optional-locks" in command
        calls.append(command)
        if "rev-parse" in command:
            return str(root).encode()
        if "status" in command:
            assert "--untracked-files=normal" in command and "--ignore-submodules=none" in command
            return status
        assert "log" in command
        revision = "c" * 40 if changed and any("status" in c for c in calls) else sha
        return f"{revision} {tree}\n".encode()

    monkeypatch.setattr(music.subprocess, "check_output", read)
    assert prepare()["base_source"] == "declared" and not calls
    auto = dict(base_sha=None, base_tree=None)
    receipt = prepare(**auto)
    assert receipt["base_source"] == "git" and receipt["request"] == dict(request(req()), base_sha=sha, base_tree=tree)
    for status in (b"?? nouveau", b" M ancien", b"M  ancien"):
        with pytest.raises(ValueError, match="sale"):
            prepare(**auto)
    calls.clear()
    status, changed = b"", True
    with pytest.raises(ValueError, match="instable"):
        prepare(**auto)
    root = tmp_path
    with pytest.raises(ValueError, match="dépôt"):
        prepare(**auto)
