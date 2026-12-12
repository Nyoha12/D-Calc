"""Fiche graphique autonome d'un programme local vérifié, sans simulation."""
from html import escape
import os
from tempfile import NamedTemporaryFile
from itertools import count, groupby

from tools import position_marks as atelier
from tools import position_program as program
from tools import position_sheet as sheet


_HEAD = """<!doctype html>
<html lang="fr"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>D-Calc · Fiche de réglages</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f3f5f2;color:#152e38;font:1rem/1.5 system-ui,sans-serif;
 font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
main{width:min(94%,57rem);margin:1rem auto}
h1,h2,h3,h4,p{margin:0}
h1,h2,h3,h4{line-height:1.2}
h1{font-size:clamp(1.35rem,4vw,2rem);margin:.25rem 0}
h2{font-size:1.35rem;margin-top:.65rem}
h3{font-size:1.05rem;padding:.8rem 1rem;border-bottom:1px solid #cad6d8}
h4{font-size:1.2rem}
header{background:#123b46;color:white;border-radius:1rem;padding:.85rem 1rem}
.brand{font-weight:750;letter-spacing:.13em;text-transform:uppercase;font-size:.81rem}
header .brand{color:#8fe8d5}
header p+p,li+li{margin-top:.35rem}
.context,footer{margin:.35rem 0;color:#435962;font-size:.93rem}
article{background:white;border:1px solid #cad6d8;border-radius:1rem;margin:.75rem 0}
.slot{padding:.75rem 1rem}
.slot+.slot{border-top:1px dashed #9ab0b5}
.row{display:flex;align-items:baseline;gap:.3rem 1rem;flex-wrap:wrap;justify-content:space-between}
.state{display:inline-block;background:#e4efed;color:#0b5f55;border-radius:.4rem;
 padding:.15rem .5rem;font-size:.9rem;font-weight:650}
.length{font-weight:750;font-size:1.22rem}
.notes{margin-top:.4rem;font-weight:650;color:#0b645e}
.action{margin:.5rem 0 .25rem}
.legend{display:inline-flex;align-items:center;flex-wrap:wrap;gap:.2rem 1rem;font-size:.94rem;
 margin:.25rem 1.25rem .25rem 0}
.legend span:before{content:"";display:inline-block;width:.8rem;height:.8rem;
 margin-right:.35rem;background:var(--ink);border:1px solid #405461;border-radius:.15rem}
.fixed{--ink:#687583}
.outer{--ink:#095765}
.inner{--ink:#efad54}
.overlap{--ink:#ae3341}
svg{display:block;width:100%;height:4rem;overflow:visible}
rect{fill:var(--ink);stroke:#152e38;stroke-width:1;vector-effect:non-scaling-stroke}
rect.overlap{fill:none;stroke:var(--ink);stroke-dasharray:4 3;stroke-width:2}
.mark{stroke:#ae3341;stroke-width:3;vector-effect:non-scaling-stroke}
input{height:1.15rem;width:1.15rem;vertical-align:middle;accent-color:#095765;margin:0 .45rem 0 0}
label,summary{cursor:pointer;color:#095765;font-weight:650;padding:.4rem 0}
label{display:inline-block}
:focus-visible{outline:3px solid #ae3341;outline-offset:3px}
#highlight:checked~section rect:not(.overlap){opacity:.42}
#highlight:checked~section rect.overlap{fill:var(--ink);fill-opacity:.48;stroke-dasharray:none}
.slide{border-left:.21rem solid #ae3341;padding-left:.75rem;margin:.45rem 0}
.slide strong{color:#922537}
summary{font-size:.95rem}
ul{margin:0 0 .5rem;padding-left:1.25rem}
details{font-size:.93rem}
article>details{padding:0 1rem .5rem}
@media(max-width:48rem){.legend{display:flex}}
@media print{
 body,header,article{background:white;color:black}
 main{width:100%;margin:0}
 body{font-size:10pt;print-color-adjust:exact;-webkit-print-color-adjust:exact}
 header{padding:0}
 header .brand,.context,footer,.notes,.state{color:black}
 input,label,details:not([open]){display:none}
 h2,h3{break-after:avoid}
 .slot,.slide,svg{break-inside:avoid}
}
</style></head><body><main>"""


def _details(title, rows):
    yield f"<details><summary>{escape(title)}</summary><ul>"
    for row in rows:
        yield f"<li>{escape(row)}</li>"
    yield "</ul></details>"


