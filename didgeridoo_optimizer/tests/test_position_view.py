"""Consultation des programmes de positions, uniquement sur données synthétiques."""
from copy import deepcopy
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from didgeridoo_optimizer.geometry import assemblies
from tools import position_program as program, position_sheet as sheet, position_view as view
from tools.configuration_evidence import digest
from .test_assemblies import fixed, q
from .test_configuration_evidence import anchors, observed, ratio, req, request, table, write
from .test_position_marks import ASSEMBLY, LINKS, OPTIONS, ROOT
from .test_position_search import arguments, pair
from .test_position_targets import source


def save(folder, case, pins, *, slots=("bas",), **kwargs):
    argv = arguments(folder, case, pins)
    path = folder / "programme local.json"
    program.save_program(path, argv[1], argv[3], slots=slots, reuse_sources=True, **kwargs)
    return path


@pytest.fixture
def concert(tmp_path):
    case = dict(pair(req(), ratio("appel", 0)), quantifier="shared")
    pins = anchors(case, source(tmp_path, "x", 70, high=175), source(tmp_path, "y", 74, high=185))
    opts = dict(OPTIONS)
    opts.pop("reuse_sources")
    return save(tmp_path, case, pins, bindings=LINKS,
                intervals=[("pas", "bas", "haut", "appel", "37/35", "1c", "hard")], **opts)


def drawings(page):
    return [ET.fromstring(svg) for svg in re.findall(r"<svg .*?</svg>", page, re.S)]


def bounds(svg, kind):
    return [(float(r.get("x")), float(r.get("width")))
            for r in svg.findall(f"rect[@class='{kind}']")]


def test_verified_single_read_shared_scale_and_accessible_controls(concert, monkeypatch):
    before = concert.read_bytes()
    expected = json.loads(before)["pins"]["report_sha256"]
    calls = []

    def spy(obj, name):
        original = getattr(obj, name)

        def record(*args, **kwargs):
            calls.append(name)
            return original(*args, **kwargs)
        monkeypatch.setattr(obj, name, record)

    spy(sheet.comparison, "evaluate")
    spy(assemblies, "read_assembly")
    spy(assemblies.Assembly, "generate")
    page = view.render_html(concert)
    assert calls == ["evaluate", "read_assembly", "generate", "generate"]
    assert concert.read_bytes() == before and digest(program.open_program(concert)) == expected
    assert str(ASSEMBLY) not in page and str(concert.parent) not in page and expected not in page
    assert '<html lang="fr">' in page and "@media print" in page and 'name="viewport"' in page
    assert 'id="highlight"' in page and 'for="highlight"' in page and ":checked" in page
    assert "<details><summary>" in page and "écart" in page and "Intervalle pas" in page
    assert "Candidat recommandé · A" in page and "réglage commun" in page and "non prédites" in page
    assert "bas → x" in page and "haut → y" in page and "verrouillé" in page
    assert "bourdon 70 Hz · toot 175 Hz" in page and "bourdon 74 Hz · toot 185 Hz" in page
    assert "bout gauche (bouche)" in page and "q 300 mm" in page and "Repère à 180 mm" in page
    long, short = drawings(page)
    for pic, length in ((long, 730), (short, 530)):
        assert pic.get("role") == "img" and pic.get("aria-labelledby") == pic.find("title").get("id")
        assert f"{length} mm" in pic.findtext("title")
        assert list(map(float, pic.get("viewBox").split())) == [0, 0, 730, 64]
        assert bounds(pic, "fixed") == [(0, 30)] and bounds(pic, "outer") == [(30, 480)]
        assert float(pic.find("line").get("x1")) == 510
    assert long.get("aria-labelledby") != short.get("aria-labelledby")
    assert bounds(long, "inner") == [(330, 400)] and bounds(long, "overlap") == [(330, 180)]
    assert bounds(short, "inner") == [(130, 400)] and bounds(short, "overlap") == [(130, 380)]


