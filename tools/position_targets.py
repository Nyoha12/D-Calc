"""Vérifier une carte discrète de positions obligatoires sur les preuves T13."""
from pathlib import Path
import sys
import unicodedata

from tools import configuration_diagnostic as diagnostic
from tools import musical_comparison as comparison
from tools import musical_request as music
from tools.configuration_evidence import _api as evidence, digest
from tools.musical_comparison import EvidenceError


_OUTPUT = 8 * 1024**2
_RULE = "all_positions_all_scenarios"


def _output_size(size):
    if size + 1 >= _OUTPUT:
        raise ValueError("rapport trop volumineux")


def _check_registers(requirements):
    """Comme T15, ne pas demander drone et toot dans la même fenêtre."""
    registers = {}
    for row in requirements:
        if row["role"] not in ("played_frequency", "frequency_ratio"):
            continue
        scope = tuple(row[k] for k in evidence["SCOPE"][3:])
        for window, register in ((row["window_or_path_id"], row["register_id"]),
                                 (row["reference_window_id"], "drone")):
            if window and registers.setdefault((scope, window), register) != register:
                raise ValueError("registres incompatibles dans une même fenêtre")


def _plan(request, positions, targets, tuning):
    original = evidence["_validate"](request)
    _check_registers(request["requirements"])
    names = evidence["_ids"](list(music._group(positions, "positions")))
    if set(names) - {config for _, config, _ in original}:
        raise ValueError("position inconnue de tous les candidats")
    required = len(names) * len(request["candidates"]) * len(request["scenarios"])
    if (len(original) + required) * len(request["requirements"]) > 4096:
        raise ValueError("plus de 4 096 lignes cumulées")

    # Une configuration T13 n'est pas un nom de variante T16 : même « référence »
    # ou deux identifiants ne différant que par la casse sont des ID exacts.
    groups = {name: [] for name in names}
    notes = set()
    for fields in music._group(targets, "remplacements", 0, 64):
        music._group(fields, "remplacement", 4, 4)
        if any(type(f) is not str or len(f) > 512 for f in fields):
            raise ValueError("quatre textes de 512 caractères maximum attendus")
        name, key, value, tolerance = fields
        if name not in groups:
            raise ValueError("remplacement hors des positions demandées")
        groups[name].append(("position", key, value, tolerance))
        if music._NOTE.fullmatch(unicodedata.normalize("NFC", value)):
            notes.add(name)
    if tuning is not None and not notes:
        raise ValueError("diapason fourni sans note")

    entries = []
    for name, edits in groups.items():
        changes = {}
        if edits:
            changes = comparison._changes(request, edits, tuning if name in notes else None)["position"]
        derived = comparison._derive(request, changes)
        evidence["_validate"](derived)
        entries.append(dict(configuration_id=name, request_sha256=digest(derived),
                            requirements=derived["requirements"], changes=list(changes.values())))
    return entries


def _candidate(request, candidate, entries, observations):
    cid = candidate["candidate_or_assembly_id"]
    configs = candidate["configurations"]
    cells, missing = [], []
    for entry in entries:
        name = entry["configuration_id"]
        if name not in configs:
            missing.append(name)
            cells.extend(dict(candidate_or_assembly_id=cid, configuration_id=name,
                              scenario_id=scenario, status="unresolved",
                              reason="missing_configuration", rows=[])
                         for scenario in request["scenarios"])
            continue
        # Le moteur T13 conserve ses règles et ses indices d'observation. Ignorer
        # entièrement son agrégation : seule la tranche de cellules nous sert.
        derived = dict(request, requirements=entry["requirements"])
        one = dict(candidate, configurations=[name])
        cells.extend(evidence["_candidate"](derived, one, observations)["cells"])
    required = {e["configuration_id"] for e in entries}
    return dict(candidate_or_assembly_id=cid, cells=cells,
                excluded_configurations=[name for name in configs if name not in required],
                missing_configurations=missing,
                status=evidence["_and"]([cell["status"] for cell in cells]))


def evaluate_positions(request, anchors, *, positions, targets=(), reuse_sources=False, a4_hz=None):
    """Évaluer chaque position exigée dans chaque scénario, sans changer de candidat."""
    if reuse_sources is not True:
        raise ValueError("réutilisation explicite des sources requise")
    try:
        request = comparison._document(request)
        entries = _plan(request, positions, targets, music._tuning(a4_hz))
    except comparison._ERRORS as exc:
        if type(exc) is ValueError:
            raise
        raise ValueError("demande ou conversion invalide") from None
    try:
        anchors = comparison._document(anchors)
    except comparison._ERRORS:
        raise EvidenceError("ancrages invalides") from None

    # Une seule lecture T13 sur la référence intégrale, même pour les sources
    # hors verdict. Ne publier ni les reçus natifs ni les chemins des sources.
    original, proof = comparison._assess(request, anchors, "référence", {})
    observations = original["report"]["observations"]
    plan = dict(quantifier=_RULE, reuse_sources=True, a4_hz=a4_hz, positions=entries,
                reference=dict(request=request, request_sha256=original["request_sha256"]))
    candidates = [_candidate(request, c, entries, observations) for c in request["candidates"]]
    accepted = [c["candidate_or_assembly_id"] for c in candidates if c["status"] == "pass"]
    unknown = [c["candidate_or_assembly_id"] for c in candidates if c["status"] == "unresolved"]
    result = dict(schema="dcalc.position_targets.report.v1", plan_sha256=digest(plan), **plan,
                  evidence=dict(anchors_sha256=digest(anchors), **proof), observations=observations,
                  candidates=candidates, status=evidence["_exists"]([c["status"] for c in candidates]),
                  unknown_competitors=unknown,
                  selection=accepted[0] if len(accepted) == 1 and not unknown else None)
    _output_size(len(evidence["encode"](result)))
    return result


