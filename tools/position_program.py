"""Programme local : rejouer les options validées, jamais une décision enregistrée."""
import hashlib
import os

from tools import musical_comparison as comparison
from tools import position_marks as atelier
from tools import position_sheet as sheet
from tools.configuration_evidence import _api as evidence, digest

_SCHEMA = "dcalc.position_program.v1"
_LIMIT = 1024**2
_FIELDS = ("request", "anchors", "workshop", "bindings", "marks", "options")
_PINS = ("request_sha256", "anchors_sha256", "marks_sha256", "report_sha256")
_DEFAULTS = dict(targets=[], locks=[], intervals=[], preferences=[], interval_preferences=[],
                 a4_hz=None, budget=sheet.search._DEFAULT, reuse_sources=False)


class ProgramError(ValueError):
    """Diagnostic français sans chemin ni contenu d'un fichier."""


def _path(name, *, output=False):
    try:
        return atelier._path(name, output=output)
    except atelier.MarksError:
        if output:
            raise ProgramError("choisir un fichier neuf dans un dossier existant, sans lien symbolique") from None
        raise ProgramError("vérifier les fichiers du programme et leur emplacement, sans lien symbolique") from None


def _relative(path, folder):
    path = _path(path)
    try:
        return os.path.relpath(path, folder)
    except ValueError:  # volumes Windows différents
        return str(path)


def _read(path):
    try:
        with path.open("rb") as stream:
            data = stream.read(_LIMIT + 1)
    except OSError:
        raise ProgramError("vérifier que les fichiers du programme sont lisibles") from None
    if len(data) > _LIMIT:
        raise ProgramError("document supérieur à 1 Mio")
    return data


def _decode(path):
    try:
        doc = evidence["decode"](_read(path))
        evidence["exact"](doc, ("schema", *_FIELDS, "pins", "document_sha256"))
        signature = doc.pop("document_sha256")
        if doc["schema"] != _SCHEMA or signature != digest(doc):
            raise ProgramError("version ou empreinte incorrecte ; reprendre le programme d’origine")
        pins = doc["pins"]
        evidence["exact"](pins, _PINS)
        if doc["marks"] is None and pins["marks_sha256"] is not None:
            raise ProgramError("empreinte de liens sans fichier associé")
        for key in _PINS:
            if key != "marks_sha256" or doc["marks"] is not None:
                evidence["sha"](pins[key])
        return doc
    except ProgramError:
        raise
    except comparison._ERRORS:
        raise ProgramError("format de programme invalide ; utiliser --save-program pour le créer") from None


def _run(doc, folder, expected=None, *, sections=None):
    """Une seule admission des sources. Les contraintes métier restent dans la fiche."""
    options = doc["options"]
    evidence["exact"](options, ("slots", *_DEFAULTS))
    if options["reuse_sources"] is not True:
        raise ProgramError("autoriser explicitement les preuves communes avec --reuse-sources")
    linked = doc["bindings"] or doc["marks"] is not None
    if type(doc["workshop"]) is not bool or (linked and not doc["workshop"]):
        raise ProgramError("les liens requièrent une vue atelier")
    sheet.music._group(doc["bindings"], "liens", 0, 64)
    for link in doc["bindings"]:
        sheet.music._group(link, "lien", 4, 4)
    if doc["bindings"] and doc["marks"] is not None:
        raise ProgramError("--bind et --marks sont incompatibles")

    request = comparison._load(_path(folder / doc["request"]))
    anchors = comparison._load(_path(folder / doc["anchors"]))
    marks = _path(folder / doc["marks"]) if doc["marks"] is not None else None
    pins = dict(request_sha256=digest(request), anchors_sha256=digest(anchors),
                marks_sha256=hashlib.sha256(_read(marks)).hexdigest() if marks else None)
    if expected is not None:
        for key, label in zip(pins, ("demande", "ancrages", "fichier de liens"), strict=True):
            if pins[key] != expected[key]:
                raise ProgramError(f"{label} : modification détectée ; reprendre les originaux ou créer un programme")

    if doc["workshop"]:
        links = [(cid, position, folder / name, config) for cid, position, name, config in doc["bindings"]]
        result = atelier.build_workshop(request, anchors, bindings=links, marks=marks, _sections=sections, **options)
        if marks and hashlib.sha256(_read(marks)).hexdigest() != pins["marks_sha256"]:
            raise ProgramError("fichier de liens modifié pendant la lecture")
    else:
        result = sheet.build_sheet(request, anchors, **options)
    pins["report_sha256"] = digest(result)
    if expected is not None and pins != expected:
        raise ProgramError("résultat différent ; vérifier les assemblages, les preuves et la version de D-Calc")
    return result, pins