def _header(report, original, verdict):
    priorities = original["priorities"]
    feasible = priorities["feasibility"]
    request = feasible["reference"]["request"]
    ranking = priorities["ranking"]
    policy = "réglage commun" if request["quantifier"] == "shared" else "réglage par scénario"
    yield '<header><p class="brand">D-Calc · Fiche de réglages</p>'
    if ranking["selection"] is not None:
        verdict = "Candidat recommandé · " + ranking["selection"]
    elif ranking["status"] == "proven":
        verdict = "Candidats ex æquo"
    yield f'<h1>{escape(verdict)}</h1>'
    status = ("optimum démontré dans le catalogue discret" if ranking["status"] == "proven"
              else "faisabilité : " + sheet.diagnostic._STATUS[feasible["status"]])
    yield f'<p>{sheet.music._DESIGNS[request["design"]].capitalize()} · {policy} · {status}</p>'
    if ranking["status"] != "proven":
        yield f'<p>{sheet.priorities._STATUS[ranking["status"]]}</p>'
    if ranking["tie_count"] > 1:
        yield f'<p>{ranking["tie_count"]} solutions en tête ex æquo. Premier exemple de chaque groupe.</p>'
    elif not ranking["best_observed"] and any(c["groups"] for c in original["candidates"]):
        yield "<p>Premier exemple de chaque groupe de réglages.</p>"
    if ranking["status"] == "unresolved":
        limits = dict.fromkeys(sheet.priorities._LIMIT[k] for card in original["candidates"] for k in card["limits"])
        if feasible["unknown_competitors"]:
            limits["candidat indéterminé"] = None
        if limits:
            yield f'<p>{" ; ".join(limits)}</p>'
    yield "</header>"
    levels = dict.fromkeys(r["evidence_level"] for r in request["requirements"])
    names = ", ".join("déclaré" if level == "declared" else level for level in levels)
    yield ('<p class="context">Fréquences issues des données fournies, non prédites par la coupe. '
           f'Niveau de preuve demandé : {escape(names)}.</p>')
    yield from _details("Objectifs, verrous et priorités", program._goals(report))


def _instructions(visible, linked):
    if not visible:
        return
    if not all(visible):
        label = "Repères partiels" if linked else "Repères non renseignés"
        yield f'<p><b>{label}.</b> Pour les compléter, associer les positions à un assemblage.</p>'
    if not any(visible):
        return
    yield '<p><b>Bouche → pavillon</b> · Même échelle par candidat et scénario.</p>'
    if any(m and m["slides"] for m in visible):
        yield ('<div class="legend"><span class="fixed">Fixe</span><span class="outer">Extérieur</span>'
               '<span class="inner">Intérieur</span><span class="overlap">Recouvrement et repère</span></div>')
        yield '<input id="highlight" type="checkbox">'
        yield '<label for="highlight">Accentuer les emboîtements</label>'


def _rect(kind, x, width, y, height, label):
    return (f'<rect class="{kind}" x="{x}" width="{width}" y="{y}" height="{height}">'
            f'<title>{escape(label)}</title></rect>')


def _drawing(mark, section, scale, index):
    spans, positions = section
    title = f"Coupe bouche → pavillon · {mark['configuration_id']} · {sheet._number(mark['deployed_length_mm'])} mm"
    yield (f'<svg role="img" aria-labelledby="cut-{index}" viewBox="0 0 {scale} 64" '
           f'preserveAspectRatio="none"><title id="cut-{index}">{escape(title)}</title>')
    for piece, group in groupby(spans, key=lambda span: span["piece_id"]):
        parts = list(group)
        start, end = parts[0]["start_m"] * 1000, parts[-1]["end_m"] * 1000
        yield _rect("fixed", start, end - start, 14, 36, "Fixe · " + piece)
    for row, slide in zip(positions, mark["slides"], strict=True):
        for kind, y, height, label in (("outer", 10, 44, "Extérieur"), ("inner", 21, 22, "Intérieur")):
            start, end = row[kind + "_start_m"] * 1000, row[kind + "_end_m"] * 1000
            yield _rect(kind, start, end - start, y, height, f"{label} · {slide[kind]}")
        outer_first = row["orientation"] == "outer_first"
        left = row["inner_start_m" if outer_first else "outer_start_m"] * 1000
        edge = row["outer_end_m" if outer_first else "outer_start_m"] * 1000
        overlap = slide["overlap_mm"]
        yield _rect("overlap", left, overlap, 7, 50, f"Recouvrement · {sheet._number(overlap)} mm")
        yield f'<line class="mark" x1="{edge}" x2="{edge}" y1="2" y2="62"/>'
    yield "</svg>"


def _instructions_for_slide(slide):
    order = [f"extérieur {slide['outer']}", f"intérieur {slide['inner']}"]
    side = "gauche (bouche)"
    if slide["orientation"] == "inner_first":
        order.reverse()
        side = "droit (pavillon)"
    overlap = sheet._number(slide["overlap_mm"])
    yield (f'<div class="slide"><b>{escape(slide["block_id"])}</b> · {escape(" → ".join(order))}'
           f'<p><strong>Repère à {overlap} mm</strong> du bout {side} de '
           f'<b>{escape(slide["inner"])}</b> · q {sheet._number(slide["q_mm"])} mm</p></div>')


