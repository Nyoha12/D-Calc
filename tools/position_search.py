"""Chercher des affectations discrètes de rôles sur un relevé T13 ancré."""
from itertools import islice, permutations
from math import perm
from pathlib import Path
import re
import sys
import unicodedata

from tools import configuration_diagnostic as diagnostic
from tools import musical_comparison as comparison
from tools import musical_request as music
from tools import position_intervals as links
from tools import position_targets as cart
from tools.configuration_evidence import _api as evidence, digest
from tools.musical_comparison import EvidenceError


_DEFAULT = 128
_MAX_BUDGET = 4096
_MAX_ROWS = 131072


def _slots(request, names, targets, tuning):
    """Chaque rôle repart de l'original. Aucun nom de rôle dans la portée T13."""
    cart._check_registers(request["requirements"])
    grouped = {name: [] for name in names}
    notes = set()
    for fields in music._group(targets, "remplacements", 0, 64):
        music._group(fields, "remplacement", 4, 4)
        if any(type(f) is not str or len(f) > 512 for f in fields):
            raise ValueError("quatre textes de 512 caractères maximum attendus")
        name, key, value, tolerance = fields
        if name not in grouped:
            raise ValueError("rôle inconnu dans les remplacements")
        grouped[name].append(("slot", key, value, tolerance))
        if music._NOTE.fullmatch(unicodedata.normalize("NFC", value)):
            notes.add(name)
    if tuning is not None and not notes:
        raise ValueError("diapason fourni sans note")

    entries = []
    for name, edits in grouped.items():
        changes = {}
        if edits:
            changes = comparison._changes(request, edits, tuning if name in notes else None)["slot"]
        derived = comparison._derive(request, changes)
        evidence["_validate"](derived)
        entries.append(dict(slot_id=name, request_sha256=digest(derived),
                            requirements=derived["requirements"], changes=list(changes.values())))
    return entries


def _locks(locks, names, known):
    fixed = {}
    for pair in music._group(locks, "verrous", 0, len(names)):
        name, config = music._group(pair, "verrou", 2, 2)
        if evidence["ident"](name) not in names or evidence["ident"](config) not in known:
            raise ValueError("rôle ou configuration du verrou inconnu")
        if name in fixed or config in fixed.values():
            raise ValueError("verrous répétés ou incompatibles")
        fixed[name] = config
    return fixed


def _domain(candidate, names, fixed):
    configs = candidate["configurations"]
    absent = [c for c in fixed.values() if c not in configs]
    free = [name for name in names if name not in fixed]
    available = [c for c in configs if c not in fixed.values()]
    # perm(n, k) = 0 si k > n et 1 si k = 0 (tous les rôles verrouillés).
    total = 0 if absent else perm(len(available), len(free))
    return dict(total=total, missing_locks=absent, free=free, available=available)


def _plan(request, slots, targets, locks, intervals, a4_hz, budget):
    if type(budget) is not int or not 1 <= budget <= _MAX_BUDGET:
        raise ValueError("budget entier de 1 à 4 096 requis")
    allowed = evidence["_validate"](request)
    names = evidence["_ids"](list(music._group(slots, "rôles")))
    fixed = _locks(locks, names, {c for _, c, _ in allowed})
    entries = _slots(request, names, targets, music._tuning(a4_hz))
    music._group(intervals, "intervalles", 0, 64)
    relations = links._relations(request, names, intervals) if intervals else []
    raw = comparison._document(dict(slots=names, targets=targets, locks=locks, intervals=intervals,
                                    a4_hz=a4_hz, budget=budget, reuse_sources=True))
    domains = [_domain(c, names, fixed) for c in request["candidates"]]
    visits = sum(min(d["total"], budget) for d in domains)
    size = len(request["requirements"])
    rows = len(allowed) * size + visits * len(request["scenarios"]) * (len(names) * size + len(relations))
    if rows > _MAX_ROWS:
        raise ValueError("plus de 131 072 lignes cumulées ; réduire le budget")
    plan = dict(request_sha256=digest(request), input=raw, quantifier=request["quantifier"],
                slots=entries, locks=fixed, intervals=relations, budget=budget, rows=rows,
                order="declared_free_slots_then_configurations")
    return plan, domains


