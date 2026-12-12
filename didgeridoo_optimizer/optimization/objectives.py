from __future__ import annotations

import math
from numbers import Real
from typing import Any, Mapping, Sequence

from ..geometry.models import Design


LINEAR_OBJECTIVE_NAMES = frozenset(
    {
        "drone_f0",
        "impedance_peaks",
        "peak_quality_Q",
        "harmonicity",
        "backpressure",
        "radiation_brightness",
        "exit_hf_radiation",
        "toot",
        "fabrication_simplicity",
        "material_simplicity",
        "beginner_robustness",
        "expert_robustness",
    }
)
INJECTED_OBJECTIVE_NAMES = frozenset({"nonlinear_threshold", "nonlinear_stability"})
SUPPORTED_OBJECTIVE_NAMES = LINEAR_OBJECTIVE_NAMES | INJECTED_OBJECTIVE_NAMES
UNKNOWN_ENABLED_OBJECTIVE_WARNING_PREFIX = "unknown_enabled_objective"


def active_objective_weights(config: Mapping[str, Any] | None) -> dict[str, float]:
    objectives = dict((config or {}).get("objectives", {}) or {})
    active: dict[str, float] = {}
    for raw_name, objective_cfg in objectives.items():
        name = str(raw_name)
        cfg = dict(objective_cfg or {})
        if not bool(cfg.get("enabled", False)):
            continue
        weight = float(cfg.get("weight", 1.0))
        if weight <= 0.0 or name not in SUPPORTED_OBJECTIVE_NAMES:
            continue
        active[name] = weight
    return active


def unknown_enabled_objectives(config: Mapping[str, Any] | None) -> list[str]:
    objectives = dict((config or {}).get("objectives", {}) or {})
    unknown: list[str] = []
    for raw_name, objective_cfg in objectives.items():
        name = str(raw_name)
        cfg = dict(objective_cfg or {})
        if bool(cfg.get("enabled", False)) and name not in SUPPORTED_OBJECTIVE_NAMES:
            unknown.append(name)
    return sorted(unknown)


def objective_config_warnings(config: Mapping[str, Any] | None) -> list[str]:
    return [
        f"{UNKNOWN_ENABLED_OBJECTIVE_WARNING_PREFIX}:{name}"
        for name in unknown_enabled_objectives(config)
    ]


def score_objectives(features: Mapping[str, Any], design: Design, config: Mapping[str, Any] | None) -> dict[str, float]:
    objectives = dict((config or {}).get("objectives", {}) or {})
    scores: dict[str, float] = {}
    for raw_name, objective_cfg in objectives.items():
        name = str(raw_name)
        if not bool(dict(objective_cfg or {}).get("enabled", False)):
            continue
        if name not in LINEAR_OBJECTIVE_NAMES:
            continue
        cfg = dict(objective_cfg or {})
        if name == "drone_f0":
            f0 = features.get("f0_hz")
            target_range = cfg.get("target_range_hz", [55.0, 75.0])
            if f0 is None:
                value = 0.0
            else:
                lo, hi = float(target_range[0]), float(target_range[1])
                center = 0.5 * (lo + hi)
                half = max(0.5 * (hi - lo), 1e-9)
                value = max(0.0, 1.0 - abs(float(f0) - center) / half)
        elif name == "impedance_peaks":
            value = min(1.0, float(features.get("peak_count", 0)) / 8.0)
        elif name == "peak_quality_Q":
            q = features.get("fundamental_q")
            if q is None:
                value = 0.0
            else:
                target_mode = str(cfg.get("target_mode", "balanced"))
                target = 12.0 if target_mode == "balanced" else 20.0
                value = max(0.0, 1.0 - abs(float(q) - target) / max(target, 1e-9))
        elif name == "harmonicity":
            err = features.get("harmonicity_error")
            value = 0.0 if err is None else max(0.0, 1.0 - float(err) / 0.5)
        elif name == "backpressure":
            bp = float(features.get("backpressure_proxy", 0.0))
            value = bp / (bp + 1e6)
        elif name == "radiation_brightness":
            bright = max(
                0.0,
                float(features.get("radiation_brightness_ratio", features.get("brightness_proxy", 0.0))),
            )
            value = bright / (bright + 1.0)
        elif name == "exit_hf_radiation":
            raw = max(0.0, float(features.get("exit_hf_radiation_proxy", 0.0)))
            reference = max(float(cfg.get("reference_value", 1.0e-5)), 1e-18)
            normalized = raw / reference
            value = normalized / (normalized + 1.0)
        elif name == "toot":
            ratio = features.get("toot_ratio")
            quality = features.get("toot_quality")
            if ratio is None:
                value = 0.0
            else:
                lo, hi = [float(v) for v in cfg.get("preferred_ratio_range", [2.5, 3.2])]
                center = 0.5 * (lo + hi)
                half = max(0.5 * (hi - lo), 1e-9)
                ratio_score = max(0.0, 1.0 - abs(float(ratio) - center) / half)
                value = 0.5 * ratio_score + 0.5 * float(quality or 0.0)
        elif name == "fabrication_simplicity":
            value = 1.0 / max(design.segment_count, 1)
        elif name == "material_simplicity":
            value = 1.0 / max(len(set(design.material_ids)), 1)
        elif name == "beginner_robustness":
            confidence = float(features.get("model_confidence", 0.0))
            q = float(features.get("fundamental_q") or 0.0)
            value = max(0.0, min(1.0, 0.7 * confidence + 0.3 * max(0.0, 1.0 - q / 30.0)))
        elif name == "expert_robustness":
            confidence = float(features.get("model_confidence", 0.0))
            q = float(features.get("fundamental_q") or 0.0)
            value = max(0.0, min(1.0, 0.5 * confidence + 0.5 * min(q / 20.0, 1.0)))
        else:
            continue
        scores[name] = float(value)
    return scores


