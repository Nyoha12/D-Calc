"""Frozen configuration obligations; no search over geometry or acoustic simulation."""
from __future__ import annotations

import math
from pathlib import Path
import runpy

# The legacy package initializers eagerly import scientific modules. The CLI
# loads this file and its one sibling by absolute path to remain stdlib only.
_reader = runpy.run_path(str(Path(__file__).resolve().parents[1] / "reporting/configuration_evidence.py"))
PREFIX, SCOPE, UNITS = (_reader[k] for k in ("PREFIX", "SCOPE", "UNITS"))
digest, encode, decode = (_reader[k] for k in ("digest", "encode", "decode"))
require, exact, ident, real, sha = (_reader[k] for k in ("require", "exact", "ident", "real", "sha"))
FIELDS = ("requirement_id", "role", "unit", "target", "tolerance", "tolerance_unit", "hard",
          "register_id", "window_or_path_id", "reference_window_id", *SCOPE[3:])
FREQUENCIES = {"played_frequency", "frequency_ratio", "passive_peak", "state_local", "spectral_peak"}
ERRORS = (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError, OSError)


def _ids(values, limit=32):
    require(type(values) is list and 1 <= len(values) <= limit
            and len({ident(v) for v in values}) == len(values), "liste d'identifiants")
    return values


def _validate(request):
    exact(request, ("schema", "base_sha", "base_tree", "design", "candidates", "scenarios",
                    "quantifier", "requirements"))
    require(request["schema"] == PREFIX + "request.v1", "version de demande")
    sha(request["base_sha"], 40)
    sha(request["base_tree"], 40)
    design = request["design"]
    require(design in ("fixed", "adjustable", "kit") and request["quantifier"] in ("per_scenario", "shared"),
            "conception ou quantificateur")
    candidates = request["candidates"]
    require(type(candidates) is list, "candidats")
    _ids([c["candidate_or_assembly_id"] for c in candidates])
    scenarios = _ids(request["scenarios"])
    allowed = set()
    for candidate in candidates:
        exact(candidate, ("candidate_or_assembly_id", "configurations"))
        for config in _ids(candidate["configurations"], 1 if design == "fixed" else 32):
            for scenario in scenarios:
                allowed.add((candidate["candidate_or_assembly_id"], config, scenario))
    requirements = request["requirements"]
    require(type(requirements) is list, "obligations")
    _ids([r["requirement_id"] for r in requirements])
    require(len(allowed) * len(requirements) <= 2048, "quota de lignes")
    occupied = set()
    intervals = {}
    for r in requirements:
        exact(r, FIELDS)
        for key in SCOPE[3:]:
            ident(r[key])
        for key in ("register_id", "window_or_path_id", "reference_window_id"):
            if r[key] is not None:
                ident(r[key])
        kind = r["role"]
        require(type(r["hard"]) is bool and kind in UNITS and r["unit"] == UNITS[kind],
                "rôle, unité ou obligation")
        t, d = real(r["target"]), real(r["tolerance"])
        cents = r["tolerance_unit"] == "cent"
        require(d >= 0 and ((cents and kind in FREQUENCIES) or r["tolerance_unit"] == r["unit"]),
                "tolérance incompatible")
        if kind in FREQUENCIES or r["unit"] == "Hz":
            require(t > 0, "cible positive")
        if kind in ("played_frequency", "frequency_ratio"):
            ident(r["register_id"])
        target = r["window_or_path_id"]
        ref = r["reference_window_id"]
        if kind == "frequency_ratio":
            require(ident(ref) != target and r["register_id"] != "drone", "référence de rapport")
        else:
            require(ref is None, "référence hors rapport")
        if target is not None and r["hard"]:
            axis = ("played_frequency" if kind == "frequency_ratio" else kind,
                    target, *(r[k] for k in SCOPE[3:]))
            if kind in FREQUENCIES:
                require(axis not in occupied, "deux cibles imposées sur une fenêtre unique")
                occupied.add(axis)
            else:
                lo, hi = intervals.get(axis, (t-d, t+d))
                bounds = max(lo, t-d), min(hi, t+d)
                require(bounds[0] <= bounds[1], "bornes disjointes")
                intervals[axis] = bounds
    require(any(r["hard"] for r in requirements), "au moins une obligation dure")
    require(len({r["control_policy_id"] for r in requirements if r["hard"]}) == 1,
            "une seule politique commune aux obligations dures")
    return allowed


