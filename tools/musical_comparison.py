"""Comparer des objectifs musicaux indépendants sur les mêmes preuves T13."""
import argparse
from pathlib import Path
import sys
import unicodedata

from tools import configuration_diagnostic as diagnostic
from tools import musical_request as music
from tools.configuration_evidence import _api as evidence, digest, evaluate


_INPUT = 1024**2
_OUTPUT = 8 * 1024**2
_EDITABLE = ("target", "tolerance", "tolerance_unit")
_ERRORS = evidence["ERRORS"] + (AttributeError, ArithmeticError, RuntimeError)


class EvidenceError(ValueError):
    """Lecture ou identité des preuves non confirmée."""


def _document(value):
    raw = evidence["encode"](value)
    if len(raw) > _INPUT:
        raise ValueError("document supérieur à 1 Mio")
    return evidence["decode"](raw)


def _changes(request, variants, tuning):
    """Grouper en ordre de saisie et ne produire que les trois champs autorisés."""
    targets = {r["requirement_id"]: r for r in request["requirements"]}
    groups, names = {}, set()
    has_note = False
    for fields in music._group(variants, "modifications", 1, 64):
        music._group(fields, "modification", 4, 4)
        if any(type(f) is not str or len(f) > 512 for f in fields):
            raise ValueError("quatre textes de 512 caractères maximum attendus")
        name, key, value, tolerance = fields
        evidence["ident"](name)
        if name not in groups:
            spelling = unicodedata.normalize("NFC", name.casefold())
            if spelling in ("référence", "reference") or spelling in names:
                raise ValueError("nom réservé ou ambigu")
            if len(groups) >= 8:
                raise ValueError("huit variantes maximum")
            groups[name] = {}
            names.add(spelling)
        if key in groups[name] or key not in targets:
            raise ValueError("identifiant inconnu ou répété dans une variante")
        original = targets[key]
        if original["role"] not in ("played_frequency", "frequency_ratio"):
            raise ValueError("seules les fréquences jouées et leurs rapports sont modifiables")

        # T15 ne sert ici qu'à convertir les deux lexèmes. T13 peut nommer
        # d'autres registres : ne recopier ni registre, ni fenêtre, ni priorité.
        register = "drone" if original["register_id"] == "drone" else "toot"
        converted, source = music._requirement(
            (key, register, "*", value, tolerance, "hard"), {}, tuning)
        if any(converted[k] != original[k] for k in ("role", "unit", "reference_window_id")):
            raise ValueError("rôle, unité et référence drone doivent rester identiques")
        has_note |= "note" in source
        groups[name][key] = dict(requirement_id=key, input=source,
                                 before={k: original[k] for k in _EDITABLE},
                                 after={k: converted[k] for k in _EDITABLE})
    if tuning is not None and not has_note:
        raise ValueError("diapason fourni sans note")
    return groups


def _derive(request, changes):
    rows = [dict(row, **changes[row["requirement_id"]]["after"])
            if row["requirement_id"] in changes else row
            for row in request["requirements"]]
    return _document(dict(request, requirements=rows))


def _assess(request, anchors, name, changes, expected=None):
    """Vérifier avant projection, notamment les reçus natifs contenant des chemins."""
    pin = digest(request)
    try:
        anchored = digest(anchors)
        report = evaluate(request, anchors)
        if (report["status"] == "contradictory_request" or report["request_sha256"] != pin
                or digest(report["request"]) != pin or digest(report["anchors"]) != anchored):
            raise EvidenceError
        proof = dict(sources_sha256=digest(report["anchors"]["sources"]),
                     receipts_sha256=digest(report["receipts"]),
                     observations_sha256=digest(report["observations"]))
        if expected is not None and proof != expected:
            raise EvidenceError
    except _ERRORS:
        raise EvidenceError("vérifier les ancrages, l’intégrité et l’identité des preuves") from None
    public = {k: v for k, v in report.items() if k not in ("schema", "anchors", "receipts")}
    return dict(name=name, changes=list(changes.values()), request_sha256=pin, report=public), proof


def _output_size(size):
    if size + 1 >= _OUTPUT:
        raise ValueError("rapport trop volumineux ; réduire le nombre de variantes")


