"""Deux rôles d'atelier, preuves documentaires synthétiques, aucune simulation."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from didgeridoo_optimizer.geometry import assemblies
from tools import position_marks as workshop
from tools import position_sheet as sheet
from tools.configuration_evidence import digest
from .test_assemblies import fixed, q
from .test_configuration_evidence import anchors, observed, ratio, req, request, table, write
from .test_position_search import arguments, pair
from .test_position_targets import source

ROOT = Path(__file__).resolve().parents[2]
ASSEMBLY = ROOT / "project_specs/examples/adjustment_policy/assembly.json"
LINKS = [("A", "x", ASSEMBLY, "long"), ("A", "y", ASSEMBLY, "short")]
OPTIONS = dict(reuse_sources=True, slots=["bas", "haut"], locks=[("haut", "y")],
               targets=[("haut", "pitch", "74Hz", "0Hz")], preferences=[(0, "bas", "pitch")])


def build(case, pins, **options):
    return workshop.build_workshop(case, pins, slots=["bas"], reuse_sources=True, **options)


@pytest.fixture
def duo(tmp_path):
    case = pair(req(), ratio("aigu", 0))
    case["quantifier"] = "shared"
    return case, anchors(case, source(tmp_path, "x", 70, high=175), source(tmp_path, "y", 74, high=185))


def test_single_admission_native_marks_and_detached_short_text(duo, monkeypatch):
    prior = deepcopy(duo)
    original = sheet.build_sheet(*duo, **OPTIONS)
    counts = []

    def spy(module, name):
        fn = getattr(module, name)

        def counted(*args, **kwargs):
            counts.append(name)
            return fn(*args, **kwargs)
        monkeypatch.setattr(module, name, counted)

    spy(sheet, "build_sheet")
    spy(sheet.comparison, "evaluate")
    spy(assemblies, "read_assembly")
    spy(assemblies.Assembly, "generate")
    result = workshop.build_workshop(*duo, bindings=LINKS, **OPTIONS)
    assert result["sheet"] == original and prior == duo
    assert result["schema"] == "dcalc.position_marks.report.v1" and result["origin"] == "user_declared"
    assert result["pins"]["request_sha256"] == digest(duo[0])
    assert result["pins"]["anchors_sha256"] == digest(duo[1])
    assert result["pins"]["sources_sha256"] == digest(duo[1]["sources"])
    assert result["pins"]["observations_sha256"] == digest(original["priorities"]["feasibility"]["observations"])
    long, short = result["marks"]
    assert long["assembly_id"] == "supplied_synthetic"
    assert long["assembly_file_sha256"] == sha256(ASSEMBLY.read_bytes()).hexdigest()
    assert long["profile_sha256"] != short["profile_sha256"]
    assert long["assembly_sha256"] == short["assembly_sha256"]
    assert [m["deployed_length_mm"] for m in result["marks"]] == [730, 530]
    assert [p["stock_length_mm"] for p in long["pieces"]] == [30, 400, 480]
    assert long["slides"] == [dict(block_id="slide", inner="inner", outer="outer", orientation="outer_first",
                                   q_mm=300, overlap_mm=180, deployed_mm=700)]
    assert short["slides"][0]["overlap_mm"] == 380
    text = workshop.render_workshop(json.loads(json.dumps(result)))
    assert counts == ["build_sheet", "evaluate", "read_assembly", "generate", "generate"]
    assert text.startswith("Recommandation démontrée selon les critères : A") and "réglage commun" in text
    assert "bas → x (libre)" in text and "haut → y (verrouillé)" in text
    assert "long : 730 mm" in text and "short : 530 mm" in text
    assert "bourdon 70 Hz · toot 175 Hz" in text and "bourdon 74 Hz · toot 185 Hz" in text
    assert "2.5 Hz" not in text and "bout inséré" in text and "recouvrement 180 mm" in text
    assert "q 300 mm" in text and "butée" in text and "--json" in text
    assert len(text.splitlines()) < 15 and max(map(len, text.splitlines())) < 110
    for secret in (str(ASSEMBLY), duo[1]["sources"][0]["path"], long["profile_sha256"]):
        assert secret not in text
    assert str(ASSEMBLY) not in json.dumps(result)


def test_cli_round_trip_from_other_folder_and_stdlib_without_bindings(duo, tmp_path, capsys, monkeypatch):
    args = [*arguments(tmp_path, *duo), "--target", "haut", "pitch", "74Hz", "0Hz",
            "--lock", "haut", "y", "--prefer", "0", "bas", "pitch"]
    plain = subprocess.check_output([sys.executable, "-B", "-S", "-m", "tools.position_sheet",
                                     *args, "--workshop", "--json"], cwd=ROOT)
    unlinked = json.loads(plain)
    assert unlinked["sheet"] == sheet.build_sheet(*duo, **OPTIONS) and unlinked["marks"] == []
    assert "repères non renseignés" in workshop.render_workshop(unlinked)
    path = tmp_path / "liens.json"
    bind = [word for link in LINKS for word in ("--bind", *map(str, link))]
    assert sheet.main([*args, *bind, "--save-marks", str(path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data == workshop.build_workshop(*duo, bindings=LINKS, **OPTIONS)
    local = json.loads(path.read_text())
    assert local["schema"] == "dcalc.position_marks.bindings.v1"
    assert local["pins"] == data["pins"] and len(local["bindings"]) == 2
    assert duo[1]["sources"][0]["path"] not in path.read_text()
    assert "deployed_length_mm" not in path.read_text()
    monkeypatch.chdir(tmp_path)
    assert sheet.main([*args, "--workshop", "--marks", path.name]) == 0
    assert capsys.readouterr().out == workshop.render_workshop(data) + "\n"
    assert workshop.build_workshop(*duo, marks=path, **OPTIONS) == data


def test_partial_zero_and_two_slides_in_opposite_directions_yaml(duo, tmp_path):
    raw = json.loads(ASSEMBLY.read_text())
    for name in ("inner", "outer"):
        raw["pieces"][name+"2"] = deepcopy(raw["pieces"][name])
    raw["pieces"]["inner2"]["length"] = q(.5)
    raw["blocks"].append(dict(raw["blocks"][1], id="second", inner="inner2", outer="outer2",
                              orientation="inner_first"))
    for config in raw["configurations"].values():
        config["q"]["second"] = q(0)
    assembly = tmp_path / "deux.yaml"
    assembly.write_text(yaml.safe_dump(raw))
    result = workshop.build_workshop(*duo, bindings=[("A", "x", assembly, "long")], **OPTIONS)
    mark, = result["marks"]
    assert mark["deployed_length_mm"] == 1230
    first, second = mark["slides"]
    assert first["orientation"] == "outer_first"
    assert second["q_mm"] == 0 and second["overlap_mm"] == 480
    assert len(mark["pieces"]) == 5
    text = workshop.render_workshop(result)
    assert "intérieur inner2 → extérieur outer2 | q 0 mm" in text
    assert "Repères partiels" in text and "haut → y (verrouillé) | repères non renseignés" in text


def test_fixed_stock_is_not_a_setting_and_passive_peak_not_a_note(tmp_path):
    raw = fixed()
    raw["pieces"]["body"]["stock"] = dict(length=q(.63), outer_diameter=q(.09))
    assembly = tmp_path / "fixe.json"
    write(assembly, raw)
    case = request(req(role="passive_peak", register_id=None))
    pins = anchors(case, table(tmp_path, observed(kind="passive_peak", register_id=None)))
    result = build(case, pins, bindings=[("A", "x", assembly, "nominal")])
    mark, = result["marks"]
    assert mark["slides"] == [] and mark["deployed_length_mm"] == 600
    assert mark["pieces"][0]["stock_length_mm"] == 630
    text = workshop.render_workshop(result)
    assert "Témoin de faisabilité" in text and "sans coulisse" in text
    assert "70 Hz" not in text and "fréquences jouées non établies" in text
    with pytest.raises(workshop.MarksError, match="incompatible"):
        build(case, pins, bindings=LINKS[:1])
    case["design"] = "adjustable"
    with pytest.raises(workshop.MarksError, match="incompatible"):
        build(case, anchors(case, *pins["sources"]), bindings=[("A", "x", assembly, "nominal")])


def test_kit_tied_discrete_choices_keep_candidates_and_scenarios_separate(tmp_path):
    case = request(req(), candidates=["A", "B"], configs=["x", "y"], scenarios=["s", "t"], design="kit")
    pins = anchors(case, *(source(tmp_path, c, 70 if (s == "s") == (c == "x") else 71,
                                  candidate=cid, scenario=s)
                           for cid in "AB" for s in "st" for c in "xy"))
    other = [("B", "x", ASSEMBLY, "short"), ("B", "y", ASSEMBLY, "long")]
    options = dict(bindings=LINKS + other, preferences=[(0, "bas", "pitch")])
    result = build(case, pins, **options)
    text = workshop.render_workshop(result)
    assert "candidats ex æquo : A, B" in text and "réglage par scénario" in text
    a, b = text.split("Candidat B :")
    assert a.index("Scénario s") < a.index("long : 730") < a.index("Scénario t") < a.index("short : 530")
    assert b.index("Scénario s") < b.index("short : 530") < b.index("Scénario t") < b.index("long : 730")
    case["quantifier"] = "shared"
    common = build(case, anchors(case, *pins["sources"]), **options)
    text = workshop.render_workshop(common)
    assert "4 solutions en tête ex æquo" in text and "Premier exemple" in text
    assert "bas → y" not in text and text.count("bas → x") == 4


def test_provisional_and_no_witness_are_not_recommendations(tmp_path):
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 71), source(tmp_path, "y", 70))
    result = build(case, pins, preferences=[(0, "bas", "pitch")], budget=1)
    text = workshop.render_workshop(result)
    assert "Choix provisoire" in text and "budget épuisé" in text
    assert "Recommandation" not in text
    pins = anchors(case, source(tmp_path, "x", 73), source(tmp_path, "y", 76))
    text = workshop.render_workshop(build(case, pins, bindings=LINKS))
    assert "Aucun témoin complet" in text and "déployés" not in text and "→" not in text


def test_saved_bindings_pin_request_proofs_bytes_and_regenerated_profile(duo, tmp_path):
    assembly = tmp_path / "source.json"
    assembly.write_bytes(ASSEMBLY.read_bytes())
    path = tmp_path / "liens"
    build(*duo, bindings=[("A", "x", assembly, "short")], save_marks=path)
    doc = json.loads(path.read_text())
    assert doc["bindings"][0]["assembly_path"] == assembly.name
    case, pins = duo
    changed = dict(case, quantifier="per_scenario")
    with pytest.raises(workshop.MarksError, match="demande"):
        build(changed, anchors(changed, *pins["sources"]), marks=path)
    with pytest.raises(workshop.MarksError, match="preuves"):
        build(case, anchors(case, *reversed(pins["sources"])), marks=path)
    assembly.write_bytes(assembly.read_bytes() + b"\n")
    with pytest.raises(workshop.MarksError, match="modifié"):
        build(*duo, marks=path)
    assembly.write_bytes(ASSEMBLY.read_bytes())
    forged = deepcopy(doc)
    forged["bindings"][0]["configuration_id"] = "long"
    write(path, forged)
    with pytest.raises(workshop.MarksError, match="empreinte"):
        build(*duo, marks=path)
    for field in ("profile_sha256", "assembly_sha256", "deployed_length_mm"):
        forged = deepcopy(doc)
        del forged["document_sha256"]
        forged["bindings"][0][field] = "0"*64
        forged["document_sha256"] = digest(forged)
        write(path, forged)
        with pytest.raises(workshop.MarksError):
            build(*duo, marks=path)
    for raw in (b'{"schema":"one","schema":"two"}', b'{"a":NaN}', b" "*1024**2 + b"{}"):
        path.write_bytes(raw)
        with pytest.raises(workshop.MarksError):
            build(*duo, marks=path)


def test_refuse_conflicts_unknown_links_and_unsafe_paths(duo, tmp_path):
    copy = tmp_path / "copy.json"
    copy.write_bytes(ASSEMBLY.read_bytes())
    bad = [LINKS*2, LINKS*33, [LINKS[0], ("A", "y", ASSEMBLY, "long")],
           [LINKS[0], ("A", "y", copy, "short")], [("A", "u", copy, "short")],
           [("B", "x", copy, "short")], [("A", "x", copy, "unknown")]]
    new = tmp_path / "nouveau"
    for bindings in bad:
        with pytest.raises(workshop.MarksError):
            build(*duo, bindings=bindings, save_marks=new)
        assert not new.exists()
    for conflict in (dict(marks=copy, bindings=LINKS), dict(marks=copy, save_marks=new),
                     dict(save_marks=new), dict(bindings=LINKS, save_marks=copy),
                     dict(bindings=LINKS, save_marks=tmp_path/"absent"/"liens")):
        with pytest.raises(workshop.MarksError):
            build(*duo, **conflict)
    assert not (tmp_path/"absent").exists() and copy.read_bytes() == ASSEMBLY.read_bytes()
    try:
        (tmp_path/"dangling").symlink_to(new)
        (tmp_path/"alias").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("création de lien indisponible sur ce système")
    for path in (tmp_path/"dangling", tmp_path/"alias"/"nouveau"):
        with pytest.raises(workshop.MarksError, match="symboliques"):
            build(*duo, bindings=LINKS, save_marks=path)
    assert not new.exists()


def test_cli_no_partial_output_or_file_on_bad_geometry_quota_or_evidence(duo, tmp_path, capsys, monkeypatch):
    args = arguments(tmp_path, *duo)
    path, bad = tmp_path / "liens", tmp_path / "privé.yaml"
    bad.write_text("x: [")
    bind = ["--bind", "A", "x", str(ASSEMBLY), "long", "--save-marks", str(path)]
    with pytest.raises(SystemExit) as repeated:
        sheet.main([*args, *bind, "--workshop", "--workshop"])
    assert repeated.value.code == 2 and not capsys.readouterr().out and not path.exists()
    for extra in (["--bind", "A", "x", str(bad), "short", "--save-marks", str(path)],
                  [*bind, "--marks", str(bad)]):
        assert sheet.main([*args, *extra]) == 2
        out, err = capsys.readouterr()
        assert not out and err and str(tmp_path) not in err and not path.exists()
    before = len(sheet.evidence["encode"](sheet.build_sheet(*duo, slots=["bas", "haut"], reuse_sources=True)))
    with monkeypatch.context() as patch:
        patch.setattr(sheet.cart, "_OUTPUT", before + 50)
        assert sheet.main([*args, *bind]) == 2
        assert not capsys.readouterr().out and not path.exists()
    write(Path(duo[1]["sources"][0]["path"]), b"changed")
    assert sheet.main([*args, *bind]) == 3
    out, err = capsys.readouterr()
    assert "Lecture refusée" in err and not out and str(tmp_path) not in err and not path.exists()


def test_several_toots_label_missing_values_and_do_not_merge_same_observation(tmp_path):
    first = req("premier", target=175, register_id="toot", window_or_path_id="t")
    second = dict(first, requirement_id="second", target=300, window_or_path_id="u", hard=False)
    case = request(req(), first, second)
    archive = source(tmp_path, "x", 70, high=175)
    text = workshop.render_workshop(build(case, anchors(case, archive)))
    assert "toot (premier) 175 Hz" in text and "toot (second) non établi" in text
    second["window_or_path_id"] = "t"
    result = build(case, anchors(case, archive))
    slots = result["sheet"]["candidates"][0]["groups"][0]["examples"][0]["scenarios"][0]["slots"]
    _, a, b = slots[0]["rows"]
    assert a["selected"]["observation"] == b["selected"]["observation"]
    text = workshop.render_workshop(result)
    assert "toot (premier) 175 Hz · toot (second) 175 Hz (hors cible)" in text
