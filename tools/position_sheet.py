"""Fiches de réglages par candidat à partir des seules preuves admises par T20."""
import math
import sys

from tools import configuration_diagnostic as diagnostic
from tools import musical_comparison as comparison
from tools import musical_request as music
from tools import position_priorities as priorities
from tools import position_search as search
from tools import position_targets as cart
from tools.configuration_evidence import _api as evidence
from tools.musical_comparison import EvidenceError


_MAX_ROWS = 4096


def _groups(candidate, ranked, shared):
    """Jamais de mélange entre un minimum local et un témoin non classé."""
    if candidate["status"] != "pass":
        return "none", []
    if ranked and ranked["score"] is not None:
        return "best_observed", ranked["groups"]

    # Un témoin (et son alternative éventuelle) dans TOUS les groupes.
    examples = {e["visit"]: e for e in candidate["examples"]}
    summaries = {None: candidate["shared"]} if shared else candidate["per_scenario"]
    groups = []
    for name, summary in summaries.items():
        kept = [examples[summary[key]] for key in ("witness", "alternative") if summary[key] is not None]
        groups.append(dict(scenario_id=name, tie_count=0, examples=kept))
    return "witness", groups


def _selected(requirement, item, observations):
    if item is None:
        return None

    def proof(index):
        if index is None:
            return None
        point = observations[index]
        return {k: point[k] for k in ("source_index", "provenance", "value", "unit")}

    # Écart signé dans la même unité et avec la même convention que _margin
    # de T13. Reprendre directement la marge et la décision, sans les déduire
    # d’un écart d’affichage ou des facteurs de classement T20.
    value, target = item["value"], requirement["target"]
    error = 1200 * math.log2(value / target) if item["margin_unit"] == "cent" else value - target
    return dict(item, error=error, proof=proof(item["observation"]),
                reference_proof=proof(item["reference"]))


def _slot(entry, cell, locked, ranks, observations):
    name = entry["slot_id"]
    changes = {c["requirement_id"]: c["input"] for c in entry["changes"]}
    rows = []
    for req, row in zip(entry["requirements"], cell["rows"], strict=True):
        key = req["requirement_id"]
        rows.append(dict(req, input=changes.get(key), rank=ranks.get((name, key)),
                         status=row["status"], reason=row["reason"],
                         evidence_indices=row["evidence_indices"],
                         selected=_selected(req, row["selected"], observations)))
    return dict(slot_id=name, configuration_id=cell["configuration_id"], locked=locked, rows=rows)


def _scenario(feasible, candidate, assignment, name, ranks):
    plan = feasible["plan"]
    request = feasible["reference"]["request"]
    observations = feasible["observations"]
    cells = {}
    for entry in plan["slots"]:
        slot = entry["slot_id"]
        config = assignment[slot]
        # Une seule cellule. Ni réouverture des preuves ni énumération des
        # positions, même si la visite est absente des exemples de T19.
        derived = dict(request, scenarios=[name], requirements=entry["requirements"])
        one = dict(candidate, configurations=[config])
        cell, = evidence["_candidate"](derived, one, observations)["cells"]
        cells[slot] = cell
    scenario = search._scenario(name, cells, plan["intervals"], observations)
    if scenario["status"] != "pass":
        raise ValueError("affectation retenue non confirmée")

    slots = [_slot(entry, cells[entry["slot_id"]], entry["slot_id"] in plan["locks"], ranks, observations)
             for entry in plan["slots"]]
    intervals = [dict(link, departure_slot=link["departure"], arrival_slot=link["arrival"],
                      rank=ranks.get(link["interval_id"]), **row)
                 for link, row in zip(plan["intervals"], scenario["intervals"], strict=True)]
    return dict(scenario_id=name, slots=slots, intervals=intervals)


