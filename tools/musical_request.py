"""Préparer une demande T13 sans simulation ni lecture de preuves."""
import argparse
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

from tools.configuration_evidence import _api as evidence, digest

# Syntaxe fermée : pas de recherche de sous-chaîne, ni de nombre sans unité.
_NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_NOTE = re.compile(r"([A-G]|(?ai:do|r[éeÉ]|mi|fa|sol|la|si))([#b♯♭]?)(-?[0-9])"
                   rf"(?:([+-]{_NUMBER})c)?")
_FRENCH = {"do": "C", "ré": "D", "re": "D", "mi": "E", "fa": "F",
           "sol": "G", "la": "A", "si": "B"}
_SEMITONE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_DESIGNS = {"fixed": "instrument fixe", "adjustable": "coulisse", "kit": "kit"}
_QUANTIFIERS = {"shared": "même réglage pour tous les scénarios",
                "per_scenario": "réglage par scénario"}


def _number(text):
    """Le lexème entier reste entier : le digest T13 distingue 70 et 70.0."""
    try:
        exact = Decimal(text)
    except InvalidOperation as error:
        raise ValueError("nombre non représentable") from error
    if exact and not Decimal("1e-100") <= exact.copy_abs() <= Decimal("1e100"):
        raise ValueError("nombre non nul hors de la plage de 1e-100 à 1e100")
    return int(text) if text.isdecimal() else float(text)


def _positive(value):
    if evidence["real"](value) <= 0:
        raise ValueError("fréquence ou rapport strictement positif requis")
    return value


def _tuning(a4_hz):
    if a4_hz is None:
        return None
    if type(a4_hz) in (float, int) and 0 < a4_hz <= 1e100:
        return _positive(a4_hz)
    if type(a4_hz) is str and len(a4_hz) <= 160 and re.fullmatch(_NUMBER, a4_hz):
        return _positive(_number(a4_hz))
    raise ValueError("diapason --a4-hz : nombre positif attendu")


def _pitch(value, tuning):
    match = _NOTE.fullmatch(unicodedata.normalize("NFC", value))
    if match:
        if tuning is None:
            raise ValueError("préciser le diapason --a4-hz pour toute note")
        name, accidental, octave, shift = match.groups()
        note = _FRENCH.get(name.lower(), name)
        accidental = {"♯": "#", "♭": "b"}.get(accidental, accidental)
        cents = _number(shift) if shift else 0
        # Même ordre d’opérations que design_contract.target_quantity.
        midi = (int(octave) + 1) * 12 + _SEMITONE[note]
        midi += {"": 0, "#": 1, "b": -1}[accidental]
        hz = float(tuning) * 2**((midi - 69) / 12 + cents / 1200)
        return _positive(hz), None, dict(note=note + accidental + octave, cents=cents)
    hz = re.fullmatch(rf"({_NUMBER})Hz", value)
    if hz:
        return _positive(_number(hz[1])), None, {}
    interval, sep, reference = value.partition("@")
    if not sep or "@" in reference or reference == "*":
        raise ValueError("note avec octave, fréquence en Hz ou intervalle avec @fenêtre drone attendu")
    evidence["ident"](reference)
    rational = re.fullmatch(r"([0-9]+)/([0-9]+)", interval)
    cents = re.fullmatch(rf"({_NUMBER})c", interval)
    if rational:
        ratio = _positive(_number(rational[1])) / _positive(_number(rational[2]))
    elif cents:
        ratio = 2**(_number(cents[1]) / 1200)
    else:
        raise ValueError("intervalle attendu : 5/2@tenue ou 1200c@tenue")
    return _positive(ratio), reference, {}


def _requirement(fields, scope, tuning):
    name, register, window, value, tolerance, priority = fields
    if register not in ("drone", "toot") or priority not in ("hard", "optional"):
        raise ValueError("registre drone ou toot et priorité hard ou optional requis")
    target, reference, details = _pitch(value, tuning)
    if reference and register != "toot":
        raise ValueError("seul un toot peut être relatif au drone")
    unit = "1" if reference else "Hz"
    match = re.fullmatch(rf"({_NUMBER})(Hz|c|r)", tolerance)
    if not match:
        raise ValueError("tolérance explicite requise : 5c, 1Hz ou 0.01r")
    tolerance_unit = {"c": "cent", "r": "1", "Hz": "Hz"}[match[2]]
    requirement = dict(requirement_id=name, register_id=register,
                       window_or_path_id=None if window == "*" else window,
                       reference_window_id=reference, hard=priority == "hard",
                       role="frequency_ratio" if reference else "played_frequency",
                       target=target, unit=unit, tolerance=_number(match[1]),
                       tolerance_unit=tolerance_unit, **scope)
    return requirement, dict(requirement_id=name, value=value, tolerance=tolerance, **details)


