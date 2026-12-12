"""French diagnostic for the detached report returned by evaluate; no file I/O."""

_ROLES = {
    "played_frequency": "fréquence jouée", "frequency_ratio": "rapport des fréquences jouées",
    "passive_peak": "pic passif", "state_local": "mode local",
    "spectral_peak": "pic spectral", "activity": "activité",
    "accessibility": "accès au jeu", "timbre": "timbre",
    "transition": "transition", "maintenance": "maintien",
    "materials": "matériaux", "fabrication": "fabrication",
    "geometry_interval": "intervalle géométrique", "acoustic_sample": "point acoustique",
    "acoustic_interval": "intervalle acoustique", "cycle_stability": "stabilité du cycle",
}
_STATUS = {"pass": "conforme", "fail": "non conforme", "unresolved": "indéterminé",
           "unsupported": "non pris en charge", "out_of_domain": "hors domaine"}
_MISSING = {"unsupported": "non pris en charge", "out_of_domain": "hors domaine",
            "budget": "budget de la source épuisé", "unresolved": "valeur non résolue"}


def _names(values):
    return ", ".join(values) or "aucun"


def _selection(report):
    passed = [c["candidate_or_assembly_id"] for c in report["candidates"] if c["status"] == "pass"]
    lines = ["Candidats conformes : " + _names(passed)]
    if report["selection"] is not None:
        lines.append("Sélection unique : " + report["selection"])
    else:
        if len(passed) > 1:
            reason = "plusieurs candidats conformes, sans classement"
        elif not passed:
            reason = "aucun candidat démontré conforme"
        else:
            reason = "un concurrent reste indéterminé"
        lines.append("Pas de sélection unique : " + reason + ".")
    if report["unknown_competitors"]:
        lines.append("Candidats indéterminés : " + _names(report["unknown_competitors"]))
    return lines


def _witnesses(candidate):
    """Explain the two readings of the same cells, even when only one is required."""
    by_setting = {}
    pending = {scenario: [] for scenario in candidate["per_scenario"]}
    for cell in candidate["cells"]:
        setting, scenario = cell["configuration_id"], cell["scenario_id"]
        states = by_setting.setdefault(setting, {"fail": [], "unresolved": []})
        if cell["status"] != "pass":
            states[cell["status"]].append(scenario)
        if cell["status"] == "unresolved":
            pending[scenario].append(setting)
    for scenario, settings in candidate["per_scenario"].items():
        yield (f"  Scénario {scenario} — réglages conformes : {_names(settings)}"
               f" ; indéterminés : {_names(pending[scenario])}")
    yield "  Réglages communs démontrés : " + _names(candidate["common"])
    if not candidate["common"]:
        possible = [s for s, states in by_setting.items() if not states["fail"]]
        if possible:
            yield "  Réglage commun indéterminé : preuves incomplètes pour " + _names(possible) + "."
        else:
            yield "  Chaque réglage échoue dans au moins un scénario."
        if all(candidate["per_scenario"].values()):
            yield "  Chaque scénario a un témoin, mais aucun réglage n’est confirmé pour tous."
    for setting, states in by_setting.items():
        if states["fail"]:
            yield f"    {setting} exclu comme réglage commun par : {_names(states['fail'])}"
        elif states["unresolved"]:
            yield f"    {setting} reste à établir pour : {_names(states['unresolved'])}"


def _quantity(number, unit, *, signed=False):
    # Keep Python's round-trip representation, including one-ULP differences.
    text = str(number)
    if signed:
        text = f"{number:+.8g}"
        if float(text) != number:
            text = "≈" + text
    return text + " " + ("(sans unité)" if unit == "1" else unit)


def _requirement(r):
    window = r["window_or_path_id"]
    location = f"fenêtre/chemin {window}" if window else "affectation libre"
    if r["reference_window_id"]:
        location += " ; référence drone " + r["reference_window_id"]
    return (f"{r['requirement_id']} — {_ROLES[r['role']]} ; registre {r['register_id'] or 'sans objet'}"
            f" ; {location} ; cible {_quantity(r['target'], r['unit'])}"
            f" ± {_quantity(r['tolerance'], r['tolerance_unit'])}"
            f" ; niveau {r['evidence_level']} ; protocole {r['protocol_id']}"
            f" ; modèle {r['model_id']} ; politique {r['control_policy_id']}")