def _summary():
    return dict(counts={"pass": 0, "fail": 0, "unresolved": 0},
                witness=None, alternative=None, failure=None, unknown=None)


def _record(summary, status, visit):
    """Retenir les deux premiers succès et un exemple de chaque difficulté."""
    summary["counts"][status] += 1
    key = {"pass": "witness", "fail": "failure", "unresolved": "unknown"}[status]
    if key == "witness" and summary[key] is not None:
        key = "alternative"
    if summary[key] is not None:
        return False
    summary[key] = visit
    return True


def _scenario(name, cells, relations, observations):
    # Les liens nomment des rôles, mais les extrémités T18 et les lignes
    # T13 conservent les véritables configurations et indices du relevé.
    positions = evidence["_and"]([c["status"] for c in cells.values()])
    rows = [links._interval(link, cells, observations) for link in relations]
    status = evidence["_and"]([positions] + [r["status"] for r in rows if r["hard"]])
    return dict(scenario_id=name, position_status=positions, status=status,
                cells=list(cells.values()), intervals=rows)


def _candidate(request, candidate, plan, domain, observations, observer=None):
    total = domain["total"]
    visited = min(plan["budget"], total)
    entries = {s["slot_id"]: s for s in plan["slots"]}
    shared = _summary()
    separate = {s: _summary() for s in request["scenarios"]}
    examples, cache = [], {}
    size = 0

    def cells_for(slot, config):
        if (slot, config) not in cache:
            derived = dict(request, requirements=entries[slot]["requirements"])
            one = dict(candidate, configurations=[config])
            cache[slot, config] = evidence["_candidate"](derived, one, observations)["cells"]
        return cache[slot, config]

    choices = permutations(domain["available"], len(domain["free"]))
    for visit, choice in enumerate(islice(choices, visited), 1):
        chosen = plan["locks"] | dict(zip(domain["free"], choice, strict=True))
        assignment = {slot: chosen[slot] for slot in entries}
        grid = {slot: cells_for(slot, config) for slot, config in assignment.items()}
        scenarios = []
        keep = False
        for index, name in enumerate(request["scenarios"]):
            cells = {slot: column[index] for slot, column in grid.items()}
            row = _scenario(name, cells, plan["intervals"], observations)
            scenarios.append(row)
            keep |= _record(separate[name], row["status"], visit)
        common = evidence["_and"]([s["status"] for s in scenarios])
        if observer is not None:
            observer.visit(candidate["candidate_or_assembly_id"], visit, assignment, scenarios, common)
        if _record(shared, common, visit) or keep:
            example = dict(visit=visit, assignment=assignment, status=common, scenarios=scenarios)
            size += len(evidence["encode"](example))
            cart._output_size(size)
            examples.append(example)

    for summary in [shared, *separate.values()]:
        states = [s for s, count in summary["counts"].items() if count]
        if visited < total:
            states.append("unresolved")
        summary["status"] = evidence["_exists"](states)
    status = (shared["status"] if plan["quantifier"] == "shared" else
              evidence["_and"]([s["status"] for s in separate.values()]))
    if not total:
        reason = "missing_locked_configuration" if domain["missing_locks"] else "insufficient_configurations"
    elif status == "unresolved":
        reason = "budget_exhausted" if visited < total else "incomplete_evidence"
    else:
        reason = "witness" if status == "pass" else "all_failed"
    return dict(candidate_or_assembly_id=candidate["candidate_or_assembly_id"], status=status,
                reason=reason, total=total, visited=visited, remaining=total-visited,
                exhaustive=total == visited, missing_locks=domain["missing_locks"],
                shared=shared, per_scenario=separate, examples=examples)


