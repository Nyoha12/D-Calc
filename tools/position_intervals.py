"""Intervalles dirigés entre fréquences jouées retenues par la carte T17."""
import math
from pathlib import Path
import re
import sys

from tools import configuration_diagnostic as diagnostic
from tools import musical_comparison as comparison
from tools import musical_request as music
from tools import position_targets as cart
from tools.configuration_evidence import _api as evidence, digest
from tools.musical_comparison import EvidenceError


def _bounds(value, target, tolerance, unit):
    """Bornes inclusives dans l'espace du rapport, avant tout logarithme."""
    if unit == "1":
        return target - tolerance, target + tolerance
    # Une saisie en cents se convertit une seule fois par borne. Une fraction
    # reste un facteur exact au sens de T15, sans aller-retour par le log.
    cents, factor = (music._number(value[:-1]), 1) if value.endswith("c") else (0, target)
    low = factor * 2**((cents - tolerance) / 1200)
    try:
        high = factor * 2**((cents + tolerance) / 1200)
    except OverflowError:
        high = math.inf
    # Les observations T13 sont dans [1e-100, 1e100] Hz : une borne haute
    # au-delà des flottants est inatteignable ; ne jamais publier Infinity.
    return low, high if math.isfinite(high) else None


def _relations(request, positions, intervals):
    original = evidence["_validate"](request)
    names = evidence["_ids"](list(music._group(positions, "positions", 2)))
    requirements = {r["requirement_id"]: r for r in request["requirements"]}
    music._group(intervals, "intervalles", 1, 64)
    count = len(request["candidates"]) * len(request["scenarios"])
    rows = (len(original) + count * len(names)) * len(requirements)
    if rows + count * len(intervals) > 4096:
        raise ValueError("plus de 4 096 lignes cumulées")

    relations, ids, links = [], set(), set()
    for fields in intervals:
        music._group(fields, "intervalle", 7, 7)
        if any(type(f) is not str or len(f) > 512 for f in fields):
            raise ValueError("sept textes de 512 caractères maximum attendus")
        name, start, end, key, value, tolerance, priority = fields
        if evidence["ident"](name) in ids or (start, end, key) in links:
            raise ValueError("identifiant ou relation dirigée répétés")
        ids.add(name)
        links.add((start, end, key))
        if start == end or start not in names or end not in names:
            raise ValueError("deux positions distinctes de la carte requises")
        if key not in requirements or requirements[key]["role"] not in ("played_frequency", "frequency_ratio"):
            raise ValueError("exigence musicale inconnue")
        if priority not in ("hard", "optional") or (priority == "hard" and not requirements[key]["hard"]):
            raise ValueError("priorité invalide ou exigence facultative sous une relation obligatoire")

        # Seule la conversion de rapport T15 nous intéresse. La référence
        # syntaxique ajoutée ici n'entre ni dans le plan ni dans l'évaluation.
        target, _, _ = music._pitch(value + "@d", None)
        match = re.fullmatch(rf"({music._NUMBER})(c|r)", tolerance)
        if not match:
            raise ValueError("tolérance en c ou r attendue")
        delta = music._number(match[1])
        unit = "cent" if match[2] == "c" else "1"
        low, high = _bounds(value, target, delta, unit)
        relations.append(dict(interval_id=name, departure=start, arrival=end, requirement_id=key,
                              target=target, tolerance=delta, tolerance_unit=unit, hard=priority == "hard",
                              lower_ratio=low, upper_ratio=high, input=dict(value=value, tolerance=tolerance)))
    return relations


def _difference(value, target, unit):
    if unit == "1":
        return value - target
    # Près de l'unisson, conserver le signe même à un flottant de distance.
    if target / 2 < value < target * 2:
        return 1200 * math.log1p((value - target) / target) / math.log(2)
    return 1200 * math.log2(value / target)


def _measure(relation, ratio):
    target, tolerance = relation["target"], relation["tolerance"]
    low, high, unit = relation["lower_ratio"], relation["upper_ratio"], relation["tolerance_unit"]
    inside = low <= ratio and (high is None or ratio <= high)
    error = _difference(ratio, target, unit)
    margin = tolerance - abs(error)
    # Le logarithme d'une borne représentable n'est pas forcément l'inverse
    # exact de l'exponentielle. La décision appartient aux bornes, sans epsilon.
    if ratio != target:
        bound = low if ratio < target else high
        if ratio == bound:
            error, margin = math.copysign(tolerance, error), 0.0
        elif margin == 0 or (margin > 0) != inside:
            margin = _difference(ratio, low, unit) if ratio < target else _difference(high, ratio, unit)
    return dict(status="pass" if inside else "fail",
                reason="within_tolerance" if inside else "outside_tolerance",
                ratio=ratio, error=error, margin=margin)