def _absence(r, scope, observations):
    kind = "played_frequency" if r["role"] == "frequency_ratio" else r["role"]
    local = [o for o in observations if o["scope"] == scope]
    if not local:
        return ("portée différente : aucune observation pour cette combinaison de réglage, "
                "scénario, modèle, politique, protocole et niveau" if observations
                else "aucune observation fournie")
    registered = [o for o in local if o["register_id"] == r["register_id"]]
    if not any(o["kind"] == kind for o in registered or local):
        kinds = sorted({_ROLES[o["kind"]] for o in registered or local})
        return f"nature différente : {_names(kinds)} ; nature attendue : {_ROLES[kind]}"
    if not registered:
        return "aucune observation de cette nature dans le registre demandé"
    return "aucune observation de ce registre sur la fenêtre ou le chemin demandé"


def _drone_gap(target, drones):
    """Describe missing inputs, never calculate an interval or a margin."""
    if not drones:
        return "référence drone absente de la fenêtre demandée"
    same = [d for d in drones if d["signal_id"] == target["signal_id"]]
    if not same:
        return "référence drone sur un autre signal"
    separate = [d for d in same if d["stop"] <= target["start"] or target["stop"] <= d["start"]]
    if not separate:
        return "chevauchement avec la référence drone"
    if len(separate) > 1:
        return "plusieurs références drone compatibles, choix ambigu"
    if separate[0]["status"] != "observed":
        return "référence drone : " + _MISSING[separate[0]["status"]]
    return None


def _gaps(r, row, observations):
    # The engine has already restricted these indices to the requested scope,
    # kind, register and window. A copy or resumption is not another support.
    points = {observations[i]["observation_id"]: observations[i] for i in row["evidence_indices"]}
    targets = [o for o in points.values() if o["register_id"] == r["register_id"]]
    if not targets:
        return _absence(r, row["scope"], observations)
    drones = [o for o in points.values() if o["register_id"] == "drone"]
    gaps = set()
    for target in targets:
        if target["status"] != "observed":
            gaps.add(_MISSING[target["status"]])
        elif r["role"] == "frequency_ratio":
            issue = _drone_gap(target, drones)
            if issue:
                gaps.add(issue)
    return " ; ".join(sorted(gaps))


def _cited_points(r, row, observations, supports):
    # Limit the in-line references, not the counts. Never promote an option.
    groups = {"cible": []}
    if r["role"] == "frequency_ratio":
        groups["référence drone"] = []
    for index in row["evidence_indices"]:
        o = observations[index]
        group = "cible" if o["register_id"] == r["register_id"] else "référence drone"
        groups[group].append(o["observation_id"])
    for name, ids in groups.items():
        keys = list(dict.fromkeys(ids))
        labels = [supports.setdefault(k, f"S{len(supports)+1}") for k in keys[:3]]
        if len(keys) > 3:
            labels.append("…")
        if not keys:
            yield f"{name} : aucun support"
            continue
        count = "1 support" if len(keys) == 1 else f"{len(keys)} supports distincts"
        entries = "1 entrée" if len(ids) == 1 else f"{len(ids)} entrées"
        yield f"{name} : {count} pour {entries} ({_names(labels)})"


def _unselected(r, row, observations, supports):
    reason = row["reason"]
    causes = {
        "ambiguous_observation": "observation non univoque",
        "ambiguous_or_insufficient_assignment": "affectation ambiguë ou supports distincts insuffisants",
        "overlap": "chevauchement des supports entre exigences",
        "no_matching_target": "cible libre sans correspondance dans la tolérance",
    }
    details = []
    if reason in causes:
        details.append(causes[reason])
    if reason not in ("ambiguous_or_insufficient_assignment", "overlap"):
        gaps = _gaps(r, row, observations)
        if gaps:
            details.append(gaps)
    details.extend(_cited_points(r, row, observations, supports))
    if row["options"]:
        details.append(f"options examinées : {len(row['options'])}, aucune retenue")
    if r["role"] == "frequency_ratio":
        need = ("fréquence jouée et référence drone unique sur le même signal, "
                "avec supports disjoints")
    else:
        need = _ROLES[r["role"]]
    if reason in ("ambiguous_or_insufficient_assignment", "overlap"):
        need += ". Chaque cible nécessite une affectation unique et sans chevauchement"
    elif reason == "no_matching_target":
        need += ". La cible doit être dans la tolérance"
    return " ; ".join(details) + ". Preuve attendue dans cette portée : " + need + "."