def search_positions(request, anchors, *, slots, targets=(), locks=(), intervals=(),
                     reuse_sources=False, a4_hz=None, budget=_DEFAULT):
    """Chercher sans simulation. Le budget borne les injections visitées par candidat."""
    return _search(request, anchors, slots=slots, targets=targets, locks=locks, intervals=intervals,
                   reuse_sources=reuse_sources, a4_hz=a4_hz, budget=budget)


def _search(request, anchors, *, slots, targets, locks, intervals, reuse_sources, a4_hz, budget,
            observer=None):
    """Point d'observation interne : plan validé puis visites, sans filtrer les exemples."""
    if reuse_sources is not True:
        raise ValueError("réutilisation explicite des sources requise")
    try:
        request = comparison._document(request)
        plan, domains = _plan(request, slots, targets, locks, intervals, a4_hz, budget)
        if observer is not None:
            observer.prepare(request, plan, domains)
    except comparison._ERRORS as exc:
        if type(exc) is ValueError:
            raise
        raise ValueError("demande ou conversion invalide") from None
    try:
        anchors = comparison._document(anchors)
    except comparison._ERRORS:
        raise EvidenceError("ancrages invalides") from None

    # L'unique admission intégrale de la référence reste obligatoire même
    # pour un domaine vide. Conserver les empreintes, jamais les chemins.
    original, proof = comparison._assess(request, anchors, "référence", {})
    observations = original["report"]["observations"]
    candidates = []
    result = dict(schema="dcalc.position_search.report.v1", plan=plan, plan_sha256=digest(plan),
                  reference=dict(request=request, request_sha256=original["request_sha256"]),
                  evidence=dict(anchors_sha256=digest(anchors), **proof),
                  observations=observations, candidates=candidates)
    size = len(evidence["encode"](result))
    cart._output_size(size)
    for candidate, domain in zip(request["candidates"], domains, strict=True):
        row = _candidate(request, candidate, plan, domain, observations, observer)
        size += len(evidence["encode"](row))
        cart._output_size(size)
        candidates.append(row)
    accepted = [c["candidate_or_assembly_id"] for c in candidates if c["status"] == "pass"]
    unknown = [c["candidate_or_assembly_id"] for c in candidates if c["status"] == "unresolved"]
    result.update(status=evidence["_exists"]([c["status"] for c in candidates]),
                  unknown_competitors=unknown,
                  selection=accepted[0] if len(accepted) == 1 and not unknown else None)
    cart._output_size(len(evidence["encode"](result)))
    return result


_REASONS = {
    "missing_locked_configuration": "position verrouillée absente du catalogue",
    "insufficient_configurations": "trop peu de positions distinctes dans ce catalogue",
    "budget_exhausted": "budget épuisé sans témoin complet",
    "incomplete_evidence": "preuves insuffisantes ou ambiguës",
    "witness": "solution démontrée",
    "all_failed": "toutes les possibilités échouent pour la règle demandée",
}


def _counts(title, summary):
    counts = summary["counts"]
    labels = [("witness", "témoin"), ("alternative", "alternative"),
              ("failure", "échec"), ("unknown", "indétermination")]
    refs = [f"{label} n°{summary[key]}" for key, label in labels if summary[key] is not None]
    return (f"  {title} : {diagnostic._STATUS[summary['status']]} ; "
            f"{counts['pass']} conformes, {counts['fail']} en échec, {counts['unresolved']} indéterminées"
            + (" ; " + ", ".join(refs) if refs else ""))


def _mapping(assignment, entries):
    return " ; ".join(f"{s['slot_id']} → {assignment[s['slot_id']]}" for s in entries)


