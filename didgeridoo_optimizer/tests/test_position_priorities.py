"""Priorités observées sur de petits catalogues T13 synthétiques."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools import position_priorities as music
from tools import position_search as search
from tools.configuration_evidence import digest
from .test_configuration_evidence import anchors, observed, ratio, req, request, table, write
from .test_position_search import arguments, pair
from .test_position_targets import source


PITCH = [(0, "bas", "pitch")]


def rank(case, pins, slots=("bas",), preferences=PITCH, **options):
    return music.rank_positions(case, pins, slots=slots, reuse_sources=True,
                                preferences=preferences, **options)


def groups(report, index=0):
    return report["ranking"]["candidates"][index]["groups"]


def first(report):
    return groups(report)[0]["examples"][0]


def test_beyond_examples_single_admission_and_no_implicit_preference(tmp_path, monkeypatch):
    case = request(req(), configs=("x", "y", "z"), design="adjustable")
    pins = anchors(case, *(source(tmp_path, c, v) for c, v in zip("xyz", [69, 71, 70], strict=True)))
    original = deepcopy((case, pins))
    old = search.search_positions(case, pins, slots=["bas"], reuse_sources=True)
    no_rank = rank(case, pins, preferences=())
    assert no_rank["feasibility"] == old
    assert no_rank["ranking"]["status"] == "not_requested"
    assert not no_rank["ranking"]["candidates"] and not no_rank["ranking"]["best_observed"]
    calls = []
    evaluate = search.comparison.evaluate

    def counted(*args, **kwargs):
        calls.append(1)
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(search.comparison, "evaluate", counted)
    report = rank(case, pins)
    assert report["schema"] == "dcalc.position_priorities.report.v1"
    assert report["feasibility"] == old and original == (case, pins)
    assert report["plan"]["search_plan_sha256"] == digest(old["plan"])
    assert report["plan_sha256"] == digest(report["plan"])
    assert [e["visit"] for e in old["candidates"][0]["examples"]] == [1, 2]
    assert first(report)["visit"] == 3 and first(report)["assignment"] == {"bas": "z"}
    assert report["ranking"]["unique_assignment"]
    text = music.render_priorities(report)
    assert "bas → z" in text.split("Faisabilité seule")[0] and "Optimum démontré" in text
    assert calls == [1]


@pytest.mark.parametrize("quantifier", ["shared", "per_scenario"])
def test_order_of_relative_toots_switches_setting_and_interleaved_interval(tmp_path, quantifier):
    case = pair(req(tolerance=40), dict(ratio("aigu", 0), tolerance=2, tolerance_unit="1"))
    case["quantifier"] = quantifier
    pins = anchors(case, source(tmp_path, "x", 70, high=175), source(tmp_path, "y", 105, high=105))
    options = dict(slots=["bas", "haut"], targets=[("haut", "aigu", "2/1@d", "2r")],
                   intervals=[("distance", "bas", "haut", "aigu", "5/3", "0r", "optional")],
                   interval_preferences=[(1, "distance")])
    low = rank(case, pins, preferences=[(2, "haut", "aigu"), (0, "bas", "aigu")], **options)
    high = rank(case, pins, preferences=[(2, "bas", "aigu"), (0, "haut", "aigu")], **options)
    link = rank(case, pins, preferences=[(2, "bas", "aigu")], **options)
    assert low["feasibility"] == high["feasibility"] == link["feasibility"]
    assert low["plan_sha256"] != high["plan_sha256"]
    assert first(low)["assignment"] == {"bas": "x", "haut": "y"}
    assert first(high)["assignment"] == first(link)["assignment"] == {"bas": "y", "haut": "x"}
    errors = first(low)["scenarios"][0]["errors"]
    assert [e["rank"] for e in errors] == [0, 1, 2]
    assert errors[0]["value"] == 2.5 and errors[0]["reference"] == 0
    assert errors[1]["value"] == 105/175 and errors[1]["status"] == "fail"
    assert errors[1]["departure"]["hz"] == 175 and errors[1]["arrival"]["hz"] == 105
    assert errors[2]["target"] == 2 and errors[2]["signed_cents"] == pytest.approx(-1200)
    assert low["ranking"]["status"] == "proven"
    forced = rank(case, pins, preferences=[(2, "bas", "aigu")], locks=[("bas", "x")], **options)
    assert first(forced)["assignment"] == first(low)["assignment"]
    assert forced["feasibility"]["candidates"][0]["total"] == 1


@pytest.mark.parametrize("policy, winners", [("shared", ["z"]), ("per_scenario", ["x", "z", "x"])])
def test_worst_then_next_scenario_before_next_priority(tmp_path, policy, winners):
    case = request(req(target=100, tolerance=25),
                   req("toot", target=200, tolerance=200, register_id="toot", window_or_path_id="t"),
                   configs=("x", "y", "z"), design="adjustable", scenarios=("a", "b", "c"))
    case["quantifier"] = policy
    # x a le meilleur écart moyen ; y et z partagent les deux pires
    # écarts. Le troisième écart prime même sur un toot parfait de y.
    values = {"x": (100, 121, 100), "y": (112, 112, 112), "z": (112, 111, 112)}
    pins = anchors(case, *(source(tmp_path, key, hz, scenario=s, high=400 if key == "z" else 200)
                           for key, series in values.items() for s, hz in zip("abc", series, strict=True)))
    report = rank(case, pins, preferences=[(9, "bas", "toot"), *PITCH])
    assert [g["examples"][0]["assignment"]["bas"] for g in groups(report)] == winners
    assert report["ranking"]["unique_assignment"]
    assert len(report["ranking"]["candidates"][0]["score"][0]) == 3


def test_local_tie_counts_multiply_without_enumerating_combinations(tmp_path):
    configs, scenarios = list("abcde"), list("0123456789")
    case = request(req(), configs=configs, scenarios=scenarios, design="adjustable")
    pins = anchors(case, *(source(tmp_path, c, 70, scenario=s) for s in scenarios for c in configs))
    report = rank(case, pins, slots=("bas", "r2", "r3", "r4", "r5"))
    result = report["ranking"]
    assert result["selection"] == "A" and not result["unique_assignment"]
    assert result["tie_count"] == 120**10
    assert len(groups(report)) == 10
    assert all(g["tie_count"] == g["ranked"] == 120 and len(g["examples"]) == 2 for g in groups(report))


def test_kit_reciprocals_unsorted_collections_and_exact_comparison(tmp_path):
    case = request(req(target=100, tolerance=100), candidates=("C", "A", "B"), design="kit")
    pins = anchors(case, *(source(tmp_path, "x", v, candidate=c) for c, v in [("A", 50), ("B", 200), ("C", 40)]))
    report = rank(case, pins)
    ranking = report["ranking"]
    assert report["feasibility"]["selection"] is None
    assert ranking["status"] == "proven" and ranking["selection"] is None
    assert ranking["order"] == [["A", "B"], ["C"]] and ranking["tie_count"] == 2
    assert ranking["decisive_rank"] == 0 and not ranking["unique_assignment"]
    # Ces nombres sont distincts dans les sources, mais leur division
    # flottante par la cible rendrait les trois erreurs nulles.
    target = 10**30
    case["requirements"][0]["target"] = target
    pins = anchors(case, *(source(tmp_path, "x", target+delta, candidate=c)
                           for c, delta in [("A", -1), ("B", 1), ("C", 2)]))
    report = rank(case, pins)
    assert report["ranking"]["selection"] == "B" and report["feasibility"]["selection"] is None
    assert report["ranking"]["order"] == [["B"], ["A"], ["C"]]
    assert first(report)["scenarios"][0]["errors"][0]["signed_cents"] > 0


@pytest.mark.parametrize("extra, reason", [
    ([], "missing_evidence"),
    ([observed(172, "t", 100)], "outside_tolerance"),
    ([observed(175, "t", 50)], "overlap"),
    ([observed(175, "t", 100), observed(174, "t", 200)], "ambiguous_observation"),
])
def test_unusable_optional_never_zero_or_hard(tmp_path, extra, reason):
    case = pair(req(), req("aigu", target=175, register_id="toot", window_or_path_id="t", hard=False))
    pins = anchors(case, table(tmp_path, observed(), *extra), source(tmp_path, "y", 70, high=175))
    report = rank(case, pins, preferences=[(10, "bas", "aigu")])
    assert report["feasibility"]["selection"] == "A"
    assert report["ranking"]["status"] == "unresolved" and report["ranking"]["selection"] is None
    assert report["ranking"]["best_observed"] == ["A"] and first(report)["visit"] == 2
    group, = groups(report)
    assert group["ranked"] == group["unranked"] == 1
    assert group["unranked_example"]["reason"] == reason
    link = rank(case, pins, slots=["bas", "haut"], preferences=(),
                intervals=[("unisson", "bas", "haut", "aigu", "1/1", "0c", "optional")],
                interval_preferences=[(1, "unisson")])
    assert link["feasibility"]["status"] == "pass"
    assert link["ranking"]["status"] == "unresolved" and not link["ranking"]["best_observed"]
    assert groups(link)[0]["unranked"] == 2


def test_budget_unknown_setting_or_kit_block_optimum_but_hard_fail_eliminates(tmp_path):
    case = request(req(), configs=("x", "y"), candidates=("A", "B"), design="kit")
    valid = source(tmp_path, "x", 70)
    rejected = source(tmp_path, "y", 75)
    bad = [source(tmp_path, c, 75, candidate="B") for c in "xy"]
    full = anchors(case, valid, rejected, *bad)
    for pins, budget, unknown, limit in [
        (full, 1, ["B"], "budget_exhausted"),
        (anchors(case, valid, *bad), 2, [], "unresolved_assignment"),
        (anchors(case, valid, rejected), 2, ["B"], None),
    ]:
        report = rank(case, pins, budget=budget)
        assert report["feasibility"]["unknown_competitors"] == unknown
        assert report["ranking"]["status"] == "unresolved" and report["ranking"]["selection"] is None
        assert report["ranking"]["best_observed"] == ["A"]
        assert not report["ranking"]["unique_assignment"]
        if limit:
            assert limit in report["ranking"]["candidates"][0]["limits"]
        assert "aucun optimum démontré" in music.render_priorities(report)
    assert rank(case, full)["ranking"]["selection"] == "A"
    impossible = rank(case, full, locks=[("bas", "y")])
    assert impossible["ranking"]["status"] == "infeasible"
    assert not impossible["ranking"]["best_observed"]


@pytest.mark.parametrize("policy", ["shared", "per_scenario"])
def test_failed_setting_or_assembly_with_an_unknown_scenario_cannot_block(tmp_path, policy):
    case = request(req(), candidates=("A", "B"), design="kit", scenarios=["s", "t"])
    case["quantifier"] = policy
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "x", 71, scenario="t"),
                   source(tmp_path, "x", 90, candidate="B"))
    report = rank(case, pins)
    assert report["ranking"]["status"] == "proven" and report["ranking"]["selection"] == "A"
    assert report["ranking"]["candidates"][1]["limits"] == [] and not groups(report, 1)


def test_quota_includes_criteria_after_domain_restrictions():
    case = request(req(), configs=list("abcdefgh"), design="adjustable", scenarios=list("stuv"))
    names = ["bas", "2", "3", "4", "5", "6", "7"]
    pins = anchors(case)
    # 32 + 4096 × 4 × 7 tient ; ajouter un critère dépasse le quota.
    old = rank(case, pins, slots=names, preferences=(), budget=1)
    assert old["plan"]["rows"] == old["feasibility"]["plan"]["rows"]
    with pytest.raises(ValueError, match="131 072"):
        rank(case, None, slots=names, budget=4096)
    locked = rank(case, pins, slots=names, locks=list(zip(names, "abcdefg", strict=True)), budget=4096)
    assert locked["plan"]["rows"] == 32 + 4 * 8


@pytest.mark.parametrize("preferences, links", [
    (None, []), (["abc"], []), ([(0, "bas")], []), ([(1, "r", "pitch")], []),
    ([(0, "bas", "accès")], []), ([(0, "bas", "absent")], []),
    ([(0, "bas", "pitch"), (1, "bas", "pitch")], []),
    ([(1, "haut", "pitch"), (1, "bas", "pitch")], []),
    ([(0, "bas", "pitch")], [(0, "u")]),
    ([], [(1, "u"), (2, "u")]), ([], [(1, "v")]), ([], [(1,)]), ([], None),
    (PITCH*64, [(1, "u")]),
    *[([(r, "bas", "pitch")], []) for r in [-1, 1001, "1", True, 1.0, None]],
])
def test_invalid_preferences_before_admission(preferences, links):
    case = pair(req(), req("accès", role="accessibility", unit="1", tolerance_unit="1"))
    with pytest.raises(ValueError) as error:
        rank(case, None, slots=["bas", "haut"], preferences=preferences, interval_preferences=links,
             intervals=[("u", "bas", "haut", "pitch", "1/1", "0c", "hard")])
    assert not isinstance(error.value, music.EvidenceError)


def test_cli_all_search_options_interleaved_json_text_and_stdlib(tmp_path, capsys):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 73))
    interval = ("pas", "bas", "haut", "pitch", "100c", "5c", "optional")
    args = [*arguments(tmp_path, case, pins), "--target", "haut", "pitch", "Ré2", "1Hz",
            "--a4-hz", "440", "--lock", "haut", "y", "--budget", "1",
            "--prefer", "1000", "haut", "pitch", "--prefer-interval", "4", "pas",
            "--interval", *interval, "--prefer", "0", "bas", "pitch"]
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.position_priorities", *args, "--json"],
                           cwd=Path(__file__).resolve().parents[2], text=True, capture_output=True, timeout=5)
    assert child.returncode == 0 and not child.stderr
    result = json.loads(child.stdout)
    assert result == rank(case, pins, slots=["bas", "haut"], targets=[("haut", "pitch", "Ré2", "1Hz")],
                          intervals=[interval], a4_hz="440", budget=1, locks=[("haut", "y")],
                          preferences=[(1000, "haut", "pitch"), *PITCH], interval_preferences=[(4, "pas")])
    assert [p["rank"] for p in result["plan"]["priorities"]] == [0, 4, 1000]
    for suffix in ([], ["--text"]):
        assert music.main(args + suffix) == 0
        captured = capsys.readouterr()
        assert captured.out == music.render_priorities(result) + "\n" and not captured.err
        assert "Rang 4 : intervalle pas" in captured.out and "haut → y" in captured.out
        assert str(tmp_path) not in captured.out + child.stdout


def test_refusals_no_partial_output_or_disclosure(tmp_path, monkeypatch, capsys):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 71))
    base = arguments(tmp_path, case, pins)
    for rank_value in ("1.0", "01", "+1", "1001", "١"):
        assert music.main([*base, "--prefer", rank_value, "bas", "pitch"]) == 2
    for extra in (["--json", "--text"], ["--pref", "1", "bas", "pitch"], ["--request", "privé"]):
        with pytest.raises(SystemExit) as exc:
            music.main(base + extra)
        assert exc.value.code == 2
    args = [*base, "--prefer", "1", "bas", "pitch"]
    with monkeypatch.context() as patch:
        old = search.search_positions(case, pins, slots=["bas", "haut"], reuse_sources=True)
        patch.setattr(music.cart, "_OUTPUT", len(music.evidence["encode"](old))+2)
        assert music.main([*args, "--json"]) == 2
    write(Path(pins["sources"][1]["path"]), b"changed")
    assert music.main([*args, "--budget", "1"]) == 3
    with pytest.raises(music.EvidenceError):
        rank(case, pins, locks=[("bas", "x")])
    captured = capsys.readouterr()
    assert not captured.out and str(tmp_path) not in captured.err and "privé" not in captured.err
