"""Exercise the path from an optimizer design through native R43 assembly files."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from didgeridoo_optimizer.geometry.profile_waists import profile_waists
from didgeridoo_optimizer.pipeline.assembly_path import load_inputs
from tools.prepare_profile_assembly import prepare


EXAMPLES = Path(__file__).resolve().parents[2] / "project_specs/examples"
KIT = EXAMPLES / "profile_assembly/kit.yaml"
CONFIG = EXAMPLES / "assembly_path/config.yaml"
REQUEST = KIT.with_name("request.yaml")
TOOTS = KIT.with_name("toots.yaml")


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def example(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture
def result(tmp_path):
    segments = []
    inlet = 3.8
    for kind, length, outlet in (
        ("cylinder", 10, 3.8), ("cone", 29.3, 3.4), ("cylinder", 5, 3.4),
        ("cone", 20.7, 4.6), ("cone", 29.8, 3.3), ("cylinder", 8, 3.3),
        ("cone", 17.2, 5), ("flare_conical", 30, 7),
    ):
        segments.append(dict(kind=kind, length_cm=length, d_in_cm=inlet, d_out_cm=outlet,
                             material_id="pvc_pressure", profile_params={}))
        inlet = outlet
    return save(tmp_path / "best_design_result.json",
                dict(valid=True, errors=[], design_id="x", design=dict(id="x", segments=segments),
                     genome={"ignored": True}, analysis_design={"segments": []}))


def preflight(root):
    return load_inputs(CONFIG, root / "assembly.json", root / "request.json")[0]


def test_both_marks_apply_to_both_bells_and_one_linked_body(result, tmp_path):
    target = tmp_path / "nominal"
    original = result.read_bytes()
    out = prepare(result, KIT, CONFIG, REQUEST, target)
    assert out == read(target / "preparation.json")
    assert out["ok"] and not out["search_executed"] and not out["unsupported"]
    assert out["degrees_of_freedom"] == 4 and out["derived_count"] == 1
    assert out["omitted_bell"]["kind"] == "flare_conical"
    assert out["body_pieces"] == ["body_1"]
    assert len({c["profile_sha256"] for c in out["nominal"]}) == 4
    assert len(out["nominal_paths"]) == 2
    assert result.read_bytes() == original
    contract = preflight(target)
    changed = {"position_courte": .02, "position_longue": .10,
               "body_waist_1_left": .30, "body_waist_2_diameter": .036}
    assembly = contract.generate([changed[v["id"]] for v in contract.variables], contract.catalogue[0])
    bodies = []
    for cid in assembly.configurations:
        short = cid.startswith("court")
        compact = cid.endswith("compact")
        state = assembly.generate(cid)
        assert state["deployed_length_m"] == pytest.approx(
            1.2 + .20 + (.02 if short else .10) + (.20 if compact else .30))
        assert state["positions"][0]["overlap_m"] == pytest.approx(.14 if short else .06)
        assert {item["piece_id"] for item in state["bom"]} == {"inner", "outer", "body_1", "compact", "large"}
        assert set(assembly.component_ids(cid)) == {"inner", "outer", "body_1", "compact" if compact else "large"}
        segments = state["design"].as_dict()["segments"]
        assert segments[-1]["d_out_cm"] == (7 if compact else 8.6)
        body = segments[:7]
        assert sum(s["length_cm"] for s in body) == pytest.approx(120.)
        assert [x["diameter_cm"] for x in profile_waists(body)] == [3.4, 3.6]
        assert [x["start_cm"] for x in profile_waists(body)] == pytest.approx([40, 94.8])
        assert [x["width_cm"] for x in profile_waists(body)] == [5, 8]
        bodies.append(body)
    assert bodies == [bodies[0]] * 4


def test_toot_targets_never_become_passive_modes(result, tmp_path):
    folder = tmp_path / "toots"
    out = prepare(result, KIT, CONFIG, REQUEST, folder, TOOTS)
    assert set(out["unsupported_hard"]) == {"court_compact:toot_aigu", "long_large:toot_premier"}
    assert len(out["unsupported"]) == 3
    assert all(c["reason"] for c in out["unsupported"])
    contract = preflight(folder)
    by_id = {c["id"]: c for c in contract.criteria}
    assert len(by_id) == 7
    assert by_id["court_compact:toot_aigu"]["target_si"] == pytest.approx(146.83238)
    assert by_id["long_large:toot_second"]["target_si"] == 210
    assert by_id["long_large:toot_second"]["role"] == "observe"
    assert all(c["level"] == "played" and c["observable"] == "played_frequency"
               for key, c in by_id.items() if ":toot_" in key)
    assert all(c["role"] == "hard" and not c["unsupported_reason"]
               for key, c in by_id.items() if key.endswith("premier_pic"))


def test_also_accept_fixed_profile_with_native_request_and_keep_original_bell(result, tmp_path):
    kit = dict(schema_version="dcalc.profile_kit.v1", id="fixed", pieces={},
               blocks=[dict(kind="profile", include_bell=True)], configurations=dict(only={}))
    targets = example(REQUEST)
    local = dict(targets["template"], criteria=targets["targets"]["court_compact"])
    request = dict(schema_version="dcalc.assembly_request.v1", variables=[], budgets=targets["budgets"],
                   projections=[dict(id="single", configuration="only", request=local)])
    folder = tmp_path / "fixed"
    plan = prepare(result, save(tmp_path / "fixed.json", kit), CONFIG,
                   save(tmp_path / "native.json", request), folder)
    assert plan["omitted_bell"] is None and plan["degrees_of_freedom"] == 0
    assert plan["nominal"][0]["deployed_length_m"] == 1.5
    assert read(folder / "request.json") == request
    contract = preflight(folder)
    new = contract.generate([], contract.catalogue[0]).generate("only")["design"].as_dict()
    for before, after in zip(read(result)["design"]["segments"], new["segments"], strict=True):
        assert before.items() <= after.items()


@pytest.mark.parametrize("kind", ["catalogue", "derived", "variables"])
def test_locked_body_field_cannot_be_overwritten(result, tmp_path, kind):
    req = example(REQUEST)
    length = "pieces.body_1.segments.body_s1.length"
    if kind == "catalogue":
        req[kind] = [dict(id="bad", values={length: dict(value=11, unit="cm")})]
    elif kind == "derived":
        req[kind] = [dict(id="bad", field=length, unit="cm", bounds=[8, 12],
                          expression=dict(constant=dict(value=10, unit="cm")))]
    else:
        req[kind].append(dict(id="bad", fields=[length], unit="cm", bounds=[8, 12]))
    with pytest.raises(ValueError, match="waists"):
        prepare(result, KIT, CONFIG, save(tmp_path / "req.json", req), tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("case", ["invalid", "error", "id", "mesh", "no_design", "material", "bell"])
def test_refuse_unsuitable_source_even_with_replacement_bell(result, tmp_path, case):
    data = read(result)
    if case == "invalid":
        data["valid"] = False
    elif case == "error":
        data["errors"] = ["geometry"]
    elif case == "id":
        data["design_id"] = "other"
    elif case == "mesh":
        data["design"]["metadata"] = {"is_discretized": True}
    elif case == "no_design":
        data.pop("design")
    elif case == "material":
        data["design"]["segments"][-1]["material_id"] = "absent"
    else:
        data["design"]["segments"][-1]["profile_params"]["unknown"] = 0
    with pytest.raises(ValueError):
        prepare(save(result, data), KIT, CONFIG, REQUEST, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("case", ["missing", "extra", "duplicated", "include", "uncovered", "no_slot",
                                  "typo", "reserved", "bad_role", "empty", "overlap"])
def test_failed_preflight_creates_no_final_folder(result, tmp_path, case):
    kit, req, toots = example(KIT), example(REQUEST), example(TOOTS)
    if case == "missing":
        del req["targets"]["court_compact"]
    elif case == "extra":
        toots["unknown"] = toots["court_compact"]
    elif case == "duplicated":
        kit["blocks"].append(kit["blocks"][0])
    elif case == "include":
        kit["blocks"][0].pop("include_bell")
    elif case == "uncovered":
        kit["configurations"]["court_large"]["mount"]["outlet"] = "compact"
    elif case == "no_slot":
        kit["blocks"].pop(0)
    elif case == "typo":
        kit["blocks"][0]["include_bal"] = True
    elif case == "reserved":
        kit["pieces"]["body_1"] = kit["pieces"]["compact"]
    elif case == "bad_role":
        toots["long_large"][0]["role"] = "silent"
    elif case == "empty":
        toots = {}
    elif case == "overlap":
        kit["blocks"][1]["min_overlap"]["value"] = 8
    with pytest.raises(ValueError):
        prepare(result, save(tmp_path / "kit.json", kit), CONFIG,
                save(tmp_path / "req.json", req), tmp_path / "out", save(tmp_path / "toots.json", toots))
    assert not (tmp_path / "out").exists()


def test_native_catalogue_checks_every_body_option_with_each_stock_choice(result, tmp_path):
    kit, req = example(KIT), example(REQUEST)
    kit["blocks"][0]["waists"] = [dict(index=1, start_choices_cm=[30, 39.3, 45]),
                                   dict(index=2, diameter_choices_mm=[31, 37])]
    req["catalogue"] = [
        dict(id="original", values={}),
        dict(id="longer", values={"pieces.large.segments.horn.length": dict(value=32, unit="cm")}),
    ]
    req["budgets"]["candidates"] = 12
    folder = tmp_path / "job"
    out = prepare(result, save(tmp_path / "kit.json", kit), CONFIG, save(tmp_path / "req.json", req), folder)
    assert out["candidate_budget"] == len(out["alternatives"]) == 12
    contract = preflight(folder)
    assert len(contract.variables) == 2 and not contract.derived
    distinct = set()
    for entry in contract.catalogue:
        assembly = contract.generate(contract.initial, entry)
        for cid in assembly.configurations:
            state = assembly.generate(cid)
            parts = state["design"].segments
            a, b = profile_waists(parts[:7])
            assert state["spans"][6]["end_m"] == 1.2
            assert a["width_cm"] == 5 and b["width_cm"] == 8
            if cid == "court_large":
                distinct.add((a["start_cm"], b["diameter_cm"], parts[-1].length_cm))
            if cid.endswith("compact"):
                assert parts[-1].length_cm == 20
    assert distinct == {(x, d, length) for x in (30, 39.3, 45)
                        for d in (3.1, 3.7) for length in (30, 32)}


@pytest.mark.parametrize("spec", [
    dict(start_choices_cm=[20, 20]), dict(start_choices_cm=[]), dict(start_choices_cm=[None]),
    dict(start_choices_cm=[10]), dict(start_choices_cm=[60]), dict(diameter_choices_mm=[38]),
    dict(diameter_choices_mm=[False]), dict(start_choices_cm=[35], start_cm=[25, 45]),
    dict(diameter_choices_mm=[32], diameter_mm=[31, 35]),
    dict(start_choices_cm=list(range(25, 35)), diameter_choices_mm=[31, 32, 33, 34]),
])
def test_bad_finite_choices_are_never_clamped_or_truncated(result, tmp_path, spec):
    kit = example(KIT)
    kit["blocks"][0]["waists"] = [dict(spec, index=1)]
    with pytest.raises(ValueError):
        prepare(result, save(tmp_path / "kit.json", kit), CONFIG, REQUEST, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("frequency", [0, -10])
def test_played_frequency_must_be_positive_even_when_unsupported(result, tmp_path, frequency):
    toots = example(TOOTS)
    toots["long_large"][0]["target"]["value"] = frequency
    with pytest.raises(ValueError, match="toot.target"):
        prepare(result, KIT, CONFIG, REQUEST, tmp_path / "out", save(tmp_path / "notes.json", toots))
    assert not (tmp_path / "out").exists()


def test_cli_refuses_existing_destination(result, tmp_path):
    output = tmp_path / "kit files"
    args = [sys.executable, "-B", "-m", "tools.prepare_profile_assembly",
            "--result", str(result), "--kit", str(KIT), "--config", str(CONFIG),
            "--request", str(REQUEST), "--output-dir", str(output)]
    first = subprocess.run(args, cwd=EXAMPLES.parents[1], capture_output=True, timeout=30)
    assert first.returncode == 0 and json.loads(first.stdout) == read(output / "preparation.json")
    snapshot = {p.name: p.read_bytes() for p in output.iterdir()}
    again = subprocess.run(args + ["--toots", str(TOOTS)], cwd=EXAMPLES.parents[1],
                           capture_output=True, timeout=30)
    assert again.returncode == 2 and not json.loads(again.stderr)["ok"]
    assert snapshot == {p.name: p.read_bytes() for p in output.iterdir()}


def test_native_report_marks_played_obligations_unresolved_even_with_passive_fit(result, tmp_path):
    # Explicitly lock all dimensions for one real static calculation.
    from didgeridoo_optimizer.pipeline.assembly_path import run
    from didgeridoo_optimizer.reporting.assembly_path import read_result

    kit, req = example(KIT), example(REQUEST)
    kit["blocks"][0].pop("waists")
    req["variables"] = []
    for criteria in req["targets"].values():
        criteria[0]["tolerance"]["value"] = 1
    job, out = tmp_path / "prepared", tmp_path / "calculation"
    prepare(result, save(tmp_path / "kit.json", kit), CONFIG,
            save(tmp_path / "req.json", req), job, TOOTS)
    response = run(CONFIG, job / "assembly.json", job / "request.json", out)
    assert response["ok"] and not response["hard_conforming"]
    r = read_result(out, preflight(job))["result"]
    assert not r["request_fully_covered"] and r["status"] == "not_fully_covered"
    passive = [c for c in r["best"]["criteria"] if c["observable"] == "resonance_frequency"]
    assert len(passive) == 4 and all(c["status"] == "satisfied" for c in passive)
    report = (out / "report.txt").read_text(encoding="utf-8")
    assert "court_compact · outlet = compact · longueur 163.000 cm" in report
    assert "long_large · outlet = large · longueur 179.000 cm" in report
    assert report.count("exposition 30.000 mm") == 2
    assert "toot_aigu · played_frequency · hard · unsupported" in report
