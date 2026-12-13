"""Compile an explicit played programme without fitting or simulating an instrument."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

from . import played_search
from .assembly_selection import select_assembly
from ..nonlinear import register_target
from ..optimization.design_contract import obj, quantity, target_quantity
from ..optimization.played_bindings import _pitch_range, compile_bindings
from ..optimization.played_budget import estimate_played_budget
from ..optimization.played_intervals import compare_intervals, render_intervals, validate_intervals
from ..optimization.played_search import SCHEMA as JOB_SCHEMA, validate_job
from ..reporting.played_search import safe_path, file_sha256

SCHEMA = 'dcalc.assembly_play.v1'
LIMIT = 2 * 1024**2
FIELDS = {'schema', 'mode', 'fit', 'search', 'scope', 'budgets', 'scenarios',
          'bindings', 'intervals', 'comparisons'}
SOURCES = {'config', 'assembly', 'request', 'program', 'selected_dir'}


def _encode(value):
    # Declaration order matters for pieces, variables, projections and scenarios.
    data = (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode()
    if len(data) > LIMIT:
        raise ValueError('Document préparé supérieur à 2 Mio')
    return data


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _source(path):
    if not isinstance(path, (str, Path)) or not str(path).strip():
        raise ValueError('Chemin de source vide')
    return safe_path(path).resolve(strict=True)


def _inputs(config, assembly, request, program, selected_dir):
    values = dict(config=config, assembly=assembly, request=request, program=program,
                  selected_dir=selected_dir)
    return {k: str(_source(v)) if k != 'selected_dir' or v is not None else None
            for k, v in values.items()}


def _compile(paths, folder):
    raw, program = played_search._source(paths['program'])
    obj(raw, FIELDS | {'witness_policy', 'study'}, 'programme', FIELDS)
    policy = raw.get('witness_policy')
    if 'witness_policy' in raw and policy not in ('program', 'study'):
        raise ValueError('witness_policy exige program ou study')
    if ('study' in raw) != (policy == 'study'):
        raise ValueError('Le fichier study et witness_policy study sont requis ensemble')
    if raw['schema'] != SCHEMA or raw['mode'] not in ('search', 'selected'):
        raise ValueError('Version ou mode de programme inconnu')
    if (paths['selected_dir'] is not None) != (raw['mode'] == 'selected'):
        raise ValueError('Le mode selected exige --selected-dir, le mode search l’exclut')

    job = dict(schema=JOB_SCHEMA, config=os.path.relpath(paths['config'], folder),
               input=dict(kind='assembly', assembly='assembly.json', request='static_request.json'),
               **{k: raw[k] for k in ('fit', 'search', 'scope', 'budgets', 'scenarios')})
    validate_job(job)
    templates = []
    expanded = []
    for scenario in raw['scenarios']:
        path = played_search._relative(Path(paths['program']).parent, scenario['template'])
        template, source = played_search._source(path)
        templates.append(dict(id=scenario['id'], **source))
        expanded.append(dict(scenario, template=template))

    original, source = played_search._source(paths['request'])
    selected = select_assembly(paths['config'], paths['assembly'], paths['request'],
                               result_dir=paths['selected_dir'])
    if source['sha256'] != selected['origin']['inputs']['request']['sha256']:
        raise ValueError('Demande modifiée pendant la sélection')
    result = compile_bindings(selected['request'], expanded, raw['bindings'], raw['intervals'])
    validate_intervals(raw['comparisons'], result['links'])
    needs_joint_stop = (raw['mode'] == 'search' and raw['search']['stop_on_witness'] and
                        any(x['role'] == 'hard' for x in raw['comparisons']))
    if policy == 'study':
        if raw['mode'] != 'search' or not raw['search']['stop_on_witness'] or 'starts' in raw['search']:
            raise ValueError('witness_policy study exige search et stop_on_witness actif, sans starts')
        study_path = played_search._relative(Path(paths['program']).parent, raw['study'])
        study, study_source = played_search._source(study_path)
    if policy == 'program' and not needs_joint_stop:
        raise ValueError('witness_policy exige program, search, stop_on_witness actif '
                         'et une comparaison obligatoire entre montages')
    if needs_joint_stop and policy is None:
        raise ValueError('Comparaison obligatoire entre montages en recherche, '
                         'fixer stop_on_witness à false ou demander witness_policy program')

    if any(x['role'] == 'hard' for x in raw['comparisons']) and not (
            any(c['role'] == 'hard' for part in result['request']['projections']
                for c in part['request']['criteria']) or
            any(c['role'] == 'hard' for s in result['scenarios'] for c in s['template']['criteria'])):
        raise ValueError('Comparaison obligatoire seule avec une recherche native descriptive')

    files = {'assembly.json': _encode(selected['assembly']),
             'original_request.json': _encode(original),
             'static_request.json': _encode(result['request'])}
    job['scenarios'] = []
    for index, scenario in enumerate(result['scenarios'], 1):
        name = f'scenario_{index}.json'
        files[name] = _encode(scenario['template'])
        job['scenarios'].append(dict(scenario, template=name))

    manifest = dict(schema='dcalc.assembly_play.links.v1', paths=paths, mode=raw['mode'],
                    program=program, templates=templates, origin=selected['origin'],
                    configurations=selected['configurations'], links=result['links'],
                    intervals=result['intervals'], comparisons=raw['comparisons'],
                    sha256={k: _hash(v) for k, v in files.items()})
    if policy:
        manifest['witness_policy'] = policy
    if policy == 'study':
        manifest.update(study=study, study_source=study_source)
    files['links.json'] = _encode(manifest)
    job['metadata'] = dict(assembly_play_sha256=_hash(files['links.json']))
    if policy == 'study':
        job['metadata']['assembly_study_stop'] = {
            k: manifest[k] for k in ('links', 'comparisons', 'study', 'study_source')}
    elif policy == 'program':
        job['metadata']['assembly_interval_stop'] = dict(
            links=result['links'], comparisons=raw['comparisons'])
    files['job.json'] = _encode(job)
    return files, manifest


def _match(folder, files):
    if {item.name for item in folder.iterdir()} != set(files):
        raise ValueError('Contenu du dossier préparé différent du programme')
    for name, data in files.items():
        path = safe_path(folder / name)
        if not path.is_file() or file_sha256(path, maximum=LIMIT) != _hash(data):
            raise ValueError('Déclaration à régénérer, fichier différent ou incomplet ' + name)


def _preflight(folder, files):
    _match(folder, files)
    plan = played_search.preflight(folder / 'job.json')
    # The native export must also be representable when static screening
    # leaves every played quantity unobserved (including unsupported ones).
    played_search._unplayed(plan)
    if plan['unsupported']:
        raise ValueError('Programme non pris en charge ' + ', '.join(plan['unsupported']))
    _match(folder, files)
    return plan


def _pitch_ranges(plan, manifest, *, repeats=()):
    """Necessary conditions on named windows, independent of the instrument.

    Mandatory pitch targets, ratios and spread limits restrict the intervals.
    Round every derived endpoint outwards. No decision here can
    establish that a scalar is observable or a configuration is playable.
    """
    if manifest.get('witness_policy') == 'study':
        repeats = manifest['study']['repeats']
    ranges = {}
    relations = []
    links = {item['id']: item for item in manifest['links']}

    def endpoint(point):
        return links[point['binding']]['scenario'], point['window']

    for scenario in plan['scenarios']:
        sid, template = scenario['id'], scenario['template']
        for window in template['windows']:
            ranges[sid, window['id']] = tuple(template['observation']['band_hz'])
        for c in template['criteria']:
            if c['role'] != 'hard':
                continue
            if c['observable'] == 'played_frequency':
                for wid in c['windows']:
                    key = sid, wid
                    low, high = _pitch_range(c, ranges[key])
                    if low > high:
                        raise ValueError(f"{sid}/{wid} • hauteurs obligatoires incompatibles")
                    ranges[key] = low, high

            if c['observable'] == 'frequency_ratio':
                # Include ratios authored directly in the template as well as
                # compiled intervals. REGISTER-TARGET uses second / first.
                lo = quantity(c['minimum'], 'scalar')[0] if 'minimum' in c else 0.
                hi = quantity(c['maximum'], 'scalar')[0] if 'maximum' in c else math.inf
                if 'target' in c:
                    target = target_quantity(c['target'], 'scalar')
                    tol = math.nextafter(quantity(c['tolerance'], 'scalar')[0], math.inf)
                    lo, hi = max(lo, target - tol), min(hi, target + tol)
                if hi <= 0 or lo > hi:
                    raise ValueError(f"{c['id']} • intervalle incompatible avec une fréquence positive")
                a, b = c['windows']
                relations.append((c['id'], (sid, a), (sid, b), lo, hi))
    for item in manifest['comparisons']:
        if item['role'] == 'hard':
            target = item['ratio'][0] / item['ratio'][1]
            exponent = item['tolerance_cents'] / 1200
            try:
                scale = math.nextafter(2. ** exponent, math.inf)
            except OverflowError:
                continue  # No useful narrowing from a tolerance this large.
            relations.append((item['id'], endpoint(item['from']), endpoint(item['to']),
                              target / scale, target * scale))

    # The spread bound is equivalent to the existence of a lower frequency
    # m such that m <= f_i <= m * scale for all i. One auxiliary vertex per
    # group keeps this linear in the declared points instead of all pairs.
    for group in repeats:
        if group['role'] != 'hard':
            continue
        try:
            scale = math.nextafter(2. ** (group['max_spread_cents'] / 1200), math.inf)
        except OverflowError:
            continue
        vertex = (None, group['id'])
        points = [endpoint(point) for point in group['points']]
        ranges[vertex] = (min(ranges[k][0] for k in points), min(ranges[k][1] for k in points))
        relations.extend((group['id'], vertex, key, 1., scale) for key in points)

    # Multiplicative form of Bellman-Ford. Without a contradictory
    # cycle every tight bound comes from a simple path (at most N-1 edges).
    # All bounds are positive and finite thanks to the observation bands.
    for _ in range(len(ranges)):
        changed = None
        for name, a, b, low, high in relations:
            low = max(0., math.nextafter(low, -math.inf))
            high = math.nextafter(high, math.inf)
            left, right = ranges[a]
            bottom, top = ranges[b]
            ranges[a] = (max(left, math.nextafter(bottom / high, -math.inf)),
                         min(right, math.nextafter(top / low, math.inf)) if low else right)
            ranges[b] = (max(bottom, math.nextafter(left * low, -math.inf)),
                         min(top, math.nextafter(right * high, math.inf)))
            if ranges[a] != (left, right) or ranges[b] != (bottom, top):
                changed = name
            if any(ranges[k][0] > ranges[k][1] for k in (a, b)):
                raise ValueError(f"{name} • intervalle incompatible avec les hauteurs ou rapports "
                                 f"obligatoires de {a[0]}/{a[1]} et {b[0]}/{b[1]}")
        if changed is None:
            break
    else:
        if ranges:
            raise ValueError(f"{changed} • cycle d’intervalles obligatoires incompatible")
    return [dict(scenario=sid, window=wid, minimum_hz=lo, maximum_hz=hi)
            for (sid, wid), (lo, hi) in ranges.items() if sid is not None]


def _unavailable(plan):
    """Retain native obligations that this experiment cannot establish."""
    rows = [dict(kind='static', **criterion)
            for criterion in plan['native_plan']['criteria'] if criterion['reason']]
    for scenario in plan['scenarios']:
        template = scenario['template']
        frame = template['observation']['frame_steps']
        short = {w['id'] for w in template['windows'] if w['stop_step'] - w['start_step'] < frame}
        for c in template['criteria']:
            reason = None
            if c['observable'] in register_target.UNSUPPORTED:
                reason = 'unsupported_obligation'
            elif c['observable'] == 'state_recurrence' and template['observation']['phase'] is None:
                reason = 'phase_unavailable'
            elif c['observable'] in ('played_frequency', 'frequency_ratio') and short.intersection(c['windows']):
                reason = 'insufficient_window'
            if reason:
                rows.append(dict(kind='played', id=c['id'], scenario=scenario['id'], role=c['role'],
                                 reason=reason))
    return rows


def _describe(folder, plan, manifest, status):
    extra = {k: manifest[k] for k in ('witness_policy', 'study', 'study_source') if k in manifest}
    return dict(ok=True, status=status, mode=manifest['mode'], **extra,
                job=None if folder is None else str(folder / 'job.json'),
                selection=manifest['origin']['selection'], configurations=manifest['configurations'],
                variables=[x['id'] for x in plan['variables']], alternatives=plan['alternatives'],
                links=manifest['links'], intervals=manifest['intervals'],
                comparisons=manifest['comparisons'], budget=estimate_played_budget(plan),
                necessary_ranges=_pitch_ranges(plan, manifest), unavailable=_unavailable(plan),
                physical_validation=False)


def _write(folder, files):
    # Publish job.json last. A partial write cannot masquerade as a prepared JOB.
    for name, data in files.items():
        with (folder / name).open('xb') as stream:
            stream.write(data)


def prepare(config, assembly, request, program, *, selected_dir=None, output_dir=None, dry_run=False):
    """Compile and run native admission. Never invoke a solver or create a dry-run destination."""
    paths = _inputs(config, assembly, request, program, selected_dir)
    if output_dir is None and not dry_run:
        raise ValueError('Destination requise pour préparer le programme')
    dest = None if output_dir is None else safe_path(output_dir, exists=False)
    if dest is not None:
        if dest.exists() or dest.name in ('', '.', '..'):
            raise FileExistsError('Destination nouvelle requise')
        dest = dest.parent.resolve(strict=True) / dest.name
    parent = None if dest is None else dest.parent
    with tempfile.TemporaryDirectory(dir=parent) as temporary:
        stage = Path(temporary).resolve()
        files, manifest = _compile(paths, stage)
        _write(stage, files)
        plan = _preflight(stage, files)
        preview = _describe(None, plan, manifest, 'preview')
        if dry_run:
            return preview
        # A sibling directory gives identical relative references without
        # renaming over a concurrently created destination.
        safe_path(dest, exists=False).mkdir()
        _write(dest, files)
    checked = _checked(dest)
    return _describe(dest, *checked, 'prepared')


def _checked(prepared):
    folder = _source(prepared)
    manifest, _ = played_search._source(folder / 'links.json')
    paths = obj(manifest.get('paths'), SOURCES, 'sources', SOURCES)
    files, rebuilt = _compile(_inputs(**paths), folder)
    return _preflight(folder, files), rebuilt


def check(prepared):
    return _describe(_source(prepared), *_checked(prepared), 'checked')

def execute(prepared, output_dir):
    """Explicit launch only. This returns a native receipt, never the combined verdict."""
    folder = _source(prepared)
    dest = safe_path(output_dir, exists=False)
    if dest.exists() or dest.resolve().is_relative_to(folder):
        raise ValueError('Nouveau dossier de résultat requis hors de la préparation')
    plan, manifest = _checked(folder)
    _pitch_ranges(plan, manifest)
    played_search.check_plan(plan)
    job = played_search.CheckedJob(folder / 'job.json', played_search.digest(plan['inputs']))
    receipt = played_search.run(job, dest)
    return dict(ok=receipt['ok'], status=receipt['status'], native=receipt,
                program_conforming=None, physical_validation=False)


def _combine(report, manifest, *, plan=None):
    """Keep the original verdict. A relation never borrows a different candidate's result."""
    passing = []
    for row in report['candidates']:
        comparisons = compare_intervals(manifest['comparisons'], manifest['links'], row)
        row['comparisons'] = comparisons
        required = [x for x in comparisons if x['role'] == 'hard']
        row['program_conforming'] = (row['conforming'] and row['units_complete'] and
                                     all(x['status'] == 'satisfied' for x in required))
        if row['program_conforming']:
            passing.append(row['candidate'])
    if 'witness_policy' in manifest:
        report['witness_policy'] = manifest['witness_policy']
        stopping = passing
        if manifest['witness_policy'] == 'study':
            from ..optimization.assembly_repeats import repeat_evidence

            study = manifest['study']
            evidence = repeat_evidence(study['repeats'], study['registers'], plan, manifest, report)
            stopping = []
            for row, item in zip(report['candidates'], evidence['candidates'], strict=True):
                checks = [g for g in item['groups'] if g['role'] == 'hard']
                if not checks or item['candidate'] != row['candidate']:
                    raise ValueError('Contrôles de tenue absents ou mal attribués')
                row['mandatory_repeats'] = {g['id']: g['status'] for g in checks}
                if row['program_conforming'] and all(g['status'] == 'satisfied' for g in checks):
                    stopping.append(row['candidate'])
            report.update(study_witnesses=stopping, study_conforming=bool(stopping),
                          study_sha256=manifest['study_source']['sha256'])
        if ((report['termination'] == 'assembly_witness_found') != bool(stopping)
                or stopping and stopping != [report['candidates'][-1]['candidate']]):
            raise ValueError('Arrêt sur témoin différent du programme relu')
    report.update(program_conforming=bool(passing), program_witnesses=passing,
                  physical_validation=False, mode=manifest['mode'],
                  selection=manifest['origin']['selection'], intervals=manifest['intervals'])
    return report