def build_sheet(request, anchors, *, slots, targets=(), locks=(), intervals=(),
                reuse_sources=False, a4_hz=None, budget=search._DEFAULT,
                preferences=(), interval_preferences=()):
    """Lire les meilleurs réglages observés ou les témoins, candidat par candidat."""
    report = priorities.rank_positions(
        request, anchors, slots=slots, targets=targets, locks=locks, intervals=intervals,
        reuse_sources=reuse_sources, a4_hz=a4_hz, budget=budget,
        preferences=preferences, interval_preferences=interval_preferences)
    feasible = report["feasibility"]
    plan = feasible["plan"]
    shared = plan["quantifier"] == "shared"
    original = feasible["reference"]["request"]
    by_id = {c["candidate_or_assembly_id"]: c for c in report["ranking"]["candidates"]}
    ranks = {(p["interval_id"] if p["kind"] == "interval" else (p["slot_id"], p["requirement_id"])): p["rank"]
             for p in report["plan"]["priorities"]}
    per_scenario = sum(len(s["requirements"]) for s in plan["slots"]) + len(plan["intervals"])
    result = dict(schema="dcalc.position_sheet.report.v1", priorities=report, rows=0, candidates=[])
    size = len(evidence["encode"](report))
    for candidate, source in zip(feasible["candidates"], original["candidates"], strict=True):
        cid = candidate["candidate_or_assembly_id"]
        ranked = by_id.get(cid)
        kind, groups = _groups(candidate, ranked, shared)
        card = dict(candidate_or_assembly_id=cid, status=candidate["status"], reason=candidate["reason"],
                    kind=kind, limits=ranked["limits"] if ranked else [],
                    tie_count=ranked["tie_count"] if ranked else 0, groups=[])
        result["candidates"].append(card)
        for group in groups:
            name = group["scenario_id"]
            names = original["scenarios"] if shared else [name]
            shown = dict(scenario_id=name, tie_count=group["tie_count"], examples=[])
            card["groups"].append(shown)
            for example in group["examples"]:
                assignment = example["assignment"]
                detailed = dict(visit=example["visit"], assignment=assignment, scenarios=[])
                shown["examples"].append(detailed)
                for scenario in names:
                    result["rows"] += per_scenario
                    if result["rows"] > _MAX_ROWS:
                        raise ValueError("plus de 4 096 lignes de fiches")
                    detail = _scenario(feasible, source, assignment, scenario, ranks)
                    size += len(evidence["encode"](detail))
                    cart._output_size(size)
                    detailed["scenarios"].append(detail)
    cart._output_size(len(evidence["encode"](result)))
    return result


_REASONS = {
    "unique_assignment": "observation identifiée",
    "within_tolerance": "dans la tolérance",
    "outside_tolerance": "hors tolérance",
    "missing_evidence": "preuve manquante",
    "ambiguous_observation": "observation ambiguë",
    "ambiguous_or_insufficient_assignment": "affectation ambiguë ou preuves insuffisantes",
    "no_matching_target": "aucune correspondance dans la tolérance",
    "overlap": "supports qui se chevauchent",
    "endpoint_not_established": "extrémité non établie",
    **diagnostic._MISSING,
}


def _number(value):
    """Précision de lecture ; comme T14, signaler tout arrondi."""
    text = f"{value:.8g}"
    return text if float(text) == value else "≈" + text


def _target(row):
    hard = "obligatoire" if row["hard"] else "facultatif"
    rank = f" ; rang {row['rank']}" if row["rank"] is not None else ""
    target = diagnostic._quantity(_number(row["target"]), row.get("unit", "1"))
    tolerance = diagnostic._quantity(_number(row["tolerance"]), row["tolerance_unit"])
    source = row["input"]
    typed = f" (saisie : {source['value']} ± {source['tolerance']})" if source else ""
    return f"{hard}{rank} ; cible {target} ± {tolerance}{typed}"


def _status(row):
    status = diagnostic._STATUS[row["status"]]
    reason = _REASONS[row["reason"]]
    return status if status == reason else f"{status} : {reason}"


def _difference(selected):
    unit = selected["margin_unit"]
    error = diagnostic._quantity(selected["error"], unit, signed=True)
    margin = diagnostic._quantity(selected["margin"], unit, signed=True)
    return f"écart {error} ; marge {margin}"