def open_program(path, *, _sections=None):
    """Réadmettre le programme local et retourner la fiche ou la vue atelier régénérée."""
    path = _path(path)
    doc = _decode(path)
    try:
        result, _ = _run(doc, path.parent, doc["pins"], sections=_sections)
        return result
    except (ProgramError, comparison.EvidenceError, atelier.MarksError):
        raise
    except comparison._ERRORS:
        raise ProgramError("réglages invalides ; reprendre le programme d’origine ou le recréer") from None


def render_program(report):
    """Restituer le texte d’origine, sans rouvrir le programme."""
    return atelier.render_workshop(report) if "sheet" in report else sheet.render_sheet(report)


def save_program(path, request, anchors, *, workshop=False, bindings=(), marks=None, **options):
    """Créer un fichier neuf après évaluation ; request et anchors sont des chemins."""
    path = _path(path, output=True)
    folder = path.parent
    sheet.music._group(bindings, "liens", 0, 64)
    for link in bindings:
        sheet.music._group(link, "lien", 4, 4)
    if type(workshop) is not bool:
        raise ProgramError("vue atelier : booléen attendu")
    links = [(cid, pos, _relative(name, folder), config) for cid, pos, name, config in bindings]
    doc = dict(schema=_SCHEMA, request=_relative(request, folder), anchors=_relative(anchors, folder),
               workshop=workshop or bool(links) or marks is not None, bindings=links,
               marks=_relative(marks, folder) if marks is not None else None, options={**_DEFAULTS, **options})
    result, doc["pins"] = _run(doc, folder)
    # Assurer la disponibilité des deux formats avant toute création.
    render_program(result)
    doc["document_sha256"] = digest(doc)
    data = evidence["encode"](doc) + b"\n"
    if len(data) > _LIMIT:
        raise ProgramError("programme supérieur à 1 Mio")
    try:
        with _path(path, output=True).open("xb") as stream:
            stream.write(data)
    except OSError:
        raise ProgramError("création impossible : vérifier le dossier et choisir un nouveau fichier") from None
    return result


def _goals(report):
    workshop = "sheet" in report
    original = report["sheet"] if workshop else report
    priorities = original["priorities"]
    feasible = priorities["feasibility"]
    plan = feasible["plan"]
    request = feasible["reference"]["request"]
    policy = ("réglage commun à tous les scénarios" if plan["quantifier"] == "shared"
              else "réglage par scénario, sur le même instrument")
    yield f"Programme · {sheet.music._DESIGNS[request['design']]} · {policy}."
    yield "Scénarios : " + sheet.diagnostic._names(request["scenarios"])
    names = [c["candidate_or_assembly_id"] for c in request["candidates"]]
    yield f"Candidats : {sheet.diagnostic._names(names)} · {plan['budget']} visites maximum par candidat."
    if plan["input"]["a4_hz"] is not None:
        yield f"Diapason : A4 = {plan['input']['a4_hz']} Hz."
    for slot in plan["slots"]:
        name = slot["slot_id"]
        lock = f"position verrouillée : {plan['locks'][name]}" if name in plan["locks"] else "position libre"
        yield f"{name} · {lock}"
        changes = {c["requirement_id"]: c["input"] for c in slot["changes"]}
        for req in slot["requirements"]:
            key = req["requirement_id"]
            register = req["register_id"]
            label = sheet.diagnostic._ROLES[req["role"]]
            if register:
                label = ("bourdon" if register == "drone" else register) + " · " + label
            if req["role"] == "frequency_ratio":
                label = f"{register} / bourdon"
            target = sheet._target(dict(req, input=changes.get(key), rank=None))
            yield f"  {key} ({label}) : {target}"
    for link in plan["intervals"]:
        label = f"{link['departure']} → {link['arrival']} ({link['requirement_id']})"
        yield f"Intervalle {link['interval_id']} : {label} ; {sheet._target(dict(link, rank=None))}"
    preferences = priorities["plan"]["priorities"]
    if preferences:
        yield "Priorités de justesse, dans l’ordre : " + " ; ".join(
            f"rang {p['rank']} : {sheet.priorities._label(p)}" for p in preferences)
    else:
        yield "Aucune préférence de classement."
    marks = report.get("marks", [])
    count = sum(len(c["configurations"]) for c in request["candidates"])
    if marks:
        yield f"Liens déclarés : {len(marks)} sur {count} positions du catalogue."
    else:
        yield "Aucun lien de montage."


def _summary(report):
    yield from _goals(report)
    workshop = "sheet" in report
    original = report["sheet"] if workshop else report
    request = original["priorities"]["feasibility"]["reference"]["request"]
    yield ""
    yield atelier.render_workshop(report if workshop else dict(sheet=original, marks=[]))
    if len(report.get("marks", [])) < sum(len(c["configurations"]) for c in request["candidates"]):
        yield ("Pour compléter les liens, reprendre la commande initiale avec --bind "
               "et choisir un nouveau fichier avec --save-program.")


def render_summary(report):
    """Objectifs avant réglages, y compris si aucun réglage n'est admissible."""
    text = "\n".join(_summary(report))
    sheet.cart._output_size(len(text.encode()))
    return text
