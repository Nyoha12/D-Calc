"""Repères d'atelier déclarés, indépendants du choix acoustique de la fiche."""
from collections import Counter
import os
from pathlib import Path

from tools import musical_comparison as comparison
from tools import position_sheet as sheet
from tools.configuration_evidence import _api as evidence, digest

_MAX_BINDINGS = 64
_MAX_FILES = 16
_MAX_DOCUMENT = 1024**2
_SCHEMA = "dcalc.position_marks.bindings.v1"
_IDENTITY = ("candidate_or_assembly_id", "position_id", "configuration_id",
             "assembly_id", "assembly_file_sha256", "assembly_sha256", "profile_sha256")


class MarksError(ValueError):
    """Message atelier affichable, sans nom de fichier ni diagnostic brut."""


def _path(name, *, output=False):
    """Vérifier aussi les parents avant réduction des éventuels « .. »."""
    try:
        path = Path(name).absolute()
        if any(part.is_symlink() for part in (path, *path.parents)):
            raise MarksError("les liens symboliques sont interdits pour les repères et assemblages")
        if output:
            if path.exists() or not path.parent.is_dir():
                raise MarksError("--save-marks exige un nouveau fichier dans un dossier existant")
            return path.parent.resolve(strict=True) / path.name
        if not path.is_file():
            raise MarksError("fichier de liens ou d’assemblage absent ou non ordinaire")
        return path.resolve(strict=True)
    except MarksError:
        raise
    except comparison._ERRORS:
        raise MarksError("chemin de liens ou d’assemblage invalide ou inaccessible") from None