def _finite_number(value: Any) -> bool:
    try:
        return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def required_objective_errors(config: Mapping[str, Any] | None) -> list[str]:
    """The classic optimizer has two checks, independent of score weights."""
    errors = []
    for name, cfg in ((config or {}).get("objectives") or {}).items():
        if not cfg or cfg.get("enabled", False) is False or cfg.get("hard_constraint", False) is False:
            continue
        if cfg["enabled"] is not True or cfg["hard_constraint"] is not True:
            errors.append(f"{name}: enabled and hard_constraint must be booleans")
        elif name == "drone_f0":
            bounds = cfg.get("target_range_hz", [55.0, 75.0])
            if not (isinstance(bounds, (list, tuple)) and len(bounds) == 2
                    and all(_finite_number(v) for v in bounds) and bounds[0] <= bounds[1]):
                errors.append("drone_f0: hard_constraint requires a finite ordered target_range_hz [min, max]")
        elif name != "impedance_peaks":
            errors.append(f"{name}: unsupported hard_constraint in the classic optimizer")
    return errors


def check_required_objectives(config: Mapping[str, Any] | None) -> None:
    errors = required_objective_errors(config)
    if errors:
        raise ValueError("; ".join(errors))


def hard_constraints_ok(features: Mapping[str, Any], design: Design, config: Mapping[str, Any] | None) -> bool:
    # A supplied design can still be analysed, but missing checks do not pass.
    if required_objective_errors(config):
        return False
    for name, cfg in ((config or {}).get("objectives") or {}).items():
        if not cfg or not cfg.get("enabled") or not cfg.get("hard_constraint"):
            continue
        if name == "drone_f0":
            f0 = features.get("f0_hz")
            lo, hi = cfg.get("target_range_hz", [55.0, 75.0])
            if not _finite_number(f0) or not lo <= f0 <= hi:
                return False
        elif name == "impedance_peaks":
            count = features.get("peak_count")
            if not _finite_number(count) or count < 1 or int(count) != count:
                return False
    return True


def admissible(candidate: Mapping[str, Any], config: Mapping[str, Any] | None) -> bool:
    """Reject missing or conflicting verdicts before coercion, quotas and deduplication."""
    result = candidate.get("result", candidate)
    if not isinstance(result, Mapping):
        return False
    if "valid" not in candidate and "valid" not in result:
        return False
    if candidate.get("valid", True) is not True or result.get("valid", True) is not True:
        return False
    features = result.get("features", {})
    return isinstance(features, Mapping) and hard_constraints_ok(features, result.get("design"), config)


def admissible_candidates(candidates: Sequence[Mapping[str, Any]], config: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    check_required_objectives(config)
    return [candidate for candidate in candidates if admissible(candidate, config)]


def penalties(design: Design, features: Mapping[str, Any], config: Mapping[str, Any] | None) -> dict[str, float]:
    materials_cfg = dict(dict((config or {}).get("materials", {}) or {}).get("complexity_penalty", {}) or {})
    material_change_weight = float(materials_cfg.get("extra_penalty_per_material_change", 0.03))
    material_changes = sum(1 for a, b in zip(design.material_ids[:-1], design.material_ids[1:]) if a != b)
    geometry_soft = float(design.metadata.get("geometry_soft_penalty", 0.0))
    topology_penalty = 0.0 if all(segment.kind in {"mouthpiece", "cylinder", "cone", "flare_conical", "flare_exponential", "flare_powerlaw"} for segment in design.segments) else 1.0
    low_confidence_penalty = max(0.0, 1.0 - float(features.get("model_confidence", 0.0)))
    segment_count_penalty = max(0.0, (design.segment_count - 6) / 10.0)
    result = {
        "segment_count_penalty": float(segment_count_penalty),
        "material_change_penalty": float(material_changes * material_change_weight),
        "topology_penalty": float(topology_penalty),
        "low_confidence_penalty": float(low_confidence_penalty),
        "geometry_soft_penalty": float(geometry_soft),
    }
    result["total_penalty"] = float(sum(result.values()))
    return result


def aggregate_score(objective_scores: Mapping[str, float], penalties_map: Mapping[str, float], config: Mapping[str, Any] | None) -> float:
    active_weights = active_objective_weights(config)
    weighted_sum = 0.0
    total_weight = 0.0
    for raw_name, score in objective_scores.items():
        name = str(raw_name)
        if name not in active_weights:
            continue
        weight = active_weights[name]
        weighted_sum += weight * float(score)
        total_weight += weight
    normalized = weighted_sum / total_weight if total_weight > 0.0 else 0.0
    total_penalty = float(penalties_map.get("total_penalty", 0.0))
    return float(normalized - total_penalty)