def _details(report):
    observations, supports = report["observations"], {}
    targets = {}
    for entry in report["positions"]:
        name = entry["configuration_id"]
        changes = {c["requirement_id"]: c for c in entry["changes"]}
        targets[name] = {r["requirement_id"]: r for r in entry["requirements"]}
        yield f"\nPosition {name} — demande : {entry['request_sha256']}"
        for key, row in targets[name].items():
            priority = "obligatoire" if row["hard"] else "facultatif"
            yield f"  {priority} : {diagnostic._requirement(row)}"
            if key in changes:
                change = changes[key]
                source = change["input"]
                yield (f"    Référence : {comparison._target(change['before'], row['unit'])}"
                       f" ; saisie : {source['value']} ± {source['tolerance']}")
            else:
                yield "    Cible héritée de la référence."
    for candidate in report["candidates"]:
        yield f"\nCandidat {candidate['candidate_or_assembly_id']} :"
        for cell in candidate["cells"]:
            name = cell["configuration_id"]
            yield (f"  Position {name} / scénario {cell['scenario_id']}"
                   f" : {diagnostic._STATUS[cell['status']]}")
            if cell.get("reason") == "missing_configuration":
                yield "    Position absente des configurations déclarées de ce candidat."
                continue
            for title, rows in diagnostic._groups(cell["rows"]):
                yield f"    {title} :"
                for row in rows:
                    key = row["requirement_id"]
                    target = targets[name][key]
                    if row["selected"] is None:
                        detail = diagnostic._unselected(target, row, observations, supports)
                    else:
                        detail = diagnostic._chosen(target, row["selected"], observations, supports)
                    yield f"      {key} ({diagnostic._STATUS[row['status']]}) : {detail}"
    if supports:
        yield from diagnostic._support_lines(supports, observations)


def _overview(candidate):
    missing = ", ".join(candidate["missing_configurations"]) or "aucune"
    excluded = ", ".join(candidate["excluded_configurations"]) or "aucune"
    yield (f"Candidat {candidate['candidate_or_assembly_id']} : "
           f"{diagnostic._STATUS[candidate['status']]} ; positions absentes : {missing} ; "
           f"hors verdict : {excluded}")
    by_position = {}
    for cell in candidate["cells"]:
        states = by_position.setdefault(cell["configuration_id"], {"pass": [], "fail": [], "unresolved": []})
        states[cell["status"]].append(cell["scenario_id"])
    for name, states in by_position.items():
        if name in candidate["missing_configurations"]:
            yield f"  Position {name} : non déclarée pour ce candidat."
        else:
            yield (f"  Position {name} — scénarios conformes : {diagnostic._names(states['pass'])}"
                   f" ; en échec : {diagnostic._names(states['fail'])}"
                   f" ; indéterminés : {diagnostic._names(states['unresolved'])}")


def render_positions(report):
    """Présentation française du rapport en mémoire, sans relecture des sources."""
    request = report["reference"]["request"]
    verdict = {"pass": "au moins un candidat conforme", "fail": "tous les candidats non conformes",
               "unresolved": "conformité indéterminée"}[report["status"]]
    names = [entry["configuration_id"] for entry in report["positions"]]
    lines = [f"Verdict : {verdict}.",
             f"Conception : {music._DESIGNS[request['design']]} ; toutes les positions imposées"
             " dans tous les scénarios sur un même candidat ou assemblage.",
             f"Positions : {diagnostic._names(names)} ; scénarios : {diagnostic._names(request['scenarios'])}.",
             *diagnostic._selection(report)]
    for candidate in report["candidates"]:
        lines.extend(_overview(candidate))
    if report["a4_hz"] is not None:
        lines.append(f"Diapason des notes saisies : A4 = {report['a4_hz']} Hz.")
    lines.append("Demande de référence : " + report["reference"]["request_sha256"])
    lines.append("Plan : " + report["plan_sha256"])
    lines.extend(_details(report))
    lines.append("Carte discrète, sans extrapolation entre les positions. "
                 "La hauteur jouée ne prouve ni la transition, ni l’accès au jeu, ni le timbre. "
                 "Une preuve manquante ne démontre pas une impossibilité.")
    text = "\n".join(lines)
    _output_size(len(text.encode()))
    return text


def main(argv=None):
    parser = comparison._Parser(prog="python -m tools.position_targets", allow_abbrev=False,
                                description="Vérifier toutes les positions imposées sur un même candidat.")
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
    modes = parser.add_mutually_exclusive_group()
    for mode, help_text in (("text", "synthèse française (défaut)"), ("json", "rapport détaillé")):
        modes.add_argument("--" + mode, dest="mode", action=music._Once, nargs=0,
                           const=mode, help=help_text)
    args = parser.parse_args(argv)
    try:
        result = evaluate_positions(comparison._load(args.request), comparison._load(args.anchors),
                                    positions=args.position, targets=args.target or (),
                                    reuse_sources=args.reuse_sources, a4_hz=args.a4_hz)
        output = evidence["encode"](result).decode("ascii") if args.mode == "json" else render_positions(result)
        print(output)
        return 0
    except EvidenceError as error:
        print(f"Lecture refusée : {error}.", file=sys.stderr)
        return 3
    except comparison._ERRORS:
        print("Carte refusée : vérifier la demande, les positions, les cibles et les limites.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