def read_program(prepared, result_dir):
    """Scientific read. Call in a fresh bounded process as in tools.assembly_play."""
    from ..reporting.assembly_performance import read_performance

    plan, manifest = _checked(prepared)
    _pitch_ranges(plan, manifest)
    report = read_performance(_source(result_dir), plan, manifest['links'])
    # Recheck the original files after the potentially long native read.
    fresh, current = _checked(prepared)
    if fresh['inputs'] != plan['inputs'] or _encode(current) != _encode(manifest):
        raise ValueError('Le programme a changé pendant la relecture')
    return _combine(report, manifest, plan=plan)


def render(result, *, within_study=False):
    if 'native' in result:
        return (f"Calcul natif • {result['status']} • {result['native']['output']}\n"
                "Le témoin de summary.txt est natif. Relire le rapport pour vérifier les intervalles "
                "et, si elle est demandée, la tenue.")
    if 'program_witnesses' in result:
        from ..reporting.assembly_performance import render_performance

        lines = [render_performance(result)]
        for row in result['candidates']:
            if row['comparisons']:
                lines.append(f"Intervalles entre montages du candidat {row['candidate']}")
                lines.append(render_intervals(row['comparisons']))
        witnesses = ', '.join(map(str, result['program_witnesses']))
        if within_study:
            lines.append('Programme hors contrôle de tenue — ' + (witnesses or 'aucun témoin'))
        elif result.get('witness_policy') == 'study':
            lines.append('Programme avant contrôle de tenue — ' + (witnesses or 'aucun témoin'))
            labels = {'satisfied': 'respectée', 'violated': 'en échec', 'unresolved': 'indéterminée'}
            for row in result['candidates']:
                for name, status in row['mandatory_repeats'].items():
                    lines.append(f"Candidat {row['candidate']} · {name} · {labels[status]}")
            ids = ', '.join(map(str, result['study_witnesses']))
            lines.append('Étude complète, tenue comprise — ' + (ids or 'aucun témoin confirmé'))
        else:
            lines.append('Candidats satisfaisant le programme complet — ' + witnesses if witnesses
                         else 'Aucun candidat confirmé pour le programme complet parmi les essais lus.')
        return '\n'.join(lines)
    budget = result['budget']
    mode = 'Géométrie retenue figée' if result['mode'] == 'selected' else 'Recherche conjointe'
    lines = [f"{mode} • {len(result['configurations'])} montage(s) • "
             f"{len(result['variables'])} variable(s) • {len(result['alternatives'])} alternative(s)"]
    roles = {'hard': 'obligatoire', 'observe': 'observation'}
    for cid, config in result['configurations'].items():
        lengths = ', '.join(f"{p['q_m'] * 1000:g} mm" for p in config['positions'])
        setting = f" • coulisse {lengths}" if lengths else ''
        lines.append(f"{cid} • {config['deployed_length_m']:.6g} m{setting} • "
                     + ', '.join(config['component_ids']))
    if result.get('witness_policy') == 'study':
        lines.append('Arrêt au premier candidat conforme, tenue et intervalles obligatoires inclus.')
        lines.append('Étude liée — ' + result['study_source']['path'])
        if not within_study:
            for group in result['study']['repeats']:
                if group['role'] == 'hard':
                    lines.append(f"Tenue · {group['id']} · étendue maximale {group['max_spread_cents']:g} cents")
    if result.get('witness_policy') == 'program':
        lines.append('Arrêt au premier candidat conforme, intervalles obligatoires inclus.')
    if result['mode'] == 'search':
        lines.append('Les cotes ci-dessus décrivent le montage de départ.')
    for item in result['links']:
        target, tol = item['target'], item['tolerance']
        pitch = (f"{target['note']} ({target['cents']:+g} cents, La {target['reference_hz']:g} Hz)"
                 if 'note' in target else f"{target['value']:g} Hz")
        lines.append(f"{item['projection']}/{item['criterion']} → {item['scenario']} "
                     f"({', '.join(item['windows'])}, {roles[item['role']]}) • "
                     f"{pitch} ± {tol['value']:g} {tol['unit']}")
    for item in result['intervals']:
        lines.append(f"{item['scenario']} • {item['numerator']}/{item['denominator']} • "
                     f"{item['target']['value']:g} ± {item['tolerance']['value']:g} ({roles[item['role']]})")
    for item in result['unavailable']:
        key = item.get('scenario', 'statique') + '/' + item['id']
        lines.append(f"Non vérifiable • {key} ({roles[item['role']]}) • {item['reason']}")
    for relation in result['comparisons']:
        n, d = relation['ratio']
        lines.append(f"{relation['from']['binding']} → {relation['to']['binding']} • "
                     f"{n}/{d} ± {relation['tolerance_cents']} cents ({roles[relation['role']]})")
    for title, key in [('Un candidat', 'per_candidate'), ('Plafond de recherche', 'at_maximum')]:
        cost = budget[key]
        lines.append(f"{title} • {cost['fits_no_cache']} ajustement(s) sans cache, "
                     f"{cost['trajectories']} appel(s), {cost['steps']} pas prescrits")
    for label, key in [('un candidat', 'one'), ('le maximum', 'maximum')]:
        missing = budget['insufficient_for_' + key]
        if missing:
            lines.append(f"Compteurs insuffisants pour {label} sans réemploi — {', '.join(missing)}")
    if result['job']:
        lines.append(result['job'])
    lines.append('Aucun calcul acoustique lancé. La durée et la réussite des ajustements restent inconnues.')
    return '\n'.join(lines)
