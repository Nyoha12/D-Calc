"""Prepare a finite diameter audit of one waist from a selected optimizer result."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

import yaml

from didgeridoo_optimizer.geometry.profile_waists import profile_waists
from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.pipeline.design_input import finite_real
from didgeridoo_optimizer.pipeline.tolerance_audit import SCHEMA, load_inputs


def _write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False, ensure_ascii=False)
        stream.write("\n")


def prepare(result, config, request, waist, diameter_delta_mm, origin, output_dir):
    """Write the selected physical design and a preflighted three-scenario job.

    The caller supplies both the model/criteria request and the amplitude's
    origin. The optimizer's search ranges do not become tolerances.
    """
    destination = Path(output_dir)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Le dossier de destination doit être nouveau")
    destination = destination.resolve()
    payload, source = read_request(result)
    design = payload.get("design") if isinstance(payload, dict) else None
    if (not isinstance(design, dict) or payload.get("valid") is not True
            or not design.get("id") or payload.get("design_id") != design["id"]
            or payload.get("errors")):
        raise ValueError("Résultat sélectionné valide avec géométrie physique et identifiant cohérent requis")
    metadata = design.get("metadata", {})
    if not isinstance(metadata, dict) or metadata.get("is_discretized"):
        raise ValueError("La géométrie physique est requise, pas le maillage")
    waists = profile_waists(design.get("segments"))
    if type(waist) is not int or not 1 <= waist <= len(waists):
        raise ValueError(f"Col absent. Nombre de cols depuis l’entrée : {len(waists)}")
    selected = waists[waist - 1]
    delta = finite_real(diameter_delta_mm, "diameter-delta-mm", positive=True)
    name = f"waist_{waist}"
    parent = destination.parent.resolve()
    job = dict(
        schema_version=SCHEMA,
        input=dict(kind="fixed", design="design.json",
                   config=os.path.relpath(Path(config).resolve(strict=True), destination),
                   request=os.path.relpath(Path(request).resolve(strict=True), destination)),
        uncertainties=[dict(id=name, fields=selected["fields"], origin=origin,
                            delta=dict(value=delta, unit="mm"))],
        scenarios=[dict(id=label, coefficients={name: coefficient})
                   for label, coefficient in (("nominal", 0), ("minus", -1), ("plus", 1))],
        coverage=dict(kind="finite"),
        budgets=dict(uncertainties=1, scenarios=3, fields=64, scenario_fields=192,
                     projections=3, spectral_calls=2000, frequencies=1000000,
                     frequency_segment_product=100000000, segments=50000,
                     seconds=90, memory_mib=650, output_mib=30),
    )
    # Sibling staging preserves the same relative CONFIG and REQUEST paths.
    # No final folder until the native reader has checked all three scenarios.
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        staged = Path(tmp)
        _write(staged / "design.json", design)
        _write(staged / "job.json", job)
        _, plan = load_inputs(staged / "job.json")
        if len({g.get("geometry_sha256") for g in plan["geometry"]}) != 3:
            raise ValueError("Écart trop petit pour distinguer les trois géométries natives")
        destination.mkdir()
        for filename in ("design.json", "job.json"):
            with (destination / filename).open("xb") as stream:
                stream.write((staged / filename).read_bytes())
    return dict(ok=True, job=str(destination / "job.json"), result_sha256=source["sha256"],
                design_id=design["id"], waist=waist, selected=selected, geometry=plan["geometry"],
                all_geometries_valid=all(g.get("issue") is None and g.get("profile_sha256")
                                         for g in plan["geometry"]),
                minimum_grid_cost=plan["minimum_grid_cost"], audit_executed=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Préparer un audit fini sur le diamètre d’un col")
    parser.add_argument("--result", required=True, help="Fichier best_design_result.json")
    parser.add_argument("--config", required=True)
    parser.add_argument("--request", required=True, help="Demande native pour instrument fixe")
    parser.add_argument("--waist", required=True, type=int, help="Rang du col depuis l’entrée, à partir de 1")
    parser.add_argument("--diameter-delta-mm", required=True, type=float, help="Écart ± sur le diamètre en mm")
    parser.add_argument("--origin", required=True, help="Origine explicite de l’écart prescrit")
    parser.add_argument("--output-dir", required=True, help="Dossier neuf pour design.json et job.json")
    args = parser.parse_args(argv)
    try:
        response = prepare(**vars(args))
    except (ValueError, OSError, ArithmeticError, RecursionError, yaml.YAMLError) as exc:
        print(json.dumps(dict(ok=False, reason=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(response, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