def _git_base():
    root = Path(__file__).resolve().parents[1]

    def git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
            cwd=root, stderr=subprocess.DEVNULL, timeout=5)

    def head():
        return git("log", "-1", "--format=%H %T").decode("ascii").split()

    try:
        owner = git("rev-parse", "--show-toplevel").decode(sys.getfilesystemencoding()).rstrip("\n")
        if Path(owner).resolve() != root:
            raise ValueError("le dépôt Git ne correspond pas au module")
        before = head()
        dirty = git("status", "--porcelain=v1", "--untracked-files=normal",
                    "--ignore-submodules=none")
        if dirty or len(before) != 2 or before != head():
            raise ValueError("dépôt sale ou instable ; fournir --base-sha et --base-tree ensemble")
        return before
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("lecture Git impossible ; fournir --base-sha et --base-tree ensemble") from error


def _group(items, label, minimum=1, maximum=32):
    if type(items) not in (tuple, list) or not minimum <= len(items) <= maximum:
        raise ValueError(f"{label} : liste de {minimum} à {maximum} éléments attendue")
    return items


def prepare(*, design, candidates, scenarios, quantifier, policy, model, protocol, level,
            targets, base_sha=None, base_tree=None, a4_hz=None):
    """Retourner le reçu de préparation ; sa clé request seule est la demande T13."""
    if (base_sha is None) != (base_tree is None):
        raise ValueError("--base-sha et --base-tree doivent être fournis ensemble")
    if type(design) is not str or type(quantifier) is not str:
        raise ValueError("conception ou quantificateur invalide")
    tuning = _tuning(a4_hz)
    scope = dict(control_policy_id=policy, model_id=model, protocol_id=protocol, evidence_level=level)
    choices = []
    for candidate in _group(candidates, "candidats"):
        name, *configs = _group(candidate, "candidat et configurations", 2, 33)
        choices.append(dict(candidate_or_assembly_id=name, configurations=configs))
    requirements, inputs = [], []
    for row in _group(targets, "cibles"):
        _group(row, "cible", 6, 6)
        if any(type(field) is not str or len(field) > 512 for field in row):
            raise ValueError("cible : six textes de 512 caractères maximum attendus")
        try:
            item, source = _requirement(row, scope, tuning)
        except OverflowError as error:
            raise ValueError(f"cible {row[0]} : dépassement numérique") from error
        except ValueError as error:
            raise ValueError(f"cible {row[0]} : {error}") from error
        requirements.append(item)
        inputs.append(source)
    if tuning is not None and not any("note" in source for source in inputs):
        raise ValueError("diapason fourni sans note")
    automatic = base_sha is None
    if automatic:
        base_sha, base_tree = _git_base()
    request = dict(schema=evidence["PREFIX"] + "request.v1", base_sha=base_sha, base_tree=base_tree,
                   design=design, quantifier=quantifier, candidates=choices,
                   scenarios=list(_group(scenarios, "scénarios")), requirements=requirements)
    evidence["_validate"](request)
    # Une fenêtre explicitement nommée garde le même registre entre les lignes.
    drones = {r["reference_window_id"] for r in requirements if r["reference_window_id"]}
    drones.update(r["window_or_path_id"] for r in requirements
                  if r["register_id"] == "drone" and r["window_or_path_id"])
    if any(r["register_id"] == "toot" and r["window_or_path_id"] in drones for r in requirements):
        raise ValueError("une même fenêtre ne peut désigner à la fois un drone et un toot")
    if len(evidence["encode"](request)) > 1024**2:
        raise ValueError("demande supérieure à 1 Mio")
    return dict(schema="dcalc.musical_request.receipt.v1", request=request,
                request_sha256=digest(request), base_source="git" if automatic else "declared",
                a4_hz=a4_hz, inputs=inputs)


