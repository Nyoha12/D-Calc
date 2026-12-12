"""Lift physical optimizer sections into shared assembly pieces and constraints."""
from __future__ import annotations

from copy import deepcopy
from fractions import Fraction

from .assemblies import MAX_PIECES, MAX_SEGMENTS
from .models import BELL_KINDS
from .profile_waists import profile_waists
from ..optimization.design_contract import identifier, integer, number, obj


def _cm(value):
    return {"value": value, "unit": "cm"}


def _exact(value):
    # The assembly reader interprets decimal inputs as exact fractions.
    return Fraction(str(value))


def _encode(value):
    """Refuse to silently round a translated bound or affine constant."""
    result = float(value)
    if _exact(result) != value:
        raise ValueError("Cote calculée non représentable exactement en cm")
    return result


def _check_si(values, scale):
    # The search exchanges floats in metres. Reject even a nominal or endpoint
    # value that would change on the way into that representation.
    for value in values:
        si = value / scale
        if _exact(float(si)) != si:
            raise ValueError("Cote non représentable exactement en mètres pour la recherche")


def _bounds(spec, key, initial):
    pair = spec[key]
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError(f"{key}: deux bornes requises")
    for value in pair:
        number(value, key, positive=True)
    lo, hi = map(_exact, pair)
    if not lo < hi or not lo <= initial <= hi:
        raise ValueError(f"{key}: intervalle croissant incluant la cote initiale requis")
    return lo, hi


def _pieces(parts):
    pieces, blocks, paths = {}, [], []
    previous = None
    for i, part in enumerate(parts, 1):
        material = part["material_id"]
        if material != previous:
            n = len(pieces) + 1
            if n > MAX_PIECES:
                raise ValueError("Trop de pièces de corps pour un assemblage")
            pid = f"body_{n}"
            pieces[pid] = dict(kind="fixed", material_id=material, segments=[])
            blocks.append(dict(id=f"body_block_{n}", kind="fixed", piece=pid))
            previous = material
        sid = f"body_s{i}"
        pieces[pid]["segments"].append(dict(
            id=sid, kind=part["kind"], length=_cm(part["length_cm"]),
            diameter_in=_cm(part["d_in_cm"]), diameter_out=_cm(part["d_out_cm"]),
            profile_params=deepcopy(part.get("profile_params", {}))))
        paths.append(f"pieces.{pid}.segments.{sid}")
    return pieces, blocks, paths


def _describe(index, waist, paths):
    mapped = []
    for field in waist["fields"]:
        _, i, name = field.split(".")
        end = {"d_in_cm": "diameter_in", "d_out_cm": "diameter_out"}[name]
        mapped.append((int(i), f"{paths[int(i)]}.{end}"))
    left, right = mapped[0][0], mapped[-1][0]
    row = dict(waist, index=index, fields=[path for _, path in mapped],
               left_length_field=paths[left] + ".length",
               right_length_field=paths[right] + ".length")
    return row, left, right


def _translate(spec, row, prefix, left, right):
    """Move the contraction's end, preserving the plateau and both outer joints."""
    lo, hi = _bounds(spec, "start_cm", prefix[left + 1])
    first, last = lo - prefix[left], hi - prefix[left]
    span = (prefix[left + 1] - prefix[left]) + (prefix[right + 1] - prefix[right])
    if first <= 0 or last >= span:
        raise ValueError("start_cm: chaque pente doit garder une longueur positive")
    _check_si((first, prefix[left + 1] - prefix[left], last), 100)
    name = f"body_waist_{row['index']}"
    field = row["left_length_field"]
    variable = dict(id=name + "_left", fields=[field], unit="cm",
                    bounds=[_encode(first), _encode(last)])
    expression = dict(offset=_cm(_encode(span)),
                      affine=[dict(coefficient=-1, expression={"field": field})])
    linked = dict(id=name + "_right", field=row["right_length_field"], unit="cm",
                  bounds=[_encode(span - last), _encode(span - first)], expression=expression)
    return variable, linked


def _choices(spec, key, interval_key):
    if interval_key in spec:
        raise ValueError(f"{key} incompatible avec {interval_key}")
    values = spec[key]
    if not isinstance(values, list) or not 1 <= len(values) <= 32:
        raise ValueError(f"{key}: 1 à 32 valeurs requises")
    for value in values:
        number(value, key, positive=True)
    if len(set(values)) != len(values):
        raise ValueError(f"{key}: doublon")
    return values


