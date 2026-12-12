"""Exact shape of the physical sections in their supplied order."""
from __future__ import annotations

import math
from typing import Any, Mapping

from .profile_identity import candidate_identity


def _bore(segments):
    # Keep both ends of every section so discontinuities and joint positions
    # survive. A constant cone is the only alternate label collapsed here.
    bore = []
    for kind, length, inlet, outlet, _, params in segments:
        if not isinstance(kind, str) or not kind.strip():
            return None
        if not all(type(v) in (float, int) and 0 < v < math.inf for v in (length, inlet, outlet)):
            return None
        if any(type(v) not in (float, int) or not -math.inf < v < math.inf for _, v in params):
            return None
        if kind == "cone" and inlet == outlet:
            kind = "cylinder"
        bore.append((kind, length, inlet, outlet, params))
    return tuple(bore)


def observation_keys(candidate: Mapping[str, Any]) -> tuple[tuple | None, tuple | None]:
    """Read the evaluated design once. Never infer a shape from an ID or a mesh."""
    try:
        profile = candidate_identity(candidate)
        if profile[0] != "profile":
            return None, None
        hash(profile)  # Reject malformed, unhashable profile parameters.
    except (AttributeError, TypeError):
        return None, None
    segments = profile[1]
    complete = all(None not in segment[:5] for segment in segments)
    return (profile if complete else None), _bore(segments)


def bore_identity(candidate: Mapping[str, Any]) -> tuple | None:
    """Compare section geometry independently of materials and construction IDs."""
    return observation_keys(candidate)[1]