def _endpoint(cell, key, observations):
    point = dict(configuration_id=cell["configuration_id"], observation=None, reference=None, hz=None)
    if not cell["rows"]:
        return dict(point, status="unresolved", reason=cell["reason"])
    row = next(r for r in cell["rows"] if r["requirement_id"] == key)
    chosen = row["selected"]
    if row["status"] == "pass" and row["reason"] == "unique_assignment" and chosen is not None:
        # Pour un toot relatif, chosen["value"] est son rapport au drone local.
        # L'intervalle entre positions exige la fréquence du toot lui-même.
        index = chosen["observation"]
        point.update(observation=index, reference=chosen["reference"], hz=observations[index]["value"])
    return dict(point, status=row["status"], reason=row["reason"])


def _interval(relation, cells, observations):
    key = relation["requirement_id"]
    start = _endpoint(cells[relation["departure"]], key, observations)
    end = _endpoint(cells[relation["arrival"]], key, observations)
    result = dict(interval_id=relation["interval_id"], hard=relation["hard"],
                  departure=start, arrival=end, margin_unit=relation["tolerance_unit"],
                  status="unresolved", reason="endpoint_not_established", ratio=None, error=None, margin=None)
    if start["hz"] is None or end["hz"] is None:
        return result
    # T13 contrôle aussi les recouvrements croisés avec les références drone.
    if evidence["_conflict"](start, end, observations):
        result["reason"] = "overlap"
        return result
    result.update(_measure(relation, end["hz"] / start["hz"]))
    return result


def _candidate(candidate, scenarios, relations, observations):
    results = []
    for scenario in scenarios:
        cells = {c["configuration_id"]: c for c in candidate["cells"] if c["scenario_id"] == scenario}
        positions = evidence["_and"]([c["status"] for c in cells.values()])
        rows = [_interval(r, cells, observations) for r in relations]
        status = evidence["_and"]([positions] + [r["status"] for r in rows if r["hard"]])
        results.append(dict(scenario_id=scenario, position_status=positions, intervals=rows, status=status))
    return dict(candidate_or_assembly_id=candidate["candidate_or_assembly_id"],
                position_status=candidate["status"], scenarios=results,
                status=evidence["_and"]([candidate["status"]] + [s["status"] for s in results]))


def evaluate_intervals(request, anchors, *, positions, intervals, targets=(), reuse_sources=False, a4_hz=None):
    """Exiger la carte et les intervalles obligatoires sur le même candidat, dans chaque scénario."""
    if reuse_sources is not True:
        raise ValueError("réutilisation explicite des sources requise")
    try:
        request = comparison._document(request)
        relations = _relations(request, positions, intervals)
    except comparison._ERRORS as exc:
        if type(exc) is ValueError:
            raise
        raise ValueError("demande ou conversion d’intervalle invalide") from None

    chart = cart.evaluate_positions(request, anchors, positions=positions, targets=targets,
                                    reuse_sources=reuse_sources, a4_hz=a4_hz)
    plan = dict(position_plan_sha256=chart["plan_sha256"], intervals=relations)
    candidates = [_candidate(c, request["scenarios"], relations, chart["observations"])
                  for c in chart["candidates"]]
    accepted = [c["candidate_or_assembly_id"] for c in candidates if c["status"] == "pass"]
    unknown = [c["candidate_or_assembly_id"] for c in candidates if c["status"] == "unresolved"]
    report = dict(schema="dcalc.position_intervals.report.v1", plan=plan, plan_sha256=digest(plan),
                  position_report=chart, position_report_sha256=digest(chart),
                  candidates=candidates, status=evidence["_exists"]([c["status"] for c in candidates]),
                  unknown_competitors=unknown,
                  selection=accepted[0] if len(accepted) == 1 and not unknown else None)
    cart._output_size(len(evidence["encode"](report)))
    return report


def _point(point):
    if point["hz"] is not None:
        ref = point["reference"]
        drone = "" if ref is None else f", référence drone {ref}"
        return f"{point['hz']} Hz (observation {point['observation']}{drone})"
    causes = {
        "missing_configuration": "position absente",
        "missing_evidence": "preuve manquante",
        "ambiguous_observation": "observation ambiguë",
        "ambiguous_or_insufficient_assignment": "affectation ambiguë ou insuffisante",
        "no_matching_target": "aucune correspondance pour la cible libre",
        "outside_tolerance": "fréquence ou rapport local hors tolérance",
        "overlap": "chevauchement sur cette position",
        **diagnostic._MISSING,
    }
    return causes.get(point["reason"], "fréquence non établie")


def _detail(row):
    head = (f"    {row['interval_id']} : {diagnostic._STATUS[row['status']]} ; "
            f"{_point(row['departure'])} → {_point(row['arrival'])}")
    if row["reason"] == "overlap":
        return head + " ; chevauchement de supports du même signal entre positions"
    if row["ratio"] is None:
        return head + " ; intervalle non établi"
    unit = "cent" if row["margin_unit"] == "cent" else "en rapport"
    return (head + f" ; rapport {row['ratio']} ; écart {row['error']:+} {unit}"
            f" ; marge {row['margin']:+} {unit}")


