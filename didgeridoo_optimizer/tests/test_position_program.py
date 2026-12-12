"""Relecture intégrale des choix, sans rejouer une acquisition acoustique."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools import position_marks, position_program as program, position_sheet as sheet
from tools.configuration_evidence import digest
from .test_configuration_evidence import anchors, ratio, req, write
from .test_position_marks import ASSEMBLY, ROOT
from .test_position_search import arguments, pair
from .test_position_targets import source


@pytest.fixture
def setup(tmp_path):
    case = pair(req(), ratio("appel", 0))
    case["quantifier"] = "shared"
    pins = anchors(case, source(tmp_path, "x", 70, high=175), source(tmp_path, "y", 74, high=185))
    args = [*arguments(tmp_path, case, pins), "--target", "haut", "pitch", "Ré2", "1Hz",
            "--a4-hz", "440", "--lock", "haut", "y", "--budget", "1",
            "--interval", "pas", "bas", "haut", "appel", "37/35", "1c", "hard",
            "--prefer", "0", "bas", "appel", "--prefer-interval", "4", "pas"]
    return args, tmp_path / "concert du soir.json"


def call(capsys, argv):
    assert sheet.main(argv) == 0
    stdout, stderr = capsys.readouterr()
    assert not stderr
    return stdout


def test_complete_program_json_text_summary_and_stdlib_parity(setup, capsys, tmp_path):
    args, path = setup
    original = call(capsys, args)
    canonical = call(capsys, [*args, "--json"])
    first = call(capsys, [*args, "--save-program", str(path)])
    assert first == original
    cmd = ["--program", str(path)]
    assert call(capsys, [*cmd, "--text"]) == original
    assert call(capsys, [*cmd, "--json"]) == canonical
    doc = json.loads(path.read_bytes())
    assert doc["schema"] == "dcalc.position_program.v1"
    assert doc["pins"]["report_sha256"] == digest(json.loads(canonical))
    assert doc["options"]["targets"] == [["haut", "pitch", "Ré2", "1Hz"]]
    assert doc["options"]["budget"] == 1 and doc["options"]["reuse_sources"] is True
    assert "observations" not in doc and "sheet" not in doc and "report" not in doc
    assert str(tmp_path) not in path.read_text()
    summary = call(capsys, ["--summary", *cmd])
    assert "réglage commun" in summary and "position verrouillée : y" in summary
    assert "Ré2" in summary and "440 Hz" in summary and "37/35" in summary
    assert "bas → haut (appel)" in summary and "toot / bourdon" in summary
    assert summary.index("rang 0") < summary.index("rang 4") < summary.index("bas → x")
    assert str(tmp_path) not in summary and doc["pins"]["report_sha256"] not in summary
    child = subprocess.check_output([sys.executable, "-B", "-S", "-m", "tools.position_sheet",
                                     "--program=" + str(path), "--json"], cwd=ROOT, timeout=5)
    assert json.loads(child) == json.loads(canonical)


@pytest.mark.parametrize("original_marks", [False, True])
def test_workshop_paths_relative_to_program_and_one_admission(
        setup, tmp_path, original_marks, monkeypatch, capsys):
    args, path = setup
    folder = tmp_path / "réglages"
    folder.mkdir()
    path = folder / path.name
    assembly = tmp_path / "coulisse.json"
    assembly.write_bytes(ASSEMBLY.read_bytes())
    binds = ["--bind", "A", "x", str(assembly), "long"]
    links = folder / "liens"
    direct = call(capsys, [*args, *binds, "--save-marks", str(links)])
    extra = ["--marks", str(links)] if original_marks else binds
    first = call(capsys, [*args, *extra, "--save-program", str(path), "--json"])
    doc = json.loads(path.read_bytes())
    if original_marks:
        assert doc["marks"] == links.name
    else:
        assert Path(doc["bindings"][0][2]) == Path("..") / assembly.name
    assert "deployed_length_mm" not in path.read_text()
    before = path.read_bytes()
    monkeypatch.chdir(folder)
    calls = []
    evaluate = sheet.comparison.evaluate

    def track(*inputs):
        calls.append(True)
        return evaluate(*inputs)

    monkeypatch.setattr(sheet.comparison, "evaluate", track)
    result = program.open_program(path.name)
    assert result == json.loads(first)
    assert program.render_program(result) == direct.rstrip("\n")
    summary = program.render_summary(result)
    assert "1 sur 2" in summary and "730 mm" in summary and "repères non renseignés" in summary
    assert summary.index("37/35") < summary.index("730 mm")
    assert "commande initiale" in summary and "nouveau fichier" in summary
    assert calls == [True] and path.read_bytes() == before
    if original_marks:
        links.write_bytes(links.read_bytes() + b"\n")
    else:
        assembly.write_bytes(assembly.read_bytes() + b"\n")
    assert sheet.main(["--program", path.name]) == 2
    stdout, stderr = capsys.readouterr()
    assert not stdout and str(tmp_path) not in stderr
    assert "modifi" in stderr or "résultat différent" in stderr


def test_save_api_per_scenario_without_recommendation_or_cotes(setup, tmp_path):
    args, path = setup
    case = pair(req())
    pins = anchors(case, source(tmp_path, "x", 70), source(tmp_path, "y", 71))
    arguments(tmp_path, case, pins)
    options = dict(slots=["bas", "haut"], reuse_sources=True, workshop=True)
    before = deepcopy(options)
    result = program.save_program(path, args[1], args[3], **options)
    assert options == before and program.open_program(path) == result
    assert result == position_marks.build_workshop(case, pins, slots=["bas", "haut"], reuse_sources=True)
    summary = program.render_summary(result)
    assert "réglage par scénario" in summary and "Aucune préférence" in summary
    assert "Aucun lien" in summary and "Recommandation" not in summary
    assert json.loads(path.read_bytes())["options"]["budget"] == sheet.search._DEFAULT


def test_infeasible_program_keeps_goals_before_verdict(setup, capsys):
    args, path = setup
    args[args.index("Ré2")] = "Ré5"
    call(capsys, [*args, "--save-program", str(path)])
    summary = call(capsys, ["--program", str(path), "--summary"])
    assert summary.index("Ré5") < summary.index("Aucun témoin complet")
    assert "Recommandation" not in summary


def test_pinned_inputs_checked_before_sources_and_missing_evidence_refused(setup, capsys, tmp_path):
    args, path = setup
    call(capsys, [*args, "--save-program", str(path)])
    before = path.read_bytes()
    for arg, key in [("--request", "demande"), ("--anchors", "ancrages")]:
        document = Path(args[args.index(arg) + 1])
        original = document.read_bytes()
        write(document, dict(json.loads(original), modified=True))
        assert sheet.main(["--program", str(path)]) == 2
        out, err = capsys.readouterr()
        assert key in err and not out and str(tmp_path) not in err
        document.write_bytes(original)
    source_path = Path(json.loads(Path(args[3]).read_bytes())["sources"][0]["path"])
    source_path.write_bytes(b"changed")
    assert sheet.main(["--program", str(path), "--summary"]) == 3
    out, err = capsys.readouterr()
    assert not out and "Reprendre" in err and str(tmp_path) not in err
    assert path.read_bytes() == before


def test_help_mentions_quick_opening(capsys):
    with pytest.raises(SystemExit) as exc:
        sheet.main(["--help"])
    assert exc.value.code == 0
    usage = " ".join(capsys.readouterr().out.split())
    assert "--program FICHIER [--summary | --text | --json]" in usage and "--save-program" in usage


def test_reject_conflicts_duplicate_options_and_overwrite(setup, tmp_path, capsys):
    args, path = setup
    new = tmp_path / "new"
    call(capsys, [*args, "--save-program", str(path)])
    before = path.read_bytes()
    cmd = ["--program", str(path)]
    for extra in (cmd, ["--request", "demande"], ["--budget", str(sheet.search._DEFAULT)],
                  ["--reuse-sources"], ["--workshop"], ["--save-marks", str(new)], ["--slot", "haut"],
                  ["--save-program", str(new)], ["--summary", "--json"], ["--summary", "--text"],
                  ["--summary", "--summary"]):
        with pytest.raises(SystemExit) as exc:
            sheet.main([*cmd, *extra])
        assert exc.value.code == 2
        out, err = capsys.readouterr()
        assert not out and "--program FICHIER [--summary | --text | --json]" in err and str(tmp_path) not in err
    for extra in (["--summary"], ["--save-marks", str(new), "--save-program", str(path)]):
        with pytest.raises(SystemExit) as exc:
            sheet.main([*args, *extra])
        assert exc.value.code == 2 and not capsys.readouterr().out
    assert sheet.main([*args, "--save-program", str(path)]) == 2
    assert not capsys.readouterr().out
    assert not new.exists() and path.read_bytes() == before


def test_no_save_on_invalid_inputs_or_formatting_failure(setup, tmp_path, capsys, monkeypatch):
    args, path = setup
    assert sheet.main([*args, "--prefer", "0", "bas", "pitch", "--save-program", str(path)]) == 2
    assert not path.exists() and not capsys.readouterr().out
    with pytest.raises(ValueError):
        program.save_program(path, args[1], args[3], slots=["bas"])
    with pytest.raises(ValueError):
        program.save_program(path, args[1], args[3], slots=["bas"], reuse_sources=True, save_marks=path)
    assert not path.exists()

    def oversized(report):
        sheet.cart._output_size(sheet.cart._OUTPUT)

    monkeypatch.setattr(sheet, "render_sheet", oversized)
    assert sheet.main([*args, "--save-program", str(path), "--json"]) == 2
    assert not path.exists() and not capsys.readouterr().out


def test_strict_program_schema_and_recomputed_digest_are_required(setup, capsys):
    args, path = setup
    call(capsys, [*args, "--save-program", str(path)])
    valid = json.loads(path.read_bytes())
    for field, value in [("schema", "other"), ("workshop", 0), ("command", "anything"),
                         ("options.budget", True), ("options.preferences", [[False, "bas", "appel"]]),
                         ("options.reuse_sources", 1), ("options.argv", []), ("bindings", {}),
                         ("pins.report_sha256", "0"*64), ("pins.extra", "x"), ("pins.anchors_sha256", None),
                         ("pins.marks_sha256", "0"*64), ("request", ["non"])]:
        forged = deepcopy(valid)
        del forged["document_sha256"]
        parent, _, name = field.rpartition(".")
        (forged[parent] if parent else forged)[name] = value
        forged["document_sha256"] = digest(forged)
        write(path, forged)
        assert sheet.main(["--program", str(path)]) == 2, field
        out, err = capsys.readouterr()
        assert not out and err and str(path) not in err
    for raw in (dict(valid, workshop=True), b'{"a":1,"a":2}', b'{"a":NaN}', b" "*1024**2 + b"{}"):
        write(path, raw)
        with pytest.raises(program.ProgramError):
            program.open_program(path)


def test_missing_parent_and_symbolic_paths_never_created_or_followed(setup, tmp_path, capsys):
    args, path = setup
    invalid = tmp_path / "absent" / "non"
    assert sheet.main([*args, "--save-program", str(invalid)]) == 2
    assert not invalid.parent.exists() and not capsys.readouterr().out
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("création de lien indisponible")
    assert sheet.main([*args, "--save-program", str(alias / path.name)]) == 2
    assert not path.exists()
    with pytest.raises(program.ProgramError):
        program.save_program(path, alias / "demande", args[3], slots=["bas"], reuse_sources=True)
    assert not path.exists()
    assert sheet.main([*args, "--save-program", str(path)]) == 0
    with pytest.raises(program.ProgramError):
        program.open_program(alias / path.name)
