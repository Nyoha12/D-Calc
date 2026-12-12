"""Fiches de lecture sur pièces T13 synthétiques, sans simulation."""
from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from tools import position_sheet as sheet
from tools.position_priorities import rank_positions
from .test_configuration_evidence import anchors, observed, ratio, req, request, table, write
from .test_position_search import arguments, pair
from .test_position_targets import source


PITCH = [(0, "bas", "pitch")]


def build(case, pins, slots=("bas",), **kwargs):
    return sheet.build_sheet(case, pins, slots=slots, reuse_sources=True, **kwargs)


def first(result):
    return result["candidates"][0]["groups"][0]["examples"][0]


def test_best_beyond_search_examples_one_admission_and_no_replay(tmp_path, monkeypatch):
    case = request(req(), configs=("x", "y", "z"), design="adjustable")
    pins = anchors(case, *(source(tmp_path, c, v) for c, v in zip("xyz", [69, 71, 70], strict=True)))
    frozen = deepcopy((case, pins))
    old = rank_positions(case, pins, slots=["bas"], preferences=PITCH, reuse_sources=True)
    calls = []
    evaluate = sheet.comparison.evaluate

    def counted(*args, **kwargs):
        calls.append(1)
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(sheet.comparison, "evaluate", counted)
    result = build(case, pins, preferences=PITCH)
    assert frozen == (case, pins) and result["priorities"] == old
    assert result["schema"] == "dcalc.position_sheet.report.v1" and result["rows"] == 1
    assert [e["visit"] for e in old["feasibility"]["candidates"][0]["examples"]] == [1, 2]
    example = first(result)
    assert example["visit"] == 3 and example["assignment"] == {"bas": "z"}
    slot, = example["scenarios"][0]["slots"]
    assert slot["configuration_id"] == "z" and slot["locked"] is False
    row, = slot["rows"]
    assert row["input"] is None and row["rank"] == 0
    assert row["selected"]["proof"] == dict(unit="Hz", value=70, source_index=2, provenance="sourced-data")
    assert row["selected"]["observation"] == 2 and row["selected"]["reference_proof"] is None
    write(Path(pins["sources"][2]["path"]), b"changed")
    text = sheet.render_sheet(json.loads(json.dumps(result)))
    assert "Candidat recommandé : A ; affectation unique" in text
    assert "bas → z" in text and "bas → x" not in text and "obs. 2, source 2, sourced-data" in text
    assert str(tmp_path) not in text + json.dumps(result) and calls == [1]


@pytest.mark.parametrize("policy", ["shared", "per_scenario"])
def test_relative_toot_interval_from_actual_hz_and_priority_switch(tmp_path, policy):
    case = pair(req(tolerance=40), dict(ratio("aigu", 0), tolerance=2, tolerance_unit="1"))
    case["quantifier"] = policy
    pins = anchors(case, source(tmp_path, "x", 70, high=175), source(tmp_path, "y", 105, high=105))
    opts = dict(slots=["bas", "haut"], targets=[("haut", "aigu", "2/1@d", "2r")],
                intervals=[("distance", "bas", "haut", "aigu", "5/3", "0r", "optional")],
                interval_preferences=[(1, "distance")])
    low = build(case, pins, preferences=[(2, "haut", "aigu"), (0, "bas", "aigu")], **opts)
    high = build(case, pins, preferences=[(2, "bas", "aigu"), (0, "haut", "aigu")], **opts)
    assert first(low)["assignment"] == {"bas": "x", "haut": "y"}
    assert first(high)["assignment"] == {"bas": "y", "haut": "x"}
    scenario, = first(low)["scenarios"]
    lower, upper = scenario["slots"]
    toot = lower["rows"][1]["selected"]
    assert toot["observation"] == 1 and toot["proof"]["value"] == 175
    assert toot["reference"] == 0 and toot["reference_proof"]["value"] == 70
    assert toot["value"] == 2.5 and toot["margin"] == 2
    assert upper["rows"][1]["target"] == 2 and upper["rows"][1]["selected"]["error"] == -1
    link, = scenario["intervals"]
    assert link["departure_slot"] == "bas" and link["departure"]["hz"] == 175
    assert link["arrival_slot"] == "haut" and link["arrival"]["hz"] == 105
    assert link["ratio"] == 105 / 175 and link["rank"] == 1
    assert link["status"] == "fail" and not link["hard"]
    assert link["error"] == link["margin"] == 105 / 175 - 5 / 3
    assert first(high)["scenarios"][0]["intervals"][0]["status"] == "pass"
    text = sheet.render_sheet(low)
    assert "rapport au bourdon / toot" in text and "rapport 2.5" in text
    assert "rapport 0.6" in text and "non conforme : hors tolérance" in text


