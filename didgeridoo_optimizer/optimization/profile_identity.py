"""Identity of evaluated profiles, independent of the search's parent IDs."""
from __future__ import annotations

from heapq import nlargest
import math
from numbers import Real
from typing import Any, Mapping, Sequence, TypeVar

from .objectives import admissible


_Candidate = TypeVar("_Candidate", bound=Mapping[str, Any])


def _field(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, Mapping) else getattr(obj, name, default)


def candidate_reference(candidate: Mapping[str, Any]) -> tuple[str, str]:
    """Fallback for results and diagnostics without a physical profile."""
    genome = candidate.get("genome") or {}
    result = candidate.get("result", candidate) or {}
    design = result.get("design")
    metadata = _field(design, "metadata") or {}
    topology = genome.get("topology", metadata.get("topology", "candidate"))
    identifier = genome.get("id") or result.get("design_id") or _field(design, "id") or candidate.get("design_id", "candidate")
    return str(identifier), str(topology)


def profile_segments(candidate: Mapping[str, Any]) -> Sequence[Any]:
    design = (candidate.get("result", candidate) or {}).get("design")
    return _field(design, "segments") or ()


def candidate_identity(candidate: Mapping[str, Any]) -> tuple[Any, ...]:
    """Compare the actual construction, not the acoustic mesh, score, or a coarse bin."""
    segments = profile_segments(candidate)
    if not segments:
        return ("reference", *candidate_reference(candidate))
    return ("profile", tuple(
        (_field(s, "kind"), _field(s, "length_cm"), _field(s, "d_in_cm"),
         _field(s, "d_out_cm"), _field(s, "material_id"),
         tuple(sorted((_field(s, "profile_params") or {}).items())))
        for s in segments
    ))


def diversify_profiles(config: Mapping[str, Any]) -> bool:
    enabled = (config.get("optimization") or {}).get("diversify_profiles", False)
    if not isinstance(enabled, bool):
        raise ValueError("optimization.diversify_profiles must be a boolean")
    return enabled


def _family(candidate: Mapping[str, Any]) -> tuple:
    kinds = tuple(_field(s, "kind") for s in profile_segments(candidate))
    return kinds or (candidate_reference(candidate)[1],)


def _contrast(reference: Sequence[Any], segments: Sequence[Any]) -> float:
    """Distance to the winner for sampling only, never an acoustic score."""
    if not reference or not segments:
        return 0.0
    # Compare corresponding sections in order. An unmatched section differs
    # on all five axes. Use relative gaps so lengths do not swamp diameters.
    difference = 5.0 * abs(len(reference) - len(segments))
    for left, right in zip(reference, segments):
        for name in ("kind", "material_id"):
            difference += _field(left, name) != _field(right, name)
        for name in ("length_cm", "d_in_cm", "d_out_cm"):
            a, b = _field(left, name), _field(right, name)
            if not all(isinstance(v, Real) and math.isfinite(v) and v >= 0 for v in (a, b)):
                return 0.0
            if a != b:
                difference += abs(a - b) / max(a, b)
    return difference / max(len(reference), len(segments))


def _coverage_quota(
    ranked: Sequence[_Candidate], limit: int, config: Mapping[str, Any], diverse: bool,
) -> list[_Candidate]:
    """Reserve a quarter of slots (rounded up), subject to winner/family priority."""
    pool = [c for c in ranked if admissible(c, config)]
    if limit < 2 or limit >= len(pool):
        return pool[:limit]

    selected = {0}
    if diverse:
        families = {_family(pool[0])}
        for i, candidate in enumerate(pool[1:], 1):
            family = _family(candidate)
            if family not in families:
                selected.add(i)
                families.add(family)
                if len(selected) == limit:
                    break

    # Compare each remaining candidate only to the winner; ties prefer rank.
    slots = min((limit + 3) // 4, limit - len(selected))
    reference = profile_segments(pool[0])
    contrasts = ((_contrast(reference, profile_segments(c)), -i)
                 for i, c in enumerate(pool) if i not in selected)
    selected.update(-index for _, index in nlargest(slots, contrasts))
    for i in range(limit):
        if len(selected) == limit:
            break
        selected.add(i)
    return [pool[i] for i in sorted(selected)]


def profile_quota(
    ranked: Sequence[_Candidate], n: int, config: Mapping[str, Any],
) -> list[_Candidate]:
    """Keep the original winner; never re-score the subset."""
    limit = max(0, int(n))
    diverse = diversify_profiles(config)
    if (config.get("optimization") or {}).get("search_mode") == "coverage":
        return _coverage_quota(ranked, limit, config, diverse)
    if not diverse or limit >= len(ranked) or limit < 2:
        return list(ranked[:limit])

    seen = set()
    representatives, others = [], []
    for candidate in ranked:
        family = _family(candidate)
        (others if family in seen else representatives).append(candidate)
        seen.add(family)
    return (representatives + others)[:limit]
