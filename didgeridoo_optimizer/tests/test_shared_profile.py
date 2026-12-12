"""Shared-body dimensions survive native assembly generation in every position."""
from fractions import Fraction
from itertools import product
from pathlib import Path

import pytest
import yaml

from didgeridoo_optimizer.geometry.assemblies import Assembly, set_field
from didgeridoo_optimizer.geometry.profile_waists import profile_waists
from didgeridoo_optimizer.geometry.shared_profile import shared_profile
from didgeridoo_optimizer.optimization.assembly_contract import AssemblyContract
from didgeridoo_optimizer.pipeline.fixed_design import load_analysis_context


EXAMPLE = Path(__file__).resolve().parents[2] / "project_specs/examples/assembly_path"


def _parts():
    def section(kind, length, inlet, outlet, material="pvc_pressure", **params):
        return dict(kind=kind, length_cm=length, d_in_cm=inlet, d_out_cm=outlet,
                    material_id=material, profile_params=params)

    return [
        section("cylinder", 10, 3.8, 3.8),
        section("cone", 29.3, 3.8, 3.3),
        section("cone", 25.7, 3.3, 4.6),
        section("cone", 29.8, 4.6, 3.3),
        section("cylinder", 3, 3.3, 3.3, "bamboo_raw"),
        section("cylinder", 5, 3.3, 3.3, "bamboo_raw"),
        section("cone", 17.2, 3.3, 5),
        section("flare_powerlaw", 30, 5, 7, power=2.25),
    ]


def _contract(body, *, telescope):
    context = load_analysis_context(EXAMPLE / "config.yaml")
    raw = yaml.safe_load((EXAMPLE / "assembly.yaml").read_text())
    request = yaml.safe_load((EXAMPLE / "request.yaml").read_text())
    if telescope:
        del raw["pieces"]["prefix"]
        raw["blocks"] = body["blocks"] + raw["blocks"][1:]
    else:
        raw = dict(schema_version="dcalc.assembly.v1", id="fixed", pieces={},
                   blocks=body["blocks"], configurations={"short": {}})
        request["projections"] = request["projections"][:1]
    raw["pieces"].update(body["pieces"])
    request.pop("catalogue")
    request.update(variables=body["variables"], derived=body["derived"])
    assembly = Assembly(raw, context["material_db"], context["config"])
    return AssemblyContract(request, assembly, context)


def test_locked_fixed_profile_preserves_native_sections_material_runs_and_bell():
    parts = _parts()
    body = shared_profile(parts, include_bell=True, waists=[])
    assert body["omitted_bell"] is None
    assert body["variables"] == body["derived"] == []
    assert [b["piece"] for b in body["blocks"]] == ["body_1", "body_2", "body_3"]
    assert [len(p["segments"]) for p in body["pieces"].values()] == [4, 2, 2]
    contract = _contract(body, telescope=False)
    result = contract.generate([], contract.catalogue[0]).generate("short")
    assert result["deployed_length_m"] == 1.5
    assert [p["segment_id"] for p in result["spans"]] == [f"body_s{i}" for i in range(1, 9)]
    for segment, expected in zip(result["design"].segments, parts, strict=True):
        assert {k: getattr(segment, k) for k in expected} == expected
    body["pieces"]["body_3"]["segments"][-1]["profile_params"]["power"] = 3
    assert parts[-1]["profile_params"]["power"] == 2.25


def test_two_minima_share_fields_across_materials_and_positions():
    # The two minima have the same initial diameter but distinct freedoms.
    specs = [dict(index=2, diameter_mm=[31, 37], start_cm=[80, 105]),
             dict(index=1, diameter_mm=[30, 36], start_cm=[25, 45])]
    parts = _parts()
    body = shared_profile(parts, include_bell=False, waists=specs)
    assert parts == _parts()
    assert body["omitted_bell"] == parts[-1]
    assert body == shared_profile(parts, include_bell=False, waists=specs[::-1])
    first, second = body["waists"]
    assert [first["index"], second["index"]] == [1, 2]
    assert first["width_cm"] == 0 and second["width_cm"] == 8
    assert len(first["fields"]) == 2
    assert second["fields"] == [
        "pieces.body_1.segments.body_s4.diameter_out",
        "pieces.body_2.segments.body_s5.diameter_in",
        "pieces.body_2.segments.body_s5.diameter_out",
        "pieces.body_2.segments.body_s6.diameter_in",
        "pieces.body_2.segments.body_s6.diameter_out",
        "pieces.body_3.segments.body_s7.diameter_in",
    ]
    assert [v["bounds"] for v in body["variables"]] == [[30, 36], [15, 35], [31, 37], [15, 40]]
    assert [v["bounds"] for v in body["derived"]] == [[20, 40], [7, 32]]
    contract = _contract(body, telescope=True)
    assert contract.initial == [.033, .293, .033, .298]
    assert contract.plan()["degrees_of_freedom"] == 4
    for d1, x1, d2, x2 in product([30, 36], [25, 45], [31, 37], [80, 105]):
        values = [d1 / 1000, (x1 - 10) / 100, d2 / 1000, (x2 - 65) / 100]
        assembly = contract.generate(values, contract.catalogue[0])
        for cid in ("short", "long"):
            generated = assembly.generate(cid)
            assert generated["spans"][6]["end_m"] == 1.2
            segments = generated["design"].segments[:7]
            assert [s.material_id for s in segments] == [s["material_id"] for s in parts[:-1]]
            minima = profile_waists(segments)
            assert [(s["diameter_cm"], s["start_cm"], s["width_cm"]) for s in minima] == [
                (d1 / 10, x1, 0), (d2 / 10, x2, 8)]
    for field in [second["fields"][2], second["right_length_field"], "pieces.body_2.segments.body_s5.length"]:
        forged = assembly.raw
        set_field(forged, field, .032)
        with pytest.raises(ValueError):
            contract.check_locks(forged)