def _point(index, proof):
    value = diagnostic._quantity(_number(proof["value"]), proof["unit"])
    return f"{value} [obs. {index}, source {proof['source_index']}, {proof['provenance']}]"


def _requirement(row):
    register = row["register_id"]
    label = diagnostic._ROLES[row["role"]]
    if row["role"] == "played_frequency":
        label = "note jouée"
    elif row["role"] == "frequency_ratio":
        label = "rapport au bourdon"
    if register:
        label += " / " + ("bourdon" if register == "drone" else register)
    line = f"{row['requirement_id']} — {label} ; {_target(row)} ; {_status(row)}"
    item = row["selected"]
    if item is None:
        return line + " ; valeur non établie"
    value = _point(item["observation"], item["proof"])
    if item["reference"] is not None:
        drone = _point(item["reference"], item["reference_proof"])
        value += f" / bourdon {drone} ; rapport {_number(item['value'])}"
    return f"{line} ; {value} ; {_difference(item)}"


def _interval(row):
    def endpoint(key):
        point = row[key]
        value = f"{_number(point['hz'])} Hz, obs. {point['observation']}" if point["hz"] is not None else "non établie"
        return f"{row[key + '_slot']} ({point['configuration_id']}, {value})"

    line = (f"Intervalle {row['interval_id']} / {row['requirement_id']} : "
            f"{endpoint('departure')} → {endpoint('arrival')} ; {_target(row)} ; {_status(row)}")
    if row["ratio"] is None:
        return line + " ; rapport non établi"
    return f"{line} ; rapport {_number(row['ratio'])} ; {_difference(row)}"


def _overview(report):
    feasible = report["feasibility"]
    plan = feasible["plan"]
    request = feasible["reference"]["request"]
    ranking = report["ranking"]
    yield (f"Faisabilité : {diagnostic._STATUS[feasible['status']]}. "
           f"{music._DESIGNS[request['design']].capitalize()} ; {music._QUANTIFIERS[plan['quantifier']]}.")
    yield priorities._STATUS[ranking["status"]]
    if ranking["selection"] is not None:
        uniqueness = ("affectation unique" if ranking["unique_assignment"]
                      else f"{ranking['tie_count']} affectations optimales ex æquo")
        yield f"Candidat recommandé : {ranking['selection']} ; {uniqueness}."
    elif ranking["best_observed"]:
        title = ("Candidats optimaux ex æquo" if ranking["status"] == "proven"
                 else "Meilleurs candidats observés (provisoire)")
        yield (f"{title} : {diagnostic._names(ranking['best_observed'])} ; "
               f"{ranking['tie_count']} solution(s) en tête.")
    elif ranking["status"] == "unresolved":
        yield "Aucune solution complète classable observée."
    if feasible["unknown_competitors"]:
        yield "Concurrents indéterminés : " + diagnostic._names(feasible["unknown_competitors"])
    if report["plan"]["priorities"]:
        yield "Justesse par rang, du pire au meilleur scénario, sans compensation : " + " ; ".join(
            f"{p['rank']} : {priorities._label(p)}" for p in report["plan"]["priorities"])
    if ranking["decisive_rank"] is not None:
        yield f"Le rang {ranking['decisive_rank']} départage la tête et le groupe suivant observé."
    yield f"Budget : {plan['budget']} visites par candidat. Indices des observations et sources à partir de zéro."
    if plan["input"]["a4_hz"] is not None:
        yield f"Diapason : A4 = {plan['input']['a4_hz']} Hz."


