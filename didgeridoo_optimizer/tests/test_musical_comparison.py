"""Comparaison de demandes T13 sur données synthétiques exclusivement."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools import musical_comparison as music
from tools.configuration_evidence import digest, evaluate
from .test_configuration_evidence import (
    anchors, mini, observed, ratio, req, request, rows, scope, table, toot, write,
)


ROOT = Path(__file__).resolve().parents[2]
CHANGE = ("nouveau", "pitch", "72Hz", "0Hz")


def compare(case, pins, *changes, **kwargs):
    return music.compare(case, pins, variants=changes or [CHANGE], reuse_sources=True, **kwargs)


def cli(tmp_path, case, pins):
    request_file, anchors_file = tmp_path / "demande", tmp_path / "ancrages"
    write(request_file, case)
    write(anchors_file, pins)
    return ["--request", str(request_file), "--anchors", str(anchors_file),
            "--reuse-sources", "--variant", *CHANGE]


def test_frozen_original_interleaved_edits_and_parity(tmp_path):
    case = request(req(), ratio("bas", 0), ratio("haut", 25))
    points = [observed(), toot(12), toot(-8, "u", 200)]
    pins = anchors(case, table(tmp_path, *points))
    edits = [("Z", "pitch", "Ré♭2+5.25c", "12c"), ("A", "haut", "1611c@d", "14c"),
             ("Z", "bas", "5/2@d", "0.02r"), ("B", "pitch", "Db2+5.25c", "0Hz")]
    frozen = deepcopy((case, pins, edits))
    result = compare(case, pins, *edits, a4_hz=440)
    assert (case, pins, edits) == frozen
    assert [entry["name"] for entry in result["variants"]] == ["Z", "A", "B"]
    z, a, b = result["variants"]
    assert [delta["requirement_id"] for delta in z["changes"]] == ["pitch", "bas"]
    source = z["changes"][0]["input"]
    assert source["value"] == "Ré♭2+5.25c" and source["note"] == "Db2" and source["cents"] == 5.25
    assert z["changes"][0]["before"] == dict(target=70, tolerance=1, tolerance_unit="Hz")
    target = 69.50611708673479
    expected = deepcopy(case)
    expected["requirements"][0].update(target=target, tolerance=12, tolerance_unit="cent")
    expected["requirements"][1].update(target=2.5, tolerance=0.02, tolerance_unit="1")
    second = deepcopy(case)
    second["requirements"][2].update(target=2**(1611/1200), tolerance=14)
    third = deepcopy(case)
    third["requirements"][0].update(target=target, tolerance=0)
    for entry, wanted in zip([result["reference"], z, a, b], [case, expected, second, third], strict=True):
        direct = evaluate(wanted, dict(pins, request_sha256=digest(wanted)))
        assert entry["request_sha256"] == digest(wanted)
        assert result["evidence"] == dict(anchors_sha256=digest(pins), sources_sha256=digest(pins["sources"]),
                                          receipts_sha256=digest(direct["receipts"]),
                                          observations_sha256=digest(direct["observations"]))
        public = {k: v for k, v in direct.items() if k not in ("schema", "anchors", "receipts")}
        assert digest(entry["report"]) == digest(public)
        assert direct["relaxations"] == []
    assert a["report"]["selection"] == "A" and b["report"]["status"] == "fail"
    # La cible de drone de Z a changé, le dénominateur est toujours l'observation de 70 Hz.
    for entry in (result["reference"], z, a):
        first, low, high = rows(entry["report"])
        assert [x["selected"]["observation"] for x in (low, high)] == [2, 1]
        assert low["selected"]["reference"] == high["selected"]["reference"] == 0
    assert result["reference"]["report"]["request"] is not case
    assert str(tmp_path) not in json.dumps(result)
    text = music.render_comparison(result)
    assert "registre drone ; fenêtre/chemin d" in text
    assert "registre toot ; affectation libre ; référence drone observé en d" in text
    assert "70 Hz ± 1 Hz → 69.50611708673479 Hz ± 12 cent" in text


def test_native_aliases_consent_and_no_mutation(tmp_path):
    case = request(req())
    pins = anchors(case, mini(tmp_path), mini(tmp_path, resume=True))
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = compare(case, pins)
    assert result["reference"]["report"]["selection"] == "A"
    variant = result["variants"][0]["report"]
    assert len(variant["observations"]) == 2 and len(rows(variant)[0]["options"]) == 1
    assert rows(variant)[0]["selected"]["margin"] == -2
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert str(tmp_path) not in json.dumps(result) + music.render_comparison(result)
    write(tmp_path/"partial"/"samples-000001.npz", b"changed")
    with pytest.raises(music.EvidenceError):
        compare(case, pins)


def test_alias_does_not_make_two_toots(tmp_path):
    case = request(ratio("bas", 0), ratio("haut", 25))
    source = table(tmp_path, observed(), toot(12), toot(12, "copie"))
    result = compare(case, anchors(case, source, source), ("autre", "haut", "5/2@d", "15c"))
    for entry in (result["reference"], *result["variants"]):
        assert entry["report"]["status"] == "unresolved"
        assert all(r["selected"] is None for r in rows(entry["report"]))
    text = music.render_comparison(result)
    assert "Obligations non démontrées" in text and "supports distincts insuffisants" in text
    assert "Observation retenue" not in text and "indéterminé" in text


@pytest.mark.parametrize("access, expected", [(0, "fail"), (None, "unresolved")])
def test_pitch_does_not_compensate_access_or_infer_timbre(tmp_path, access, expected):
    case = request(req(), req("accès", role="accessibility", unit="1", target=1, tolerance=0,
                              tolerance_unit="1"), req("couleur", role="timbre", unit="1",
                                                       tolerance_unit="1", hard=False))
    point = observed(access, kind="accessibility", unit="1",
                     status="unsupported" if access is None else "observed")
    result = compare(case, anchors(case, table(tmp_path, observed(72), point)))
    assert result["reference"]["report"]["status"] == "fail"
    variant = result["variants"][0]["report"]
    assert rows(variant)[0]["status"] == "pass"
    assert variant["status"] == expected and variant["selection"] is None
    text = music.render_comparison(result)
    assert "Violations obligatoires" in text and "Facultatif, non bloquant" in text
    assert ("Obligations non démontrées" in text) == (expected == "unresolved")


def grid(tmp_path, case, *entries):
    sources = []
    for candidate, setting, scenario, hz in entries:
        key = scope(candidate, setting, scenario)
        obs = observed(hz, signal_id=digest(key), artifact_sha256=digest([key, hz]))
        sources.append(table(tmp_path, obs, binding=key))
    return compare(case, anchors(case, *sources))


@pytest.mark.parametrize("mode, status", [("shared", "fail"), ("per_scenario", "pass")])
def test_adjustable_witnesses(tmp_path, mode, status):
    case = request(req(), configs=("x", "y"), scenarios=("s", "t"), design="adjustable")
    case["quantifier"] = mode
    result = grid(tmp_path, case, ("A", "x", "s", 70), ("A", "x", "t", 72),
                  ("A", "y", "s", 72), ("A", "y", "t", 70))
    before, after = result["reference"]["report"], result["variants"][0]["report"]
    assert before["status"] == after["status"] == status
    assert before["candidates"][0]["per_scenario"] == {"s": ["x"], "t": ["y"]}
    assert after["candidates"][0]["per_scenario"] == {"s": ["y"], "t": ["x"]}
    assert not after["candidates"][0]["common"]
    assert music.render_comparison(result).count("aucun réglage n’est confirmé pour tous") == 2


def test_kit_separate_selections_and_unresolved_competitor(tmp_path):
    case = request(req(), candidates=("A", "B"), design="kit")
    a, b = ("A", "x", "s", 70), ("B", "x", "s", 72)
    result = grid(tmp_path, case, a, b)
    assert result["reference"]["report"]["selection"] == "A"
    assert result["variants"][0]["report"]["selection"] == "B"
    assert "selection" not in result and "score" not in result
    overview = music.render_comparison(result).split("\n\n")[0]
    assert "Référence : conforme | conformes : A | sélection unique : A" in overview
    assert ("Variante « nouveau » : conforme | conformes : B | sélection unique : B"
            " | cellules devenues conformes : 1 ; conformité perdue : 1") in overview
    partial = grid(tmp_path, case, b)
    assert partial["reference"]["report"]["status"] == "unresolved"
    variant = partial["variants"][0]["report"]
    assert variant["status"] == "pass" and variant["selection"] is None
    assert "un concurrent reste indéterminé" in music.render_comparison(partial)


@pytest.mark.parametrize("consent", [None, False, 1, "yes", []])
def test_explicit_consent_before_read(consent, monkeypatch):
    monkeypatch.setattr(music, "evaluate", lambda *_: pytest.fail("accès indu aux sources"))
    case = request(req())
    with pytest.raises(ValueError):
        music.compare(case, anchors(case), variants=[CHANGE], reuse_sources=consent)


@pytest.mark.parametrize("changes, tuning", [
    ([], None), ([CHANGE, CHANGE], None), ([("NOUVEAU", "bas", "5/2@d", "5c"), CHANGE], None),
    ([("Référence", *CHANGE[1:])], None), ([("reference", *CHANGE[1:])], None),
    ([(" ", *CHANGE[1:])], None), ([("x", "absent", "70Hz", "0Hz")], None),
    ([("x", "pic", "70Hz", "0Hz")], None), ([("x", "pitch", "2/1@d", "0c")], None),
    ([("x", "bas", "2/1@autre", "0c")], None), ([("x", "bas", "140Hz", "0c")], None),
    ([("x", "bas", "2/1@d", "1Hz")], None), ([("x", "pitch", "70Hz", "1r")], None),
    ([("x", "bas", "1/0@d", "0c")], None), ([("x", "pitch", "C4", "0c")], None),
    ([CHANGE], 440), ([("x", "pitch", "Ré2", "0c")], True),
    ([("x", "pitch", "1e101Hz", "0c")], None), ([("x", "pitch", "C4+1e99c", "0c")], 440),
    ([("x", "pitch", "0"*511+"70Hz", "1Hz")], None), ([(*CHANGE, "optional")], None),
    ([{"requirement_id": "pitch", "hard": False}], None),
    ([(str(i), *CHANGE[1:]) for i in range(9)], None), ([CHANGE]*65, None),
])
def test_refuse_non_musical_or_incompatible_edits(changes, tuning):
    case = request(req(), ratio("bas", 0), req("pic", role="passive_peak"))
    with pytest.raises(ValueError):
        music.compare(case, anchors(case), variants=changes, reuse_sources=True, a4_hz=tuning)


@pytest.mark.parametrize("bad", [{"hard": False}, {"extra": 0}, {"role": "passive_peak"},
                                 {"register_id": "toot"}, {"window_or_path_id": "autre"},
                                 {"control_policy_id": "other"}, {"protocol_id": "other"},
                                 {"model_id": "other"}, {"evidence_level": "other"}])
def test_original_must_match_anchor(tmp_path, bad):
    case = request(req())
    pins = anchors(case, table(tmp_path, observed()))
    case["requirements"][0].update(bad)
    with pytest.raises(ValueError):
        compare(case, pins)


@pytest.mark.parametrize("field", ["observations", "receipts", "sources", "request"])
def test_any_canonical_drift_aborts_even_if_numeric_equality(tmp_path, monkeypatch, capsys, field):
    case = request(req())
    pins = anchors(case, table(tmp_path, observed()))
    args = cli(tmp_path, case, pins)
    calls = []

    def drift(r, a):
        calls.append(digest(r))
        report = evaluate(r, a)
        if len(calls) == 2:
            if field == "observations":
                report["observations"][0]["value"] = 70.0
            elif field == "receipts":
                report["receipts"][0]["declared_only"] = 1
            elif field == "sources":
                report["anchors"]["sources"][0]["path"] = str(tmp_path / "privé")
            else:
                report["request"]["requirements"][0]["target"] = 72.0
        return report

    monkeypatch.setattr(music, "evaluate", drift)
    assert music.main([*args, "--json"]) == 3
    assert calls == [digest(case), digest(request(req(target=72, tolerance=0)))]
    captured = capsys.readouterr()
    assert not captured.out and "refusée" in captured.err and str(tmp_path) not in captured.err


@pytest.mark.parametrize("extra", [
    ["--reuse-sources"], ["--text", "--text"], ["--json", "--json"], ["--json", "--text"],
    ["--request", "privé"], ["--anchors", "privé"], ["--a4-hz", "440", "--a4-hz", "441"],
    ["--quantifier", "shared"], ["--relaxations", "privé"], ["--var", *CHANGE],
])
def test_no_implicit_cli_overrides_or_paths(tmp_path, capsys, extra):
    case = request(req())
    args = cli(tmp_path, case, anchors(case))
    with pytest.raises(SystemExit) as exc:
        music.main([*args, *extra])
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out and "privé" not in captured.err and str(tmp_path) not in captured.err


def test_cli_stdlib_json_default_text_indeterminate_and_clean_refusal(tmp_path, capsys):
    case = request(req())
    pins = anchors(case)
    args = cli(tmp_path, case, pins)
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.musical_comparison", *args,
                            "--variant", "note", "pitch", "Ré2", "5c", "--a4-hz", "440", "--json"],
                           cwd=ROOT, text=True, capture_output=True, timeout=5)
    assert child.returncode == 0 and not child.stderr
    assert json.loads(child.stdout) == compare(case, pins, CHANGE, ("note", "pitch", "Ré2", "5c"),
                                               a4_hz="440")
    assert music.main(args) == 0
    default = capsys.readouterr().out
    assert "indéterminé" in default and "aucune observation" in default and str(tmp_path) not in default
    assert music.main([*args, "--text"]) == 0
    assert capsys.readouterr().out == default
    with pytest.raises(SystemExit) as exc:
        music.main([arg for arg in args if arg != "--reuse-sources"])
    assert exc.value.code == 2 and not capsys.readouterr().out
    assert music.main([*args, "--variant", "fin", "inconnu", "1Hz", "0c"]) == 2
    assert not capsys.readouterr().out
    for bad in [b'{"sources":[],"sources":[]}', b"x"*(1024**2+1), b'{"a":1e-9999}']:
        write(tmp_path / "ancrages", bad)
        assert music.main(args) == 3
        assert not capsys.readouterr().out
    (tmp_path / "ancrages").unlink()
    assert music.main(args) == 3
    captured = capsys.readouterr()
    assert not captured.out and str(tmp_path) not in captured.err and "Traceback" not in captured.err


def test_cumulative_work_and_output_limits(tmp_path, monkeypatch, capsys):
    ids = tuple(map(str, range(32)))
    case = request(req(), req("opt", hard=False), configs=ids, scenarios=ids, design="adjustable")
    changes = [CHANGE, ("autre", *CHANGE[1:])]
    with pytest.raises(ValueError, match="4 096"):
        compare(case, anchors(case), *changes)
    case = request(req())
    pins = anchors(case, table(tmp_path, observed()))
    with pytest.raises(music.EvidenceError, match="128"):
        compare(case, anchors(case, *pins["sources"]*43), *changes)
    args = cli(tmp_path, case, pins)
    # Inclure le saut de ligne dans le plafond strict de la sortie complète.
    limit = len(music.evidence["encode"](compare(case, pins))) + 1
    monkeypatch.setattr(music, "_OUTPUT", limit)
    assert music.main([*args, "--json"]) == 2
    assert not capsys.readouterr().out
