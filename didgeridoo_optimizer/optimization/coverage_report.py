"""Count observed constructions, not trial IDs, scores or parent genomes."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Mapping

from .bore_identity import observation_keys
from .objectives import admissible
from .profile_identity import candidate_identity


def search_plan(config: Mapping[str, Any]) -> dict[str, Any]:
    """Run after bounds validation. Preserve the classic preview verbatim."""
    from .profile_identity import diversify_profiles
    from .runtime_estimator import linear_plan

    plan = dict(linear_plan(config), diversify_profiles=diversify_profiles(config))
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
    for item in rows:
        counts = by_origin[_origin(item)]
        counts["calls"] += 1
        key, bore = observation_keys(item)
        if key is None or bore is None:
            counts["unidentified_calls"] += 1
        elif bore not in bores:
            counts["new_bores"] += 1
            bores.add(bore)
        if key is None:
            continue
        profiles.add(key)
        known += 1
        if admissible(item, config):
            eligible.add(key)
            if bore is not None:
                eligible_bores.add(bore)
    if trials > len(rows):
        by_origin["unknown"]["calls"] += trials - len(rows)
        by_origin["unknown"]["unidentified_calls"] += trials - len(rows)
    unidentified = sum(group["unidentified_calls"] for group in by_origin.values())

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
