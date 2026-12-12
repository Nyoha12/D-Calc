"""Read-only admission of one REGISTER-TARGET saved_state scenario."""
from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

from ..nonlinear import register_target as register
from ..nonlinear import state_local as local
from ..nonlinear.passive_resonator import digest
from ..reporting import register_target as native
from ..reporting import state_local as report
from ..reporting.regime_reference import read_json_source
from . import register_target as workflow
from . import state_register_context as context
from .time_domain_reference import strict_input

_LOADED_SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
_ENTRY = "tools/state_local.py"
_ENTRY_SHA256 = native.file_sha256(native.ROOT / _ENTRY)
_TERMINAL = ("manifest.json", "execution.json", "execution.closed.json", "execution.completed.json")


class UnsupportedRequest(ValueError):
    """The input describes a case outside the bounded local diagnostic."""


def _sources():
    pins = {_ENTRY: _ENTRY_SHA256}
    for path, sha in ((local.__file__, local._LOADED_SOURCE_SHA256),
                      (__file__, _LOADED_SOURCE_SHA256),
                      (report.__file__, report._LOADED_SOURCE_SHA256)):
        pins[Path(path).resolve().relative_to(native.ROOT).as_posix()] = sha
    native.verify_sources(pins)
    return pins


def _preflight(path):
    # REGISTER-TARGET validates a destination, but never creates it here.
    placeholder = Path.cwd() / (".state-local-unused-" + uuid4().hex)
    try:
        p = workflow.preflight(path, placeholder).as_dict()
    except ValueError as exc:
        if str(exc).startswith(("Only inward -1", "CLI requires real saved")):
            raise UnsupportedRequest(str(exc)) from exc
        raise
    if p["request"]["case"]["kind"] != "saved_state":
        raise UnsupportedRequest("Only saved_state plans are supported")
    workflow.check_inputs(p)
    return p


def _verify_acquisition(out, pins, p, checkpoint):
    for name, fingerprint in pins.items():
        if native.file_sha256(out / name) != fingerprint:
            raise ValueError("Acquired artifact changed: " + name)
    # The checkpoint tip commits its whole ancestry, including external parents.
    chain = native.inspect_checkpoint(native.verify_reference(checkpoint), expected_request=p["request"])
    if chain[-1][1]["context_sha256"] != p["context_sha256"]:
        raise ValueError("Acquired tip identity changed")