def _and(statuses):
    return "fail" if "fail" in statuses else ("pass" if all(s == "pass" for s in statuses) else "unresolved")


def _exists(statuses):
    return "pass" if "pass" in statuses else ("fail" if all(s == "fail" for s in statuses) else "unresolved")


def _disjoint(a, b):
    return a["stop"] <= b["start"] or b["stop"] <= a["start"]


def _margin(r, value):
    if r["tolerance_unit"] == "cent":
        error = 1200 * math.log2(value / r["target"])
    else:
        error = value - r["target"]
    return r["tolerance"] - abs(error)


def _options(r, scope, observations):
    """Only explicit, directly observed violations fail. No matching target is unknown."""
    ratio = r["role"] == "frequency_ratio"
    kind = "played_frequency" if ratio else r["role"]
    pool = [(i, o) for i, o in enumerate(observations) if o["scope"] == scope and o["kind"] == kind]
    targets = [(i, o) for i, o in pool if o["register_id"] == r["register_id"]
               and r["window_or_path_id"] in (None, o["window_or_path_id"])]
    refs = [(i, o) for i, o in pool if ratio and o["register_id"] == "drone"
            and o["window_or_path_id"] == r["reference_window_id"]]
    result = dict(requirement_id=r["requirement_id"], hard=r["hard"], scope=scope,
                  status="unresolved", reason="missing_evidence", options=[], selected=None)
    unique = {}
    unavailable = set()
    for i, obs in targets:
        if obs["status"] != "observed":
            unavailable.add(obs["status"])
            continue
        value = obs["value"]
        reference = None
        if ratio:
            compatible = {o["observation_id"]: (j, o) for j, o in refs
                          if o["signal_id"] == obs["signal_id"] and _disjoint(obs, o)}
            if len(compatible) != 1:
                unavailable.add("unresolved")
                continue
            reference, drone = next(iter(compatible.values()))
            if drone["status"] != "observed":
                unavailable.add(drone["status"])
                continue
            value /= drone["value"]
        key = obs["observation_id"]
        unique.setdefault(key, dict(observation=i, reference=reference, value=value,
                                    margin=_margin(r, value), margin_unit=r["tolerance_unit"]))
    result["evidence_indices"] = sorted({i for i, _ in targets + refs})
    result["options"] = list(unique.values())
    if not unique:
        if len(unavailable) == 1:
            status = unavailable.pop()
            result.update(status="unresolved" if status == "budget" else status, reason=status)
        return result
    pinned = r["window_or_path_id"] is not None
    if (pinned or kind not in FREQUENCIES) and (len(unique) != 1 or unavailable):
        result["reason"] = "ambiguous_observation"
        return result
    valid = [item for item in unique.values() if item["margin"] >= 0]
    if not valid:
        if pinned or kind not in FREQUENCIES:
            result.update(status="fail", reason="outside_tolerance", selected=result["options"][0])
        else:
            result["reason"] = "no_matching_target"
    elif kind not in FREQUENCIES:
        result.update(status="pass", reason="within_tolerance", selected=valid[0])
    else:
        result["reason"] = "pending_assignment"
    return result


def _matching(edges, forbidden=None):
    """Maximum bipartite matching by augmenting paths (at most 32 left vertices)."""
    owners = {}

    def augment(left, seen):
        for right in edges[left]:
            if right in seen or (left, right) == forbidden:
                continue
            seen.add(right)
            if right not in owners or augment(owners[right], seen):
                owners[right] = left
                return True
        return False

    for left in edges:
        augment(left, set())
    return {left: right for right, left in owners.items()}


def _conflict(a, b, observations):
    # A drone can be the target of one pitch obligation and the reference
    # of many intervals. A different, partly overlapping support cannot.
    for role in ("observation", "reference"):
        if a[role] is None:
            continue
        x = observations[a[role]]
        for other in ("observation", "reference"):
            if b[other] is None:
                continue
            y = observations[b[other]]
            if x["kind"] != y["kind"] or x["signal_id"] != y["signal_id"] or _disjoint(x, y):
                continue
            if (role == "reference" or other == "reference") and x["observation_id"] == y["observation_id"]:
                continue
            return True
    return False


