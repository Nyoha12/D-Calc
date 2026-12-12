from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..optimization.objectives import admissible_candidates
from ..optimization.profile_identity import candidate_identity
from ..optimization.selector import FinalSelector


def diversity_key(candidate: Mapping[str, Any]) -> tuple[Any, ...]:
    return candidate_identity(candidate)


def deduplicate(candidates: Sequence[Mapping[str, Any]], config: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    best_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    for candidate in admissible_candidates(candidates, config):
        normalized = dict(candidate)
        key = diversity_key(normalized)
        current = best_by_key.get(key)
        current_score = float((current or {}).get('aggregate_score', dict((current or {}).get('result', {}) or {}).get('aggregate_score', float('-inf'))))
        candidate_score = float(normalized.get('aggregate_score', dict(normalized.get('result', {}) or {}).get('aggregate_score', float('-inf'))))
        if current is None or candidate_score > current_score:
            best_by_key[key] = normalized
    return list(best_by_key.values())


def rank(candidates: Sequence[Mapping[str, Any]], config: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    cfg = dict(config or {})
    method = str(dict(cfg.get('optimization', {}) or {}).get('final_selector', 'knee'))
    selector = FinalSelector()
    ranked = selector.rank_top_n(candidates, len(candidates), method, cfg)
    for index, candidate in enumerate(ranked, start=1):
        candidate['report_rank'] = index
        candidate['report_diversity_key'] = diversity_key(candidate)
    return ranked