def preview(receipt):
    """Présentation sans lecture des ancrages ni verdict."""
    request = receipt["request"]
    common = request["requirements"][0]
    base = "dépôt propre" if receipt["base_source"] == "git" else "déclarée"
    lines = [
        f"Demande : {_DESIGNS[request['design']]} — {_QUANTIFIERS[request['quantifier']]}",
        f"Base ({base}) : {request['base_sha']} ; arbre : {request['base_tree']}",
        f"Politique : {common['control_policy_id']} ; modèle : {common['model_id']} ; "
        f"protocole : {common['protocol_id']} ; niveau : {common['evidence_level']}",
        "Scénarios : " + ", ".join(request["scenarios"]),
    ]
    for candidate in request["candidates"]:
        lines.append(f"Candidat {candidate['candidate_or_assembly_id']} : "
                     + ", ".join(candidate["configurations"]))
    if receipt["a4_hz"] is not None:
        lines.append(f"Diapason : A4 = {receipt['a4_hz']} Hz (octaves scientifiques)")
    for item, source in zip(request["requirements"], receipt["inputs"], strict=True):
        window = item["window_or_path_id"]
        where = "fenêtre " + window if window else "affectation libre"
        priority = "obligatoire" if item["hard"] else "facultatif"
        ref = item["reference_window_id"]
        unit = f"fois le drone observé en {ref}" if ref else "Hz"
        delta = "en rapport" if item["tolerance_unit"] == "1" else item["tolerance_unit"]
        lines.append(f"{item['requirement_id']} ({priority}) : {item['register_id']}, {where} ; "
                     f"{source['value']} → {item['target']} {unit} ± {item['tolerance']} {delta}")
    lines.append("SHA-256 de la demande : " + receipt["request_sha256"])
    lines.append("Préparation seule : aucune preuve ni conclusion sur le jeu ou le timbre.")
    return "\n".join(lines)


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} : option répétée")
        setattr(namespace, self.dest, self.const if self.nargs == 0 else values)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Préparer des objectifs musicaux pour tools.configuration_evidence.",
        allow_abbrev=False,
        epilog="Exemples : --target ton drone d ré2+5c 10c hard ; "
               "--target aigu toot '*' 5/2@d 0.02r optional. "
               "Sans base explicite : lecture du commit et de l’arbre du dépôt propre.")
    parser.add_argument("--design", required=True, action=_Once, choices=_DESIGNS,
                        help="instrument fixe, coulisse ou kit")
    parser.add_argument("--quantifier", required=True, action=_Once, choices=_QUANTIFIERS,
                        help="réglage commun ou par scénario")
    for option, label in (("policy", "politique de commande"), ("model", "modèle"),
                          ("protocol", "protocole"), ("level", "niveau de preuve")):
        parser.add_argument("--" + option, required=True, action=_Once, help=label)
    parser.add_argument("--candidate", dest="candidates", required=True, action="append",
                        nargs="+", metavar="ID", help="candidat puis ses configurations (répétable)")
    parser.add_argument("--scenario", dest="scenarios", required=True, action="append",
                        metavar="ID", help="scénario (répétable)")
    parser.add_argument("--target", dest="targets", required=True, action="append", nargs=6,
                        metavar=("ID", "REGISTRE", "FENÊTRE", "VALEUR", "TOLÉRANCE", "PRIORITÉ"),
                        help="drone ou toot ; '*' pour libre ; note, Hz ou intervalle relatif "
                             "au drone ; tolérance en c, Hz ou r ; hard ou optional (répétable)")
    parser.add_argument("--a4-hz", action=_Once, help="diapason en Hz, requis avec les notes")
    parser.add_argument("--base-sha", action=_Once, help="SHA du commit déclaré")
    parser.add_argument("--base-tree", action=_Once, help="SHA de l’arbre déclaré")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--preview", dest="mode", action=_Once, nargs=0, const="preview",
                       help="aperçu en français")
    modes.add_argument("--receipt", dest="mode", action=_Once, nargs=0, const="receipt",
                       help="reçu JSON incluant la demande")
    options = vars(parser.parse_args(argv))
    mode = options.pop("mode")
    try:
        receipt = prepare(**options)
        output = preview(receipt) if mode == "preview" else json.dumps(
            receipt if mode == "receipt" else receipt["request"], ensure_ascii=False,
            allow_nan=False, separators=(",", ":"))
        print(output)
        return 0
    except ValueError as error:
        print(f"Demande refusée : {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