def _load(path, pins):
    """Un reçu local ne contient aucune cote : toujours régénérer les repères."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_DOCUMENT + 1)
        if len(raw) > _MAX_DOCUMENT:
            raise MarksError("fichier de liens supérieur à 1 Mio")
        doc = evidence["decode"](raw)
        evidence["exact"](doc, ("schema", "pins", "bindings", "document_sha256"))
        signature = doc.pop("document_sha256")
        if doc["schema"] != _SCHEMA or signature != digest(doc):
            raise MarksError("version ou empreinte du fichier de liens incorrecte")
        if doc["pins"] != pins:
            raise MarksError("les liens concernent une autre demande ou d’autres preuves")
        rows = doc["bindings"]
        if type(rows) is not list or not 1 <= len(rows) <= _MAX_BINDINGS:
            raise MarksError("le fichier doit contenir 1 à 64 liens")
        bindings = []
        for row in rows:
            evidence["exact"](row, (*_IDENTITY, "assembly_path"))
            for key in _IDENTITY:
                if key.endswith("_sha256"):
                    evidence["sha"](row[key])
                else:
                    evidence["ident"](row[key])
            bindings.append((row["candidate_or_assembly_id"], row["position_id"],
                             path.parent / row["assembly_path"], row["configuration_id"]))
        return bindings, rows
    except MarksError:
        raise
    except comparison._ERRORS:
        raise MarksError("fichier de liens illisible ou structure incorrecte") from None


def _save(path, pins, bindings, marks):
    rows = []
    for (_, _, assembly, _), mark in zip(bindings, marks, strict=True):
        try:
            name = os.path.relpath(assembly, path.parent)
        except ValueError:  # volumes Windows différents
            name = str(assembly)
        rows.append(dict(_identity(mark), assembly_path=name))
    doc = dict(schema=_SCHEMA, pins=pins, bindings=rows)
    doc["document_sha256"] = digest(doc)
    raw = evidence["encode"](doc) + b"\n"
    if len(raw) > _MAX_DOCUMENT:
        raise MarksError("trop de données pour le fichier de liens (1 Mio)")
    try:
        with _path(path, output=True).open("xb") as stream:
            stream.write(raw)
    except OSError:
        raise MarksError("création impossible : vérifier le dossier et choisir un nouveau fichier") from None


def _identity(mark):
    return {key: mark[key] for key in _IDENTITY}


def _validate(bindings, request):
    if type(bindings) not in (tuple, list) or len(bindings) > _MAX_BINDINGS:
        raise MarksError("liste de 64 liens maximum attendue")
    catalog = {c["candidate_or_assembly_id"]: c["configurations"] for c in request["candidates"]}
    paths, positions, configs, checked = {}, set(), set(), []
    for row in bindings:
        if type(row) not in (tuple, list) or len(row) != 4:
            raise MarksError("préciser le candidat, la position, le fichier et la configuration")
        cid, position, file, config = row
        if type(cid) is not str or type(position) is not str or position not in catalog.get(cid, ()):
            raise MarksError("candidat ou position absent de la demande")
        if type(config) is not str or not config:
            raise MarksError("nom de configuration attendu")
        if (cid, position) in positions:
            raise MarksError("position liée plusieurs fois pour un candidat")
        if (cid, config) in configs:
            raise MarksError("deux positions du même candidat visent la même configuration")
        path = _path(file)
        if paths.setdefault(cid, path) != path:
            raise MarksError("un seul fichier d’assemblage par candidat est autorisé")
        positions.add((cid, position))
        configs.add((cid, config))
        checked.append((cid, position, path, config))
    if len(set(paths.values())) > _MAX_FILES:
        raise MarksError("16 fichiers d’assemblage maximum")
    return checked


def _mark(cid, position, config, assembly, file_sha, blocks, sections):
    result = assembly.generate(config)
    pieces = [dict(piece_id=p["piece_id"], kind=p["kind"], material_id=p["material_id"],
                   stock_length_mm=p["stock_length_m"] * 1000) for p in result["bom"]]
    slides = []
    for row in result["positions"]:
        block = blocks[row["block_id"]]
        slides.append(dict(block_id=row["block_id"], inner=block["inner"], outer=block["outer"],
                           orientation=row["orientation"], q_mm=row["q_m"] * 1000,
                           overlap_mm=row["overlap_m"] * 1000, deployed_mm=row["deployed_m"] * 1000))
    if sections is not None:
        # Données transitoires pour le dessin, jamais dans le rapport signé.
        fixed = {p["piece_id"] for p in pieces if p["kind"] == "fixed"}
        spans = [s for s in result["spans"] if s["piece_id"] in fixed]
        sections[cid, position] = spans, result["positions"]
    return dict(candidate_or_assembly_id=cid, position_id=position, configuration_id=config,
                assembly_id=result["design"].metadata["assembly_id"], assembly_file_sha256=file_sha,
                assembly_sha256=assembly.sha256, profile_sha256=result["profile_sha256"],
                deployed_length_mm=result["deployed_length_m"] * 1000, pieces=pieces, slides=slides)


def _generate(bindings, design, expected, sections):
    try:
        import yaml
        from didgeridoo_optimizer.geometry.assemblies import Assembly, read_assembly
        from didgeridoo_optimizer.materials.database import MaterialDatabase
    except ImportError:
        raise MarksError("utiliser l’environnement Python du projet pour lire les assemblages") from None

    cache, marks = {}, []
    try:
        db = MaterialDatabase.from_yaml(Path(__file__).resolve().parents[1] / "project_specs/materials_base_v1.yaml")
        for index, (cid, position, path, config) in enumerate(bindings):
            if path not in cache:
                raw, info = read_assembly(path)
                cache[path] = (Assembly(raw, db, {}), info["sha256"], {b["id"]: b for b in raw["blocks"]})
            assembly, file_sha, blocks = cache[path]
            if config not in assembly.configurations:
                raise MarksError("configuration absente de l’assemblage indiqué")
            mark = _mark(cid, position, config, assembly, file_sha, blocks, sections)
            if design != "kit" and bool(mark["slides"]) != (design == "adjustable"):
                raise MarksError("type d’assemblage incompatible avec la demande fixe ou à coulisse")
            if expected is not None and any(expected[index][key] != mark[key] for key in _IDENTITY):
                raise MarksError("assemblage, configuration ou profil modifié depuis l’enregistrement")
            marks.append(mark)
    except MarksError:
        raise
    except (*comparison._ERRORS, yaml.YAMLError):
        raise MarksError("vérifier le fichier JSON/YAML, les matériaux et la géométrie des configurations") from None
    return marks


def build_workshop(request, anchors, *, bindings=(), marks=None, save_marks=None, _sections=None, **options):
    """Reprendre les options de build_sheet ; liens explicites ou fichier de liens local."""
    if marks is not None and (bindings or save_marks is not None):
        raise MarksError("--marks s’utilise sans --bind ni --save-marks")
    if save_marks is not None and not bindings:
        raise MarksError("--save-marks nécessite au moins un --bind")
    output = _path(save_marks, output=True) if save_marks is not None else None
    original = sheet.build_sheet(request, anchors, **options)
    feasible = original["priorities"]["feasibility"]
    pins = dict(feasible["evidence"], request_sha256=feasible["reference"]["request_sha256"])
    expected = None
    if marks is not None:
        bindings, expected = _load(_path(marks), pins)
    catalog = feasible["reference"]["request"]
    checked = _validate(bindings, catalog)
    linked = _generate(checked, catalog["design"], expected, _sections) if checked else []
    report = dict(schema="dcalc.position_marks.report.v1", sheet=original, origin="user_declared",
                  pins=pins, marks=linked)
    sheet.cart._output_size(len(evidence["encode"](report)))
    if output is not None:
        render_workshop(report)
        _save(output, pins, checked, linked)
    return report


def _frequencies(rows):
    """Hz des exigences jouées ; une même observation peut servir à plusieurs lectures."""
    played = [r for r in rows if r["role"] in ("played_frequency", "frequency_ratio")]
    counts = Counter(r["register_id"] for r in played)
    drone, other, references, shown = [], [], {}, set()
    for row in played:
        register = row["register_id"]
        label = "bourdon" if register == "drone" else register
        if counts[register] > 1:
            label += f" ({row['requirement_id']})"
        group = drone if register == "drone" else other
        point = row["selected"]
        if point is None:
            group.append(f"{label} non établi")
            continue
        if point["reference"] is not None:
            hz = sheet._number(point["reference_proof"]["value"])
            references[point["reference"]] = f"bourdon {hz} Hz"
        value = f"{label} {sheet._number(point['proof']['value'])} Hz"
        if row["status"] == "fail":
            value += " (rapport hors cible)" if point["reference"] is not None else " (hors cible)"
        group.append(value)
        shown.add(point["observation"])
    drone.extend(text for index, text in references.items() if index not in shown)
    return " · ".join(drone + other) or "fréquences jouées non établies"


def _setting(slot, mark):
    lock = "verrouillé" if slot["locked"] else "libre"
    role = f"{slot['slot_id']} → {slot['configuration_id']} ({lock})"
    setting = "repères non renseignés"
    if mark:
        length = sheet._number(mark["deployed_length_mm"])
        setting = f"{mark['configuration_id']} : {length} mm déployés"
        if not mark["slides"]:
            setting += ", sans coulisse"
    line = f"  {role} | {setting}"
    hz = _frequencies(slot["rows"])
    if len(line) + len(hz) + 3 >= 110:
        yield line
        yield "    " + hz
    else:
        yield f"{line} | {hz}"
    if mark:
        for slide in mark["slides"]:
            pair = [f"extérieur {slide['outer']}", f"intérieur {slide['inner']}"]
            if slide["orientation"] == "inner_first":
                pair.reverse()
            q, overlap = sheet._number(slide["q_mm"]), sheet._number(slide["overlap_mm"])
            yield f"    {slide['block_id']} : {' → '.join(pair)} | q {q} mm | recouvrement {overlap} mm"


def _verdict(original):
    ranking = original["priorities"]["ranking"]
    cards = {c["candidate_or_assembly_id"]: c for c in original["candidates"]}
    leaders = ranking["best_observed"]
    if ranking["selection"] is not None:
        verdict = "Recommandation démontrée selon les critères"
    elif leaders:
        verdict = "Optimum démontré selon les critères" if ranking["status"] == "proven" else "Choix provisoire"
        if len(leaders) > 1:
            verdict += " · candidats ex æquo"
    else:
        leaders = [cid for cid, card in cards.items() if card["groups"]]
        verdict = "Témoin de faisabilité" if leaders else "Aucun témoin complet"
    return cards, leaders, verdict


def _lines(report):
    original = report["sheet"]
    ranking = original["priorities"]["ranking"]
    feasible = original["priorities"]["feasibility"]
    request = feasible["reference"]["request"]
    common = request["quantifier"] == "shared"
    policy = "réglage commun" if common else "réglage par scénario"
    design = sheet.music._DESIGNS[request["design"]]
    cards, leaders, verdict = _verdict(original)
    if not leaders:
        yield f"{verdict} · {design} · {policy}."
        for cid, card in cards.items():
            yield f"  {cid} : {sheet.search._REASONS[card['reason']]}."
        return

    yield f"{verdict} : {', '.join(leaders)} · {design} · {policy}."
    if ranking["tie_count"] > 1:
        yield f"{ranking['tie_count']} solutions en tête ex æquo. Premier exemple de chaque groupe affiché."
    elif not ranking["best_observed"]:
        reason = "Sans préférence" if ranking["status"] == "not_requested" else "Sans score complet"
        yield f"{reason}. Premier exemple de chaque groupe affiché."
    if ranking["status"] == "unresolved":
        limits = dict.fromkeys(sheet.priorities._LIMIT[k] for card in cards.values() for k in card["limits"])
        if feasible["unknown_competitors"]:
            limits["candidat indéterminé"] = None
        yield "Classement indéterminé : " + " ; ".join(limits) + "."

    by_position = {(m["candidate_or_assembly_id"], m["position_id"]): m for m in report["marks"]}
    assemblies = {m["candidate_or_assembly_id"]: m["assembly_id"] for m in report["marks"]}
    slides, missing = False, False
    for cid in leaders:
        card = cards[cid]
        if len(leaders) > 1:
            yield f"Candidat {cid} :"
        for group in card["groups"]:
            for scenario in group["examples"][0]["scenarios"]:
                assembly = f" · assemblage déclaré : {assemblies[cid]}" if cid in assemblies else ""
                yield f"Scénario {scenario['scenario_id']}{assembly}"
                for slot in scenario["slots"]:
                    mark = by_position.get((cid, slot["configuration_id"]))
                    slides |= bool(mark and mark["slides"])
                    missing |= mark is None
                    yield from _setting(slot, mark)
    if missing:
        label = "Repères partiels" if by_position else "Repères non renseignés"
        yield f"{label} : compléter avec --bind CANDIDAT POSITION ASSEMBLAGE CONFIGURATION."
    if slides:
        yield "Depuis le bout inséré du tube intérieur, marquer le recouvrement. Aligner le bord de l’extérieur dessus."
        yield "q = longueur non recouverte du tube extérieur, pas une course depuis la butée. Ordre : bouche → pavillon."
    if by_position:
        yield "Liens déclarés : les cotes nominales ne garantissent pas les fréquences jouées."


def render_workshop(report):
    """Afficher les réglages sans lecture de fichier ni nouvelle décision."""
    note = "Positions discrètes, sans garantie de continuité, d’accès au jeu ni de timbre. Détail : --json."
    lines = []
    size = len(note.encode())
    for line in _lines(report):
        size += len(line.encode()) + 1
        sheet.cart._output_size(size)
        lines.append(line)
    return "\n".join([*lines, note])
