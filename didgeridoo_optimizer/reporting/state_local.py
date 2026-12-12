"""Versioned JSON and concise French output; no score or inferred played note."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..nonlinear.passive_resonator import digest
from . import register_target as native

_LOADED_SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
SCHEMA = "dcalc.state_local.report.v1"
MAX_BYTES = 8 * 1024**2
_OBSERVABLES = ("status", "reason", "frequency_hz", "spectral_peak_hz", "passage_frequency_hz",
                "activity_rms_pa", "duration_s", "drift_cents", "dispersion_cents")


def encode(doc):
    payload = json.dumps(doc, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(payload.encode("utf-8")) + 1 > MAX_BYTES:
        raise ValueError("STATE-LOCAL JSON exceeds 8 MiB")
    return payload


def build(plan, identity, rows, checks, acquired, sources):
    r, meta = plan["request"], plan["metadata"]
    domain = meta["evidence"]["domain_hz"]
    windows = []
    for window in r["windows"]:
        if acquired:
            observation = acquired["windows"][window["id"]]
            summary = {k: observation.get(k) for k in _OBSERVABLES}
        else:
            summary = dict.fromkeys(_OBSERVABLES)
            summary.update(status="unavailable", reason="no_result")
        windows.append(dict(window=window, observation=summary))
    obligations = dict(criteria=None, conformity=None, hard_conforming=None, reason="no_result")
    if acquired:
        obligations = {k: acquired["analysis"][k] for k in ("criteria", "conformity", "hard_conforming")}
    for row in rows:
        for mode in row["local"]["modes"] or []:
            hz = mode["discrete_frequency_hz"]
            mode["in_training_band"] = None if hz is None else domain[0] <= hz <= domain[1]
    return dict(schema=SCHEMA, ok=True, input_mode="read_result" if acquired else "plan",
                producer=native.provenance(), diagnostic_sources_sha256=sources,
                request_source=plan["request_source"], request_sha256=digest(r),
                scenario=identity, case=r["case"], reference_lips=r["reference_lips"],
                rho_kg_m3=r["rho_kg_m3"], source=r["source"], port_model=r["port_model"],
                input_files=plan["input_files"], acoustic_context=meta, checks=checks,
                dc_coverage="extrapolated" if domain[0] > 0 else "in_training_domain",
                qualification=dict(dynamics="inferred_local_only", lips="to_calibrate",
                                   modes="full_state", port_observability="not_established",
                                   observations="verified_series" if acquired else "unavailable",
                                   physical_validation="not_validated"),
                plateaus=rows, acquisition=acquired["reference"] if acquired else None,
                observation_protocol=r["observation"], windows=windows,
                requested_criteria=r["criteria"], obligations=obligations)


_LABELS = {
    "stable": "Équilibre stable ; une petite perturbation décroît.",
    "unstable": "Équilibre instable ; au moins un mode croît.",
    "marginal": "Équilibre marginal ; signe indéterminé.",
    "boundary": "Équilibre à une frontière ; tangente non établie.",
    "contact": "Contact ; branche libre non applicable.",
    "ambiguous": "Équilibre ambigu ; aucune branche sélectionnée.",
    "unresolved": "Diagnostic numérique non résolu.",
    "unsupported": "Conditions hors domaine du diagnostic.",
}
_REASONS = {
    "no_result": "aucun résultat fourni",
    "insufficient_window": "fenêtre trop courte",
    "low_ac": "activité insuffisante",
    "unresolved_frame_or_sensitivity": "périodicité non résolue",
    "temporal_drift_or_dispersion": "dérive ou dispersion excessive",
    "requires_ideal_conjugate_inward": "source idéale, port conjugué et signe inward requis",
    "sample_rate_outside_register_domain": "fréquence d’échantillonnage hors domaine",
    "equilibrium_not_unique": "plusieurs branches ou racines ambiguës",
    "equilibrium_not_established": "aucun équilibre unique établi",
    "not_free": "contact des lèvres",
    "non_regular_equilibrium": "ouverture ou différence de pression à une frontière",
    "native_boundary": "proximité d’une frontière au pas médian",
    "uniqueness_not_established": "marge d’unicité insuffisante au pas médian",
    "equilibrium_residual": "résidu d’équilibre excessif",
    "affine_port_residual": "écart excessif de la charge affine",
    "singular_midpoint": "élimination singulière au pas médian",
    "nonfinite_tangent": "tangente non finie",
    "spectral_residual": "désaccord spectral ou résidu excessif",
    "nonfinite_spectrum": "spectre non fini",
    "conjugacy": "conjugaison des pôles non établie",
    "ambiguous_real_pair": "nature réelle ou oscillante incertaine",
    "zero_multiplier": "taux logarithmique non représentable",
    "requested_observable_unavailable": "observable indisponible",
    "unsupported_obligation": "obligation non prise en charge",
}


def _number(value):
    return f"{value:.8g}".replace(".", ",")


def describe(local):
    """Describe modes only. The caller must report observations separately."""
    lines = [_LABELS[local["status"]]]
    if local["reason"]:
        lines.append("Motif : " + _REASONS.get(local["reason"], local["reason"]) + ".")
    if local["equilibrium"]:
        eq = local["equilibrium"]
        lines.append(f"Pression acoustique d’équilibre : {_number(eq['downstream_pa'])} Pa ; "
                     f"ouverture : {_number(1000 * eq['h_m'])} mm.")
    if local["modes"]:
        for i, mode in enumerate(local["modes"]):
            if i not in (local["dominant_index"], local["oscillatory_index"]) and mode["status"] != "unstable":
                continue
            label = "du mode dominant" if i == local["dominant_index"] else (
                "du premier mode oscillant" if i == local["oscillatory_index"] else "du mode instable")
            if mode["kind"] == "real":
                description = "Pôle réel, sans hauteur"
            else:
                hz = f"{mode['discrete_frequency_hz']:.4f}".replace(".", ",")
                description = f"Mode local discret : {hz} Hz"
                if mode.get("in_training_band") is False:
                    description += " (hors bande)"
            rate_label = "Taux brut (signe indéterminé)" if mode["status"] == "marginal" else "Taux"
            lines.append(f"{description}. {rate_label} {label} : {_number(mode['growth_s_inv'])} s⁻¹.")
    return "\n".join(lines)


def render(doc):
    case = doc["scenario"]
    domain = doc["acoustic_context"]["evidence"]["domain_hz"]
    lines = [f"STATE-LOCAL — {case['case_id']} / {case['design_id']} ; configuration fixe.",
             f"Domaine acoustique déclaré : {_number(domain[0])} à {_number(domain[1])} Hz."]
    if case["declared"]:
        lines.append("Identification déclarée : " + json.dumps(case["declared"], ensure_ascii=False))
    if doc["dc_coverage"] == "extrapolated":
        lines.append("À 0 Hz : extrapolation du modèle, aucune mesure de pression statique.")
    lines.append("Modes de l’état complet : leur visibilité au port n’est pas établie ; "
                 "un mode ne garantit pas de pic de pression.")
    for row in doc["plateaus"]:
        c = row["controls"]
        lines += ["", f"Plateau {c['id']} : commande {_number(c['pressure_pa'])} Pa, "
                  f"lèvres {_number(c['resonance_hz'])} Hz, amortissement {_number(c['damping_ratio'])}.",
                  describe(row["local"])]
        selected = [w for w in doc["windows"] if w["window"]["plateau"] == c["id"]]
        if not selected:
            lines.append("Note jouée : non observée (aucune fenêtre prescrite).")
        for window in selected:
            obs = window["observation"]
            reason = _REASONS.get(obs["reason"], obs["reason"])
            value = (f"non observée ({reason})" if obs["frequency_hz"] is None
                     else _number(obs["frequency_hz"]) + " Hz selon le protocole")
            spec = window["window"]
            lines.append(f"Fenêtre {spec['id']} [{spec['start_step']}, {spec['stop_step']}[ pas "
                         f"— Note jouée : {value}.")
            for key, label, unit in (("activity_rms_pa", "Pression efficace centrée", "Pa"),
                                     ("spectral_peak_hz", "Pic spectral", "Hz"),
                                     ("passage_frequency_hz", "Passages", "Hz")):
                if obs[key] is not None:
                    lines.append(f"  {label} : {_number(obs[key])} {unit}.")
    obligations = doc["obligations"]
    if obligations["criteria"] is not None:
        verdict = {"conforming": "conforme", "violated": "non conforme",
                   "unresolved": "indéterminée", "descriptive": "descriptive"}
        statuses = {"pass": "satisfait", "fail": "non satisfait",
                    "unsupported": "non pris en charge", "unresolved": "non résolu"}
        lines.append("\nConformité de l’expérience : " + verdict[obligations["conformity"]])
        for c in obligations["criteria"]:
            role = "obligatoire" if c["role"] == "hard" else "observation"
            lines.append(f"  {c['id']} ({role}) : {statuses[c['status']]}"
                         + (" — " + _REASONS.get(c["reason"], c["reason"]) if c["reason"] else ""))
    else:
        lines.append("\nCritères de jeu non évalués : aucun résultat fourni.")
    lines.append("Modèle V2 à calibrer. Aucun seuil, toot, timbre, transition ou verdict global de jouabilité.")
    return "\n".join(lines)
