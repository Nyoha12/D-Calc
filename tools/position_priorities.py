"""Départager les affectations conformes de T19, sans altérer la faisabilité."""
from fractions import Fraction
from itertools import groupby
import math
import re
import sys

from tools import configuration_diagnostic as diagnostic
from tools import musical_comparison as comparison
from tools import musical_request as music
from tools import position_search as search
from tools import position_targets as cart
from tools.configuration_evidence import _api as evidence, digest
from tools.musical_comparison import EvidenceError


_MAX_PRIORITIES = 64


def _priorities(plan, preferences, interval_preferences):
    music._group(preferences, "préférences", 0, _MAX_PRIORITIES)
    music._group(interval_preferences, "préférences d'intervalle", 0, _MAX_PRIORITIES)
    if len(preferences) + len(interval_preferences) > _MAX_PRIORITIES:
        raise ValueError("64 préférences au total maximum")
    local = {(s["slot_id"], r["requirement_id"]): r
             for s in plan["slots"] for r in s["requirements"]}
    links = {r["interval_id"]: r for r in plan["intervals"]}
    ordered, seen = {}, set()

    def add(rank, key, row, kind, **identity):
        if type(rank) is not int or not 0 <= rank <= 1000:
            raise ValueError("rang entier de 0 à 1 000 attendu")
        if rank in ordered or key in seen:
            raise ValueError("rang ou préférence répétés")
        seen.add(key)
        ordered[rank] = dict(rank=rank, kind=kind, **identity, target=row["target"],
                             unit=row.get("unit", "1"), hard=row["hard"])

    for fields in preferences:
        rank, slot, name = music._group(fields, "préférence", 3, 3)
        key = (evidence["ident"](slot), evidence["ident"](name))
        if key not in local or local[key]["role"] not in ("played_frequency", "frequency_ratio"):
            raise ValueError("fréquence jouée ou rapport local d'un rôle attendu")
        add(rank, key, local[key], local[key]["role"], slot_id=slot, requirement_id=name)
    for fields in interval_preferences:
        rank, name = music._group(fields, "préférence d'intervalle", 2, 2)
        if evidence["ident"](name) not in links:
            raise ValueError("intervalle demandé attendu")
        add(rank, name, links[name], "interval", interval_id=name)
    return [ordered[rank] for rank in sorted(ordered)]


def _cents(factor):
    # log1p préserve aussi une différence d'une unité entre deux grands entiers.
    return 1200 * math.log1p((factor.numerator - factor.denominator) / factor.denominator) / math.log(2)


def _error(priority, row):
    """Lire seulement le choix déjà établi. Aucune nouvelle affectation T13."""
    if priority["kind"] == "interval":
        value = row["ratio"]
        if value is None:
            return None
        proof = dict(departure=row["departure"], arrival=row["arrival"])
    else:
        selected = row["selected"]
        if row["status"] != "pass" or row["reason"] != "unique_assignment" or selected is None:
            return None
        value = selected["value"]
        proof = dict(observation=selected["observation"], reference=selected["reference"])
    target = priority["target"]
    # Ne pas arrondir value / target avant la comparaison. Le rapport T13
    # ou T18 lui-même est en revanche celui du moteur, sans le recalculer.
    factor = Fraction(max(value, target)) / Fraction(min(value, target))
    cents = _cents(factor)
    detail = dict(rank=priority["rank"], value=value, target=target, status=row["status"],
                  factor=str(factor), absolute_cents=cents, signed_cents=-cents if value < target else cents,
                  **proof)
    return factor, detail


def _key(vectors):
    """Une colonne par rang, du pire au meilleur scénario pour chacun."""
    return tuple(tuple(sorted(column, reverse=True)) for column in zip(*vectors, strict=True))


