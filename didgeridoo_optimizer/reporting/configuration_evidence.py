"""Read-only documentary intake. No import of a D-Calc scientific module."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import statistics

PREFIX = "dcalc.configuration_evidence."
RT = "dcalc.register_target."
SCOPE = ("candidate_or_assembly_id", "configuration_id", "scenario_id",
         "control_policy_id", "model_id", "protocol_id", "evidence_level")
UNITS = {"played_frequency": "Hz", "frequency_ratio": "1", "passive_peak": "Hz",
         "state_local": "Hz", "spectral_peak": "Hz", "activity": "Pa",
         "accessibility": "1", "timbre": "1", "transition": "s", "maintenance": "s",
         "materials": "1", "fabrication": "mm", "geometry_interval": "mm",
         "acoustic_sample": "Hz", "acoustic_interval": "Hz", "cycle_stability": "1"}
PROVENANCE = {"sourced-code", "sourced-publication", "sourced-data", "inferred", "to_calibrate"}


def require(condition, label):
    if not condition:
        raise ValueError(label)


def exact(obj, keys):
    require(type(obj) is dict and set(obj) == set(keys), f"champs attendus : {sorted(keys)}")


def ident(value):
    require(type(value) is str and 0 < len(value) <= 160 and value.strip() == value
            and value.isprintable(), "identifiant invalide")
    return value


def sha(value, length=64):
    require(type(value) is str and len(value) == length and re.fullmatch("[a-f0-9]+", value),
            "empreinte invalide")
    return value


def integer(value, maximum=72000):
    require(type(value) is int and 0 <= value <= maximum, "compteur invalide")
    return value


def real(value):
    require(type(value) in (float, int) and math.isfinite(value) and abs(value) <= 1e100
            and (value == 0 or abs(value) >= 1e-100), "valeur non finie ou hors plage")
    return value


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def _pairs(items):
    result = dict(items)
    require(len(items) == len(result), "clé dupliquée")
    return result


def _float(token):
    number = float(token)
    require(math.isfinite(number) and (number or not re.search("[1-9]", token.lower().split("e")[0])),
            "nombre non représentable")
    return number


def decode(raw):
    return json.loads(raw.decode("utf8"), object_pairs_hook=_pairs,
                      parse_float=_float, parse_constant=_float)


def path_of(name):
    path = Path(name)
    require(path.is_absolute() and str(path) == name and path.resolve(strict=True) == path,
            "chemin absolu canonique sans lien requis")
    return path


class Files:
    """Bounded reads; parse only hashed bytes. Recheck all admitted paths at exit."""
    def __init__(self):
        self.pins = {}
        self.remaining = 768 * 1024**2

    def read(self, path, expected=None, *, parse=True):
        path = path_of(str(path))
        require(path.is_file() and len(self.pins) < 4096, "fichier ordinaire requis ou quota")
        h = hashlib.sha256()
        raw = bytearray()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                self.remaining -= len(chunk)
                require(self.remaining >= 0, "quota de lecture")
                h.update(chunk)
                if parse:
                    raw.extend(chunk)
                    require(len(raw) <= 8 * 1024**2, "quota JSON")
        actual = h.hexdigest()
        if expected is not None:
            require(sha(expected) == actual, "empreinte de fichier différente : " + path.name)
        require(self.pins.setdefault(path, actual) == actual, "fichier instable")
        return decode(raw) if parse else actual

    def verify(self):
        for path, value in list(self.pins.items()):
            self.read(path, value, parse=False)


def _identity(ctx, source):
    require(ctx["schema"] == RT + "execution_plan.v1" and
            digest({k: v for k, v in ctx.items() if k != "context_sha256"}) == ctx["context_sha256"],
            "contexte du plan")
    producer = ctx["producer"]
    exact(producer, ("software", "versions", "loaded_sources_sha256"))
    software = producer["software"]
    require(sha(software["sha"], 40) == source["producer_sha"]
            and type(software["working_tree_dirty"]) is bool and producer["versions"],
            "producteur inattendu")
    fingerprints = producer["loaded_sources_sha256"]
    for folder in ("tools", "didgeridoo_optimizer/pipeline", "didgeridoo_optimizer/reporting",
                   "didgeridoo_optimizer/nonlinear"):
        sha(fingerprints[folder + "/register_target.py"])
    for value in fingerprints.values():
        sha(value)
    request = ctx["request"]
    require(request["schema"] == RT + "plan.v1" and request["case"]["kind"] in ("saved", "saved_state"),
            "plan natif requis")
    sha(ctx["request_source"]["sha256"])
    require(set(ctx["input_files"]) == {"config", "design", "materials", "variant_rules"},
            "sources d'entrée")
    for key, item in ctx["input_files"].items():
        if key in ("config", "design") or item["sha256"] is not None:
            sha(item["sha256"])
    integer(ctx["accepted_before"])
    integer(ctx["steps_this_run"])
    return digest([request, ctx["metadata"], ctx["input_files"], producer])


def _envelope(env, name):
    exact(env, ("payload", "sha256"))
    payload = env["payload"]
    require(digest(payload) == env["sha256"] and payload["schema"] == RT + name + ".v1",
            "enveloppe de checkpoint")
    return payload


def _chain(files, out, manifest, result, source):
    """Follow the tip backwards, including sibling runs. Never open NPZ as arrays."""
    plan = result["plan"]
    identity = _identity(plan, source)
    request_hash = digest(plan["request"])
    ref = result["checkpoint"]
    cursor = integer(result["accepted_steps"])
    expected_context = plan["context_sha256"]
    expected_sequence = None
    snapshot = None
    visited = set()
    for _ in range(256):
        exact(ref, ("path", "sha256"))
        path = path_of(ref["path"])
        require(path not in visited, "cycle de reprise")
        visited.add(path)
        pin = sha(ref["sha256"])
        c = _envelope(files.read(path, pin), "saved_checkpoint")
        exact(c, ("schema", "sequence", "context_sha256", "context", "previous", "series", "experiment"))
        ctx = c["context"]
        seq = integer(c["sequence"], 255)
        require(path.parent == path_of(ctx["output"]) and path.name == f"checkpoint-{seq:06d}.json"
                and _identity(ctx, source) == identity and c["context_sha256"] == ctx["context_sha256"],
                "contexte de reprise")
        if expected_context is not None:
            require(c["context_sha256"] == expected_context, "contexte du segment")
        if expected_sequence is not None:
            require(seq == expected_sequence, "séquence de reprise")
        if path.parent == out:
            require(manifest[path.name] == pin, "checkpoint non engagé")
        exp = _envelope(c["experiment"], "checkpoint")
        require(exp["request_sha256"] == request_hash == digest(exp["request"])
                and integer(exp["accepted_steps"]) == cursor
                and ctx["accepted_before"] <= cursor <= ctx["accepted_before"] + ctx["steps_this_run"],
                "compteur ou demande du checkpoint")
        if len(visited) == 1:
            require(path.parent == out and digest([exp["sums"], exp["events"]]) ==
                    digest([result["sums"], result["events"]]), "bilan du résultat")
        if snapshot is not None:
            require(snapshot == digest(exp), "reprise différente de l'instantané parent")
        series = c["series"]
        ref = c["previous"]
        if seq == 0:
            require(series is None and cursor == ctx["accepted_before"] and digest(ref) == digest(ctx["resume"]),
                    "lien de reprise")
            if ref is None:
                require(cursor == 0, "origine manquante")
                return
            snapshot = digest(exp)
            expected_sequence = expected_context = None
        else:
            snapshot = None
            expected_sequence = seq - 1
            expected_context = ctx["context_sha256"]
            exact(series, ("file", "start_step", "stop_step"))
            exact(series["file"], ("path", "sha256"))
            start = integer(series["start_step"])
            require(integer(series["stop_step"]) == cursor and
                    0 < cursor - start <= integer(plan["request"]["budgets"]["chunk_steps"]),
                    "discontinuité des séries")
            sample = path_of(series["file"]["path"])
            require(sample == path.parent / f"samples-{seq:06d}.npz", "série hors contexte")
            h = sha(series["file"]["sha256"])
            if sample.parent == out:
                require(manifest[sample.name] == h, "série non engagée")
            files.read(sample, h, parse=False)
            cursor = start
    raise ValueError("ascendance excessive")

def _frequency(row, protocol, length, fs):
    """Check links to recorded frames, including a final frame anchored at the end."""
    if row["status"] != "observed":
        require(row["status"] == "unresolved" and row["frequency_hz"] is None,
                "état de fenêtre incohérent")
        return None
    low, high = map(real, protocol["band_hz"])
    size = integer(protocol["frame_steps"])
    hop = integer(protocol["hop_steps"])
    require(row["reason"] is None and 0 < low < high and digest(row["band_hz"]) == digest(protocol["band_hz"])
            and 0 < hop <= size <= length and real(row["activity_rms_pa"]) >= real(protocol["min_rms_pa"])
            and 0 <= real(row["drift_cents"]) <= real(protocol["max_drift_cents"])
            and 0 <= real(row["dispersion_cents"]) <= real(protocol["max_dispersion_cents"]),
            "support de périodicité")
    starts = list(range(0, length - size + 1, hop))
    if starts[-1] != length - size:
        starts.append(length - size)
    require(len(starts) == len(row["frames"]) <= 128, "trames incomplètes")
    values = []
    for frame, start in zip(row["frames"], starts):
        require(integer(frame["start_sample"]) == start and integer(frame["stop_sample"]) == start + size
                and len(frame["sensitivities"]) == 2, "trame ou sensibilité manquante")
        for estimate in [frame["central"], *frame["sensitivities"]]:
            value = real(estimate["frequency_hz"])
            lag = real(estimate["selected_lag_samples"])
            require(estimate["status"] == "observed" and estimate["reason"] is None
                    and lag > 0 and low <= value <= high and value == fs / lag and
                    any(real(c["frequency_hz"]) == value and c["competitive"] is True and
                        real(c["lag_samples"]) == lag for c in estimate["candidates"]),
                    "fréquence sans observation correspondante")
            values.append(value)
    require(real(row["frequency_hz"]) == statistics.median(values), "médiane des trames")
    return row["frequency_hz"]


def _confirmed(files, source):
    out = path_of(source["path"])
    marker = files.read(out / "execution.completed.json", sha(source["sha256"]))
    exact(marker, ("schema", "execution_sha256", "closure_sha256"))
    require(marker["schema"] == RT + "completion.v1", "marqueur terminal")
    closed = files.read(out / "execution.closed.json", sha(marker["closure_sha256"]))
    execution = files.read(out / "execution.json", sha(marker["execution_sha256"]))
    require(closed == {"execution_sha256": marker["execution_sha256"]}, "clôture")
    children = execution["children"]
    require(type(children) is list and len(children) == 1 and children[0]["reaped"] is True
            and integer(children[0]["exit_code"]) == 0 and execution["ok"] is True
            and execution["status"] == "complete", "exécution non confirmée")
    manifest = files.read(out / "manifest.json", sha(execution["manifest_sha256"]))
    require(type(manifest) is dict and len(manifest) <= 550 and
            {"plan.json", "result.json", "criteria.csv", "controls.csv", "events.csv", "summary.txt"}
            <= set(manifest), "inventaire incomplet")
    for name, h in manifest.items():
        require(Path(name).name == name and not name.startswith("."), "nom hors inventaire")
        files.read(out / name, sha(h), parse=False)
    plan = files.read(out / "plan.json", manifest["plan.json"])
    result = files.read(out / "result.json", manifest["result.json"])
    require(plan["output"] == str(out) and plan["context_sha256"] == sha(source["context_sha256"])
            and result["schema"] == RT + "result.v1" and result["status"] == "complete"
            and digest(plan) == digest(result["plan"]), "plan ou résultat inattendu")
    analysis = result["analysis"]
    require(analysis["schema"] == RT + "analysis.v1" and analysis["source"]["kind"] == "verified_bundle"
            and analysis["source"]["checkpoint"] == result["checkpoint"], "source de l'analyse")
    phase = "phase.json" if plan["request"]["observation"]["phase"] is not None else None
    require(analysis["phase_file"] == phase and (phase is None or phase in manifest), "référence PHASE")
    _chain(files, out, manifest, result, source)
    return out, manifest, result


def _register(files, source):
    exact(source, ("kind", "path", "sha256", "scope", "producer_sha", "context_sha256", "registers"))
    require(source["scope"]["evidence_level"] == "documentary", "niveau documentaire requis")
    out, manifest, result = _confirmed(files, source)
    plan = result["plan"]
    request = plan["request"]
    protocol = request["observation"]
    fs = integer(request["case"]["recipe"]["sample_rate_hz"], 12000)
    require(fs >= 1000 and 1 <= len(request["plateaus"]) <= 8, "échantillonnage ou plateaux")
    plateaus = {}
    total = 0
    for p in request["plateaus"]:
        key = ident(p["id"])
        require(key not in plateaus and integer(p["steps"]) > 0, "plateau invalide")
        plateaus[key] = (total, p)
        total += p["steps"]
    require(total == result["accepted_steps"] == plan["accepted_before"] + plan["steps_this_run"]
            and integer(result["new_steps_this_run"]) == plan["steps_this_run"], "durée acquise")
    windows = request["windows"]
    refs = result["analysis"]["windows"]
    registers = source["registers"]
    names = {ident(w["id"]) for w in windows}
    require(1 <= len(names) == len(windows) <= 16, "fenêtres dupliquées")
    exact(refs, names)
    exact(registers, names)
    # Exclude run paths, checkpoints, aliases, targets and chunk boundaries.
    signal = digest([sha(plan["metadata"]["model_sha256"]), fs,
                     {k: v["sha256"] for k, v in plan["input_files"].items()},
                     [request[k] for k in ("reference_lips", "rho_kg_m3", "source", "port_model", "initial")],
                     [{k: v for k, v in p.items() if k != "id"} for p in request["plateaus"]]])
    observations = []
    for window in windows:
        key = window["id"]
        name = "window-" + key + ".json"
        require(refs[key] == name and name in manifest, "fenêtre non engagée")
        row = files.read(out / name, manifest[name])
        offset, p = plateaus[window["plateau"]]
        a, b = integer(window["start_step"]), integer(window["stop_step"])
        require(a < b <= p["steps"] and real(row["duration_s"]) == (b - a) / fs
                and real(row["pressure_max_pa"]) == real(p["pressure_pa"]), "bornes de fenêtre")
        value = _frequency(row, protocol, b - a, fs)
        observations.append(dict(kind="played_frequency", unit="Hz", value=value,
                                 status="observed" if value is not None else "unresolved",
                                 provenance="sourced-code", register_id=ident(registers[key]),
                                 window_or_path_id=key, signal_id=signal, start=offset+a, stop=offset+b,
                                 artifact_sha256=manifest[name]))
    receipt = dict(producer=plan["producer"]["software"], producer_digest=digest(plan["producer"]),
                   request_sha256=digest(request), observation_sha256=digest(protocol),
                   checkpoint=result["checkpoint"], signal_id=signal)
    return observations, receipt


def _table(files, source):
    exact(source, ("kind", "path", "sha256", "scope", "producer_sha"))
    sha(source["producer_sha"], 40)
    table = files.read(path_of(source["path"]), sha(source["sha256"]))
    exact(table, ("schema", "producer_sha", "scope", "observations"))
    require(table["schema"] == PREFIX + "table.v1" and table["producer_sha"] == source["producer_sha"]
            and table["scope"] == source["scope"], "table non ancrée")
    rows = table["observations"]
    require(type(rows) is list and 1 <= len(rows) <= 128, "taille de table")
    for row in rows:
        exact(row, ("kind", "unit", "value", "status", "provenance", "register_id", "window_or_path_id",
                    "signal_id", "start", "stop", "artifact_sha256"))
        for key in ("register_id", "window_or_path_id"):
            if row[key] is not None:
                ident(row[key])
        sha(row["signal_id"])
        sha(row["artifact_sha256"])
        require(integer(row["start"], 10**12) < integer(row["stop"], 10**12), "support vide")
        kind = row["kind"]
        require(kind in UNITS and kind != "frequency_ratio" and row["unit"] == UNITS[kind]
                and row["provenance"] in PROVENANCE, "nature, unité ou provenance")
        if row["status"] == "observed":
            value = real(row["value"])
            require(row["unit"] != "Hz" or value > 0, "fréquence positive requise")
        else:
            require(row["status"] in ("unsupported", "out_of_domain", "unresolved", "budget")
                    and row["value"] is None, "état de table")
    return rows, dict(producer_sha=table["producer_sha"], declared_only=True)


def intake(anchors, allowed):
    """Anchors are a separate trust input, never inferred from discovery."""
    files = Files()
    observations = []
    receipts = []
    bindings = {}
    signals = {}
    supports = {}
    sources = anchors["sources"]
    require(type(sources) is list and len(sources) <= 64, "nombre de sources")
    for index, source in enumerate(sources):
        scope = source["scope"]
        exact(scope, SCOPE)
        key = tuple(ident(scope[name]) for name in SCOPE)
        require(key[:3] in allowed, "portée étrangère")
        require(source["kind"] in ("register_target", "table"), "type de source")
        if source["kind"] == "register_target":
            rows, receipt = _register(files, source)
            signature = (receipt["signal_id"], receipt["observation_sha256"])
            require(signals.setdefault(key, signature) == signature, "réglages ou protocoles mélangés")
        else:
            rows, receipt = _table(files, source)
        receipts.append(receipt)
        for row in rows:
            support = (row["signal_id"], row["start"], row["stop"])
            channel = (row["kind"], *support)
            signature = (key, row["status"], row["value"], row["register_id"])
            require(bindings.setdefault(channel, signature) == signature, "observation réattribuée")
            if row["kind"] in ("played_frequency", "passive_peak", "state_local", "spectral_peak"):
                original = supports.setdefault((row["kind"], row["artifact_sha256"]), support)
                require(original == support, "copie de preuve réétiquetée")
            observations.append(dict(row, scope=scope, source_index=index,
                                     observation_id=digest(channel)))
            require(len(observations) <= 512, "quota d'observations")
    files.verify()
    return observations, receipts