def test_terminal_flare_only_reopens_a_waist_when_kept():
    parts = _parts()[:6] + [dict(_parts()[-1], d_in_cm=3.3)]
    selected = [dict(index=2, diameter_mm=[32, 34])]
    kept = shared_profile(parts, include_bell=True, waists=selected)
    assert kept["variables"][0]["fields"][-1].endswith("body_s7.diameter_in")
    assert len(kept["variables"]) == 1 and not kept["derived"]
    assembly = _contract(kept, telescope=False)
    result = assembly.generate([.032], assembly.catalogue[0]).generate("short")
    assert result["design"].segments[-1].d_in_cm == 3.2
    without = shared_profile(parts, include_bell=False, waists=[])
    assert len(without["waists"]) == 1
    assert without["omitted_bell"] == parts[-1]
    without["omitted_bell"]["profile_params"]["power"] = 3
    assert parts[-1]["profile_params"]["power"] == 2.25
    with pytest.raises(ValueError):
        shared_profile(parts, include_bell=False, waists=selected)


def test_no_bell_means_no_trimming_and_unlisted_dimensions_stay_locked():
    parts = _parts()[:-1]
    spec = [dict(index=2, start_cm=[94.2, 95.1])]
    body = shared_profile(parts, include_bell=False, waists=spec)
    assert body == shared_profile(parts, include_bell=True, waists=spec)
    assert body["omitted_bell"] is None
    assert body["variables"] == [dict(id="body_waist_2_left",
        fields=[body["waists"][1]["left_length_field"]], bounds=[29.2, 30.1], unit="cm")]
    assert body["derived"][0]["bounds"] == [16.9, 17.8]


@pytest.mark.parametrize("waists", [
    None, {}, [None], [{}], [{"index": 1}], [{"index": 1, "length_cm": [1, 10]}],
    [dict(index=1, start_cm=[20, 40]), dict(index=1, diameter_mm=[30, 34])],
    *[[dict(index=i, diameter_mm=[30, 34])] for i in (0, 3, True, 1., "1")],
    *[[dict(index=1, diameter_mm=values)] for values in (
        33, [30], [30, 31, 32], [True, 34], [float("nan"), 34], [30, float("inf")],
        ["30", 34], [0, 34], [33, 33], [34, 30], [34, 35], [30, 38])],
    [dict(index=2, diameter_mm=[32, 46])],
    *[[dict(index=2, start_cm=values)] for values in (
        [65, 99], [70, 112], [99, 100], [92, 94.79999999999998])],
])
def test_bad_freedoms_are_never_clamped_or_dropped(waists):
    with pytest.raises(ValueError):
        shared_profile(_parts(), include_bell=False, waists=waists)


@pytest.mark.parametrize("change", [
    {"d_in_cm": 4.9}, {"kind": "branch"}, {"material_id": "bad.id"},
    {"profile_params": {"power": .01}}, {"length_cm": False}, {"position_end_cm": 23},
])
def test_even_an_omitted_bell_is_validated(change):
    parts = _parts()
    parts[-1].update(change)
    with pytest.raises(ValueError):
        shared_profile(parts, include_bell=False, waists=[])


@pytest.mark.parametrize("parts", [None, [{}], [], [_parts()[-1]], [object()]])
def test_missing_physical_body(parts):
    with pytest.raises(ValueError):
        shared_profile(parts, include_bell=False, waists=[])


def test_no_implicit_bell_policy_or_rounding_of_unrepresentable_bound():
    with pytest.raises(ValueError):
        shared_profile(_parts(), include_bell=1, waists=[])
    parts = _parts()
    parts[0]["length_cm"] = .0000000000000001
    with pytest.raises(ValueError, match="exactement"):
        shared_profile(parts, include_bell=False, waists=[dict(index=1, start_cm=[20, 40])])


def test_unrepresentable_si_endpoint_is_rejected_before_search():
    with pytest.raises(ValueError, match="mètres"):
        shared_profile(_parts(), include_bell=False,
                       waists=[dict(index=1, diameter_mm=[1e-323, 34])])


def test_native_exact_affine_guard_is_preserved_between_valid_endpoints():
    body = shared_profile(_parts(), include_bell=False,
                          waists=[dict(index=2, start_cm=[80, 105])])
    contract = _contract(body, telescope=False)
    # The generated piece has 0.47 m for its two slopes. Check an interior
    # value whose exact complement cannot be stored as a float in m, cm or mm.
    point = 0.19181544886283164
    complement = Fraction("0.47") - Fraction(str(point))
    assert all(Fraction(str(float(complement * n))) != complement * n for n in (1, 100, 1000))
    with pytest.raises(ValueError, match="non représentable"):
        contract.generate([point], contract.catalogue[0])