class _Group:
    """Minimum commun ou local, nombre exact d'ex æquo et mémoire bornée."""

    def __init__(self, scenario_id):
        self.best = None
        self.report = dict(scenario_id=scenario_id, ranked=0, unranked=0, tie_count=0,
                           examples=[], unranked_example=None)

    def consider(self, visit, assignment, scenarios, priorities):
        report = self.report
        vectors, details = [], []
        for scenario in scenarios:
            name = scenario["scenario_id"]
            rows = {(slot, row["requirement_id"]): row
                    for slot, cell in zip(assignment, scenario["cells"], strict=True)
                    for row in cell["rows"]}
            rows.update({r["interval_id"]: r for r in scenario["intervals"]})
            vector, errors = [], []
            for p in priorities:
                key = p["interval_id"] if p["kind"] == "interval" else (p["slot_id"], p["requirement_id"])
                result = _error(p, rows[key])
                if result is None:
                    report["unranked"] += 1
                    if report["unranked_example"] is None:
                        report["unranked_example"] = dict(visit=visit, assignment=assignment,
                                                          scenario_id=name, rank=p["rank"],
                                                          reason=rows[key]["reason"])
                    return
                factor, detail = result
                vector.append(factor)
                errors.append(detail)
            vectors.append(vector)
            details.append(dict(scenario_id=name, errors=errors))
        score = _key(vectors)
        report["ranked"] += 1
        if self.best is None or score < self.best:
            self.best = score
            report.update(tie_count=0, examples=[])
        if score == self.best:
            report["tie_count"] += 1
            if len(report["examples"]) < 2:
                report["examples"].append(dict(visit=visit, assignment=assignment, scenarios=details))


def _candidate(candidate, groups):
    cid = candidate["candidate_or_assembly_id"]
    result = dict(candidate_or_assembly_id=cid, limits=[], tie_count=0, groups=[], score=None)
    # Un seul scénario impossible peut éliminer le candidat per_scenario,
    # même si d'autres scénarios ont des témoins ou des inconnues.
    if candidate["status"] == "fail":
        return result, None
    if not candidate["exhaustive"]:
        result["limits"].append("budget_exhausted")
    summaries = [candidate["shared"]] if None in groups else candidate["per_scenario"].values()
    if any(s["counts"]["unresolved"] for s in summaries):
        result["limits"].append("unresolved_assignment")
    result["groups"] = [group.report for group in groups.values()]
    if any(g["unranked"] for g in result["groups"]):
        result["limits"].append("missing_criterion")
    if any(group.best is None for group in groups.values()):
        return result, None

    if None in groups:
        score = groups[None].best
    else:
        # Améliorer une seule coordonnée améliore strictement sa colonne
        # triée. On combine les minima locaux, jamais le produit des visites.
        score = _key([[column[0] for column in group.best] for group in groups.values()])
    result["tie_count"] = math.prod(g["tie_count"] for g in result["groups"])
    result["score"] = [[_cents(factor) for factor in column] for column in score]
    return result, score


