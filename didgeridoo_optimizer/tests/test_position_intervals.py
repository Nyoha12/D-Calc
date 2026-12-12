"""Intervalles entre positions sur des tables synthétiques ancrées T13."""
from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from tools import position_intervals as music
from tools import position_targets as cart
from tools.configuration_evidence import digest
from .test_configuration_evidence import anchors, observed, ratio, req, request, scope, table, write
from .test_position_targets import cli, source


LINK = ("unisson", "x", "y", "pitch", "0c", "0c", "hard")


def check(case, pins, intervals=(LINK,), **kwargs):
    return music.evaluate_intervals(case, pins, positions=("x", "y"), intervals=intervals,
                                    reuse_sources=True, **kwargs)


def row(result, candidate=0, scenario=0, interval=0):
    return result["candidates"][candidate]["scenarios"][scenario]["intervals"][interval]


def pair(*requirements, **kwargs):
    return request(*requirements, configs=("x", "y"), design="adjustable", **kwargs)


def test_positions_pass_but_interval_fails_and_chart_is_unchanged(tmp_path, monkeypatch):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 73))
    edits = [("y", "pitch", "Ré2", "1Hz")]
    links = [("pas", "x", "y", "pitch", "100c", "5c", "hard")]
    original = deepcopy((case, pins, edits, links))
    direct = cart.evaluate_positions(case, pins, positions=["x", "y"], targets=edits,
                                     reuse_sources=True, a4_hz=440)
    calls = []
    evaluate = cart.evaluate_positions

    def counted(*args, **kwargs):
        calls.append(1)
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(cart, "evaluate_positions", counted)
    result = check(case, pins, links, targets=edits, a4_hz=440)
    assert original == (case, pins, edits, links) and calls == [1]
    assert result["schema"] == "dcalc.position_intervals.report.v1"
    assert result["position_report"] == direct
    assert result["position_report_sha256"] == digest(direct)
    assert result["plan_sha256"] == digest(result["plan"])
    assert result["plan"]["position_plan_sha256"] == direct["plan_sha256"]
    assert direct["selection"] == "A" and result["selection"] is None
    assert result["status"] == "fail" and row(result)["reason"] == "outside_tolerance"
    assert row(result)["ratio"] == 73/70
    assert row(result)["error"] == pytest.approx(1200 * math.log2(73/70) - 100)
    assert row(result)["margin"] == pytest.approx(5 - abs(row(result)["error"]))
    with pytest.raises(ValueError):
        check(direct, pins)


def test_local_toot_ratios_are_not_the_interval_or_its_reference(tmp_path):
    case = pair(req(), ratio("haut", 0))
    pins = anchors(case, source(tmp_path, "x", 70, high=175), source(tmp_path, "y", 105, high=210))
    edits = [("y", "pitch", "105Hz", "0Hz"), ("y", "haut", "2/1@d", "0r")]
    links = [("aller", "x", "y", "haut", "6/5", "0r", "hard"),
             ("retour", "y", "x", "haut", "5/6", "0c", "hard"),
             ("quinte", "x", "y", "pitch", "3/2", "0c", "hard"),
             ("octave", "y", "x", "pitch", "4/3", "0c", "optional")]
    result = check(case, pins, links, targets=edits)
    assert result["selection"] == "A"
    first, back, drone, optional = result["candidates"][0]["scenarios"][0]["intervals"]
    assert first["ratio"] == 210/175 and back["ratio"] == 175/210
    assert drone["ratio"] == 105/70 and optional["ratio"] == 70/105
    assert optional["status"] == "fail" and optional["error"] == -1200
    for point, expected in [(first["departure"], (1, 0, 175)), (first["arrival"], (3, 2, 210))]:
        assert (point["observation"], point["reference"], point["hz"]) == expected
    text = music.render_intervals(result)
    assert "175 Hz" in text and "210 Hz" in text and "référence drone 2" in text
    assert "facultatif, non bloquant" in text and "marge" in text
    assert str(tmp_path) not in text + json.dumps(result)


@pytest.mark.parametrize("target, tolerance, lower, upper", [
    ("200c", "5c", 2**(195/1200), 2**(205/1200)),
    ("3/2", "5c", 1.5 * 2**(-5/1200), 1.5 * 2**(5/1200)),
    ("3/2", "0.1r", 1.4, 1.6),
    ("0c", "0c", 1.0, 1.0),
])
def test_inclusive_bounds_not_a_rounded_logarithm(tmp_path, target, tolerance, lower, upper):
    case = pair(req(target=1, tolerance=1))
    links = [("lien", "x", "y", "pitch", target, tolerance, "hard")]
    for value, expected in [(lower, "pass"), (upper, "pass"),
                            (math.nextafter(lower, 0), "fail"), (math.nextafter(upper, math.inf), "fail")]:
        pins = anchors(case, source(tmp_path, "x", 1), source(tmp_path, "y", value))
        result = check(case, pins, links)
        assert result["status"] == expected
        assert row(result)["margin"] == 0 if expected == "pass" else row(result)["margin"] < 0


