"""Cartes par position : uniquement des pièces synthétiques T13."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools import position_targets as cart
from tools.configuration_evidence import digest, evaluate
from .test_configuration_evidence import (
    anchors, mini, observed, ratio, req, request, rows, scope, table, toot, write,
)


ROOT = Path(__file__).resolve().parents[2]


def check(case, pins, positions=("x",), targets=(), **kwargs):
    return cart.evaluate_positions(case, pins, positions=positions, targets=targets,
                                   reuse_sources=True, **kwargs)


def source(folder, config, hz, *, candidate="A", scenario="s", high=None):
    binding = scope(candidate, config, scenario)
    points = [observed(hz)]
    if high is not None:
        points.append(observed(high, "t", 100))
    for point in points:
        point.update(signal_id=digest(binding), artifact_sha256=digest([binding, point]))
    return table(folder, *points, binding=binding)


def cli(folder, case, pins):
    write(folder/"demande", case)
    write(folder/"ancrages", pins)
    return ["--request", str(folder/"demande"), "--anchors", str(folder/"ancrages"),
            "--reuse-sources", "--position", "x"]


@pytest.mark.parametrize("quantifier", ["per_scenario", "shared"])
def test_discrete_map_not_a_permutation_or_an_existing_setting(tmp_path, quantifier):
    case = request(req(), dict(ratio("high", 0), window_or_path_id="t"),
                   configs=("x", "y", "z"), scenarios=("s", "t"), design="adjustable")
    case["quantifier"] = quantifier
    pins = anchors(case, *(source(tmp_path, name, hz, high=high, scenario=scenario)
                           for scenario in case["scenarios"]
                           for name, hz, high in [("x", 70, 175), ("y", 80, 160), ("z", 60, 200)]))
    edits = [("y", "pitch", "80Hz", "0Hz"), ("y", "high", "2/1@d", "0r")]
    frozen = deepcopy((case, pins, edits))
    result = check(case, pins, ["y", "x"], edits)
    assert frozen == (case, pins, edits)
    assert result["status"] == "pass" and result["selection"] == "A"
    assert result["quantifier"] == "all_positions_all_scenarios"
    assert result["reference"] == dict(request=case, request_sha256=digest(case))
    assert result["plan_sha256"] == digest({k: result[k] for k in (
        "quantifier", "reuse_sources", "a4_hz", "positions", "reference")})
    first, second = result["positions"]
    assert [first["configuration_id"], second["configuration_id"]] == ["y", "x"]
    assert second["changes"] == []
    derived = deepcopy(case)
    derived["requirements"][0].update(target=80, tolerance=0)
    derived["requirements"][1].update(target=2.0, tolerance=0, tolerance_unit="1")
    candidate, = result["candidates"]
    assert candidate["excluded_configurations"] == ["z"]
    assert len(candidate["cells"]) == 4
    for entry, wanted, cells in [(first, derived, candidate["cells"][:2]),
                                 (second, case, candidate["cells"][2:])]:
        direct = evaluate(wanted, dict(pins, request_sha256=digest(wanted)))
        assert direct["status"] == "pass"  # Un autre réglage suffit pour T13.
        assert entry["request_sha256"] == digest(wanted)
        assert entry["requirements"] == wanted["requirements"]
        expected = [c for c in direct["candidates"][0]["cells"]
                    if c["configuration_id"] == entry["configuration_id"]]
        assert digest(cells) == digest(expected)
        assert result["observations"] == direct["observations"]
        assert result["evidence"] == dict(anchors_sha256=digest(pins),
                                          sources_sha256=digest(pins["sources"]),
                                          receipts_sha256=digest(direct["receipts"]),
                                          observations_sha256=digest(direct["observations"]))
    inverted = check(case, pins, ["y", "x"], [("x", *row[1:]) for row in edits])
    assert inverted["status"] == "fail" and inverted["selection"] is None
    assert all(c["status"] == "fail" for c in inverted["candidates"][0]["cells"])
    assert check(case, pins, ["x", "y"])["status"] == "fail"
    assert check(case, pins, ["x"])["status"] == "pass"
    text = cart.render_positions(result)
    assert "hors verdict : z" in text and "Position y / scénario t" in text
    assert "saisie : 2/1@d ± 0r" in text and "Cible héritée" in text
    assert str(tmp_path) not in text + json.dumps(result)


def test_one_failed_scenario_is_enough_despite_other_settings(tmp_path):
    case = request(req(), configs=("x", "y"), scenarios=("s", "t"), design="adjustable")
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "x", 72, scenario="t"),
                   source(tmp_path, "y", 70, scenario="t"))
    assert evaluate(case, pins)["status"] == "pass"
    result = check(case, pins, ["x", "y"])
    assert result["status"] == "fail"
    cells = result["candidates"][0]["cells"]
    assert [c["status"] for c in cells] == ["pass", "fail", "unresolved", "pass"]
    assert cells[1]["rows"][0]["selected"]["margin"] == -1
    assert cells[2]["rows"][0]["reason"] == "missing_evidence"
    overview = cart.render_positions(result).split("Demande de référence")[0]
    assert "positions absentes : aucune" in overview
    assert "Position x — scénarios conformes : s ; en échec : t ; indéterminés : aucun" in overview
    assert "Position y — scénarios conformes : t ; en échec : aucun ; indéterminés : s" in overview


def test_kit_complementary_assemblies_cannot_be_combined(tmp_path):
    case = request(req(), candidates=("A", "B"), scenarios=("s", "t"), design="kit")
    case["candidates"][1]["configurations"] = ["y"]
    pins = anchors(case, *(source(tmp_path, config, hz, candidate=cid, scenario=s)
                           for cid, config, hz in [("A", "x", 70), ("B", "y", 80)]
                           for s in case["scenarios"]))
    result = check(case, pins, ["x", "y"], [("y", "pitch", "80Hz", "1Hz")])
    assert result["status"] == "unresolved" and result["selection"] is None
    assert result["unknown_competitors"] == ["A", "B"]
    for candidate, missing in zip(result["candidates"], ["y", "x"], strict=True):
        assert candidate["missing_configurations"] == [missing]
        gaps = [c for c in candidate["cells"] if c.get("reason") == "missing_configuration"]
        assert [c["scenario_id"] for c in gaps] == case["scenarios"]
        assert all(c["configuration_id"] == missing and c["rows"] == [] for c in gaps)
    text = cart.render_positions(result)
    assert text.count("Position absente") == 4
    assert text.split("Demande de référence")[0].count("non déclarée pour ce candidat") == 2
    # Une position absente n'annule pas une violation établie ailleurs.
    assert check(case, pins, ["x", "y"], [("x", "pitch", "80Hz", "0Hz")])["status"] == "fail"


@pytest.mark.parametrize("other, status, selected", [
    (None, "unresolved", None), (70, "pass", None), (85, "fail", "A")])
def test_unique_selection_only_without_competitors(tmp_path, other, status, selected):
    case = request(req(), candidates=("A", "B"), configs=("x", "y"), design="kit")
    sources = [source(tmp_path, "x", 70), source(tmp_path, "y", 70),
               source(tmp_path, "x", 70, candidate="B")]
    if other is None:
        case["candidates"][1]["configurations"] = ["x"]
    else:
        sources.append(source(tmp_path, "y", other, candidate="B"))
    report = check(case, anchors(case, *sources), ["x", "y"])
    assert report["status"] == "pass" and report["selection"] == selected
    assert report["candidates"][1]["status"] == status
    assert report["unknown_competitors"] == (["B"] if other is None else [])


@pytest.mark.parametrize("access, expected", [(0, "fail"), (None, "unresolved"), (1, "pass")])
def test_fixed_keeps_non_musical_obligations_and_optional_rows(tmp_path, access, expected):
    case = request(req(), req("accès", role="accessibility", unit="1", target=1, tolerance=0,
                              tolerance_unit="1"), req("couleur", role="timbre", unit="1",
                                                       tolerance_unit="1", hard=False))
    point = observed(access, kind="accessibility", unit="1",
                     status="unsupported" if access is None else "observed")
    result = check(case, anchors(case, table(tmp_path, observed(72), point)),
                   targets=[("x", "pitch", "72Hz", "0Hz")])
    assert result["status"] == expected
    assert rows(result)[0]["status"] == "pass"
    assert rows(result)[2]["status"] == "unresolved" and not rows(result)[2]["hard"]
    assert result["positions"][0]["requirements"][1:] == case["requirements"][1:]
    assert "Facultatif, non bloquant" in cart.render_positions(result)


def test_two_toots_share_observed_drone_not_supports(tmp_path):
    case = request(req(), ratio("bas", 0), ratio("haut", 25))
    points = [observed(), toot(12)]
    edits = [("x", "pitch", "71Hz", "1Hz"), ("x", "bas", "5/2@d", "15c")]
    pins = anchors(case, table(tmp_path, *points, toot(-8, "u", 200)))
    result = check(case, pins, targets=edits)
    drone, low, high = [r["selected"] for r in rows(result)]
    assert result["status"] == "pass"
    assert low["reference"] == high["reference"] == drone["observation"] == 0
    assert (low["observation"], high["observation"]) == (2, 1)
    assert low["value"] == pytest.approx(2.5 * 2**(-8/1200))
    alias = table(tmp_path, *points, toot(12, "copie"))
    incomplete = check(case, anchors(case, alias, alias), targets=edits)
    assert incomplete["status"] == "unresolved"
    assert all(r["selected"] is None for r in rows(incomplete)[1:])
    assert "supports distincts insuffisants" in cart.render_positions(incomplete)


def test_exact_position_ids_interleaved_edits_and_tuning(tmp_path):
    case = request(req(), ratio("haut", 0), configs=("Référence", "X", "x"), design="adjustable")
    edits = [("X", "haut", "1200c@d", "0.01r"), ("Référence", "pitch", "Ré♭2+5.25c", "10c"),
             ("X", "pitch", "72Hz", "1Hz")]
    pins = anchors(case, source(tmp_path, "Référence", 69.5))
    result = check(case, pins, ["x", "X", "Référence"], edits, a4_hz=440)
    x, upper, ref = result["positions"]
    assert x["requirements"] == case["requirements"]
    assert [r["requirement_id"] for r in upper["changes"]] == ["haut", "pitch"]
    assert upper["requirements"][1]["target"] == 2.0
    assert ref["requirements"][1] == case["requirements"][1]
    change, = ref["changes"]
    assert change["input"]["note"] == "Db2" and change["input"]["cents"] == 5.25
    assert change["before"]["target"] == 70
    assert change["after"]["target"] == pytest.approx(69.50611708673479)


def test_native_proofs_paths_hidden_and_integrity_checked(tmp_path):
    case = request(req())
    pins = anchors(case, mini(tmp_path), mini(tmp_path, resume=True))
    args = cli(tmp_path, case, pins)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = check(case, pins)
    assert result["status"] == "pass" and len(rows(result)[0]["options"]) == 1
    assert str(tmp_path) not in json.dumps(result) + cart.render_positions(result)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    write(tmp_path/"partial"/"samples-000001.npz", b"changed")
    with pytest.raises(cart.EvidenceError) as error:
        check(case, pins)
    assert str(tmp_path) not in str(error.value)
    assert cart.main(args) == 3


def test_reject_tampering_even_outside_verdict(tmp_path, capsys):
    case = request(req(), configs=("x", "y"), design="adjustable")
    unused = source(tmp_path, "y", 80)
    pins = anchors(case, source(tmp_path, "x", 70), unused)
    args = cli(tmp_path, case, pins)
    write(Path(unused["path"]), b"changed")
    assert cart.main([*args, "--json"]) == 3
    captured = capsys.readouterr()
    assert not captured.out and "refusée" in captured.err and str(tmp_path) not in captured.err


@pytest.mark.parametrize("field", ["target", "window_or_path_id", "register_id", "protocol_id",
                                   "control_policy_id", "model_id", "evidence_level"])
def test_reference_must_be_anchored_before_replacement(tmp_path, field):
    case = request(req())
    pins = anchors(case, table(tmp_path, observed()))
    case["requirements"][0][field] = 71 if field == "target" else "other"
    with pytest.raises(cart.EvidenceError):
        check(case, pins, targets=[("x", "pitch", "70Hz", "1Hz")])


@pytest.mark.parametrize("consent", [None, False, 1, "yes", []])
def test_requires_boolean_true(consent):
    case = request(req())
    with pytest.raises(ValueError):
        cart.evaluate_positions(case, anchors(case), positions=["x"], reuse_sources=consent)


EDIT = ("x", "pitch", "70Hz", "0Hz")


@pytest.mark.parametrize("positions, targets, tuning", [
    ([], [], None), (["x", "x"], [], None), (["z"], [], None), (["X"], [], None),
    ("x", [], None), (["x"], [EDIT, EDIT], None), (["x"], [EDIT] * 65, None),
    (["x"], [("y", *EDIT[1:])], None), (["x"], [("x", "absent", *EDIT[2:])], None),
    (["x"], [("x", "pitch", "2/1@d", "5c")], None), (["x"], [("x", "haut", "2/1@e", "5c")], None),
    (["x"], [("x", "haut", "150Hz", "0Hz")], None), (["x"], [("x", "pitch", "70Hz", "1r")], None),
    (["x"], [("x", "haut", "2/1@d", "1Hz")], None), (["x"], [("x", "pic", "70Hz", "1Hz")], None),
    (["x"], [("x", "pitch", "D2", "1Hz")], None), (["x"], [], 440), (["x"], [EDIT], "440"),
    (["x"], [("x", "pitch", "1e101Hz", "1Hz")], None), (["x"], [(*EDIT, "optional")], None),
    (["x"], [("x", "pitch", 70, "1Hz")], None), (["x"], [("x", "pitch", "0"*511+"70Hz", "1Hz")], None),
])
def test_reject_invalid_map(positions, targets, tuning):
    case = request(req(), ratio("haut", 0), req("pic", role="passive_peak"),
                   configs=("x", "y"), design="adjustable")
    with pytest.raises(ValueError):
        check(case, anchors(case), positions, targets, a4_hz=tuning)


def test_contradictions_rejected_before_proof_read():
    for case in (request(req(), req("other")),
                 request(req(register_id="toot"), ratio("high", 0)),
                 request(req(hard=False)), request(req(tolerance=-1))):
        with pytest.raises(ValueError) as error:
            check(case, None)
        assert not isinstance(error.value, cart.EvidenceError)


def test_cli_stdlib_json_and_text(tmp_path, capsys):
    case = request(req(), configs=("x", "y"), design="adjustable")
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 73))
    args = [*cli(tmp_path, case, pins), "--position", "y",
            "--target", "y", "pitch", "Ré2", "1Hz", "--a4-hz", "440"]
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.position_targets", *args, "--json"],
                           cwd=ROOT, text=True, capture_output=True, timeout=5)
    assert child.returncode == 0 and not child.stderr
    result = json.loads(child.stdout)
    assert result["selection"] == "A"
    assert result == check(case, pins, ["x", "y"], [("y", "pitch", "Ré2", "1Hz")], a4_hz="440")
    assert cart.main(args) == 0
    text = capsys.readouterr().out
    assert text == cart.render_positions(result) + "\n"
    assert "marge" in text and "A4 = 440 Hz" in text and str(tmp_path) not in text
    assert cart.main([*args, "--text"]) == 0
    assert capsys.readouterr().out == text
    assert cart.main(cli(tmp_path, case, anchors(case))) == 0
    assert "indéterminé" in capsys.readouterr().out


@pytest.mark.parametrize("extra", [
    ["--reuse-sources"], ["--text", "--text"], ["--json", "--json"], ["--text", "--json"],
    ["--request", "privé"], ["--anchors", "privé"], ["--a4-hz", "440", "--a4-hz", "441"],
    ["--quantifier", "shared"], ["--relaxations", "privé"], ["--pos", "y"],
])
def test_cli_syntax_no_paths_or_implicit_overrides(tmp_path, capsys, extra):
    case = request(req())
    args = cli(tmp_path, case, anchors(case))
    with pytest.raises(SystemExit) as exc:
        cart.main([*args, *extra])
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out and "privé" not in captured.err and str(tmp_path) not in captured.err


def test_no_partial_output_on_refusal(tmp_path, capsys):
    case = request(req())
    args = cli(tmp_path, case, anchors(case))
    for options in (args[:-2], [arg for arg in args if arg != "--reuse-sources"]):
        with pytest.raises(SystemExit) as exc:
            cart.main(options)
        assert exc.value.code == 2
    assert cart.main([*args, "--position", "x"]) == 2
    assert cart.main([*args, "--target", *EDIT, "--target", *EDIT]) == 2
    for bad in [b'{"sources":[],"sources":[]}', b"x"*(1024**2+1), b'{"a":1e-9999}']:
        write(tmp_path/"ancrages", bad)
        assert cart.main(args) == 3
    (tmp_path/"ancrages").unlink()
    assert cart.main(args) == 3
    captured = capsys.readouterr()
    assert not captured.out and str(tmp_path) not in captured.err and "Traceback" not in captured.err


def test_cumulative_row_and_output_budgets(tmp_path, capsys, monkeypatch):
    # T13 ne compte ici que 32 configurations ; la carte en exige 32 par candidat.
    ids = list(map(str, range(32)))
    case = request(req(), candidates=ids, scenarios=ids, design="kit")
    for candidate, name in zip(case["candidates"], ids, strict=True):
        candidate["configurations"] = [name]
    with pytest.raises(ValueError, match="4 096"):
        check(case, anchors(case), ids)
    case = request(req())
    pins = anchors(case, table(tmp_path, observed()))
    args = cli(tmp_path, case, pins)
    limit = len(cart.evidence["encode"](check(case, pins))) + 1
    monkeypatch.setattr(cart, "_OUTPUT", limit)
    assert cart.main([*args, "--json"]) == 2
    assert not capsys.readouterr().out