def _combine(rows, options):
    if len(rows) * len(options) > 32:
        raise ValueError("Plus de 32 combinaisons de cotes du corps")
    return [{**row, **option} for row in rows for option in options]


def _finite(rows, spec, row, prefix, left, right, limit):
    """Emit complete pairs of slope lengths and all endpoints of each diameter."""
    if "start_choices_cm" in spec:
        options = []
        for x in _choices(spec, "start_choices_cm", "start_cm"):
            delta = _exact(x) - prefix[left + 1]
            a = prefix[left + 1] - prefix[left] + delta
            b = prefix[right + 1] - prefix[right] - delta
            if min(a, b) <= 0:
                raise ValueError("start_choices_cm: chaque pente doit rester positive")
            options.append({row["left_length_field"]: _cm(_encode(a)),
                            row["right_length_field"]: _cm(_encode(b))})
        rows = _combine(rows, options)
    if "diameter_choices_mm" in spec:
        options = []
        for diameter in _choices(spec, "diameter_choices_mm", "diameter_mm"):
            if _exact(diameter) >= 10 * limit:
                raise ValueError("diameter_choices_mm: le col doit rester un minimum strict")
            options.append({f: dict(value=diameter, unit="mm") for f in row["fields"]})
        rows = _combine(rows, options)
    return rows


def shared_profile(segments, *, include_bell, waists):
    """Return a fixed assembly prefix with explicit freedoms on its interior waists.

    Each entry in waists selects one minimum by rank from 1, with a diameter_mm
    and/or start_cm interval or a finite list of diameter_choices_mm or
    start_choices_cm. Positions are relative to the imported body's inlet.
    Unlisted dimensions remain fixed. The native assembly preflight checks the
    final kit, material database, model and whole-instrument constraints.
    """
    if type(include_bell) is not bool:
        raise ValueError("include_bell: booléen requis")
    if not isinstance(segments, list) or not all(isinstance(s, dict) for s in segments):
        raise ValueError("Tronçons physiques du résultat requis")
    # Validate the entire input, even when replacing the original terminal flare.
    minima = profile_waists(segments)
    for part in segments:
        identifier(part["material_id"], "material_id")
    omitted = None
    if not include_bell and segments[-1]["kind"] in BELL_KINDS:
        omitted = deepcopy(segments[-1])
        segments = segments[:-1]
        minima = profile_waists(segments)
    if len(segments) > MAX_SEGMENTS:
        raise ValueError("Trop de tronçons physiques pour un assemblage")

    if not isinstance(waists, list):
        raise ValueError("waists: liste requise")
    selected = {}
    for spec in waists:
        obj(spec, {"index", "diameter_mm", "start_cm", "start_choices_cm", "diameter_choices_mm"},
            "waist", {"index"})
        index = integer(spec["index"], 1, len(minima), "waist.index")
        if index in selected or len(spec) == 1:
            raise ValueError("Demande de col dupliquée ou sans liberté")
        selected[index] = spec

    pieces, blocks, paths = _pieces(segments)
    prefix = [Fraction(0)]
    for part in segments:
        prefix.append(prefix[-1] + _exact(part["length_cm"]))
    rows, variables, derived = [], [], []
    choices = [{}]
    for index, waist in enumerate(minima, 1):
        row, left, right = _describe(index, waist, paths)
        rows.append(row)
        spec = selected.get(index, {})
        limit = min(_exact(segments[left]["d_in_cm"]), _exact(segments[right]["d_out_cm"]))
        choices = _finite(choices, spec, row, prefix, left, right, limit)
        if "diameter_mm" in spec:
            diameter = _exact(segments[left]["d_out_cm"])
            lo, hi = _bounds(spec, "diameter_mm", 10 * diameter)
            _check_si((lo, 10 * diameter, hi), 1000)
            if hi >= 10 * limit:
                raise ValueError("diameter_mm: le col doit rester un minimum strict")
            variables.append(dict(id=f"body_waist_{index}_diameter", fields=row["fields"].copy(),
                                  unit="mm", bounds=spec["diameter_mm"].copy()))
        if "start_cm" in spec:
            variable, linked = _translate(spec, row, prefix, left, right)
            variables.append(variable)
            derived.append(linked)
    if len(variables) > 16:
        raise ValueError("L’assemblage accepte au plus 16 variables communes")
    return dict(pieces=pieces, blocks=blocks, variables=variables, derived=derived,
                waists=rows, omitted_bell=omitted, choices=choices if choices[0] else [])