def test_separate_minima_and_shared_ties_without_recombination(tmp_path):
    case = request(req(), configs=list("xyz"), scenarios=("s", "t"), design="adjustable")
    data = {"s": (70, 71, 70), "t": (71, 70, 71)}
    pins = [source(tmp_path, c, hz, scenario=s) for s, values in data.items()
            for c, hz in zip("xyz", values, strict=True)]
    local = build(case, anchors(case, *pins), preferences=PITCH)
    card, = local["candidates"]
    assert card["tie_count"] == 2 and local["rows"] == 3
    assert [g["tie_count"] for g in card["groups"]] == [2, 1]
    assert [[e["assignment"]["bas"] for e in g["examples"]] for g in card["groups"]] == [["x", "z"], ["y"]]
    for group in card["groups"]:
        for example in group["examples"]:
            scenario, = example["scenarios"]
            assert scenario["scenario_id"] == group["scenario_id"]
            assert scenario["slots"][0]["rows"][0]["selected"]["value"] == 70
    text = sheet.render_sheet(local)
    assert "t (n°2) : bas → y" in text.split("Rôle bas")[0]
    assert "Candidat recommandé : A ; 2 affectations optimales ex æquo" in text
    assert "affectation unique" not in text

    case["quantifier"] = "shared"
    shared = build(case, anchors(case, *pins), preferences=PITCH)
    group, = shared["candidates"][0]["groups"]
    assert group["scenario_id"] is None and shared["rows"] == 4
    assert group["tie_count"] == 3 and not shared["priorities"]["ranking"]["unique_assignment"]
    assert len(group["examples"]) == 2
    for example in group["examples"]:
        slots = [s["slots"][0] for s in example["scenarios"]]
        assert [s["configuration_id"] for s in slots] == [example["assignment"]["bas"]] * 2
        assert sorted(s["rows"][0]["selected"]["value"] for s in slots) == [70, 71]
    assert "2 exemples sur 3 ex æquo observés" in sheet.render_sheet(shared)


def test_no_complete_score_falls_back_to_all_witnesses(tmp_path):
    case = pair(req(), req("aigu", target=175, register_id="toot", window_or_path_id="t", hard=False),
                scenarios=("s", "t"))
    pins = anchors(case, source(tmp_path, "x", 70, high=172), source(tmp_path, "y", 71, high=175),
                   source(tmp_path, "x", 70, scenario="t"), source(tmp_path, "y", 70, scenario="t"))
    no_rank = build(case, pins)
    assert no_rank["priorities"]["feasibility"]["selection"] == "A"
    assert no_rank["candidates"][0]["kind"] == "witness"
    assert "Témoin de faisabilité sans préférence" in sheet.render_sheet(no_rank)
    assert "recommandé" not in sheet.render_sheet(no_rank)
    report = build(case, pins, preferences=[(5, "bas", "aigu")])
    ranked = report["priorities"]["ranking"]
    assert ranked["status"] == "unresolved" and not ranked["selection"]
    assert ranked["candidates"][0]["groups"][0]["examples"][0]["visit"] == 2
    card, = report["candidates"]
    assert card["kind"] == "witness" and card["limits"] == ["missing_criterion"]
    assert [g["examples"][0]["visit"] for g in card["groups"]] == [1, 1]
    off, missing = [g["examples"][0]["scenarios"][0]["slots"][0]["rows"][1] for g in card["groups"]]
    assert off["status"] == "fail" and off["selected"]["value"] == 172
    assert off["selected"]["error"] == -3 and off["selected"]["margin"] == -2
    assert missing["reason"] == "missing_evidence" and missing["selected"] is None
    text = sheet.render_sheet(report)
    assert "Témoin de faisabilité sans score complet" in text and "recommandé" not in text
    assert "préférence non calculable" in text and "valeur non établie" in text
    assert "marge -2 Hz" in text and "observation identifiée" in text