class _Ranking:
    def __init__(self, preferences, interval_preferences):
        self.preferences = preferences
        self.interval_preferences = interval_preferences

    def prepare(self, request, plan, domains):
        self.priorities = _priorities(plan, self.preferences, self.interval_preferences)
        visits = sum(min(plan["budget"], d["total"]) for d in domains)
        rows = plan["rows"] + visits * len(request["scenarios"]) * len(self.priorities)
        if rows > search._MAX_ROWS:
            raise ValueError("plus de 131 072 lignes cumulées avec les préférences")
        self.plan = dict(search_plan_sha256=digest(plan), priorities=self.priorities, rows=rows)
        self.shared = plan["quantifier"] == "shared"
        names = [None] if self.shared else request["scenarios"]
        self.groups = {c["candidate_or_assembly_id"]: {s: _Group(s) for s in names}
                       for c in request["candidates"]}

    def visit(self, cid, visit, assignment, scenarios, common):
        if not self.priorities:
            return
        groups = self.groups[cid]
        if self.shared:
            if common == "pass":
                groups[None].consider(visit, assignment, scenarios, self.priorities)
        else:
            for scenario in scenarios:
                if scenario["status"] == "pass":
                    groups[scenario["scenario_id"]].consider(visit, assignment, [scenario], self.priorities)

    def finish(self, feasibility):
        result = dict(status="not_requested", best_observed=[], order=[], tie_count=0,
                      selection=None, unique_assignment=False, decisive_rank=None, candidates=[])
        if not self.priorities:
            return result
        scores = {}
        for candidate in feasibility["candidates"]:
            cid = candidate["candidate_or_assembly_id"]
            row, score = _candidate(candidate, self.groups[cid])
            result["candidates"].append(row)
            if score is not None:
                scores[cid] = score

        if feasibility["status"] == "fail":
            result["status"] = "infeasible"
        elif not scores or feasibility["unknown_competitors"] or any(c["limits"] for c in result["candidates"]):
            result["status"] = "unresolved"
        else:
            result["status"] = "proven"
        if scores:
            ordered = sorted(scores, key=scores.get)
            result["order"] = [list(ids) for _, ids in groupby(ordered, key=scores.get)]
            best = result["order"][0]
            result["best_observed"] = best
            if len(result["order"]) > 1:
                runner = result["order"][1][0]
                result["decisive_rank"] = next(
                    p["rank"] for p, a, b in zip(self.priorities, scores[best[0]], scores[runner], strict=True)
                    if a != b)
            result["tie_count"] = sum(c["tie_count"] for c in result["candidates"]
                                      if c["candidate_or_assembly_id"] in best)
            if result["status"] == "proven" and len(best) == 1:
                result["selection"] = best[0]
                result["unique_assignment"] = result["tie_count"] == 1
        return result


def rank_positions(request, anchors, *, slots, targets=(), locks=(), intervals=(),
                   reuse_sources=False, a4_hz=None, budget=search._DEFAULT,
                   preferences=(), interval_preferences=()):
    """Comparer toutes les solutions observées de T19, sans rouvrir les sources."""
    observer = _Ranking(preferences, interval_preferences)
    feasibility = search._search(request, anchors, slots=slots, targets=targets, locks=locks,
                                 intervals=intervals, reuse_sources=reuse_sources,
                                 a4_hz=a4_hz, budget=budget, observer=observer)
    result = dict(schema="dcalc.position_priorities.report.v1", plan=observer.plan,
                  plan_sha256=digest(observer.plan), feasibility=feasibility,
                  ranking=observer.finish(feasibility))
    cart._output_size(len(evidence["encode"](result)))
    return result


_STATUS = {
    "not_requested": "Aucune préférence : pas de classement.",
    "infeasible": "Aucune affectation conforme dans ce catalogue.",
    "unresolved": "Classement indéterminé : aucun optimum démontré.",
    "proven": "Optimum démontré dans le catalogue discret pour ces priorités.",
}
_LIMIT = {
    "budget_exhausted": "budget épuisé",
    "unresolved_assignment": "affectation potentielle indéterminée",
    "missing_criterion": "préférence non calculable",
}


def _label(priority):
    if priority["kind"] == "interval":
        return "intervalle " + priority["interval_id"]
    kind = "rapport local" if priority["kind"] == "frequency_ratio" else "fréquence jouée"
    return f"{priority['slot_id']} / {priority['requirement_id']} ({kind})"


def _witnesses(candidate, slots):
    for group in candidate["groups"]:
        name = group["scenario_id"]
        title = "Commun" if name is None else "Scénario " + name
        for example in group["examples"]:
            mapping = search._mapping(example["assignment"], slots)
            yield f"  {title} n°{example['visit']} : {mapping}"
            for scenario in example["scenarios"]:
                errors = [f"rang {e['rank']} : {diagnostic._quantity(e['signed_cents'], 'cents', signed=True)}"
                          for e in scenario["errors"]]
                yield f"    {scenario['scenario_id']} — " + " ; ".join(errors)
        if group["tie_count"] > 2:
            yield f"  {title} : deux exemples sur {group['tie_count']} ex æquo."