def _examples(card, slots):
    if len(card["groups"]) > 1:
        yield "  Aperçu : premier exemple de chaque scénario."
        for group in card["groups"]:
            example = group["examples"][0]
            mapping = search._mapping(example["assignment"], slots)
            yield f"    {group['scenario_id']} (n°{example['visit']}) : {mapping}"
    for group in card["groups"]:
        name = group["scenario_id"]
        title = "Affectation commune" if name is None else "Scénario " + name
        if group["tie_count"] > 1:
            yield f"  {title} : {len(group['examples'])} exemples sur {group['tie_count']} ex æquo observés."
        for example in group["examples"]:
            mapping = search._mapping(example["assignment"], slots)
            yield f"  {title}, visite n°{example['visit']} : {mapping}"
            for scenario in example["scenarios"]:
                if name is None:
                    yield "    Scénario " + scenario["scenario_id"]
                for slot in scenario["slots"]:
                    lock = "verrouillé" if slot["locked"] else "libre"
                    yield f"    Rôle {slot['slot_id']} : position {slot['configuration_id']} ({lock})"
                    for row in slot["rows"]:
                        yield "      " + _requirement(row)
                for interval in scenario["intervals"]:
                    yield "    " + _interval(interval)


def _lines(result):
    report = result["priorities"]
    yield from _overview(report)
    feasible = report["feasibility"]
    ranking = report["ranking"]
    order = {cid: i for i, ids in enumerate(ranking["order"], 1) for cid in ids}
    candidates = {c["candidate_or_assembly_id"]: c for c in feasible["candidates"]}
    for card in sorted(result["candidates"], key=lambda c: order.get(c["candidate_or_assembly_id"], math.inf)):
        cid = card["candidate_or_assembly_id"]
        candidate = candidates[cid]
        extent = "exhaustif" if candidate["exhaustive"] else "budget épuisé"
        yield (f"\nCandidat {cid} : {diagnostic._STATUS[card['status']]} ; "
               f"{candidate['visited']}/{candidate['total']} visites ({extent}).")
        if card["limits"]:
            yield "  Limites : " + " ; ".join(priorities._LIMIT[k] for k in card["limits"]) + "."
        if card["kind"] == "none":
            yield "  Aucun témoin complet : " + search._REASONS[card["reason"]] + "."
            if candidate["missing_locks"]:
                yield "  Verrous impossibles : " + diagnostic._names(candidate["missing_locks"])
        elif card["kind"] == "witness":
            reason = "sans préférence" if ranking["status"] == "not_requested" else "sans score complet"
            yield f"  Témoin de faisabilité {reason}."
        else:
            yield (f"  Groupe observé {order[cid]} : {card['tie_count']} solution(s) "
                   "au meilleur niveau observé de ce candidat.")
        yield from _examples(card, feasible["plan"]["slots"])
    yield ("Positions discrètes uniquement. La hauteur jouée ne démontre ni continuité, "
           "ni transition, ni accès au jeu, ni timbre.")


def render_sheet(report):
    """Texte français de build_sheet, sans nouvelle lecture de preuves."""
    text = "\n".join(_lines(report))
    cart._output_size(len(text.encode()))
    return text


_OPEN_USAGE = "--program FICHIER [--summary | --text | --json] ou --program FICHIER --html FICHE.html"


class _ProgramParser(comparison._Parser):
    def error(self, message):
        self.exit(2, f"Réouverture : {_OPEN_USAGE}, sans autre option.\n")


def _program_options(parser):
    parser.add_argument("--program", action=music._Once, metavar="FICHIER",
                        help=f"rouvrir sans ressaisie : {_OPEN_USAGE}")
    parser.add_argument("--html", action=music._Once, metavar="FICHE.html",
                        help="avec --program, créer une fiche graphique autonome dans un nouveau fichier")
    parser.add_argument("--summary", action=music._Once, nargs=0, const=True,
                        help="avec --program, lire les objectifs puis les réglages")


def _reopen(argv):
    from tools import position_program as program

    # Liste fermée : même une option de conception à sa valeur par défaut est exclue.
    parser = _ProgramParser(prog="python -m tools.position_sheet", allow_abbrev=False)
    _program_options(parser)
    modes = parser.add_mutually_exclusive_group()
    for mode in ("text", "json"):
        modes.add_argument("--" + mode, dest="mode", action=music._Once, nargs=0, const=mode)
    args = parser.parse_args(argv)
    if sum(x is not None for x in (args.summary, args.mode, args.html)) > 1:
        parser.error("une seule vue")
    if args.html is not None:
        from tools import position_view

        position_view.export_html(args.program, args.html)
        return "Fiche créée. Ouvrir le fichier HTML dans un navigateur."
    report = program.open_program(args.program)
    if args.summary:
        return program.render_summary(report)
    if args.mode == "json":
        return evidence["encode"](report).decode("ascii")
    return program.render_program(report)