def test_two_slides_zero_tiny_overlap_opposite_sides_and_missing_link(tmp_path):
    doc = json.loads(ASSEMBLY.read_text())
    for name in ("inner", "outer"):
        doc["pieces"][name+"2"] = deepcopy(doc["pieces"][name])
    doc["pieces"]["inner2"]["length"] = q(.5)
    doc["blocks"].append(dict(doc["blocks"][1], id="second", inner="inner2", outer="outer2",
                              orientation="inner_first"))
    doc["blocks"][1]["min_overlap"] = q(.000001)
    for config in doc["configurations"].values():
        config["q"].update(slide=q(.479999), second=q(0))
    assembly = tmp_path / "deux.json"
    write(assembly, doc)
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 71))
    path = save(tmp_path, case, pins, slots=["bas", "haut"], locks=[("haut", "y")],
                bindings=[("A", "x", assembly, "long")])
    page = view.render_html(path)
    svg, = drawings(page)
    assert "Repères partiels" in page and "Repères non renseignés" in page
    assert "q 0 mm" in page and "bout droit (pavillon)" in page and "Repère à 0.001 mm" in page
    assert "intérieur inner2 → extérieur outer2" in page
    assert [float(line.get("x1")) for line in svg.findall("line")] == pytest.approx([510, 929.999])
    assert [w for _, w in bounds(svg, "overlap")] == pytest.approx([.001, 480])
    assert [x for x, _ in bounds(svg, "inner")] == pytest.approx([509.999, 909.999])


def test_fixed_drawing_uses_exposed_length_not_stock_and_peak_not_played(tmp_path):
    doc = fixed()
    doc["pieces"]["body"]["stock"] = dict(length=q(.63), outer_diameter=q(.09))
    assembly = tmp_path / "fixe.json"
    write(assembly, doc)
    case = request(req(role="passive_peak", register_id=None))
    pins = anchors(case, table(tmp_path, observed(kind="passive_peak", register_id=None)))
    page = view.render_html(save(tmp_path, case, pins, bindings=[("A", "x", assembly, "nominal")]))
    svg, = drawings(page)
    assert bounds(svg, "fixed") == [(0, 600)] and not bounds(svg, "outer")
    assert "Sans coulisse" in page and "630 mm" not in page and "<input" not in page
    assert "pic passif" in page and "fréquences jouées non établies" in page and "bourdon 70 Hz" not in page


def test_kit_coleaders_first_example_per_scenario_via_saved_marks(tmp_path):
    case = request(req(), candidates="AB", configs="xy", scenarios="st", design="kit")
    pins = anchors(case, *(source(tmp_path, pos, 70 if (s == "s") == (pos == "x") else 71,
                                  candidate=cid, scenario=s)
                           for cid in "AB" for s in "st" for pos in "xy"))
    bindings = LINKS + [("B", "x", ASSEMBLY, "short"), ("B", "y", ASSEMBLY, "long")]
    marks = tmp_path / "liens"
    program.atelier.build_workshop(case, pins, bindings=bindings, slots=["bas"], reuse_sources=True,
                                   save_marks=marks)
    page = view.render_html(save(tmp_path, case, pins, marks=marks, preferences=[(0, "bas", "pitch")]))
    assert "Candidats ex æquo" in page and "réglage par scénario" in page and "Candidat recommandé" not in page
    assert len(drawings(page)) == 4
    a, b = page.split("Candidat B")
    assert a.index("Scénario s") < a.index("730 mm") < a.index("Scénario t") < a.index("530 mm")
    assert b.index("Scénario s") < b.index("530 mm") < b.index("Scénario t") < b.index("730 mm")


@pytest.mark.parametrize("hz,label,shown", [
    (71, "Choix provisoire", True), (73, "budget épuisé", False), (None, "indéterminé", False)])
def test_budget_or_missing_evidence_never_promoted(tmp_path, hz, label, shown):
    case = pair(req())
    sources = [source(tmp_path, "y", 70)]
    if hz is not None:
        sources.append(source(tmp_path, "x", hz))
    path = save(tmp_path, case, anchors(case, *sources), bindings=LINKS, budget=1,
                preferences=[(0, "bas", "pitch")])
    page = view.render_html(path)
    assert label in page and bool(drawings(page)) == shown and "Candidat recommandé" not in page
    assert "Objectifs" in page and "cible 70 Hz" in page and "530 mm" not in page


def test_zero_solution_never_draws_even_when_bound(tmp_path):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 80), source(tmp_path, "y", 81))
    page = view.render_html(save(tmp_path, case, pins, bindings=LINKS))
    assert "Aucun témoin complet" in page and "échouent" in page
    assert not drawings(page) and "Candidat recommandé" not in page


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        assert not any(name.startswith("on") or name in ("href", "src") for name, _ in attrs)


