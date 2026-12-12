"""Count observed constructions, not trial IDs, scores or parent genomes."""
from __future__ import annotations

from collections import Counter, defaultdict
import math
from numbers import Real
from typing import Any, Mapping

from .bore_identity import observation_keys
from .objectives import admissible
from .profile_identity import candidate_identity


def search_plan(config: Mapping[str, Any]) -> dict[str, Any]:
    """Run after bounds validation. Preserve the classic preview verbatim."""
    from .profile_identity import diversify_profiles
    from .runtime_estimator import linear_plan

    plan = dict(linear_plan(config), diversify_profiles=diversify_profiles(config))
    geometry = config.get("geometry_constraints", {})
    if "waist_profile" in geometry or "landmark_profile" in geometry:
        from .profile_bounds import ProfileBounds

        bounds = ProfileBounds(config)
        profile = bounds.linked_profile
        if bounds.waist is not None:
            details = dict(bell_kind=geometry["waist_profile"].get("bell", {}).get("kind"))
        else:
            details = dict(axial_step_cm=profile.axial_step_cm, sections=list(profile.kinds),
                           bell_kind=profile.kinds[-1] if profile.layout[1] else None)
        locked, ranges = {}, {}
        for key, (lo, hi) in profile.ranges.items():
            if key.startswith("bell_"):
                key = "bell." + key[5:]
            elif key in ("power", "flare_parameter"):
                key = "bell." + key
            if lo == hi:
                locked[key] = lo
            else:
                ranges[key] = [lo, hi]
        plan[bounds.profile_key] = dict(body_segments=profile.layout[0], locked=locked,
                                        ranges=ranges, **details)
    mode = (config.get("optimization") or {}).get("search_mode", "classic")
    if mode == "classic":
        return plan
    if mode != "coverage":
        raise ValueError("optimization.search_mode must be 'classic' or 'coverage'")
    from .coverage_search import coverage_plan

    coverage = coverage_plan(config)
    size = coverage["domain_size"]
    return {
        **plan, **coverage,
        "retained_linear": min(plan["retained_linear"], coverage["linear_evaluations"]),
        "budget_sufficient": None if size is None else plan["linear_evaluations"] >= size,
    }


def _origin(item):
    if not isinstance(item, Mapping):
        return "unknown"
    result = item.get("result", item)
    design = result.get("design") if isinstance(result, Mapping) else None
    for source in (item.get("genome"), design):
        metadata = source.get("metadata") if isinstance(source, Mapping) else getattr(source, "metadata", None)
        value = metadata.get("origin") if isinstance(metadata, Mapping) else None
        if isinstance(value, str) and value.strip():
            return value
    return "unknown"


def _families(profiles):
    return {tuple(segment[0] for segment in key[1]) for key in profiles}


def _refinement(stage, name, families):
    # Apply the same evidence rule as top20_scores.csv, including a false onset.
    from ..reporting.export import _stage_data

    rows = stage.get("evaluated", [])
    profiles, observed = set(), set()
    bores, observed_bores = set(), set()
    states = Counter()
    for item in rows:
        key, bore = observation_keys(item)
        if key is None:
            continue
        profiles.add(key)
        status = _stage_data(item.get("result", item), name)
        states[status] += 1
        if bore is not None:
            bores.add(bore)
        if status == "present":
            observed.add(key)
            if bore is not None:
                observed_bores.add(bore)
    return {
        "calls": len(rows),
        "distinct_profiles": len(profiles),
        "profiles_with_data": len(observed),
        "distinct_bores": len(bores),
        "bores_with_data": len(observed_bores),
        "disabled_calls": states["disabled"],
        "unavailable_calls": len(rows) - states["present"] - states["disabled"],
        "families_without_data": len(families - _families(observed)),
    }, _families(profiles)


def _observed_score(item):
    score = item.get("aggregate_score", item.get("result", item).get("aggregate_score"))
    if isinstance(score, Real) and not isinstance(score, bool):
        try:
            if math.isfinite(score):
                return float(score)
        except OverflowError:
            pass
    return None


def _origin_counts():
    return {"calls": 0, "new_bores": 0, "unidentified_calls": 0}