def _acquired(path):
    out = native.safe_path(path)
    terminal = {name: native.file_sha256(out / name) for name in _TERMINAL}
    receipt = native.read_result(out)  # strict only; never opt into historical policies
    if receipt["ok"] is not True or receipt["status"] != "complete":
        raise ValueError("Unconfirmed or partial REGISTER-TARGET result: "
                         + str(receipt.get("reason", receipt["status"])))
    execution = receipt["execution"]
    result = receipt["result"]
    p = result["plan"]
    reading = receipt["reading"]
    if p["request"]["case"]["kind"] != "saved_state":
        raise UnsupportedRequest("Only saved_state results are supported")
    # Canonical JSON distinguishes false from 0, and true from 1.
    expected_execution = dict(
        ok=True, status="complete", reason=None, manifest_sha256=terminal["manifest.json"],
        children=[dict(created=True, exit_code=0, reaped=True, collected=True, pipes_closed=True)])
    if (digest(execution) != digest(expected_execution) or result["reason"] is not None
            or reading["mode"] != "strict" or digest(reading["producer"]) != digest(p["producer"])):
        raise ValueError("Execution or producer receipt mismatch")
    manifest, source = read_json_source(out / "manifest.json")
    if source["sha256"] != terminal["manifest.json"]:
        raise ValueError("Acquired manifest changed")
    if "worker.log" not in manifest:
        raise ValueError("Worker receipt missing from manifest")
    pins = {**manifest, **terminal}
    _verify_acquisition(out, pins, p, result["checkpoint"])

    def committed(name):
        value, source = read_json_source(out / name)
        if source["sha256"] != manifest[name]:
            raise ValueError("Acquired bytes differ: " + name)
        return value

    if digest(committed("result.json")) != digest(result) or digest(committed("plan.json")) != digest(p):
        raise ValueError("Acquired result/context mismatch")
    accepted = sum(row["steps"] for row in p["request"]["plateaus"])
    counters = (result["accepted_steps"], result["new_steps_this_run"],
                p["accepted_before"], p["steps_this_run"])
    if (any(type(x) is not int for x in counters) or result["accepted_steps"] != accepted
            or not 0 <= p["accepted_before"] <= accepted
            or p["steps_this_run"] != accepted - p["accepted_before"]
            or result["new_steps_this_run"] != p["steps_this_run"]):
        raise ValueError("Completed segment counters mismatch")
    expected = dict(ok=True, status="complete", reason=None, accepted_steps=accepted,
                    hard_conforming=result["analysis"]["hard_conforming"])
    if (digest(committed("worker.log")) != digest(expected)
            or (expected["hard_conforming"] is not None and type(expected["hard_conforming"]) is not bool)):
        raise ValueError("Worker receipt mismatch")
    # Resolve only the source named in the accepted result. Output, parent and
    # steps_this_run are execution-specific and do not enter this comparison.
    fresh = _preflight(p["request_source"]["path"])
    for key in ("request", "request_source", "input_files", "metadata"):
        if digest(p[key]) != digest(fresh[key]):
            raise ValueError("Acquired request/context mismatch: " + key)
    analysis = result["analysis"]
    windows = {key: committed(name) for key, name in analysis["windows"].items()}
    reference = dict(path=str(out), context_sha256=p["context_sha256"], terminal_sha256=terminal,
                     resume=p["resume"], accepted_before=p["accepted_before"],
                     accepted_steps=result["accepted_steps"], new_steps=result["new_steps_this_run"],
                     reading=reading, checkpoint=result["checkpoint"])
    return p, dict(reference=reference, windows=windows, analysis=analysis,
                   checks=result["context_checks"], pins=pins)


def _identity(p):
    raw = strict_input(p["request"]["case"]["design"])
    metadata = raw.get("metadata") or {}
    fields = ("assembly_id", "assembly_sha256", "configuration_id", "configuration_role",
              "generated_profile_sha256", "scenario_id", "scenario_role")
    return dict(case_id=p["request"]["case"]["id"], design_id=raw.get("id"),
                scope="single_fixed_configuration", declared={k: metadata[k] for k in fields if k in metadata})


def analyze(*, plan=None, read_result=None):
    """Return a versioned report. Memory API: caller owns CPU/RAM/thread limits."""
    if (plan is None) == (read_result is None):
        raise ValueError("Exactly one plan or read_result is required")
    sources = _sources()
    if plan is not None:
        p, acquired = _preflight(plan), None
    else:
        p, acquired = _acquired(read_result)
    workflow.check_inputs(p)
    r, meta = p["request"], p["metadata"]
    # load_verified redoes case_context and verifies both native realization
    # and finite evidence. A metadata-only plan is never a scientific receipt.
    model, checks = context.load_verified(r["case"], meta, r["observation"], r["rho_kg_m3"])
    if digest(model.parameters()) != meta["model_parameters_sha256"]:
        raise ValueError("PassiveState parameter identity")
    if acquired and digest(checks) != digest(acquired["checks"]):
        raise ValueError("Acquired scientific checks differ")
    rows = []
    for i, controls in enumerate(r["plateaus"]):
        params = register.active_parameters(r, i)
        dynamics = local.diagnose(model, params, r["rho_kg_m3"], source=r["source"],
                                  port_model=r["port_model"])
        rows.append(dict(controls=controls, active_lips=params.as_dict(), local=dynamics))
    doc = report.build(p, _identity(p), rows, checks, acquired, sources)
    workflow.check_inputs(p)
    if acquired:
        ref = acquired["reference"]
        _verify_acquisition(Path(ref["path"]), acquired["pins"], p, ref["checkpoint"])
    native.verify_sources(doc["producer"]["loaded_sources_sha256"])
    _sources()
    report.encode(doc)  # same finite JSON and size contract for API and CLI
    return doc
