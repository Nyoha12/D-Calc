"""Recherche bornée sur des preuves synthétiques, sans modèle acoustique."""
from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from tools import position_intervals as links
from tools import position_search as search
from tools import position_targets as cart
from tools.configuration_evidence import digest
from .test_configuration_evidence import anchors, observed, ratio, req, request, table, write
from .test_position_targets import source


def run(case, pins, slots=("bas", "haut"), **options):
    return search.search_positions(case, pins, slots=slots, reuse_sources=True, **options)


def pair(*requirements, **kwargs):
    return request(*requirements, configs=("x", "y"), design="adjustable", **kwargs)


def example(candidate, summary, key="witness"):
    return next(e for e in candidate["examples"] if e["visit"] == summary[key])


@pytest.mark.parametrize("policy, expected", [("shared", "fail"), ("per_scenario", "pass")])
def test_inverted_scenarios_do_not_change_original_quantifier(tmp_path, policy, expected):
    case = pair(req(), scenarios=("s", "t"))
    case["quantifier"] = policy
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 105),
                   source(tmp_path, "x", 105, scenario="t"), source(tmp_path, "y", 70, scenario="t"))
    # Même orthographe que les positions, en ordre inverse : deux espaces distincts.
    result = run(case, pins, ("y", "x"), targets=[("x", "pitch", "105Hz", "0Hz")],
                 intervals=[("quinte", "y", "x", "pitch", "3/2", "0c", "hard")])
    candidate, = result["candidates"]
    assert result["status"] == candidate["status"] == expected
    assert result["plan"]["quantifier"] == policy
    overview = search.render_search(result).split("Affectation n°")[0]
    if policy == "per_scenario":
        assert "Témoin du scénario s n°1 : y → x ; x → y" in overview
        assert "Témoin du scénario t n°2 : y → y ; x → x" in overview
    else:
        assert "Témoin du scénario" not in overview and "Témoin commun" not in overview
    assert candidate["shared"]["counts"] == {"pass": 0, "fail": 2, "unresolved": 0}
    assert candidate["shared"]["witness"] is None
    separate = candidate["per_scenario"]
    assert example(candidate, separate["s"])["assignment"] == {"y": "x", "x": "y"}
    assert example(candidate, separate["t"])["assignment"] == {"y": "y", "x": "x"}
    assert all(len(e["scenarios"]) == 2 for e in candidate["examples"])
    first = run(case, pins, ("y", "x"), targets=[("x", "pitch", "105Hz", "0Hz")], budget=1)
    assert first["status"] == "unresolved"
    candidate, = first["candidates"]
    assert candidate["per_scenario"]["s"]["status"] == "pass"
    assert candidate["per_scenario"]["t"]["status"] == "unresolved"


def test_non_greedy_first_complete_solution_and_budget(tmp_path):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 71))
    edits = [("haut", "pitch", "70Hz", "0Hz")]
    # x convient au rôle large, mais il est indispensable au rôle exact.
    short = run(case, pins, targets=edits, budget=1)["candidates"][0]
    assert (short["visited"], short["remaining"], short["total"]) == (1, 1, 2)
    assert not short["exhaustive"] and short["reason"] == "budget_exhausted"
    assert short["status"] == "unresolved" and short["shared"]["failure"] == 1
    full = run(case, pins, targets=edits, budget=2)["candidates"][0]
    assert full["status"] == "pass" and full["exhaustive"] and full["shared"]["witness"] == 2
    assert example(full, full["shared"])["assignment"] == {"bas": "y", "haut": "x"}
    locked = run(case, pins, targets=edits, locks=[("bas", "x")], budget=1)["candidates"][0]
    assert locked["status"] == "fail" and locked["total"] == 1 and locked["exhaustive"]


