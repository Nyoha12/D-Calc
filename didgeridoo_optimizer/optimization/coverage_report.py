"""Count observed constructions, not trial IDs, scores or parent genomes."""
from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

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


def _profiles(rows):
    for item in rows:
        key = candidate_identity(item)
        if key[0] == "profile" and all(None not in segment[:5] for segment in key[1]):
            yield key, item


def _families(profiles):
    return {tuple(segment[0] for segment in key[1]) for key in profiles}


def _refinement(stage, name, families):
    # Apply the same evidence rule as top20_scores.csv, including a false onset.
    from ..reporting.export import _stage_data

    rows = stage.get("evaluated", [])
    profiles, observed = set(), set()
    states = Counter()
    for key, item in _profiles(rows):
        profiles.add(key)
        status = _stage_data(item.get("result", item), name)
        states[status] += 1
        if status == "present":
            observed.add(key)
    return {
        "calls": len(rows),
        "distinct_profiles": len(profiles),
        "profiles_with_data": len(observed),
        "disabled_calls": states["disabled"],
        "unavailable_calls": len(rows) - states["present"] - states["disabled"],
        "families_without_data": len(families - _families(observed)),
    }, _families(profiles)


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
    known = 0
    for key, item in _profiles(rows):
        profiles.add(key)
        known += 1
        if admissible(item, config):
            eligible.add(key)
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
        "repeated_evaluations": known - len(profiles),
        "unidentified_evaluations": trials - known,
        "admissible_profiles": len(eligible),
        "retained_profiles": len({key for key, _ in _profiles(linear.get("ranked", []))}),
        "observed_families": len(families),
        "families_without_refinement": len(families - checked - simulated),
        "robustness": robustness,
        "nonlinear": nonlin,
        "nonlinear_enabled": bool((config.get("nonlinear_simulation") or {}).get("enabled", True)),
    }
