"""Identity of evaluated profiles, independent of the search's parent IDs."""
from __future__ import annotations

from typing import Any, Mapping, Sequence, TypeVar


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


def profile_quota(
    ranked: Sequence[_Candidate], n: int, config: Mapping[str, Any],
) -> list[_Candidate]:
    """One stable pass over a ranked pool. Keep its winner; never re-score the subset."""
    limit = max(0, int(n))
    if not diversify_profiles(config) or limit >= len(ranked) or limit < 2:
        return list(ranked[:limit])

    seen = set()
    representatives, others = [], []
    for candidate in ranked:
        family = tuple(_field(s, "kind") for s in profile_segments(candidate))
        if not family:
            family = (candidate_reference(candidate)[1],)
        (others if family in seen else representatives).append(candidate)
        seen.add(family)
    return (representatives + others)[:limit]