def _assign(rows, observations):
    # Process hard obligations first. Removing one matched edge and finding
    # another maximum matching detects ambiguity without enumerating solutions.
    reserved = set()
    for hard in (True, False):
        edges = {}
        for i, row in enumerate(rows):
            if row["hard"] != hard or row["reason"] != "pending_assignment":
                continue
            edges[i] = {observations[item["observation"]]["observation_id"]: item for item in row["options"]
                        if item["margin"] >= 0 and observations[item["observation"]]["observation_id"] not in reserved}
        matched = _matching(edges)
        for left, options in edges.items():
            right = matched.get(left)
            row = rows[left]
            if right is None or len(_matching(edges, (left, right))) == len(matched):
                row["reason"] = "ambiguous_or_insufficient_assignment"
                reserved.update(options)
            else:
                row.update(status="pass", selected=options[right], reason="unique_assignment")
                reserved.add(right)
        # Distinct IDs with overlapping sample support cannot certify two targets.
        conflicts = set()
        for i in edges:
            if rows[i]["status"] != "pass":
                continue
            for j, other in enumerate(rows):
                if i == j or other["status"] != "pass" or (hard and not other["hard"]):
                    continue
                if _conflict(rows[i]["selected"], other["selected"], observations):
                    conflicts.add(i)
        for i in conflicts:
            rows[i].update(status="unresolved", reason="overlap", selected=None)


def _candidate(request, candidate, observations):
    cid = candidate["candidate_or_assembly_id"]
    configs, scenarios = candidate["configurations"], request["scenarios"]
    grid = {}
    cells = []
    for config in configs:
        for scenario in scenarios:
            base = dict(zip(SCOPE[:3], (cid, config, scenario)))
            rows = []
            for r in request["requirements"]:
                scope = dict(base, **{k: r[k] for k in SCOPE[3:]})
                rows.append(_options(r, scope, observations))
            _assign(rows, observations)
            status = _and([row["status"] for row in rows if row["hard"]])
            cells.append(dict(base, status=status, rows=rows))
            grid[config, scenario] = status
    common = {c: _and([grid[c, s] for s in scenarios]) for c in configs}
    separate = {s: _exists([grid[c, s] for c in configs]) for s in scenarios}
    witnesses = {s: [c for c in configs if grid[c, s] == "pass"] for s in scenarios}
    status = (_exists(list(common.values())) if request["quantifier"] == "shared"
              else _and(list(separate.values())))
    return dict(candidate_or_assembly_id=cid, status=status, cells=cells,
                per_scenario=witnesses, common=[c for c in configs if common[c] == "pass"])


def evaluate(request, anchors, *, relaxations=None):
    """Return a detached report. Invalid evidence raises ValueError; never rank it."""
    request = decode(encode(request))
    report = dict(schema=PREFIX + "report.v1", request=request, request_sha256=digest(request),
                  candidates=[], selection=None, relaxations=[])
    try:
        allowed = _validate(request)
    except ERRORS as error:
        return dict(report, status="contradictory_request", reason=str(error))
    try:
        anchors = decode(encode(anchors))
        exact(anchors, ("schema", "request_sha256", "sources"))
        require(anchors["schema"] == PREFIX + "anchors.v1" and anchors["request_sha256"] ==
                report["request_sha256"], "ancrage de demande")
        if relaxations is not None:
            proposals = decode(encode(relaxations))
            require(type(proposals) is list and len(proposals) <= 32, "propositions")
            for proposal in proposals:
                exact(proposal, ("requirement_id", "proposed_tolerance"))
                require(any(r["requirement_id"] == proposal["requirement_id"]
                            and real(proposal["proposed_tolerance"]) >= r["tolerance"]
                            for r in request["requirements"]), "relaxation non applicable")
            report["relaxations"] = proposals
        observations, receipts = _reader["intake"](anchors, allowed)
        candidates = [_candidate(request, c, observations) for c in request["candidates"]]
    except ERRORS as error:
        raise ValueError(f"preuve non confirmée : {error}") from error
    accepted = [c["candidate_or_assembly_id"] for c in candidates if c["status"] == "pass"]
    unknown = [c["candidate_or_assembly_id"] for c in candidates if c["status"] == "unresolved"]
    # Existence of a conforming candidate and unique robust selection differ.
    selection = accepted[0] if len(accepted) == 1 and not unknown else None
    return dict(report, anchors=anchors, observations=observations, receipts=receipts,
                candidates=candidates, status=_exists([c["status"] for c in candidates]),
                selection=selection, unknown_competitors=unknown)
