"""Bounded profile exploration for the optional classic-pipeline coverage mode."""
from __future__ import annotations

from itertools import product
from typing import Any, Iterator, Mapping

from .bore_identity import observation_keys
from .coverage_grid import GridRefinement, indexed_codes
from .objectives import active_objective_weights
from .profile_bounds import ProfileBounds
from .runtime_estimator import linear_plan

_GRID_LIMIT = 4096


def _closed_grid(config, bounds):
    body = config.get("geometry_constraints", {}).get("body_segments", {})
    count = body.get("min_count")
    # The free grid includes shapes outside the requested profile.
    return (bounds.linked_profile is None and count is not None and body.get("max_count") == count
            and bounds.length[0] == bounds.length[1]
            and not bounds.steps and bounds.reverse
            and config.get("topology", {}).get("allow_bell") is False
            and len(config.get("materials", {}).get("allowed_materials", [])) == 1)


def coverage_plan(config: Mapping[str, Any]) -> dict[str, Any]:
    """Recognize only a closed construction set, not a discretized continuum."""
    limit = linear_plan(config)["linear_evaluations"]
    bounds = ProfileBounds(config)
    size = None
    if _closed_grid(config, bounds):
        # One inlet. Each segment either copies it (cylinder) or has any
        # of n outlets (cone), including a cone with equal end diameters.
        count, _ = bounds.layouts[0]
        n = bounds.grid[1] - bounds.grid[0] + 1
        size = n * (n + 1) ** count
        limit = min(limit, size)
        try:
            str(size)  # JSON/YAML must respect the interpreter's integer digit limit.
        except ValueError:
            size = None

    exact = size is not None and size <= _GRID_LIMIT and limit == size
    return dict(mode="exact" if exact else "hybrid", domain_size=size, linear_evaluations=limit)


def _codes(bounds):
    count, _ = bounds.layouts[0]
    ticks = range(bounds.grid[0], bounds.grid[1] + 1)
    outlets = (*ticks, None)
    return product(ticks, *[outlets] * count)


def _segments(bounds, material, code):
    inlet, *outputs = code
    body = []
    for tick in outputs:
        outlet = inlet if tick is None else tick
        body.append(dict(kind="cylinder" if tick is None else "cone",
                         d_in_cm=bounds.diameter_at(inlet), d_out_cm=bounds.diameter_at(outlet),
                         length_cm=bounds.length[0], material_id=material, profile_params={}))
        inlet = outlet
    return body


def iter_exact_profiles(config: Mapping[str, Any]) -> Iterator[list[dict[str, Any]]]:
    """Expected constructions, independent of trial IDs, draw order or solver results."""
    if coverage_plan(config)["mode"] != "exact":
        raise ValueError("coverage: no fully budgeted small grid")
    bounds = ProfileBounds(config)
    material = config["materials"]["allowed_materials"][0]
    for code in _codes(bounds):
        yield _segments(bounds, material, code)


def _small_codes(space):
    # For any joint diameters there is exactly one representation with
    # cylinders on all constant sections. Evaluate that representation
    # before spending calls on equivalent constant-diameter cones.
    bounds, rng = space.bounds, space.rng
    first, deferred = {}, {}
    for code in _codes(bounds):
        inlet = code[0]
        groups = first
        for tick in code[1:]:
            if tick is not None:
                if inlet == tick:
                    groups = deferred
                inlet = tick
        family = tuple(t is None for t in code[1:])
        corners, interior = groups.setdefault(family, ([], []))
        target = corners if all(t is None or t in bounds.grid for t in code) else interior
        target.append(code)

    for groups in (first, deferred):
        for code in _round_robin(list(groups.values()), rng):
            yield code, "coverage_grid"


def _grid_trials(space, domain, guide):
    bounds = space.bounds
    count, _ = bounds.layouts[0]
    if count <= 2 and domain is not None and domain <= _GRID_LIMIT:
        codes = _small_codes(space)
    else:
        codes = indexed_codes(bounds, space.rng, guide)
    for code, origin in codes:
        body = _segments(bounds, space.allowed_material_ids[0], code)
        trial = space.repair_genome(dict(body_segments=body, metadata={"origin": origin}))
        if space.decode(trial)["segments"] != body:
            raise ValueError("coverage: decoded construction differs from its grid point")
        yield trial