def render_intervals(report):
    """Synthèse française du rapport en mémoire, sans relecture des sources."""
    chart = report["position_report"]
    request = chart["reference"]["request"]
    status = diagnostic._STATUS
    lines = [f"Verdict avec intervalles : {status[report['status']]}.",
             f"Conception : {music._DESIGNS[request['design']]} ; toutes les positions et tous les "
             "intervalles obligatoires dans chaque scénario sur le même candidat ou assemblage.",
             *diagnostic._selection(report),
             "Positions : " + diagnostic._names([p["configuration_id"] for p in chart["positions"]]),
             "Plan : " + report["plan_sha256"], "Carte T17 : " + report["position_report_sha256"]]
    if chart["a4_hz"] is not None:
        lines.append(f"Diapason : A4 = {chart['a4_hz']} Hz.")
    for relation in report["plan"]["intervals"]:
        priority = "obligatoire" if relation["hard"] else "facultatif, non bloquant"
        source = relation["input"]
        lines.append(f"  {relation['interval_id']} ({priority}) : {relation['departure']} → "
                     f"{relation['arrival']} ; {relation['requirement_id']} ; "
                     f"cible {source['value']} ± {source['tolerance']}")
    for candidate, original in zip(report["candidates"], chart["candidates"], strict=True):
        lines.append(f"\nCandidat {candidate['candidate_or_assembly_id']} : {status[candidate['status']]}")
        for scenario in candidate["scenarios"]:
            name = scenario["scenario_id"]
            lines.append(f"  Scénario {name} : {status[scenario['status']]} ; "
                         f"positions seules : {status[scenario['position_status']]}")
            for cell in original["cells"]:
                if cell["scenario_id"] != name or cell["status"] == "pass":
                    continue
                issues = [f"{r['requirement_id']} : {status[r['status']]}" for r in cell["rows"]
                          if r["hard"] and r["status"] != "pass"]
                lines.append(f"    Position {cell['configuration_id']} : "
                             + (" ; ".join(issues) or "position absente"))
            lines.extend(_detail(row) for row in scenario["intervals"])
    lines.append("Rapport arrivée/départ sans réduction à l’octave. Ces positions discrètes ne prouvent "
                 "ni continuité, ni transition, ni accès au jeu, ni timbre.")
    text = "\n".join(lines)
    cart._output_size(len(text.encode()))
    return text


def main(argv=None):
    parser = comparison._Parser(prog="python -m tools.position_intervals", allow_abbrev=False,
                                description="Vérifier les intervalles joués entre positions imposées.")
    parser.add_argument("--request", required=True, action=music._Once, type=Path,
                        help="demande T13 existante")
    parser.add_argument("--anchors", required=True, action=music._Once, type=Path,
                        help="ancrages de confiance de cette demande")
    parser.add_argument("--reuse-sources", action=music._Once, nargs=0, const=True, required=True,
                        help="autoriser les mêmes preuves pour toutes les positions")
    parser.add_argument("--position", required=True, action="append", metavar="CONFIG",
                        help="répéter pour chaque position obligatoire, même sans remplacement")
    parser.add_argument("--target", action="append", nargs=4,
                        metavar=("CONFIG", "ID", "VALEUR", "TOLÉRANCE"),
                        help="répéter par remplacement, par exemple : court ton Ré2 10c")
    parser.add_argument("--a4-hz", action=music._Once, help="diapason requis avec les notes")
    parser.add_argument("--interval", action="append", nargs=7, required=True,
                        metavar=("ID", "DÉPART", "ARRIVÉE", "EXIGENCE", "CIBLE", "TOLÉRANCE", "PRIORITÉ"),
                        help="répéter par intervalle, par exemple : quinte long court ton 3/2 5c hard")
    modes = parser.add_mutually_exclusive_group()
    for mode, help_text in (("text", "synthèse française (défaut)"), ("json", "rapport détaillé")):
        modes.add_argument("--" + mode, dest="mode", action=music._Once, nargs=0,
                           const=mode, help=help_text)
    args = parser.parse_args(argv)
    try:
        result = evaluate_intervals(comparison._load(args.request), comparison._load(args.anchors),
                                    positions=args.position, targets=args.target or (), intervals=args.interval,
                                    reuse_sources=args.reuse_sources, a4_hz=args.a4_hz)
        output = evidence["encode"](result).decode("ascii") if args.mode == "json" else render_intervals(result)
        print(output)
        return 0
    except EvidenceError as error:
        print(f"Lecture refusée : {error}.", file=sys.stderr)
        return 3
    except comparison._ERRORS:
        print("Plan refusé : vérifier la demande, les positions, les intervalles et les limites.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