def _witnesses(candidate, plan, scenarios):
    if candidate["status"] != "pass":
        return
    assignments = {e["visit"]: e["assignment"] for e in candidate["examples"]}
    if plan["quantifier"] == "shared":
        visit = candidate["shared"]["witness"]
        yield f"  Témoin commun n°{visit} : {_mapping(assignments[visit], plan['slots'])}"
    else:
        for name in scenarios:
            visit = candidate["per_scenario"][name]["witness"]
            yield f"  Témoin du scénario {name} n°{visit} : {_mapping(assignments[visit], plan['slots'])}"


def _examples(candidate, entries, observations, supports):
    targets = [{r["requirement_id"]: r for r in slot["requirements"]} for slot in entries]
    for example in candidate["examples"]:
        yield f"  Affectation n°{example['visit']} : {_mapping(example['assignment'], entries)}"
        for scenario in example["scenarios"]:
            yield f"    Scénario {scenario['scenario_id']} : {diagnostic._STATUS[scenario['status']]}"
            for slot, cell, requirements in zip(entries, scenario["cells"], targets, strict=True):
                yield f"      Rôle {slot['slot_id']} / position {cell['configuration_id']}"
                for title, rows in diagnostic._groups(cell["rows"]):
                    yield f"        {title} :"
                    for row in rows:
                        key = row["requirement_id"]
                        if row["selected"] is None:
                            detail = diagnostic._unselected(requirements[key], row, observations, supports)
                        else:
                            detail = diagnostic._chosen(requirements[key], row["selected"], observations, supports)
                        yield f"          {key} ({diagnostic._STATUS[row['status']]}) : {detail}"
            for interval in scenario["intervals"]:
                yield "  " + links._detail(interval)


def render_search(report):
    """Lire les témoins et contre-exemples sans rouvrir les archives."""
    plan = report["plan"]
    request = report["reference"]["request"]
    policy = ("même affectation dans tous les scénarios" if plan["quantifier"] == "shared"
              else "une affectation complète par scénario, éventuellement différente")
    lines = [f"Recherche de positions : {diagnostic._STATUS[report['status']]}.",
             f"Conception : {music._DESIGNS[request['design']]} ; {policy}, sur un même candidat.",
             *diagnostic._selection(report),
             f"Budget : {plan['budget']} affectations par candidat, dans l’ordre déclaré.",
             "Demande de référence : " + plan["request_sha256"],
             "Plan : " + report["plan_sha256"],
             "Ancrages : " + report["evidence"]["anchors_sha256"]]
    if plan["input"]["a4_hz"] is not None:
        lines.append(f"Diapason : A4 = {plan['input']['a4_hz']} Hz.")
    for slot in plan["slots"]:
        name = slot["slot_id"]
        lock = "verrouillé sur " + plan["locks"][name] if name in plan["locks"] else "libre"
        lines.append(f"Rôle {name} ({lock}) — demande : {slot['request_sha256']}")
        changes = {c["requirement_id"]: c["input"] for c in slot["changes"]}
        for row in slot["requirements"]:
            priority = "obligatoire" if row["hard"] else "facultatif"
            source = changes.get(row["requirement_id"])
            origin = f"saisie : {source['value']} ± {source['tolerance']}" if source else "cible héritée"
            lines.append(f"  {priority} : {diagnostic._requirement(row)} ; {origin}")
    for link in plan["intervals"]:
        priority = "obligatoire" if link["hard"] else "facultatif, non bloquant"
        inp = link["input"]
        lines.append(f"Intervalle {link['interval_id']} ({priority}) : {link['departure']} → "
                     f"{link['arrival']} ; {link['requirement_id']} ; {inp['value']} ± {inp['tolerance']}")
    supports = {}
    for c in report["candidates"]:
        lines.append(f"\nCandidat {c['candidate_or_assembly_id']} : {diagnostic._STATUS[c['status']]} "
                     f"({_REASONS[c['reason']]}).")
        if c["missing_locks"]:
            lines.append("  Verrous impossibles : " + diagnostic._names(c["missing_locks"]))
        extent = "recherche exhaustive" if c["exhaustive"] else "budget épuisé"
        lines.append(f"  Visites : {c['visited']}/{c['total']} ; {c['remaining']} restantes ; {extent}.")
        lines.extend(_witnesses(c, plan, request["scenarios"]))
        lines.append(_counts("Affectation commune", c["shared"]))
        for name in request["scenarios"]:
            lines.append(_counts("Scénario " + name, c["per_scenario"][name]))
        lines.extend(_examples(c, plan["slots"], report["observations"], supports))
    if supports:
        lines.extend(diagnostic._support_lines(supports, report["observations"]))
    lines.append("Les témoins ne prouvent ni optimalité ni unicité. Positions discrètes uniquement ; "
                 "la hauteur jouée ne démontre ni transition, ni accès au jeu, ni timbre.")
    text = "\n".join(lines)
    cart._output_size(len(text.encode()))
    return text