def test_kit_order_ties_unknown_competitor_budget_and_missing_lock(tmp_path):
    case = request(req(), candidates=("C", "A", "B"), configs=("x", "y"), design="kit")
    case["candidates"][0]["configurations"] = ["y"]
    data = [source(tmp_path, "y", 71, candidate="C")]
    data.extend(source(tmp_path, c, hz, candidate=cid) for cid in "AB" for c, hz in [("x", 70), ("y", 71)])
    full = build(case, anchors(case, *data), preferences=PITCH)
    ranking = full["priorities"]["ranking"]
    assert ranking["status"] == "proven" and ranking["selection"] is None
    assert ranking["best_observed"] == ["A", "B"] and ranking["tie_count"] == 2
    assert [c["candidate_or_assembly_id"] for c in full["candidates"]] == ["C", "A", "B"]
    text = sheet.render_sheet(full)
    assert text.index("Candidat A :") < text.index("Candidat B :") < text.index("Candidat C :")
    assert "Candidats optimaux ex æquo : A, B" in text and "recommandé" not in text
    assert "rang 0 départage" in text
    for card in full["candidates"]:
        slot = card["groups"][0]["examples"][0]["scenarios"][0]["slots"][0]
        index = slot["rows"][0]["selected"]["proof"]["source_index"]
        assert data[index]["scope"]["candidate_or_assembly_id"] == card["candidate_or_assembly_id"]

    provisional = build(case, anchors(case, *data[:3]), preferences=PITCH, budget=1)
    assert provisional["priorities"]["ranking"]["best_observed"] == ["A"]
    assert provisional["candidates"][1]["kind"] == "best_observed"
    assert "budget_exhausted" in provisional["candidates"][1]["limits"]
    assert provisional["candidates"][2]["kind"] == "none"
    text = sheet.render_sheet(provisional)
    assert "Concurrents indéterminés : B" in text and "budget épuisé" in text
    assert "provisoire" in text and "recommandé" not in text
    locked = build(case, anchors(case, *data), locks=[("bas", "x")], preferences=PITCH)
    excluded = locked["candidates"][0]
    assert excluded["reason"] == "missing_locked_configuration" and not excluded["groups"]
    assert "Verrous impossibles : x" in sheet.render_sheet(locked)


@pytest.mark.parametrize("second,status", [(90, "fail"), (None, "unresolved")])
def test_one_missing_or_failed_scenario_never_yields_a_partial_sheet(tmp_path, second, status):
    case = request(req(), scenarios=["s", "t"])
    sources = [source(tmp_path, "x", 70)]
    if second is not None:
        sources.append(source(tmp_path, "x", second, scenario="t"))
    report = build(case, anchors(case, *sources), preferences=PITCH)
    card, = report["candidates"]
    assert card["status"] == status and card["kind"] == "none"
    assert card["groups"] == [] and report["rows"] == 0
    assert "Aucun témoin complet" in sheet.render_sheet(report)
    assert "bas → x" not in sheet.render_sheet(report)


def test_fixed_fabrication_optional_unsupported_and_signed_rounding(tmp_path):
    case = request(req(tolerance_unit="cent", tolerance=10),
                   req("épaisseur", role="fabrication", unit="mm", target=2.2, tolerance=0.1,
                       tolerance_unit="mm", register_id=None, window_or_path_id="w"),
                   req("accès", role="accessibility", unit="1", tolerance_unit="1", hard=False))
    hz = math.nextafter(70, 0)
    pins = anchors(case, table(tmp_path, observed(hz),
                               observed(2.25, "w", kind="fabrication", unit="mm", register_id=None,
                                        provenance="inferred"),
                               observed(None, kind="accessibility", unit="1", status="unsupported",
                                        provenance="to_calibrate")))
    result = build(case, pins)
    note, wall, access = first(result)["scenarios"][0]["slots"][0]["rows"]
    error = 1200 * math.log2(hz / 70)
    assert note["selected"]["error"] == error < 0
    assert note["selected"]["margin"] == 10 - abs(error)
    assert wall["selected"]["error"] == 2.25 - 2.2
    assert wall["selected"]["margin"] == 0.1 - (2.25 - 2.2)
    assert wall["selected"]["proof"]["provenance"] == "inferred"
    assert access["status"] == "unsupported" and access["selected"] is None
    assert access["evidence_indices"] == [2]
    text = sheet.render_sheet(result)
    assert "écart ≈-" in text and "e-13 cent" in text
    assert "écart ≈+0.05 mm ; marge ≈+0.05 mm" in text
    assert "fabrication" in text and text.count("non pris en charge") == 1