def test_partial_success_alternative_and_single_source_read(tmp_path, monkeypatch):
    case = request(req(), configs=("x", "y", "z"), design="adjustable")
    pins = anchors(case, *(source(tmp_path, config, 70) for config in ("x", "y", "z")))
    calls = []
    evaluate = search.comparison.evaluate

    def counted(*args, **kwargs):
        calls.append(1)
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(search.comparison, "evaluate", counted)
    result = run(case, pins, budget=2)
    assert calls == [1] and result["selection"] == "A"
    candidate, = result["candidates"]
    assert candidate["total"] == 6 and candidate["remaining"] == 4 and not candidate["exhaustive"]
    assert example(candidate, candidate["shared"])["assignment"] == {"bas": "x", "haut": "y"}
    assert example(candidate, candidate["shared"], "alternative")["assignment"] == {"bas": "x", "haut": "z"}
    text = search.render_search(result)
    assert "alternative n°2" in text and "budget épuisé" in text and "marge" in text
    assert calls == [1]


@pytest.mark.parametrize("optional, expected", [(True, "pass"), (False, "fail")])
def test_slot_projection_exactly_matches_t17_t18_with_relative_toot(tmp_path, optional, expected):
    case = pair(req(), ratio("toot", 0))
    case["quantifier"] = "shared"
    pins = anchors(case, source(tmp_path, "x", 70, high=175), source(tmp_path, "y", 105, high=210))
    edits = [("haut", "pitch", "105Hz", "0Hz"), ("haut", "toot", "2/1@d", "0r")]
    intervals = [("tierce", "bas", "haut", "toot", "6/5", "0c", "hard"),
                 ("octave", "bas", "haut", "pitch", "2/1", "5c", "optional" if optional else "hard")]
    original = deepcopy((case, pins, edits, intervals))
    result = run(case, pins, targets=edits, intervals=intervals, locks=[("haut", "y")])
    assert original == (case, pins, edits, intervals)
    assert result["status"] == expected
    assert result["plan_sha256"] == digest(result["plan"])
    assert result["plan"]["input"]["targets"] == [list(t) for t in edits]
    assert result["reference"] == dict(request=case, request_sha256=digest(case))
    direct = links.evaluate_intervals(case, pins, positions=["x", "y"], reuse_sources=True,
                                      targets=[("y", *e[1:]) for e in edits],
                                      intervals=[(r[0], "x", "y", *r[3:]) for r in intervals])
    chart = direct["position_report"]
    assert result["evidence"] == chart["evidence"] and result["observations"] == chart["observations"]
    assert result["status"] == direct["status"] and result["selection"] == direct["selection"]
    for entry, position in zip(result["plan"]["slots"], chart["positions"], strict=True):
        assert entry["request_sha256"] == position["request_sha256"]
        assert entry["requirements"] == position["requirements"] and entry["changes"] == position["changes"]
    cell = result["candidates"][0]["examples"][0]["scenarios"][0]
    assert cell["cells"] == chart["candidates"][0]["cells"]
    assert cell["intervals"] == direct["candidates"][0]["scenarios"][0]["intervals"]
    first, second = cell["intervals"]
    assert first["ratio"] == 210/175 and first["departure"]["reference"] == 0
    assert second["margin"] < 0 and second["status"] == "fail"
    text = search.render_search(result)
    if optional:
        assert "Témoin commun n°1 : bas → x ; haut → y" in text
        assert "facultatif, non bloquant" in text
    assert "175 Hz" in text and "210 Hz" in text and "référence drone 2" in text


@pytest.mark.parametrize("other, expected, selection", [(None, "unresolved", None), (70, "pass", None),
                                                       (75, "fail", "A")])
def test_kit_selection_unknown_competitor_and_per_candidate_budget(tmp_path, other, expected, selection):
    case = request(req(), candidates=("A", "B"), configs=("x", "y"), design="kit")
    points = [source(tmp_path, "x", 70), source(tmp_path, "y", 70), source(tmp_path, "x", 70, candidate="B")]
    if other is not None:
        points.append(source(tmp_path, "y", other, candidate="B"))
    result = run(case, anchors(case, *points), budget=2)
    assert result["status"] == "pass" and result["selection"] == selection
    assert result["unknown_competitors"] == (["B"] if other is None else [])
    a, b = result["candidates"]
    assert a["visited"] == b["visited"] == 2 and b["status"] == expected
    if other is None:
        assert b["reason"] == "incomplete_evidence"
        rows = example(b, b["shared"], "unknown")["scenarios"][0]["cells"][1]["rows"]
        assert rows[0]["reason"] == "missing_evidence" and not rows[0]["evidence_indices"]