def compare(request, anchors, *, variants, reuse_sources=False, a4_hz=None):
    """Comparer sans mutation. Exiger True, même pour une référence non conforme."""
    if reuse_sources is not True:
        raise ValueError("réutilisation explicite des sources requise")
    try:
        request = _document(request)
        cells = evidence["_validate"](request)
        groups = _changes(request, variants, music._tuning(a4_hz))
        if (len(groups) + 1) * len(cells) * len(request["requirements"]) > 4096:
            raise ValueError("plus de 4 096 lignes cumulées")
    except _ERRORS as error:
        if type(error) is ValueError:
            raise
        raise ValueError("demande ou conversion invalide") from None
    try:
        anchors = _document(anchors)
        if (len(groups) + 1) * len(anchors["sources"]) > 128:
            raise EvidenceError
    except _ERRORS:
        raise EvidenceError("ancrages invalides ou plus de 128 lectures de sources") from None

    reference, proof = _assess(request, anchors, "référence", {})
    used = len(evidence["encode"](reference))
    _output_size(used)
    results = []
    for name, changes in groups.items():
        derived = _derive(request, changes)
        # L'original vient de passer evaluate, y compris si son verdict est
        # fail ou unresolved. Ne changer que son engagement sur la demande.
        internal = dict(anchors, request_sha256=digest(derived))
        entry, _ = _assess(derived, internal, name, changes, proof)
        used += len(evidence["encode"](entry))
        _output_size(used)
        results.append(entry)
    comparison = dict(schema="dcalc.musical_comparison.report.v1", reuse_sources=True,
                      a4_hz=a4_hz, evidence=dict(anchors_sha256=digest(anchors), **proof),
                      reference=reference, variants=results)
    _output_size(len(evidence["encode"](comparison)))
    return comparison


def _target(row, unit):
    return (diagnostic._quantity(row["target"], unit) + " ± "
            + diagnostic._quantity(row["tolerance"], row["tolerance_unit"]))


def _overview(reference, variants):
    """Transitions depuis l'original, jamais un total de points par variante."""
    baseline = set()
    for entry in (reference, *variants):
        report = entry["report"]
        passed = [c["candidate_or_assembly_id"] for c in report["candidates"] if c["status"] == "pass"]
        cells = {(c["candidate_or_assembly_id"], cell["configuration_id"], cell["scenario_id"])
                 for c in report["candidates"] for cell in c["cells"] if cell["status"] == "pass"}
        if entry is reference:
            name, transitions, baseline = "Référence", "", cells
        else:
            name = "Variante « " + entry["name"] + " »"
            transitions = (f" | cellules devenues conformes : {len(cells - baseline)}"
                           f" ; conformité perdue : {len(baseline - cells)}")
        selected = report["selection"] or "aucune"
        yield (f"{name} : {diagnostic._STATUS[report['status']]} | conformes : {diagnostic._names(passed)}"
               f" | sélection unique : {selected}{transitions}")


def _summary(entry, supports, *, reference=False):
    report = entry["report"]
    targets = {r["requirement_id"]: r for r in report["request"]["requirements"]}
    title = "Référence" if reference else "Variante « " + entry["name"] + " »"
    yield f"\n{title} — {diagnostic._STATUS[report['status']]}"
    if reference:
        for key, row in targets.items():
            priority = "obligatoire" if row["hard"] else "facultatif"
            role = diagnostic._ROLES[row["role"]]
            ref = row["reference_window_id"]
            relative = f" ; référence drone observé en {ref}" if ref else ""
            register = f" ; registre {row['register_id']}" if row["register_id"] else ""
            window = row["window_or_path_id"]
            where = f"fenêtre/chemin {window}" if window else "affectation libre"
            yield (f"  {key} ({priority}, {role}{register} ; {where}{relative}) : "
                   f"{_target(row, row['unit'])}")
    for change in entry["changes"]:
        key, source = change["requirement_id"], change["input"]
        unit = targets[key]["unit"]
        yield (f"  {key} : {_target(change['before'], unit)} → {_target(change['after'], unit)}"
               f" (saisie : {source['value']} ± {source['tolerance']})")
    yield from diagnostic._selection(report)
    observations = report["observations"]
    for candidate in report["candidates"]:
        yield f"Candidat {candidate['candidate_or_assembly_id']} : {diagnostic._STATUS[candidate['status']]}"
        if report["request"]["design"] != "fixed":
            yield from diagnostic._witnesses(candidate)
        for cell in candidate["cells"]:
            yield (f"  Réglage {cell['configuration_id']} / scénario {cell['scenario_id']}"
                   f" : {diagnostic._STATUS[cell['status']]}")
            for title, rows in diagnostic._groups(cell["rows"]):
                yield f"    {title} :"
                for row in rows:
                    key = row["requirement_id"]
                    if row["selected"] is None:
                        detail = diagnostic._unselected(targets[key], row, observations, supports)
                    else:
                        detail = diagnostic._chosen(targets[key], row["selected"], observations, supports)
                    yield f"      {key} ({diagnostic._STATUS[row['status']]}) : {detail}"