def _budget(value):
    if not re.fullmatch(r"[1-9][0-9]{0,3}", value):
        raise ValueError("budget entier positif attendu")
    return int(value)


def _parser(prog, description):
    parser = comparison._Parser(prog=prog, allow_abbrev=False, description=description)
    parser.add_argument("--request", required=True, action=music._Once, type=Path,
                        help="demande T13 existante")
    parser.add_argument("--anchors", required=True, action=music._Once, type=Path,
                        help="ancrages de confiance de cette demande")
    parser.add_argument("--reuse-sources", action=music._Once, nargs=0, const=True, required=True,
                        help="autoriser les mêmes preuves pour tous les rôles")
    parser.add_argument("--slot", required=True, action="append", metavar="ID",
                        help="rôle obligatoire, à répéter même sans remplacement")
    parser.add_argument("--target", action="append", nargs=4,
                        metavar=("SLOT", "EXIGENCE", "VALEUR", "TOLÉRANCE"),
                        help="remplacement musical, par exemple : haut ton Ré2 10c")
    parser.add_argument("--a4-hz", action=music._Once, help="diapason requis avec les notes")
    parser.add_argument("--lock", action="append", nargs=2, metavar=("SLOT", "CONFIG"),
                        help="imposer une position à un rôle")
    parser.add_argument("--interval", action="append", nargs=7,
                        metavar=("ID", "DÉPART", "ARRIVÉE", "EXIGENCE", "CIBLE", "TOLÉRANCE", "PRIORITÉ"),
                        help="intervalle dirigé, par exemple : quinte bas haut ton 3/2 5c hard")
    parser.add_argument("--budget", action=music._Once, type=_budget, metavar="N",
                        help=f"visites par candidat : 1 à {_MAX_BUDGET}, par défaut {_DEFAULT}")
    modes = parser.add_mutually_exclusive_group()
    for mode, help_text in (("text", "synthèse française (défaut)"), ("json", "rapport détaillé")):
        modes.add_argument("--" + mode, dest="mode", action=music._Once, nargs=0,
                           const=mode, help=help_text)
    return parser


def main(argv=None):
    parser = _parser("python -m tools.position_search",
                     "Chercher des positions distinctes pour des rôles musicaux.")
    args = parser.parse_args(argv)
    try:
        result = search_positions(comparison._load(args.request), comparison._load(args.anchors),
                                  slots=args.slot, targets=args.target or (), locks=args.lock or (),
                                  intervals=args.interval or (), reuse_sources=args.reuse_sources,
                                  a4_hz=args.a4_hz, budget=_DEFAULT if args.budget is None else args.budget)
        output = evidence["encode"](result).decode("ascii") if args.mode == "json" else render_search(result)
        print(output)
        return 0
    except EvidenceError as error:
        print(f"Lecture refusée : {error}.", file=sys.stderr)
        return 3
    except comparison._ERRORS:
        print("Recherche refusée : vérifier la demande, les rôles, les objectifs, les verrous et les quotas.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