def test_extreme_but_admissible_hz_and_tolerance_stay_finite(tmp_path):
    case = pair(req(tolerance=1e100))
    pins = anchors(case, source(tmp_path, "x", 1e-100), source(tmp_path, "y", 1e100))
    result = check(case, pins, [("large", "x", "y", "pitch", "1/1", "1e100c", "hard")])
    assert result["status"] == "pass" and row(result)["ratio"] == 1e200
    assert row(result)["error"] == pytest.approx(1200 * math.log2(1e200))
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("other, status, selected", [
    (None, "unresolved", None), (70, "pass", None), (71, "fail", "A")])
def test_kit_recompute_selection_per_assembly_and_scenario(tmp_path, other, status, selected):
    case = request(req(), configs=("x", "y"), candidates=("A", "B"), scenarios=("s", "t"), design="kit")
    sources = []
    for cid in ("A", "B"):
        for scenario in case["scenarios"]:
            for name in ("x", "y"):
                hz = other if (cid, scenario, name) == ("B", "t", "y") else 70
                if hz is not None:
                    sources.append(source(tmp_path, name, hz, candidate=cid, scenario=scenario))
    result = check(case, anchors(case, *sources))
    assert result["status"] == "pass" and result["selection"] == selected
    assert row(result, 1, 0)["status"] == "pass" and row(result, 1, 1)["status"] == status
    assert result["candidates"][1]["status"] == status
    assert result["unknown_competitors"] == (["B"] if other is None else [])
    assert result["position_report"]["selection"] is None


def test_complementary_assemblies_cannot_share_observations(tmp_path):
    case = request(req(), candidates=("A", "B"), design="kit")
    case["candidates"][1]["configurations"] = ["y"]
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 70, candidate="B"))
    result = check(case, pins)
    assert result["status"] == "unresolved" and result["unknown_competitors"] == ["A", "B"]
    for i, side in enumerate(("arrival", "departure")):
        assert row(result, i)[side]["reason"] == "missing_configuration"
        assert row(result, i)["ratio"] is None


def test_failure_of_position_preserved_even_if_other_scenario_lacks_proof(tmp_path):
    case = pair(req(), scenarios=("s", "t"))
    pins = anchors(case, source(tmp_path, "x", 72), source(tmp_path, "y", 70))
    result = check(case, pins)
    assert result["status"] == "fail"
    assert row(result)["status"] == "unresolved" and row(result)["ratio"] is None
    assert row(result)["departure"]["reason"] == "outside_tolerance"
    assert row(result)["departure"]["hz"] is None
    assert row(result, scenario=1)["arrival"]["reason"] == "missing_evidence"


def test_unrelated_obligation_still_blocks_even_when_interval_passes(tmp_path):
    case = pair(req(), req("accès", role="accessibility", unit="1", tolerance_unit="1", target=1, tolerance=0))
    point = observed(0, kind="accessibility", unit="1")
    pins = anchors(case, table(tmp_path, observed(), point), source(tmp_path, "y", 70))
    result = check(case, pins)
    assert result["status"] == "fail" and row(result)["status"] == "pass"
    assert "accès : non conforme" in music.render_intervals(result)


def test_ambiguous_free_assignment_and_missing_optional_row(tmp_path):
    case = pair(req(window_or_path_id=None), ratio("haut", 0) | {"hard": False})
    options = table(tmp_path, observed(), observed(71, "d2", 100, register_id="drone"))
    optional = ("autre", "x", "y", "haut", "1/1", "5c", "optional")
    result = check(case, anchors(case, options, source(tmp_path, "y", 70)), [LINK, optional])
    assert result["status"] == "unresolved" and row(result)["ratio"] is None
    assert row(result)["departure"]["reason"] == "ambiguous_or_insufficient_assignment"
    result = check(case, anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 70)), [optional])
    assert result["selection"] == "A" and row(result)["status"] == "unresolved"


@pytest.mark.parametrize("drone, toot, status", [
    (50, 700, "unresolved"), (250, 700, "unresolved"), (700, 50, "unresolved"),
    (700, 350, "unresolved"), (100, 400, "pass"),
])
def test_cross_position_supports_including_local_references(tmp_path, drone, toot, status):
    case = pair(ratio("haut", 0))

    def shared(name, d, t):
        low = observed(70, "d", d, artifact_sha256=digest([name, "d"]))
        high = observed(175, "t", t, artifact_sha256=digest([name, "t"]))
        return table(tmp_path, low, high, binding=scope(config=name))

    pins = anchors(case, shared("x", 0, 300), shared("y", drone, toot))
    links = [("haut", "x", "y", "haut", "0c", "0r", "hard")]
    result = check(case, pins, links)
    assert result["position_report"]["status"] == "pass" and result["status"] == status
    if status == "unresolved":
        assert row(result)["reason"] == "overlap"
        assert row(result)["ratio"] is row(result)["error"] is row(result)["margin"] is None
        assert "chevauchement" in music.render_intervals(result)