def main(argv=None):
    from tools import position_program as program

    argv = sys.argv[1:] if argv is None else list(argv)
    opening = any(a == "--program" or str(a).startswith("--program=") for a in argv)
    parser = search._parser("python -m tools.position_sheet",
                            "Lire les réglages, observations et marges de chaque instrument.")
    parser.epilog = "Pour rouvrir : python -m tools.position_sheet " + _OPEN_USAGE
    parser.add_argument("--prefer", action="append", nargs=3, metavar=("RANG", "SLOT", "EXIGENCE"),
                        help="justesse d'une fréquence jouée ou d'un rapport local ; rang 0 à 1000")
    parser.add_argument("--prefer-interval", action="append", nargs=2, metavar=("RANG", "ID"),
                        help="justesse d'un intervalle déclaré ; le plus petit rang passe d'abord")
    parser.add_argument("--workshop", action=music._Once, nargs=0, const=True,
                        help="vue atelier : réglages, fréquences jouées et repères disponibles")
    parser.add_argument("--bind", action="append", nargs=4,
                        metavar=("CANDIDAT", "POSITION", "ASSEMBLAGE", "CONFIGURATION"),
                        help="lier une position à un fichier JSON/YAML pour l’atelier ; répétable")
    parser.add_argument("--save-marks", action=music._Once, metavar="FICHIER",
                        help="retenir les liens --bind dans un nouveau fichier local")
    parser.add_argument("--marks", action=music._Once, metavar="FICHIER",
                        help="rouvrir les liens d’atelier, sans --bind ni --save-marks")
    _program_options(parser)
    parser.add_argument("--save-program", action=music._Once, metavar="FICHIER",
                        help="enregistrer le programme complet dans un nouveau fichier local")
    try:
        if opening:
            print(_reopen(argv))
            return 0
        args = parser.parse_args(argv)
        if args.summary or args.html is not None or (args.save_marks is not None and args.save_program is not None):
            parser.error("--summary ou --html requiert --program ; une seule sauvegarde à la fois")
        local = [(priorities._rank(rank), slot, key) for rank, slot, key in args.prefer or ()]
        links = [(priorities._rank(rank), key) for rank, key in args.prefer_interval or ()]
        options = dict(slots=args.slot, targets=args.target or (), locks=args.lock or (),
                       intervals=args.interval or (), reuse_sources=args.reuse_sources,
                       a4_hz=args.a4_hz, budget=search._DEFAULT if args.budget is None else args.budget,
                       preferences=local, interval_preferences=links)
        workshop = bool(args.workshop or args.bind or args.marks is not None or args.save_marks is not None)
        if args.save_program is not None:
            result = program.save_program(args.save_program, args.request, args.anchors, workshop=workshop,
                                          bindings=args.bind or (), marks=args.marks, **options)
        else:
            request, anchors = comparison._load(args.request), comparison._load(args.anchors)
            if workshop:
                result = program.atelier.build_workshop(request, anchors, bindings=args.bind or (),
                                                        marks=args.marks, save_marks=args.save_marks, **options)
            else:
                result = build_sheet(request, anchors, **options)
        output = (evidence["encode"](result).decode("ascii") if args.mode == "json"
                  else program.render_program(result))
        print(output)
        return 0
    except program.ProgramError as error:
        print(f"Programme refusé : {error}.", file=sys.stderr)
        return 2
    except program.atelier.MarksError as error:
        print(f"Repères refusés : {error}.", file=sys.stderr)
        return 2
    except EvidenceError as error:
        remedy = " Reprendre les preuves et ancrages d’origine." if opening else ""
        print(f"Lecture refusée : {error}.{remedy}", file=sys.stderr)
        return 3
    except comparison._ERRORS:
        print("Fiche refusée : vérifier la demande, le plan, les priorités et les quotas.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
