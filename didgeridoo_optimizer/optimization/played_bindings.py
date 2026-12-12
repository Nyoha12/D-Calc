"""Bind explicit played targets to prescribed experiments on one assembly.

Pure compilation. Native assembly validation precedes this transformation and
PLAYED-SEARCH checks the resulting job (including fit and geometry) afterwards.
"""
from __future__ import annotations

import math

from ..nonlinear import register_target as rt
from ..nonlinear.passive_resonator import json_copy
from ..pipeline.design_input import _validate_annotations
from . import assembly_contract, design_contract, played_search
from .design_contract import identifier, obj, quantity, target_quantity


def _extract_targets(request):
    """Split only the working copy. A criterion id is local to a projection."""
    if type(request) is not dict or request.get("schema_version") != assembly_contract.SCHEMA:
        raise ValueError("Demande d'assemblage native requise")
    rt.unique(request.get("projections"), "projections", 64, 1)
    configurations = set()
    targets = {}
    for projection in request["projections"]:
        rt.exact(projection, {"id", "configuration", "request"}, "projection")
        pid = projection["id"]
        cid = identifier(projection["configuration"], "configuration")
        configurations.add(cid)
        local = projection["request"]
        if type(local) is not dict or local.get("schema_version") != design_contract.SCHEMA:
            raise ValueError(f"{pid} : demande locale native requise")
        rt.unique(local.get("criteria"), f"{pid}.criteria", 64, 1)
        remaining = []
        for criterion in local["criteria"]:
            if criterion.get("observable") != "played_frequency":
                remaining.append(criterion)
                continue
            name = f"{pid}:{criterion['id']}"
            required = {"id", "observable", "level", "unit", "target", "tolerance", "role"}
            obj(criterion, required | {"scope", "metadata"}, name, required)
            if (criterion["level"] != "played" or criterion["unit"] != "Hz"
                    or criterion["role"] not in ("hard", "observe")):
                raise ValueError(f"{name} : fréquence jouée en Hz, rôle hard ou observe requis")
            if any(parent.get("scope", {}) != {} for parent in (request, local, criterion)):
                raise ValueError(f"{name} : portée supplémentaire non délégable")
            tol, dimension = quantity(criterion["tolerance"])
            if tol <= 0 or dimension not in ("frequency", "cent"):
                raise ValueError(f"{name} : tolérance positive en Hz ou cent requise")
            targets[pid, criterion["id"]] = cid, criterion
        if not remaining:
            raise ValueError(f"{pid} : conserver au moins un critère statique")
        local["criteria"] = remaining
    return configurations, targets


def _windows(scenario):
    """Key each window by its effective control history and absolute step range.

    A native window stays inside one plateau. Adjacent equal controls do not
    restart the solver. Neither splitting such a plateau, changing labels or
    observation parameters, nor adding later commands creates new samples.
    """
    template = scenario["template"]
    clock = (scenario["configuration"], rt.sample_rate(template), template["rho_kg_m3"])
    history = []
    offset = 0
    plateaus = {}
    for index, plateau in enumerate(template["plateaus"]):
        active = rt.active_parameters(template, index)
        if not history or active != history[-1][1]:
            history.append((offset, active))
        plateaus[plateau["id"]] = (clock, tuple(history)), offset
        offset += plateau["steps"]
    windows = {}
    for window in template["windows"]:
        track, offset = plateaus[window["plateau"]]
        windows[window["id"]] = track, offset + window["start_step"], offset + window["stop_step"]
    return windows


def _pitch_range(criterion, band):
    """Intersect one hard frequency constraint with a closed range in Hz."""
    lo, hi = band
    if "minimum" in criterion:
        lo = max(lo, quantity(criterion["minimum"], "frequency")[0])
    if "maximum" in criterion:
        hi = min(hi, quantity(criterion["maximum"], "frequency")[0])
    if "target" in criterion:
        target = target_quantity(criterion["target"], "frequency")
        tol, dimension = quantity(criterion["tolerance"])
        if dimension == "cent":
            # Round outwards in this contradiction check only. REGISTER-TARGET
            # retains the original target/tolerance and evaluates its own law.
            try:
                exponent = math.nextafter(tol / 1200, math.inf)
                scale = math.nextafter(2.0 ** exponent, math.inf)
            except OverflowError:
                return lo, hi  # inconclusive, keep any explicit bounds
            left, right = target / scale, target * scale
        else:
            # Subtraction in the native residual can round to the tolerance
            # even if an endpoint is several ULPs away after cancellation.
            tol = math.nextafter(tol, math.inf)
            left, right = target - tol, target + tol
        lo = max(lo, math.nextafter(left, -math.inf))
        hi = min(hi, math.nextafter(right, math.inf))
    return lo, hi


def _check_hard_pitch(template, windows, link):
    # Only the very same samples with the same observation protocol must give
    # the same scalar. Partial overlap alone cannot establish a contradiction.
    initial = _pitch_range(link, template["observation"]["band_hz"])
    ranges = {windows[wid]: initial for wid in link["windows"]}
    for other in template["criteria"]:
        if other["role"] != "hard" or other["observable"] != "played_frequency":
            continue
        for wid in other["windows"]:
            key = windows[wid]
            if key in ranges:
                lo, hi = ranges[key] = _pitch_range(other, ranges[key])
                if lo > hi:
                    raise ValueError(f"{link['id']} et {other['id']} : hauteurs incompatibles sur {wid}")