def render_comparison(comparison):
    """Synthèse française d'un résultat de compare, sans relecture des fichiers."""
    reference = comparison["reference"]
    request = reference["report"]["request"]
    lines = ["Comparaison sur les mêmes observations — chaque variante part de la référence.",
             f"Conception : {music._DESIGNS[request['design']]} ; "
             f"{music._QUANTIFIERS[request['quantifier']]}."]
    if comparison["a4_hz"] is not None:
        lines.append(f"Diapason des notes saisies : A4 = {comparison['a4_hz']} Hz.")
    lines.extend(_overview(reference, comparison["variants"]))
    supports = {}
    lines.extend(_summary(reference, supports, reference=True))
    for variant in comparison["variants"]:
        lines.extend(_summary(variant, supports))
    if supports:
        lines.append("\nLes repères S1, S2… désignent les mêmes supports entre demandes.")
    lines.append("Sélection par demande uniquement, sans classement des variantes.\n"
                 "Aucune simulation nouvelle. Une preuve manquante ne démontre pas une impossibilité. "
                 "La hauteur jouée ne prouve ni l’accès au jeu ni le timbre.")
    text = "\n".join(lines)
    _output_size(len(text.encode()))
    return text


def _load(path):
    try:
        if not path.is_file():
            raise EvidenceError
        with path.open("rb") as stream:
            raw = stream.read(_INPUT + 1)
        if len(raw) > _INPUT:
            raise EvidenceError
        return evidence["decode"](raw)
    except _ERRORS:
        raise EvidenceError("deux documents JSON ordinaires de 1 Mio maximum chacun attendus") from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse peut citer un chemin dans les arguments inconnus.
        self.exit(2, "Syntaxe refusée : vérifier les options et leurs répétitions (--help).\n")


def main(argv=None):
    parser = _Parser(prog="python -m tools.musical_comparison", allow_abbrev=False,
                     description="Comparer des objectifs sur les preuves de la demande d’origine.")
    parser.add_argument("--request", required=True, action=music._Once, type=Path,
                        help="demande T13 existante")
    parser.add_argument("--anchors", required=True, action=music._Once, type=Path,
                        help="ancrages de confiance de cette demande")
    parser.add_argument("--reuse-sources", action=music._Once, nargs=0, const=True, required=True,
                        help="autoriser explicitement les mêmes sources pour chaque variante")
    parser.add_argument("--variant", required=True, action="append", nargs=4,
                        metavar=("NOM", "ID", "VALEUR", "TOLÉRANCE"),
                        help="répéter par cible, par exemple : accord ton Ré2 10c")
    parser.add_argument("--a4-hz", action=music._Once, help="diapason requis avec les notes")
    modes = parser.add_mutually_exclusive_group()
    for mode, help_text in (("text", "synthèse française (défaut)"), ("json", "rapport détaillé")):
        modes.add_argument("--" + mode, dest="mode", action=music._Once, nargs=0,
                           const=mode, help=help_text)
    args = parser.parse_args(argv)
    try:
        result = compare(_load(args.request), _load(args.anchors), variants=args.variant,
                         reuse_sources=args.reuse_sources, a4_hz=args.a4_hz)
        output = evidence["encode"](result).decode("ascii") if args.mode == "json" else render_comparison(result)
        print(output)
        return 0
    except EvidenceError as error:
        print(f"Lecture refusée : {error}.", file=sys.stderr)
        return 3
    except _ERRORS:
        print("Comparaison refusée : vérifier la demande, les modifications et les limites.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