def _round_robin(groups, rng):
    """Take turns across segment types; alternate corners and interior."""
    rng.shuffle(groups)
    for corners, interior in groups:
        rng.shuffle(corners)
        rng.shuffle(interior)
    while any(primary or secondary for primary, secondary in groups):
        for primary, secondary in groups:
            if primary or secondary:
                yield (primary or secondary).pop()
        groups = [(secondary, primary) for primary, secondary in groups]


def _hybrid_trials(space, parents, seen, explored, size):
    """Prefer a new bore for the same material sequence, within a bounded batch."""
    batch = []
    deferred = {}
    start = len(seen)
    misses = 0
    for attempt in range(8 * size):
        phase = (start + attempt) % 4
        if parents and phase in (1, 3):
            parent = space.rng.choice(parents)["genome"]
            if phase == 3 and len(parents) > 1:
                proposal = space.crossover(parent, space.rng.choice(parents)["genome"])
            else:
                proposal = space.mutate(parent)
        else:
            proposal = space.sample_wide(edges=phase == 0)
        design = space.decode(proposal)
        key, bore = observation_keys({"design": design})
        if key is None or bore is None:
            raise ValueError("coverage: incomplete decoded construction")
        if key not in seen and key not in deferred:
            # Comparing materials at fixed geometry remains possible. Only
            # defer alternate descriptions of the same bore and materials.
            materials = tuple(s["material_id"] for s in design["segments"])
            group = (bore, materials)
            if group not in explored:
                seen.add(key)
                explored.add(group)
                batch.append(proposal)
                if len(batch) == size:
                    return batch
                misses = 0
                continue
            if len(deferred) < size:
                deferred[key] = proposal
                misses = 0  # A new fallback is not a duplicate.
                continue
        misses += 1
        if misses == 32:
            break

    # A stall does not prove exhaustion. Commit only the backups we actually
    # evaluate. A variant displaced in this batch stays eligible later.
    for key, proposal in deferred.items():
        seen.add(key)
        batch.append(proposal)
        if len(batch) == size:
            break
    return batch


def run_coverage(optimizer, evaluator, space, config):
    """Use the same evaluation and Pareto selection as the classic path."""
    keys = ("geometry_constraints", "topology", "materials", "bell")
    if any(space.config.get(k, {}) != config.get(k, {}) for k in keys):
        raise ValueError("coverage: configuration differs from the search space")
    plan = coverage_plan(config)
    domain = plan["domain_size"]
    grid = guide = None
    if _closed_grid(config, space.bounds):
        count, _ = space.bounds.layouts[0]
        if (count > 2 or domain is None or domain > _GRID_LIMIT) and active_objective_weights(config):
            guide = GridRefinement(space.bounds, space.rng)
        grid = _grid_trials(space, domain, guide)
    schedule = linear_plan(config)
    history, parents = [], []
    seen, explored = set(), set()
    generations = 0

    for _ in range(schedule["generations"]):
        remaining = plan["linear_evaluations"] - len(history)
        if remaining <= 0:
            break
        size = min(schedule["population"], remaining)
        if grid is not None:
            batch = [next(grid) for _ in range(size)]
        else:
            batch = _hybrid_trials(space, parents, seen, explored, size)
        if not batch:
            break
        evaluated = optimizer.evaluate_population(batch, evaluator, config)
        generations += 1
        history.extend(evaluated)
        if guide is not None:
            guide.observe(evaluated, config)
        if grid is None and len(history) < plan["linear_evaluations"]:
            # Carry over parents for variation, never to spend another evaluation.
            keep = max(1, round(0.3 * len(evaluated)))
            parents = optimizer._rank_candidates(parents + evaluated)[:keep]

    return dict(evaluated=history, pareto_front=optimizer.pareto_front(history, config),
                evaluation_count=len(history), generations_completed=generations)