@pytest.mark.parametrize("links", [
    [], LINK, [LINK[:-1]], [LINK, LINK], [LINK, ("autre", *LINK[1:])],
    [LINK, (LINK[0], "y", "x", *LINK[3:])], [(" ", *LINK[1:])],
    [("lien", "x", "x", *LINK[3:])], [("lien", "x", "z", *LINK[3:])],
    [(*LINK[:3], "z", *LINK[4:])], [(*LINK[:3], "pic", *LINK[4:])],
    [(*LINK[:3], "haut", *LINK[4:])], [(*LINK[:-1], True)], [(*LINK[:-1], "required")],
    [(*LINK[:4], "0/2", "0c", "hard")], [(*LINK[:4], "1/0", "0r", "hard")],
    [(*LINK[:4], "2/1@d", "5c", "hard")], [(*LINK[:4], "1e90c", "0c", "hard")],
    [(*LINK[:4], "A2", "1Hz", "hard")], [(*LINK[:4], "1/1", "1Hz", "hard")],
    [(*LINK[:4], "0c", "-1c", "hard")], [(*LINK[:4], "0c", "1e-101r", "hard")],
    [(*LINK[:4], "0c", "NaNc", "hard")], [(*LINK[:4], "0"*512+"c", "1c", "hard")],
])
def test_invalid_plan_rejected_before_proof_read(links):
    case = pair(req(), req("pic", role="passive_peak"), dict(ratio("haut", 0), hard=False))
    with pytest.raises(ValueError) as error:
        check(case, None, links)
    assert not isinstance(error.value, music.EvidenceError)


def test_fixed_and_missing_explicit_permission():
    case = request(req())
    with pytest.raises(ValueError):
        check(case, anchors(case))
    case = pair(req())
    for consent in (1, "true", False):
        with pytest.raises(ValueError):
            music.evaluate_intervals(case, anchors(case), positions=["x", "y"],
                                     intervals=[LINK], reuse_sources=consent)


def test_cumulative_quota_includes_relations():
    ids = list(map(str, range(32)))
    case = pair(req(), candidates=ids, scenarios=ids)
    with pytest.raises(ValueError, match="4 096"):
        check(case, anchors(case))


def args(folder, case, pins):
    return [*cli(folder, case, pins), "--position", "y", "--interval", *LINK]


def test_cli_stdlib_json_matches_api_and_default_text(tmp_path, capsys):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 71))
    options = args(tmp_path, case, pins) + ["--target", "y", "pitch", "Ré2", "3Hz", "--a4-hz", "440"]
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.position_intervals", *options, "--json"],
                           cwd=Path(__file__).resolve().parents[2], text=True, capture_output=True, timeout=5)
    assert child.returncode == 0 and not child.stderr
    result = json.loads(child.stdout)
    assert result["status"] == "fail"
    assert result == check(case, pins, targets=[("y", "pitch", "Ré2", "3Hz")], a4_hz="440")
    for mode in ([], ["--text"]):
        assert music.main([*options, *mode]) == 0
        captured = capsys.readouterr()
        assert captured.out == music.render_intervals(result) + "\n" and not captured.err
        assert "A4 = 440 Hz" in captured.out and "non conforme" in captured.out


def test_cli_rejects_tampering_and_excess_without_partial_output(tmp_path, capsys, monkeypatch):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 70))
    options = args(tmp_path, case, pins)
    for invalid in [options[:-8], options + ["--text", "--json"], options + ["--request", "privé"],
                    options + ["--reuse-sources"], options + ["--inter", *LINK]]:
        with pytest.raises(SystemExit) as exc:
            music.main(invalid)
        assert exc.value.code == 2
    assert music.main(options + ["--interval", *LINK]) == 2
    limit = len(cart.evidence["encode"](check(case, pins))) + 1
    monkeypatch.setattr(cart, "_OUTPUT", limit)
    assert music.main(options + ["--json"]) == 2
    write(Path(pins["sources"][0]["path"]), b"changed")
    assert music.main(options) == 3
    for bad in [b'{"sources":[],"sources":[]}', b"x"*(1024**2+1)]:
        write(tmp_path/"ancrages", bad)
        assert music.main(options) == 3
    captured = capsys.readouterr()
    assert not captured.out and "privé" not in captured.err and str(tmp_path) not in captured.err