def _append(scenario, windows, spec, observable, selected, occupied=None):
    """Add an explicit native target. Ratios can reuse the pitches they relate."""
    template = scenario["template"]
    lo, hi = template["observation"]["band_hz"]
    name = spec["id"]
    if observable == "frequency_ratio":
        lo, hi = lo / hi, hi / lo
    target = target_quantity(spec["target"], rt.DIMENSIONS[observable][0])
    if not lo <= target <= hi:
        raise ValueError(f"{name} : cible hors bande observable [{lo}, {hi}]")
    if type(selected) is not list or not 1 <= len(selected) <= 16:
        raise ValueError(f"{name} : fenêtres explicites requises")
    for wid in selected:
        identifier(wid, "window")
        if wid not in windows:
            raise ValueError(f"{name} : fenêtre inconnue {wid}")
        track, start, stop = windows[wid]
        if stop - start < template["observation"]["frame_steps"]:
            raise ValueError(f"{name} : fenêtre {wid} trop courte pour une trame")
        if occupied is not None:
            ranges = occupied.setdefault(track, [])
            for left, right, other in ranges:
                if other != name and start < right and left < stop:
                    raise ValueError(f"{name} et {other} : fenêtres de jeu superposées")
            ranges.append((start, stop, name))
    if observable == "played_frequency" and spec["role"] == "hard":
        _check_hard_pitch(template, windows, spec)
    template["criteria"].append(json_copy(dict(
        id=name, observable=observable, windows=selected, role=spec["role"],
        target=spec["target"], tolerance=spec["tolerance"],
    )))


def _compile(request, scenarios, bindings, intervals):
    configurations, targets = _extract_targets(request)
    rt.unique(scenarios, "scenarios", played_search.LIMITS["scenarios"], 1)
    by_id, windows = {}, {}
    for scenario in scenarios:
        required = {"id", "configuration", "template"}
        obj(scenario, required | {"steps_per_call"}, "scenario", required)
        identifier(scenario["configuration"], "configuration")
        rt.validate_request(scenario["template"])
        played_search.validate_steps_per_call(scenario, scenario["template"])
        by_id[scenario["id"]] = scenario
        windows[scenario["id"]] = _windows(scenario)
    if {s["configuration"] for s in scenarios} != configurations:
        raise ValueError("Les scénarios doivent couvrir exactement les configurations")

    # PLAYED-SEARCH accepts at most 512 scalar criterion rows per candidate.
    binding_ids = rt.unique(bindings, "bindings", 512)
    if binding_ids & rt.unique(intervals, "intervals", 256):
        raise ValueError("Identifiant commun à une liaison et un intervalle")
    links, occupied = [], {}
    for binding in bindings:
        rt.exact(binding, {"id", "projection", "criterion", "scenario", "windows"}, "binding")
        pair = (identifier(binding["projection"], "projection"), identifier(binding["criterion"], "criterion"))
        if pair not in targets:
            raise ValueError(f"{pair[0]}:{pair[1]} : cible de jeu absente ou déjà liée")
        cid, criterion = targets.pop(pair)
        sid = identifier(binding["scenario"], "scenario")
        if sid not in by_id or by_id[sid]["configuration"] != cid:
            raise ValueError(f"{sid} : scénario attendu pour la configuration {cid}")
        link = dict(binding, configuration=cid, role=criterion["role"],
                    target=criterion["target"], tolerance=criterion["tolerance"])
        _append(by_id[sid], windows[sid], link, "played_frequency", link["windows"], occupied)
        links.append(link)
    if targets:
        raise ValueError("Fréquences jouées sans liaison : " + ", ".join(f"{p}:{c}" for p, c in targets))

    for interval in intervals:
        rt.exact(interval, {"id", "scenario", "denominator", "numerator", "target",
                            "tolerance", "role"}, "interval")
        sid = identifier(interval["scenario"], "scenario")
        if sid not in by_id:
            raise ValueError(f"{sid} : scénario d'intervalle inconnu")
        interval["configuration"] = by_id[sid]["configuration"]
        # Native frequency_ratio divides the second observation by the first.
        _append(by_id[sid], windows[sid], interval, "frequency_ratio",
                [interval["denominator"], interval["numerator"]])

    for scenario in scenarios:
        # Recheck native ids, quotas, dimensions and independent ratio windows.
        rt.validate_request(scenario["template"])
    return dict(request=request, scenarios=scenarios, links=links, intervals=intervals)


def compile_bindings(request, scenarios, bindings, intervals):
    """Return detached JSON views or reject the entire mapping without mutation."""
    try:
        # Expand shared YAML objects before editing per-configuration copies.
        # Assembly expressions have their own depth limits, distinct from RT.
        _validate_annotations(request, "request", set())
        for value in (scenarios, bindings, intervals):
            rt.bounded_json(value)
        return _compile(*(json_copy(value) for value in (request, scenarios, bindings, intervals)))
    except (TypeError, KeyError, OverflowError, RecursionError) as exc:
        raise ValueError(f"Structure ou valeur de jeu invalide : {exc}") from exc