def _chosen(r, item, observations, supports):
    def describe(index):
        o = observations[index]
        # An aliased observation can have its own window, source and provenance.
        # Cite the exact index selected; share only the physical support.
        key = o["observation_id"]
        label = supports.setdefault(key, f"S{len(supports)+1}")
        return (f"{_quantity(o['value'], o['unit'])} ({o['window_or_path_id'] or 'sans fenêtre'}"
                f" ; {label}, observation {index}, source {o['source_index']}, {o['provenance']})")

    result = "Observation retenue : " + describe(item["observation"])
    if item["reference"] is not None:
        result += " ; drone : " + describe(item["reference"])
        result += " ; rapport : " + _quantity(item["value"], r["unit"])
    return result + " ; marge " + _quantity(item["margin"], item["margin_unit"], signed=True)


def _groups(rows):
    def group(row):
        if not row["hard"]:
            return "optional"
        return row["status"] if row["status"] in ("pass", "fail") else "unknown"

    for status, title in (("fail", "Violations obligatoires"),
                          ("unknown", "Obligations non démontrées"),
                          ("pass", "Obligations satisfaites"),
                          ("optional", "Facultatif, non bloquant")):
        matching = [r for r in rows if group(r) == status]
        if matching:
            yield title, matching


def _support_lines(supports, observations):
    yield "Supports cités — indices du rapport à partir de zéro :"
    for key, label in supports.items():
        indices = [i for i, o in enumerate(observations) if o["observation_id"] == key]
        first = observations[indices[0]]
        note = f" ; {len(indices)} entrées pour un seul support" if len(indices) > 1 else ""
        refs = ", ".join(str(i) for i in indices)
        yield (f"  {label} : [{first['start']}, {first['stop']}) ; identifiant {key}"
               f" ; indices : {refs}{note}")


def render_diagnostic(report):
    """Render a trusted in-memory evaluate() result; never read anchors or reassess it."""
    if report["status"] == "contradictory_request":
        return ("Demande contradictoire : " + report["reason"] +
                ".\nAucun candidat évalué, aucune sélection.\nDemande : " + report["request_sha256"])

    request, observations = report["request"], report["observations"]
    design = {"fixed": "fixe", "adjustable": "réglable", "kit": "kit"}[request["design"]]
    rule = ("un même réglage pour tous les scénarios" if request["quantifier"] == "shared"
            else "un réglage par scénario, éventuellement différent")
    if request["design"] == "fixed":
        rule = "le réglage unique doit satisfaire tous les scénarios"
    verdict = {"pass": "au moins un candidat conforme", "fail": "tous les candidats non conformes",
               "unresolved": "conformité indéterminée"}[report["status"]]
    lines = ["Verdict : " + verdict + ".", *_selection(report),
             f"Conception : {design} ; exigence : {rule}.",
             "Demande : " + report["request_sha256"]]
    if request["design"] == "kit":
        lines.append("Chaque assemblage est évalué séparément, sans emprunt de réglage.")
    requirements = {r["requirement_id"]: r for r in request["requirements"]}
    supports = {}
    for candidate in report["candidates"]:
        lines.append(f"\nCandidat {candidate['candidate_or_assembly_id']} : {_STATUS[candidate['status']]}")
        if request["design"] != "fixed":
            lines.extend(_witnesses(candidate))
        for cell in candidate["cells"]:
            lines.append(f"  Réglage {cell['configuration_id']} / scénario {cell['scenario_id']}"
                         f" : {_STATUS[cell['status']]}")
            for title, rows in _groups(cell["rows"]):
                lines.append(f"    {title} :")
                for row in rows:
                    r = requirements[row["requirement_id"]]
                    lines.append(f"      {_STATUS[row['status']]} : {_requirement(r)}")
                    if row["selected"] is not None:
                        detail = _chosen(r, row["selected"], observations, supports)
                    else:
                        detail = _unselected(r, row, observations, supports)
                    lines.append("        " + detail)
    if supports:
        lines.extend(_support_lines(supports, observations))
    lines.append("La hauteur jouée ne prouve ni l’accès au jeu ni le timbre. "
                 "Un défaut de preuve ne démontre pas une impossibilité physique.")
    return "\n".join(lines)
