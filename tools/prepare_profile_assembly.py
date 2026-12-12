"""Prepare one shared physical body and configuration-specific native requests."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

import yaml

from didgeridoo_optimizer.geometry.assemblies import Assembly
from didgeridoo_optimizer.geometry.shared_profile import shared_profile
from didgeridoo_optimizer.optimization.design_contract import identifier, number, obj, read_request, target_quantity
from didgeridoo_optimizer.pipeline.assembly_path import load_inputs
from didgeridoo_optimizer.pipeline.design_input import validate_design


def _mount(kit, design):
    if not isinstance(kit, dict) or kit.get("schema_version") != "dcalc.profile_kit.v1":
        raise ValueError("Gabarit dcalc.profile_kit.v1 requis")
    blocks, pieces = kit.get("blocks"), kit.get("pieces")
    if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        raise ValueError("Liste de blocs requise")
    if not isinstance(pieces, dict) or any(k.startswith("body_") for k in pieces):
        raise ValueError("Objet pieces requis, préfixe body_ réservé")
    indices = [i for i, block in enumerate(blocks) if block.get("kind") == "profile"]
    if len(indices) != 1:
        raise ValueError("Un seul bloc profile requis")
    i = indices[0]
    spec = obj(blocks[i], {"kind", "include_bell", "waists"}, "profile", {"include_bell"})
    body = shared_profile(design.get("segments"), include_bell=spec["include_bell"],
                          waists=spec.get("waists", []))
    physical = dict(kit, schema_version="dcalc.assembly.v1",
                    pieces={**pieces, **body["pieces"]},
                    blocks=blocks[:i] + body["blocks"] + blocks[i+1:])
    return physical, body


def _projections(request, toots):
    """Expand shared settings without replacing any per-configuration obligation."""
    if not isinstance(request, dict):
        raise ValueError("Demande attendue")
    if request.get("schema_version") == "dcalc.profile_targets.v1":
        template, targets = request.pop("template", None), request.pop("targets", None)
        if (not isinstance(template, dict) or "criteria" in template or "projections" in request
                or not isinstance(targets, dict) or not 1 <= len(targets) <= 64):
            raise ValueError("template sans criteria et 1 à 64 entrées targets requis")
        request["schema_version"] = "dcalc.assembly_request.v1"
        request["projections"] = [
            dict(id=cid, configuration=cid, request=dict(template, criteria=criteria))
            for cid, criteria in targets.items()
        ]
    projections = request.get("projections")
    if not isinstance(projections, list) or not 1 <= len(projections) <= 64:
        raise ValueError("Liste de projections requise")
    if not isinstance(toots, dict):
        raise ValueError("Toots attendus par identifiant de projection")
    remaining = set(toots)
    for projection in projections:
        if not isinstance(projection, dict) or not isinstance(projection.get("request"), dict):
            raise ValueError("Projection avec demande requise")
        pid = identifier(projection.get("id"), "projection.id")
        criteria = projection["request"].get("criteria")
        if not isinstance(criteria, list) or any(not isinstance(c, dict) for c in criteria):
            raise ValueError(f"{pid} : liste de critères requise")
        if pid not in toots:
            continue
        remaining.discard(pid)
        if not isinstance(toots[pid], list) or not 1 <= len(toots[pid]) <= 64:
            raise ValueError(f"{pid} : liste non vide de toots requise")
        for toot in toots[pid]:
            keys = {"id", "target", "tolerance", "role"}
            obj(toot, keys, "toot", keys)
            if toot["role"] not in ("observe", "hard"):
                raise ValueError("Le rôle du toot doit être observe ou hard")
            number(target_quantity(toot["target"], "frequency"), "toot.target", positive=True)
            # No reduction to a passive mode, and no inferred frequency ratio.
            criteria.append(dict(id="toot_" + identifier(toot["id"], "toot.id"),
                                 observable="played_frequency", level="played", scope={},
                                 role=toot["role"], target=toot["target"], unit="Hz",
                                 tolerance=toot["tolerance"]))
    if remaining:
        raise ValueError(f"Projection absente pour les toots {sorted(remaining)}")


def _link(request, body):
    # All writers of a physical field in the native contract. The user can
    # refer to a body coordinate in a relation but only waists can change it.
    def check(field):
        if not isinstance(field, str) or field.startswith("pieces.body_"):
            raise ValueError("Écriture sur le corps réservée aux réglages waists")

    variables, derived = request.get("variables"), request.get("derived", [])
    catalogue = request.get("catalogue", [])
    if not all(isinstance(seq, list) and all(isinstance(v, dict) for v in seq)
               for seq in (variables, derived, catalogue)):
        raise ValueError("Listes de variables, relations et alternatives attendues")
    for v in variables:
        if not isinstance(v.get("fields"), list):
            raise ValueError("Liste de champs attendue")
        for field in v["fields"]:
            check(field)
    for d in derived:
        check(d.get("field"))
    for option in catalogue:
        if not isinstance(option.get("values"), dict):
            raise ValueError("Alternative sans valeurs")
        for field in option["values"]:
            check(field)
    if body["choices"]:
        # The native catalogue fixes both slopes together for each of the
        # requested manufacturing positions. User alternatives retain their
        # dimensions and orientations. Never truncate a Cartesian product.
        stock = request.get("catalogue", [dict(id="nominal", values={})])
        if not stock or len(stock) * len(body["choices"]) > 32:
            raise ValueError("Le catalogue combiné doit contenir de 1 à 32 possibilités")
        for option in stock:
            identifier(option.get("id"), "alternative.id")
        request["catalogue"] = [
            dict(option, id=f"body{i}_" + option["id"], values={**option["values"], **values})
            for i, values in enumerate(body["choices"], 1) for option in stock
        ]
    variables.extend(body["variables"])
    if body["derived"]:
        request["derived"] = derived + body["derived"]


def _write(path, value):
    with path.open("x", encoding="utf-8") as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write("\n")


def prepare(result, kit, config, request, output_dir, toots=None):
    """Prepare physical files and preflight the complete mounted configurations."""
    destination = Path(output_dir)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Dossier de sortie neuf requis")
    payload, origin = read_request(result)
    design = payload.get("design") if isinstance(payload, dict) else None
    if (not isinstance(design, dict) or payload.get("valid") is not True or payload.get("errors")
            or not design.get("id") or design["id"] != payload.get("design_id")):
        raise ValueError("Résultat valide avec géométrie physique et identifiant cohérent requis")
    metadata = design.get("metadata", {})
    if not isinstance(metadata, dict) or metadata.get("is_discretized"):
        raise ValueError("Géométrie physique requise, pas le maillage")
    template, kit_source = read_request(kit)
    targets, request_source = read_request(request)
    extras, toot_source = ({}, None) if toots is None else read_request(toots)
    if toots is not None and not extras:
        raise ValueError("Fichier de toots vide")
    # JSON round-trip separates YAML aliases shared between projections.
    targets = json.loads(json.dumps(targets, allow_nan=False))
    physical, body = _mount(template, design)
    _projections(targets, extras)
    _link(targets, body)

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        staged = Path(tmp)
        _write(staged / "assembly.json", physical)
        _write(staged / "request.json", targets)
        contract, plan = load_inputs(config, staged / "assembly.json", staged / "request.json")
        # Also validate any original bell that is not part of this new kit.
        validate_design(design, contract.context["material_db"], {})
        assembly = Assembly(physical, contract.context["material_db"], contract.context["config"])
        paths = assembly.certify_paths()
        mounted = []
        for cid in assembly.configurations:
            state = assembly.generate(cid)
            mounted.append(dict(configuration=cid, pieces=assembly.component_ids(cid),
                                deployed_length_m=state["deployed_length_m"],
                                profile_sha256=state["profile_sha256"]))
        unsupported = [c for c in plan["criteria"] if c["reason"]]
        summary = dict(ok=True, search_executed=False, design_id=design["id"],
                       inputs=dict(result=origin, kit=kit_source, request=request_source,
                                   toots=toot_source, native=plan["input_files"]),
                       body_pieces=list(body["pieces"]), waists=body["waists"],
                       omitted_bell=body["omitted_bell"], nominal=mounted,
                       nominal_paths=paths, degrees_of_freedom=plan["degrees_of_freedom"],
                       alternatives=plan["alternatives"], candidate_budget=plan["budgets"]["candidates"],
                       derived_count=plan["derived_count"], unsupported=unsupported,
                       unsupported_hard=[c["id"] for c in unsupported if c["role"] == "hard"])
        _write(staged / "preparation.json", summary)
        destination.mkdir()
        for name in ("assembly.json", "request.json", "preparation.json"):
            with (destination / name).open("xb") as stream:
                stream.write((staged / name).read_bytes())
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Préparer un assemblage à corps commun")
    for name in ("result", "kit", "config", "request", "output-dir"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--toots", help="Cibles de fréquences jouées par projection")
    try:
        summary = prepare(**vars(parser.parse_args(argv)))
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, RecursionError, yaml.YAMLError) as exc:
        print(json.dumps(dict(ok=False, reason=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