def test_cli_note_replacement_locked_inclusive_bound_and_stdlib(tmp_path, capsys):
    case = pair(req())
    hz = 70 * 2**(100 / 1200)
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", hz))
    change = ("haut", "pitch", "Ré2", "1Hz")
    interval = ("pas", "bas", "haut", "pitch", "95c", "5c", "hard")
    args = [*arguments(tmp_path, case, pins), "--target", *change, "--a4-hz", "440",
            "--lock", "haut", "y", "--budget", "1", "--prefer", "0", "haut", "pitch",
            "--prefer-interval", "4", "pas", "--interval", *interval]
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.position_sheet", *args, "--json"],
                           cwd=Path(__file__).resolve().parents[2], text=True, capture_output=True, timeout=5)
    assert child.returncode == 0 and not child.stderr
    result = json.loads(child.stdout)
    assert result == build(case, pins, ["bas", "haut"], targets=[change], intervals=[interval],
                           a4_hz="440", budget=1, locks=[("haut", "y")],
                           preferences=[(0, "haut", "pitch")], interval_preferences=[(4, "pas")])
    scenario, = first(result)["scenarios"]
    lower, upper = scenario["slots"]
    assert not lower["locked"] and upper["locked"]
    row, = upper["rows"]
    assert row["input"]["value"] == "Ré2" and row["target"] == 440 * 2**(-31 / 12)
    link, = scenario["intervals"]
    assert link["hard"] and link["status"] == "pass"
    assert link["ratio"] == link["upper_ratio"] and link["error"] == 5 and link["margin"] == 0
    for extra in ([], ["--text"]):
        assert sheet.main(args + extra) == 0
        captured = capsys.readouterr()
        assert captured.out == sheet.render_sheet(result) + "\n" and not captured.err
        assert "Ré2 ± 1Hz" in captured.out and "position y (verrouillé)" in captured.out
        assert "écart +5 cent ; marge +0 cent" in captured.out
        assert str(tmp_path) not in captured.out + child.stdout


def test_quota_and_tamper_no_partial_or_private_output(tmp_path, capsys, monkeypatch):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 71))
    args = [*arguments(tmp_path, case, pins), "--prefer", "0", "bas", "pitch"]
    with pytest.raises(ValueError):
        sheet.build_sheet(case, pins, slots=["bas"])
    with pytest.raises(SystemExit) as exc:
        sheet.main([*args, "--report", "privé"])
    assert exc.value.code == 2
    assert sheet.main([*args, "--prefer", "0", "haut", "pitch"]) == 2
    result = build(case, pins, ["bas", "haut"], preferences=PITCH)
    with monkeypatch.context() as patch:
        patch.setattr(sheet, "_MAX_ROWS", 1)
        assert sheet.main(args) == 2
    with monkeypatch.context() as patch:
        patch.setattr(sheet.cart, "_OUTPUT", len(sheet.evidence["encode"](result)) + 1)
        assert sheet.main([*args, "--json"]) == 2
        patch.setattr(sheet.cart, "_OUTPUT", len(sheet.render_sheet(result).encode()) + 1)
        with pytest.raises(ValueError):
            sheet.render_sheet(result)
    write(Path(pins["sources"][1]["path"]), b"changed")
    assert sheet.main([*args, "--budget", "1"]) == 3
    with pytest.raises(sheet.EvidenceError):
        build(case, pins, locks=[("bas", "x")])
    captured = capsys.readouterr()
    assert not captured.out and str(tmp_path) not in captured.err and "privé" not in captured.err