def _slot(slot, mark, section, scale, index):
    lock = "verrouillé" if slot["locked"] else "libre"
    role = f"{slot['slot_id']} → {slot['configuration_id']}"
    yield (f'<div class="slot"><div class="row"><h4>{escape(role)} '
           f'<span class="state">{lock}</span></h4>')
    if mark:
        length = sheet._number(mark["deployed_length_mm"])
        yield f'<p>{escape(mark["configuration_id"])} · <b class="length">{length} mm</b> déployés</p>'
    else:
        yield '<p>Repères non renseignés</p>'
    yield f'</div><p class="notes">{escape(atelier._frequencies(slot["rows"]))}</p>'
    if mark:
        yield from _drawing(mark, section, scale, index)
        fixed = dict.fromkeys(s["piece_id"] for s in section[0])
        if fixed:
            yield f'<p>Fixe : {escape(", ".join(fixed))}</p>'
        for slide in mark["slides"]:
            yield from _instructions_for_slide(slide)
        if not mark["slides"]:
            yield "<p>Sans coulisse</p>"
    yield from _details("Cibles, écarts et preuves", map(sheet._requirement, slot["rows"]))
    yield "</div>"


def _page(report, sections):
    yield _HEAD
    original = report.get("sheet", report)
    cards, leaders, verdict = atelier._verdict(original)
    yield from _header(report, original, verdict)
    if not leaders:
        for cid, card in cards.items():
            yield f'<h2>Candidat {escape(cid)}</h2><p>{sheet.search._REASONS[card["reason"]]}.</p>'

    marks = {(m["candidate_or_assembly_id"], m["position_id"]): m for m in report.get("marks", [])}
    groups = {cid: [s for g in cards[cid]["groups"] for s in g["examples"][0]["scenarios"]] for cid in leaders}
    visible = [marks.get((cid, slot["configuration_id"])) for cid in leaders
               for scenario in groups[cid] for slot in scenario["slots"]]
    yield from _instructions(visible, marks)
    ids = count(1)
    for cid, scenarios in groups.items():
        yield f"<section><h2>Candidat {escape(cid)}</h2>"
        for scenario in scenarios:
            keys = [(cid, slot["configuration_id"]) for slot in scenario["slots"]]
            scale = max((marks[k]["deployed_length_mm"] for k in keys if k in marks), default=None)
            assembly = next((marks[k]["assembly_id"] for k in keys if k in marks), None)
            label = f"Scénario {scenario['scenario_id']}"
            if assembly:
                label += " · Assemblage déclaré : " + assembly
            yield f"<article><h3>{escape(label)}</h3>"
            for slot, key in zip(scenario["slots"], keys, strict=True):
                yield from _slot(slot, marks.get(key), sections.get(key), scale, next(ids))
            if scenario["intervals"]:
                yield from _details("Intervalles entre positions", map(sheet._interval, scenario["intervals"]))
            yield "</article>"
        yield "</section>"
    if any(m and m["slides"] for m in visible):
        yield ('<p class="action"><b>Comment tracer le repère ?</b> Marquer le recouvrement depuis '
               'le bout inséré du tube intérieur. Aligner le bord du tube extérieur sur ce trait. '
               'q = partie non recouverte de l’extérieur, pas la course depuis la butée.</p>')
    if any(visible):
        yield '<p class="context">Coupes axiales nominales. Épaisseurs schématiques.</p>'
    yield ("<footer>Positions discrètes. Ni la continuité entre positions, ni la facilité de jeu, "
           "ni le timbre ne sont garantis.</footer></main></body></html>")


def render_html(path):
    """Rouvrir un programme et produire une page complète, sans écrire de fichier."""
    sections = {}
    report = program.open_program(path, _sections=sections)
    size, lines = 0, []
    for line in _page(report, sections):
        size += len(line.encode()) + 1
        sheet.cart._output_size(size)
        lines.append(line)
    return "\n".join(lines)


def export_html(path, output):
    """Créer une fiche neuve. Ne publier le fichier qu'une fois ses octets écrits."""
    target = program._path(output, output=True)
    if target.suffix.lower() != ".html":
        raise program.ProgramError("choisir un nouveau fichier avec l’extension .html")
    data = render_html(path).encode()
    try:
        # Lien dur exclusif dans le même dossier ; jamais de remplacement, même
        # si un autre programme a créé la destination pendant la génération.
        stream = NamedTemporaryFile(dir=target.parent, delete=False)
        try:
            with stream:
                stream.write(data)
            os.link(stream.name, program._path(output, output=True))
        finally:
            os.unlink(stream.name)
    except OSError:
        raise program.ProgramError("création impossible : vérifier le dossier et choisir un nouveau fichier") from None