def test_stdlib_played_toots_escape_labels_and_no_external_files(tmp_path):
    hostile = 't</li><script>alert("x&y")</script><img src=z onerror=x>'
    first = req("premier", target=175, register_id="toot", window_or_path_id="t")
    second = dict(first, requirement_id="second", target=300, window_or_path_id="u", hard=False)
    case = request(req(hostile), first, second, candidates=[hostile])
    path = save(tmp_path, case, anchors(case, source(tmp_path, "x", 70, high=175, candidate=hostile)))
    dest = tmp_path / "concert du soir.html"
    cmd = [sys.executable, "-B", "-S", "-m", "tools.position_sheet",
           "--program=" + str(path), "--html", str(dest)]
    proc = subprocess.run(cmd, capture_output=True, cwd=ROOT, timeout=5)
    assert proc.returncode == 0 and not proc.stderr and str(tmp_path).encode() not in proc.stdout
    page = dest.read_text(encoding="utf-8")
    assert page == view.render_html(path) and "Repères non renseignés" in page
    assert "Témoin de faisabilité" in page and "toot (premier) 175 Hz" in page and "toot (second) non établi" in page
    assert escape(hostile) in page and hostile not in page and "default-src 'none'" in page
    parser = _Tags()
    parser.feed(page)
    assert not set(parser.tags) & {"img", "script", "iframe", "a", "svg", "input", "link", "object"}


def test_cli_exclusive_options_reject_duplicates_or_html_without_program(concert, tmp_path, capsys):
    dest = tmp_path / "page.html"
    html = ["--html", str(dest)]
    for extra in (["--summary"], ["--text"], ["--json"], html, ["--slot", "bas"]):
        with pytest.raises(SystemExit) as exc:
            sheet.main(["--program", str(concert), *html, *extra])
        out, err = capsys.readouterr()
        assert exc.value.code == 2 and "--html" in err and not out and str(tmp_path) not in err
    with pytest.raises(SystemExit):
        sheet.main(["--request", "r", "--anchors", "a", "--slot", "x", "--reuse-sources", *html])
    assert not dest.exists() and not capsys.readouterr().out


def test_new_html_only_and_no_files_on_quota_or_changed_sources(concert, tmp_path, capsys, monkeypatch):
    dest = tmp_path / "page.html"
    before = set(tmp_path.iterdir())
    cmd = ["--program", str(concert), "--html"]
    for path in (tmp_path / "page.svg", tmp_path / "absent" / "page.html"):
        assert sheet.main([*cmd, str(path)]) == 2
    with monkeypatch.context() as patch:
        patch.setattr(view, "_page", lambda *a: iter(["é"*2**22]))
        assert sheet.main([*cmd, str(dest)]) == 2
    assert set(tmp_path.iterdir()) == before
    assert not capsys.readouterr().out
    assert sheet.main([*cmd, str(dest)]) == 0 and capsys.readouterr().out
    dest.write_bytes(b"existing")
    assert sheet.main([*cmd, str(dest)]) == 2 and dest.read_bytes() == b"existing"
    pins = json.loads((tmp_path / "ancrages").read_text())
    Path(pins["sources"][0]["path"]).write_text("changed")
    assert sheet.main([*cmd, str(tmp_path / "bad.html")]) == 3
    assert set(tmp_path.iterdir()) == before | {dest}
    out, err = capsys.readouterr()
    assert "Lecture refusée" in err and str(tmp_path) not in err and not out


def test_symlinks_and_failed_publication_never_leave_temporary_files(concert, tmp_path, monkeypatch):
    dest = tmp_path / "page.html"
    try:
        (tmp_path / "alias").symlink_to(tmp_path, target_is_directory=True)
        (tmp_path / "link.html").symlink_to(dest)
    except OSError:
        pytest.skip("création de lien indisponible")
    before = set(tmp_path.iterdir())
    for path in (tmp_path / "alias" / "page.html", tmp_path / "link.html"):
        with pytest.raises(program.ProgramError):
            view.export_html(concert, path)

    def refuse(*args):
        raise OSError("private")

    monkeypatch.setattr(view.os, "link", refuse)
    with pytest.raises(program.ProgramError, match="création impossible"):
        view.export_html(concert, dest)
    assert set(tmp_path.iterdir()) == before