def render_priorities(report):
    """D'abord le choix musical et ses limites, puis le détail de faisabilité."""
    ranking, feasible = report["ranking"], report["feasibility"]
    plan = report["plan"]
    lines = [f"Faisabilité : {diagnostic._STATUS[feasible['status']]}. {_STATUS[ranking['status']]}"]
    if ranking["best_observed"]:
        lines.append("Meilleurs candidats observés : " + diagnostic._names(ranking["best_observed"])
                     + f" ; {ranking['tie_count']} solution(s) en tête.")
    elif ranking["status"] == "unresolved":
        lines.append("Aucune solution complète classable observée.")
    if feasible["unknown_competitors"]:
        lines.append("Concurrents indéterminés : " + diagnostic._names(feasible["unknown_competitors"]))
    for candidate in ranking["candidates"]:
        if candidate["limits"]:
            cid = candidate["candidate_or_assembly_id"]
            lines.append(f"Limites pour {cid} : " + " ; ".join(_LIMIT[key] for key in candidate["limits"]))
            for group in candidate["groups"]:
                issue = group["unranked_example"]
                if issue:
                    lines.append(f"  Exemple : scénario {issue['scenario_id']}, visite n°{issue['visit']}, "
                                 f"rang {issue['rank']} sans valeur recevable.")
    for p in plan["priorities"]:
        kind = "obligatoire" if p["hard"] else "facultatif"
        target = diagnostic._quantity(p["target"], p["unit"])
        lines.append(f"Rang {p['rank']} : {_label(p)} ; cible {target} ; {kind}.")
    if plan["priorities"]:
        lines.append("Écarts absolus par rang, du pire au meilleur scénario, sans compensation.")
    if ranking["decisive_rank"] is not None:
        lines.append(f"Le rang {ranking['decisive_rank']} départage la tête et le groupe suivant observé.")
    by_id = {c["candidate_or_assembly_id"]: c for c in ranking["candidates"]}
    for index, ids in enumerate(ranking["order"], 1):
        for cid in ids:
            candidate = by_id[cid]
            lines.append(f"Groupe observé {index} — {cid} : {candidate['tie_count']} solution(s) à ce niveau.")
            lines.extend(_witnesses(candidate, feasible["plan"]["slots"]))
    lines.extend(["Plan de priorités : " + report["plan_sha256"],
                  "\nFaisabilité seule — les témoins suivants suivent l’ordre de visite.",
                  search.render_search(feasible)])
    text = "\n".join(lines)
    cart._output_size(len(text.encode()))
    return text


def _rank(value):
    if not re.fullmatch(r"0|[1-9][0-9]{0,3}", value):
        raise ValueError("rang décimal attendu")
    return int(value)


def main(argv=None):
    parser = search._parser("python -m tools.position_priorities",
                            "Départager les positions conformes par ordre de justesse musicale.")
    parser.add_argument("--prefer", action="append", nargs=3, metavar=("RANG", "SLOT", "EXIGENCE"),
                        help="justesse d'une fréquence jouée ou d'un rapport local ; rang 0 à 1000")
    parser.add_argument("--prefer-interval", action="append", nargs=2, metavar=("RANG", "ID"),
                        help="justesse d'un intervalle déclaré ; le plus petit rang passe d'abord")
    args = parser.parse_args(argv)
    try:
        preferences = [(_rank(rank), slot, key) for rank, slot, key in args.prefer or ()]
        intervals = [(_rank(rank), key) for rank, key in args.prefer_interval or ()]
        result = rank_positions(comparison._load(args.request), comparison._load(args.anchors),
                                slots=args.slot, targets=args.target or (), locks=args.lock or (),
                                intervals=args.interval or (), reuse_sources=args.reuse_sources,
                                a4_hz=args.a4_hz, budget=search._DEFAULT if args.budget is None else args.budget,
                                preferences=preferences, interval_preferences=intervals)
        output = evidence["encode"](result).decode("ascii") if args.mode == "json" else render_priorities(result)
        print(output)
        return 0
    except EvidenceError as error:
        print(f"Lecture refusée : {error}.", file=sys.stderr)
        return 3
    except comparison._ERRORS:
        print("Classement refusé : vérifier la demande, le plan, les priorités et les quotas.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