def search_coverage(config, linear, robust, nonlinear) -> dict[str, Any]:
    """Account for each stage separately. Even an exact first pass can miss a late winner."""
    mode, size = "classic", None
    if (config.get("optimization") or {}).get("search_mode") == "coverage":
        from .coverage_search import coverage_plan, iter_exact_profiles

        plan = coverage_plan(config)
        mode, size = plan["mode"], plan["domain_size"]

    rows = linear.get("evaluated", [])
    trials = max(linear.get("evaluation_count", 0), len(rows))
    profiles, eligible = set(), set()
    bores, eligible_bores = set(), set()
    by_origin = defaultdict(_origin_counts)
    known = 0
    # Credit the first observation across all origins in evaluation order.
    # Proposals discarded before an evaluation never enter this history.
    # A compact running record of the *observed* admissible aggregate.
    # This is separate from the final selector and downstream refinements.
    best = best_at = previous = None
    scored = improvements = recent_bores = 0
    recent = (trials + 3) // 4
    boundary = trials - recent
    for index, item in enumerate(rows, 1):
        if index == boundary + 1:
            previous = best
        counts = by_origin[_origin(item)]
        counts["calls"] += 1
        key, bore = observation_keys(item)
        if key is None or bore is None:
            counts["unidentified_calls"] += 1
        elif bore not in bores:
            counts["new_bores"] += 1
            recent_bores += int(index > boundary)
            bores.add(bore)
        if key is None:
            continue
        profiles.add(key)
        known += 1
        if admissible(item, config):
            eligible.add(key)
            score = _observed_score(item)
            if score is not None:
                scored += 1
                if best is None or score > best:
                    improvements += int(best is not None)
                    best, best_at = score, index
            if bore is not None:
                eligible_bores.add(bore)
    if trials > len(rows):
        by_origin["unknown"]["calls"] += trials - len(rows)
        by_origin["unknown"]["unidentified_calls"] += trials - len(rows)
    unidentified = sum(group["unidentified_calls"] for group in by_origin.values())

    # Gaps make chronological claims unsafe. A gain needs an earlier
    # finite reference, including when that reference was zero or negative.
    complete = trials == len(rows)
    gain = best - previous if previous is not None else None
    progress = {
        "history_complete": complete,
        "scored_admissible_evaluations": scored,
        "best_aggregate_score": best,
        "best_at_evaluation": best_at if complete else None,
        "evaluations_since_best": trials - best_at if complete and best_at is not None else None,
        "strict_improvements": improvements if complete else None,
        "recent_evaluations": recent if complete else None,
        "recent_new_bores": recent_bores if complete else None,
        "recent_gain": gain if complete and gain is not None and math.isfinite(gain) else None,
    }

    retained, retained_bores = set(), set()
    for item in linear.get("ranked", []):
        key, bore = observation_keys(item)
        if key is not None:
            retained.add(key)
            if bore is not None:
                retained_bores.add(bore)
    exhausted = False
    if mode == "exact" and trials == len(rows) == known == len(profiles) == size:
        expected = {candidate_identity({"design": {"segments": segments}})
                    for segments in iter_exact_profiles(config)}
        exhausted = profiles == expected

    families = _families(profiles)
    robustness, checked = _refinement(robust, "robustness", families)
    nonlin, simulated = _refinement(nonlinear, "nonlinear", families)
    return {
        "mode": mode,
        "domain_size": size,
        "linear_domain_exhausted": exhausted,
        "evaluations": trials,
        "distinct_profiles": len(profiles),
        "distinct_bores": len(bores),
        "repeated_bore_evaluations": trials - unidentified - len(bores),
        "unidentified_bore_evaluations": unidentified,
        "by_origin": dict(by_origin),
        "linear_progress": progress,
        "repeated_evaluations": known - len(profiles),
        "unidentified_evaluations": trials - known,
        "admissible_profiles": len(eligible),
        "admissible_bores": len(eligible_bores),
        "retained_profiles": len(retained),
        "retained_bores": len(retained_bores),
        "observed_families": len(families),
        "families_without_refinement": len(families - checked - simulated),
        "robustness": robustness,
        "nonlinear": nonlin,
        "nonlinear_enabled": bool((config.get("nonlinear_simulation") or {}).get("enabled", True)),
    }
