"""Identify the endpoints of each interior waist on a physical axial profile."""
from __future__ import annotations

from collections.abc import Mapping
import math

from .models import BELL_KINDS, Segment


def _number(value, name):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value)
    except OverflowError:
        pass
    raise ValueError(f"{name}: nombre fini requis")


def _section(segment, index, position, last):
    if isinstance(segment, Segment) and not isinstance(segment.profile_params, Mapping):
        raise ValueError(f"segments.{index}: paramètres de profil incomplets")
    part = segment.as_dict() if isinstance(segment, Segment) else segment
    required = {"kind", "d_in_cm", "d_out_cm", "length_cm", "material_id"}
    optional = {"profile_params", "position_start_cm", "position_end_cm"}
    if not isinstance(part, Mapping) or not required <= part.keys() <= required | optional:
        raise ValueError(f"segments.{index}: tronçon physique incomplet ou champs inconnus")
    kind = part["kind"]
    if kind not in ("cone", "cylinder") and not (last and kind in BELL_KINDS):
        raise ValueError(f"segments.{index}: corps conique ou cylindrique et pavillon terminal requis")
    if not isinstance(part["material_id"], str) or not part["material_id"].strip():
        raise ValueError(f"segments.{index}: matériau absent")
    params = part.get("profile_params", {})
    allowed = {"flare_exponential": {"flare_parameter"},
               "flare_powerlaw": {"power", "flare_parameter"}}.get(kind, set())
    if not isinstance(params, Mapping) or not params.keys() <= allowed or len(params) > 1:
        raise ValueError(f"segments.{index}: maillage ou paramètres de profil ambigus")
    for key, value in params.items():
        value = _number(value, key)
        if ((kind == "flare_powerlaw" and value < .05) or
                (kind == "flare_exponential" and not 1e-6 <= value <= 709)):
            raise ValueError(f"segments.{index}: paramètre hors domaine du profil")

    inlet, outlet, length = (_number(part[k], k) for k in ("d_in_cm", "d_out_cm", "length_cm"))
    end = position + length
    if min(inlet, outlet) <= 0 or not position < end < math.inf:
        raise ValueError(f"segments.{index}: dimensions positives et représentables requises")
    if kind == "cylinder" and inlet != outlet:
        raise ValueError(f"segments.{index}: cylindre de diamètre variable")
    if kind in BELL_KINDS and inlet >= outlet:
        raise ValueError(f"segments.{index}: pavillon sans ouverture")
    if "position_start_cm" in part or "position_end_cm" in part:
        # Unpositioned Segment objects use (0, 0). Otherwise check the
        # duplicated coordinates, but always locate the waist by lengths.
        start_key, end_key = "position_start_cm", "position_end_cm"
        start_pos = _number(part.get(start_key), start_key)
        end_pos = _number(part.get(end_key), end_key)
        if (start_pos, end_pos) != (0, 0) and not (
                math.isclose(start_pos, position, rel_tol=1e-12) and
                math.isclose(end_pos, end, rel_tol=1e-12)):
            raise ValueError(f"segments.{index}: positions incompatibles avec les longueurs")
    return inlet, outlet, length, end


def profile_waists(segments):
    """List local minima from the inlet, grouping both sides of each joint.

    A falling section opens a possible minimum. A further fall replaces it.
    Only a subsequent rise confirms it, including any intervening plateau.
    """
    if not isinstance(segments, (list, tuple)) or not segments:
        raise ValueError("Liste non vide de tronçons physiques requise")
    result = []
    position = 0.
    previous = pending = None
    plateau = []
    for i, segment in enumerate(segments):
        inlet, outlet, length, end = _section(segment, i, position, i == len(segments) - 1)
        if previous is not None and inlet != previous:
            raise ValueError(f"segments.{i}: raccord discontinu")
        if outlet < inlet:
            plateau.clear()
            pending = dict(start_cm=end, width_cm=0., diameter_cm=outlet,
                           fields=[f"segments.{i}.d_out_cm"])
        elif pending is not None:
            pending["fields"].append(f"segments.{i}.d_in_cm")
            if outlet == inlet:
                pending["fields"].append(f"segments.{i}.d_out_cm")
                plateau.append(length)
            else:
                # Subtracting two rounded positions can distort a locked width.
                pending["width_cm"] = math.fsum(plateau)
                result.append(pending)
                pending = None
        previous, position = outlet, end
    return result
