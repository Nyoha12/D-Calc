"""Exercise the diagnostic exclusively through synthetic, anchored evaluations."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools import configuration_evidence as cli
from tools.configuration_diagnostic import render_diagnostic
from .test_configuration_evidence import (
    anchors, digest, mini, observed, ratio, req, request, scope, table, toot, write,
)


def diagnostic(r, *sources):
    return render_diagnostic(cli.evaluate(r, anchors(r, *sources)))


def grid(tmp_path, r, *entries):
    sources = []
    for candidate, setting, scenario, hz in entries:
        key = scope(candidate, setting, scenario)
        obs = observed(hz, signal_id=digest(key), artifact_sha256=digest([key, hz]))
        sources.append(table(tmp_path, obs, binding=key))
    return diagnostic(r, *sources)


def test_different_settings_and_pending_shared_witness(tmp_path):
    r = request(req(), configs=("x", "y"), scenarios=("s", "t"), design="adjustable")
    entries = [("A", "x", "s", 70), ("A", "x", "t", 79),
               ("A", "y", "s", 80), ("A", "y", "t", 70)]
    separate = grid(tmp_path, r, *entries)
    assert "Sélection unique : A" in separate
    assert "Scénario s — réglages conformes : x" in separate
    assert "Scénario t — réglages conformes : y" in separate
    assert "aucun réglage n’est confirmé pour tous" in separate
    r["quantifier"] = "shared"
    shared = grid(tmp_path, r, *entries)
    assert "tous les candidats non conformes" in shared
    assert "x exclu comme réglage commun par : t" in shared
    assert "y exclu comme réglage commun par : s" in shared
    partial = grid(tmp_path, r, entries[0], *entries[2:])
    assert "conformité indéterminée" in partial and "Réglage commun indéterminé" in partial
    assert "x reste à établir pour : t" in partial and "Chaque réglage échoue" not in partial
    both = grid(tmp_path, r, *[(c, x, s, 70) for c, x, s, _ in entries])
    assert "Réglages communs démontrés : x, y" in both and "Sélection unique : A" in both


def test_kits_separate_selection_from_existence(tmp_path):
    r = request(req(), candidates=("A", "B"), scenarios=("s", "t"), design="kit")
    a, b = ("A", "x", "s", 70), ("B", "x", "t", 70)
    other = ("A", "x", "t", 70)
    assert "Candidats conformes : aucun" in grid(tmp_path, r, a, b)
    text = grid(tmp_path, r, a, b, other)
    assert "Candidats conformes : A" in text and "Candidats indéterminés : B" in text
    assert "Pas de sélection unique" in text
    assert "plusieurs candidats conformes" in grid(tmp_path, r, a, b, other, ("B", "x", "s", 70))
    assert "Sélection unique : A" in grid(tmp_path, r, a, b, other, ("B", "x", "s", 80))


def test_group_order_units_and_exact_target(tmp_path):
    r = request(req("preference", role="spectral_peak", hard=False),
                req("missing", role="passive_peak"), req("ok", role="fabrication", unit="mm",
                                                         tolerance_unit="mm", target=1),
                req(target=128, tolerance=0, tolerance_unit="cent"))
    src = table(tmp_path, observed(128.00000000000003), observed(2, kind="fabrication", unit="mm"),
                observed(131, kind="spectral_peak"))
    text = diagnostic(r, src)
    headings = ["Violations obligatoires", "Obligations non démontrées",
                "Obligations satisfaites", "Facultatif, non bloquant"]
    assert [text.index(h) for h in headings] == sorted(text.index(h) for h in headings)
    assert "cible 128 Hz ± 0 cent" in text and "128.00000000000003 Hz" in text
    assert "marge ≈-3.8441118e-13 cent" in text.split("Obligations non démontrées")[0]
    assert "marge +0 mm" in text and "marge -60 Hz" in text
    assert "nature différente" in text and "pic spectral" in text
    assert "niveau documentary ; protocole protocol" in text


def test_chosen_toots_share_the_drone_not_the_target(tmp_path):
    r = request(ratio("low", 0), ratio("high", 25))
    source = table(tmp_path, observed(), toot(12), toot(-8, "u", 200))
    report = cli.evaluate(r, anchors(r, source, source))
    frozen = deepcopy(report)
    text = render_diagnostic(report)
    assert text == render_diagnostic(report) and report == frozen
    assert "registre toot ; affectation libre ; référence drone d" in text
    low, high = text.split("high —")
    assert "(u ;" in low and "(t ;" in high
    assert "+7 cent" in low and "+2 cent" in high
    assert text.count("drone : 70 Hz") == 2
    assert text.count("2 entrées pour un seul support") == 3
    assert text.count(report["observations"][0]["observation_id"]) == 1
    assert source["path"] not in text and "éventuellement différent" not in text


def test_resumed_unresolved_support_counted_once(tmp_path):
    r = request(req())
    text = diagnostic(r, mini(tmp_path, unavailable=True), mini(tmp_path, resume=True, unavailable=True))
    assert "valeur non résolue" in text and "1 support pour 2 entrées" in text
    assert text.count("[0, 200)") == 1 and "indices : 0, 1" in text
    assert "Observation retenue" not in text and "marge" not in text
    assert "réglage unique" in text and "Réglages communs" not in text


@pytest.mark.parametrize("points, reason", [
    ([], "aucune observation fournie"),
    ([observed()], "cible : aucun support ; référence drone : 1 support"),
    ([toot(0)], "référence drone absente"),
    ([observed(), toot(0, signal_id=digest("other"))], "autre signal"),
    ([observed(), toot(0, start=50)], "chevauchement avec la référence drone"),
    ([observed(), observed(71, start=200), toot(0)], "plusieurs références drone"),
    ([observed(None, status="budget"), toot(0)], "référence drone : budget"),
    ([observed(), toot(400)], "cible libre sans correspondance"),
    ([observed(), toot(0), toot(2, "u", 200)], "affectation ambiguë"),
    ([observed(), toot(0, kind="spectral_peak")], "nature différente : pic spectral"),
    ([observed(), toot(0, kind="state_local")], "nature différente : mode local"),
])
def test_unselected_toot_never_appears_as_chosen(tmp_path, points, reason):
    r = request(ratio("low", 0))
    sources = [table(tmp_path, *points)] if points else []
    text = diagnostic(r, *sources)
    assert "conformité indéterminée" in text and reason in text
    assert "Preuve attendue" in text and "Observation retenue" not in text
    assert "marge" not in text and "175 Hz" not in text


def test_competing_targets_and_wrong_scope(tmp_path):
    r = request(ratio("low", 0), ratio("high", 25))
    copy = table(tmp_path, observed(), toot(12), toot(12, "copy"))
    text = diagnostic(r, copy)
    assert "supports distincts insuffisants" in text and "cible : 1 support pour 2 entrées" in text
    overlap = table(tmp_path, observed(), toot(12), toot(-8, "u", 150))
    assert "chevauchement des supports entre exigences" in diagnostic(r, overlap)
    wrong = table(tmp_path, observed(), toot(12), binding=dict(scope(), protocol_id="other"))
    assert "portée différente" in diagnostic(r, wrong)


@pytest.mark.parametrize("status, label", [
    ("unsupported", "non pris en charge"), ("budget", "budget de la source épuisé"),
    ("unresolved", "valeur non résolue"), ("out_of_domain", "hors domaine"),
])
def test_non_blocking_access_is_separate(tmp_path, status, label):
    r = request(req(), req("access", role="accessibility", unit="1", hard=False, target=1,
                           tolerance_unit="1", tolerance=0))
    source = table(tmp_path, observed(), observed(None, kind="accessibility", unit="1", status=status))
    text = diagnostic(r, source)
    assert "Sélection unique : A" in text
    optional = text.split("Facultatif, non bloquant")[1]
    assert label in optional and "accès au jeu" in optional and "Observation retenue" not in optional


def test_cli_modes_and_single_evaluation(tmp_path, capsys, monkeypatch):
    r = request(req())
    a = anchors(r, table(tmp_path, observed()))
    expected = cli.evaluate(r, a)
    req_path, anchors_path = tmp_path/"request.json", tmp_path/"anchors.json"
    write(req_path, r)
    write(anchors_path, a)
    args = ["--request", str(req_path), "--anchors", str(anchors_path)]
    assert cli.main(args) == 0
    assert capsys.readouterr().out == json.dumps(expected, ensure_ascii=False) + "\n"
    assert cli.main([*args, "--text"]) == 0
    assert capsys.readouterr().out == (
        f"Demande : {digest(r)}\nExistence d’un candidat conforme : conforme\n"
        "A : conforme\n  x / s : conforme\n    pitch (obligatoire) : conforme ; marge 1 Hz\n"
        "Sélection unique : A\nContrôle documentaire : la hauteur ne démontre ni l’accès au jeu ni le timbre.\n"
    )

    calls = []
    original = cli.evaluate

    def counted(request, anchors):
        calls.append(request)
        return original(request, anchors)

    monkeypatch.setattr(cli, "evaluate", counted)
    with pytest.raises(SystemExit) as conflict:
        cli.main([*args, "--text", "--diagnostic"])
    assert conflict.value.code == 2 and not calls
    assert cli.main([*args, "--diagnostic"]) == 0 and calls == [r]
    assert capsys.readouterr().out == render_diagnostic(expected) + "\n"


def test_stdlib_cli_exit_codes_and_private_paths(tmp_path, capsys):
    r = request(req())
    req_path, anchors_path = tmp_path/"request.json", tmp_path/"anchors.json"
    write(req_path, r)
    write(anchors_path, anchors(r))
    args = ["--request", str(req_path), "--anchors", str(anchors_path), "--diagnostic"]
    child = subprocess.run([sys.executable, "-B", "-S", "-m", "tools.configuration_evidence", *args],
                           cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=5)
    assert child.returncode == 1 and "conformité indéterminée" in child.stdout
    source = dict(table(tmp_path, observed()), path=str(tmp_path/"private.json"))
    write(anchors_path, anchors(r, source))
    assert cli.main(args) == 3
    refusal = capsys.readouterr()
    assert not refusal.out and "Lecture refusée" in refusal.err and "private.json" not in refusal.err
    write(req_path, request(req(target=-1)))
    assert cli.main(args) == 2 and "Demande contradictoire" in capsys.readouterr().out