def test_closed_catalogue_no_borrowing_and_integrity_even_on_empty_domain(tmp_path):
    case = request(req(), candidates=("A", "B"), design="kit")
    case["candidates"][1]["configurations"] = ["y"]
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 70, candidate="B"))
    empty = run(case, pins)
    assert empty["status"] == "fail" and not empty["unknown_competitors"]
    for c in empty["candidates"]:
        assert c["reason"] == "insufficient_configurations"
        assert c["total"] == c["visited"] == 0 and c["exhaustive"] and not c["examples"]
    locked = run(case, pins, slots=["bas"], locks=[("bas", "y")])
    assert locked["selection"] == "B"
    assert locked["candidates"][0]["reason"] == "missing_locked_configuration"
    assert locked["candidates"][0]["missing_locks"] == ["y"]
    with pytest.raises(search.EvidenceError):
        run(case, dict(pins, request_sha256="0"*64))
    write(Path(pins["sources"][0]["path"]), b"changed")
    with pytest.raises(search.EvidenceError):
        run(case, pins)


@pytest.mark.parametrize("access, expected", [(None, "unresolved"), (0, "fail"), (1, "pass")])
def test_fixed_inherits_unrelated_obligations_and_optional_rows(tmp_path, access, expected):
    case = request(req(), req("accès", role="accessibility", unit="1", target=1, tolerance=0,
                              tolerance_unit="1"), req("couleur", role="timbre", unit="1",
                                                       tolerance_unit="1", hard=False))
    point = observed(access, kind="accessibility", unit="1",
                     status="unsupported" if access is None else "observed")
    pins = anchors(case, table(tmp_path, observed(72), point))
    result = run(case, pins, ["référence"], targets=[("référence", "pitch", "72Hz", "0Hz")])
    assert result["status"] == expected
    assert result["plan"]["slots"][0]["requirements"][1:] == case["requirements"][1:]
    assert "Facultatif, non bloquant" in search.render_search(result)
    assert run(case, pins)["status"] == "fail"
    # Violation directe du drone, même si l'accès au jeu n'est pas établi.
    assert run(case, pins, ["r"])["status"] == "fail"
    with pytest.raises(ValueError):
        run(case, pins, ["r"], targets=[("r", "accès", "10Hz", "1Hz")])


def test_ambiguous_evidence_not_renegotiated_to_satisfy_interval(tmp_path):
    case = pair(req(window_or_path_id=None))
    ambiguous = table(tmp_path, observed(), observed(71, "d2", 100, register_id="drone"))
    pins = anchors(case, ambiguous, source(tmp_path, "y", 70))
    result = run(case, pins, intervals=[("unisson", "bas", "haut", "pitch", "1/1", "0c", "hard")])
    assert result["status"] == "unresolved"
    row = result["candidates"][0]["examples"][0]["scenarios"][0]["intervals"][0]
    assert row["departure"]["reason"] == "ambiguous_or_insufficient_assignment"
    assert row["ratio"] is None and row["reason"] == "endpoint_not_established"


def test_huge_domain_and_late_locks_are_not_enumerated():
    configs = [f"p{i}" for i in range(32)]
    slots = [f"r{i}" for i in range(32)]
    case = request(req(), configs=configs, design="adjustable")
    pins = anchors(case)
    large = run(case, pins, slots, budget=1)["candidates"][0]
    assert large["total"] == math.factorial(32) and large["visited"] == 1
    reverse = list(zip(slots, reversed(configs), strict=True))
    for locks in (reverse, reverse[1:]):
        one = run(case, pins, slots, locks=locks, budget=1)["candidates"][0]
        assert one["total"] == 1 and one["exhaustive"]
        assert one["examples"][0]["assignment"] == dict(reverse)
    with pytest.raises(ValueError, match="131 072"):
        run(case, pins, slots, budget=4096)


@pytest.mark.parametrize("options", [
    {"slots": ()}, {"slots": ["r", "r"]}, {"locks": [("bas", "z")]}, {"locks": [("r", "x")]},
    {"locks": [("bas", "x"), ("bas", "x")]}, {"locks": [("bas", "x"), ("bas", "y")]},
    {"locks": [("bas", "x"), ("haut", "x")]}, {"locks": ["xy"]},
    {"targets": [("r", "pitch", "70Hz", "1Hz")]}, {"a4_hz": 440},
    {"targets": [("haut", "pitch", "Ré2", "1Hz")]},
    {"targets": [("haut", "pitch", "70Hz", "1Hz")]*2},
    {"intervals": [("u", "bas", "x", "pitch", "0c", "0c", "hard")]},
    {"intervals": None}, {"budget": True}, {"budget": 1.0}, {"budget": "1"},
    {"budget": 0}, {"budget": 4097},
])
def test_plan_invalid_before_proof(options):
    with pytest.raises(ValueError) as error:
        run(pair(req()), None, **options)
    assert not isinstance(error.value, search.EvidenceError)


def test_explicit_reuse_and_quota_after_locks():
    case = pair(req(), scenarios=["s", "t"])
    for value in (False, 1, "true"):
        with pytest.raises(ValueError):
            search.search_positions(case, anchors(case), slots=["x"], reuse_sources=value)
    report = run(case, anchors(case), budget=4096, locks=[("haut", "x")])
    assert report["plan"]["rows"] == 8


def arguments(folder, case, pins):
    write(folder/"demande", case)
    write(folder/"ancrages", pins)
    return ["--request", str(folder/"demande"), "--anchors", str(folder/"ancrages"),
            "--reuse-sources", "--slot", "bas", "--slot", "haut"]


def test_cli_stdlib_json_matches_api_and_default_text(tmp_path, capsys):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 73))
    edits = [("haut", "pitch", "Ré2", "1Hz")]
    intervals = [("pas", "bas", "haut", "pitch", "100c", "5c", "optional")]
    options = [*arguments(tmp_path, case, pins), "--target", *edits[0], "--a4-hz", "440",
               "--interval", *intervals[0], "--lock", "haut", "y", "--budget", "1"]
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.position_search", *options, "--json"],
                           cwd=Path(__file__).resolve().parents[2], text=True, capture_output=True, timeout=5)
    assert child.returncode == 0 and not child.stderr
    result = json.loads(child.stdout)
    assert result == run(case, pins, targets=edits, intervals=intervals, a4_hz="440",
                         locks=[("haut", "y")], budget=1)
    assert result["schema"] == "dcalc.position_search.report.v1" and result["status"] == "pass"
    for mode in ([], ["--text"]):
        assert search.main([*options, *mode]) == 0
        captured = capsys.readouterr()
        assert captured.out == search.render_search(result) + "\n" and not captured.err
        assert "Ré2" in captured.out and "A4 = 440 Hz" in captured.out
        assert str(tmp_path) not in captured.out + child.stdout


def test_cli_no_partial_output_or_private_paths(tmp_path, capsys, monkeypatch):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 70))
    options = arguments(tmp_path, case, pins)
    for extra in [["--reuse-sources"], ["--text", "--json"], ["--request", "privé"],
                  ["--budget", "1", "--budget", "2"], ["--bud", "2"], ["--quantifier", "shared"],
                  ["--budget", "1.0"], ["--budget", "+1"], ["--budget", "0"]]:
        with pytest.raises(SystemExit) as exc:
            search.main(options + extra)
        assert exc.value.code == 2
    assert search.main(options + ["--lock", "bas", "inconnu"]) == 2
    limit = len(cart.evidence["encode"](run(case, pins))) + 1
    monkeypatch.setattr(cart, "_OUTPUT", limit)
    assert search.main(options + ["--json"]) == 2
    write(Path(pins["sources"][0]["path"]), b"changed")
    assert search.main(options) == 3
    for bad in [b'{"sources":[],"sources":[]}', b"x"*(1024**2+1)]:
        write(tmp_path/"ancrages", bad)
        assert search.main(options) == 3
    captured = capsys.readouterr()
    assert not captured.out and str(tmp_path) not in captured.err and "privé" not in captured.err
