"""One read-only view over a comparison and any prepared manufacturing grids.

Every row starts at the same completed passive audit. Only native study
readers supply played evidence. An absent grid still contributes all of
its prescribed points, but only its nominal job can already be examined.
"""
from __future__ import annotations

from pathlib import Path

from . import assembly_comparison as nominal
from . import assembly_play as play
from . import assembly_play_grid as grid
from . import assembly_study as study
from . import campaign_inputs, play_grid_stock, played_search
from ..optimization import campaign_budget, campaign_order, comparison_budget
from ..reporting import assembly_campaign as comparison, play_grid
from ..reporting.played_search import file_sha256
from ..reporting import assembly_attempts
from . import campaign_usage


_ROOT = played_search.ROOT


def _modules():
    modules = (campaign_inputs, comparison, campaign_budget, campaign_order, grid, play_grid,
               campaign_usage, assembly_attempts)
    paths = [Path(m.__file__).resolve() for m in modules]
    paths.extend([Path(__file__).resolve(), _ROOT / 'tools/assembly_campaign.py'])
    return {str(p.relative_to(_ROOT)): play._hash(p.read_bytes()) for p in paths}


_LOADED = _modules()


def _prepare_view(inputs):
    """Check the common closure once, even for a comparison with many grids."""
    folder = play._source(inputs['comparison'])
    data, receipt, plans, cost = nominal._checked(folder)
    attempts = inputs.get('attempts', {})
    if (inputs['grids'].keys() | inputs['results'].keys() | attempts.keys()) - plans.keys():
        raise ValueError('Variante inconnue ou non admise sur la grille passive')
    locations = nominal._locations(folder, receipt)
    variants = {}
    for key, plan in plans.items():
        stock = data['exports'][key]
        audit = play_grid_stock.reconstruct(receipt['paths']['passive_prepared'], key,
                                          receipt['passive_sha256'], stock)
        center = audit['nominal']
        if audit['candidate'] != key or audit['assemblies'][center] != stock['assembly.json']:
            raise ValueError('Construction nominale différente du stock admis')
        job, budget = locations[key], cost['per_candidate'][key]
        prepared = inputs['grids'].get(key)
        if prepared:
            # Compile against THIS comparison, never follow a foreign grid's
            # own reference to a different campaign with the same labels.
            source = dict(folder=folder, candidate=key, data=data, receipt=receipt, grid=audit,
                          job=job, plan=plan, budget=budget)
            state = grid._compile(play._source(prepared), source, write=False, sealed=True)
            entries = state['entries']
            marker = play._hash(play._encode(state['receipt']))
            # Mesh bounds are geometry-specific. The prescribed counts
            # and independent ceilings must agree even when the mesh changes.
            if any(row['budget'][field] != budget[field] for row in entries.values()
                   for field in ('at_maximum', 'limits', 'insufficient_for_one')):
                raise ValueError('Coût d’un point différent du protocole nominal')
        else:
            entries = {center: grid._entry(job, plan, budget)}
            marker = None
        supplied = inputs['results'].get(key, {}).keys() | attempts.get(key, {}).keys()
        if supplied - entries.keys():
            raise ValueError('Point inconnu ou grille de jeu manquante pour ' + key)
        variants[key] = dict(prepared=prepared, grid_sha256=marker, points=audit['points'],
                             plan_sha256=audit['plan_sha256'], nominal=center, entries=entries)
    return dict(folder=folder, data=data, receipt=receipt, plans=plans, variants=variants)


def _closure(path):
    try:
        return file_sha256(play._source(Path(path) / 'execution.completed.json'), maximum=play.LIMIT)
    except FileNotFoundError as exc:
        raise ValueError('Clôture absente. Utiliser assembly_study attempts pour le diagnostic seul.') from exc


def _record(root, digest, value, status, seen=None):
    context = value['context_sha256']
    usage = campaign_usage.read_usage(root, context_sha256=context, execution_sha256=digest, status=status, seen=seen)
    return dict(path=str(root), execution_sha256=digest, context_sha256=context, usage=usage)


def _read(view, inputs):
    results, evidence, attempts = {}, {}, []
    seen = set()
    attempts_seen = set()
    for key, variant in view['variants'].items():
        supplied = inputs['results'].get(key, {})
        partial = inputs.get('attempts', {}).get(key, {})
        for point, entry in variant['entries'].items():
            if point in supplied:
                root = play._source(supplied[point])
                digest = _closure(root)
                # A failed study read must never fall back to a diagnostic.
                value = study.read_study(entry['job'], view['receipt']['paths']['study'], root)
                results.setdefault(key, {})[point] = value
                evidence.setdefault(key, {})[point] = _record(root, digest, value, 'complete')
                seen.add(digest)
            for path in partial.get(point, ()):
                root = play._source(path)
                digest = _closure(root)
                if digest in seen:
                    raise ValueError('Clôture de tentative répétée')
                seen.add(digest)
                diagnostic = study.read_attempted_program(entry['job'], root)
                if (diagnostic['status'] != 'partial' or diagnostic['closure_confirmed'] is not True
                        or diagnostic['diagnostic_only'] is not True or diagnostic['ok'] is not False):
                    raise ValueError('Tentative partielle confirmée requise')
                record = _record(root, digest, diagnostic, 'partial', attempts_seen)
                attempts.append(dict(record, candidate=key, point=point, diagnostic=diagnostic))
    return results, evidence, attempts


def _usage(evidence, attempts):
    def total(records):
        counts = dict(runs=0, fits=0, trajectories=0, steps_charged=0, accepted_steps=0)
        for record in records:
            counts['runs'] += 1
            for key, n in record['usage'].items():
                counts[key] += n
        return counts

    complete = total(record for group in evidence.values() for record in group.values())
    partial = total(attempts)
    return dict(complete=complete, partial=partial, total={k: n + partial[k] for k, n in complete.items()})


def _decisions(view, results):
    data, receipt, variants = view['data'], view['receipt'], view['variants']
    if results.keys() - variants.keys():
        raise ValueError('Variante étrangère à la comparaison')
    at_center, decisions, contexts = {}, {}, set()
    for key, variant in variants.items():
        studies = results.get(key, {})
        entries = variant['entries']
        center = variant['nominal']
        for point, value in studies.items():
            if (point not in entries or value['study_sha256'] != receipt['study']['sha256']
                    or value['registers']['assembly_play_sha256'] != entries[point]['links_sha256']
                    or value['context_sha256'] in contexts):
                raise ValueError('Étude répétée ou affectée à une autre variante ou un autre point')
            contexts.add(value['context_sha256'])
        if center in studies:
            at_center[key] = studies[center]
        verdict = play_grid.evaluate(data['decision'], key, variant['points'], studies)
        if (verdict['nominal'] != center or verdict['plan_sha256'] != variant['plan_sha256']
                or verdict['examined'] != [p for p in entries if p in studies]):
            raise ValueError('Divergence entre la fabrication et les résultats de jeu')
        decisions[key] = verdict
    cost = comparison_budget.estimate(view['plans'], examined=list(at_center))
    summary = nominal._summary('report', view['folder'], data, receipt, cost, at_center)
    return summary, decisions


def _next(view, queue):
    if not queue:
        return None
    item = queue[0]
    key, point = item['candidate'], item['point']
    variant = view['variants'][key]
    if point == variant['nominal']:
        command = ['tools.assembly_comparison', 'run', '--prepared', str(view['folder']), '--candidate', key]
    elif item['needs_preparation']:
        command = ['tools.assembly_play_grid', 'prepare', '--comparison', str(view['folder']), '--candidate', key]
    else:
        command = ['tools.assembly_play_grid', 'run', '--prepared', variant['prepared'], '--point', point]
    return dict(candidate=key, point=point, module=command[0], operation=command[1], arguments=command[2:],
                requires_new_output_dir=True)


def _summary(view, results, policy, *, order=None, caps=None, attempts=(), retry_attempts=False):
    summary, decisions = _decisions(view, results)
    receipt, variants = view['receipt'], view['variants']
    prepared = {key: dict(path=v['prepared'], grid_sha256=v['grid_sha256'])
                for key, v in variants.items() if v['prepared']}
    decision = comparison.compare(summary['decision'], decisions)
    charges = [{k: row[k] for k in ('candidate', 'point', 'usage')} for row in attempts]
    budget = campaign_budget.estimate(summary['budget'], decisions, prepared=list(prepared),
                                      policy=policy, order=order, caps=caps,
                                      attempts=charges, retry_attempts=retry_attempts)
    return dict(ok=True, status='report', schema='dcalc.assembly_campaign.report.v1',
                comparison=str(view['folder']), comparison_sha256=play._hash(play._encode(receipt)),
                passive_sha256=receipt['passive_sha256'], protocol_sha256=receipt['protocol_sha256'],
                study_sha256=receipt['study']['sha256'], modules=dict(_LOADED), grids=prepared,
                decision=decision, settings=summary['settings'], skipped=summary['skipped'],
                budget=budget, next_action=_next(view, budget['queue']) if campaign_budget.actionable(budget) else None,
                physical_validation=False, continuous_robustness_certified=False, global_optimum_proven=False)


def _verify(view, inputs, evidence, attempts=()):
    if evidence or attempts:
        fresh = _prepare_view(inputs)
        if (play._encode(fresh['receipt']) != play._encode(view['receipt'])
                or fresh['variants'] != view['variants']):
            raise ValueError('Programmes ou comparaison modifiés pendant la relecture')
        records = [row for group in evidence.values() for row in group.values()]
        for record in [*records, *attempts]:
            if _closure(record['path']) != record['execution_sha256']:
                raise ValueError('Clôture de jeu modifiée pendant la relecture')
    else:
        nominal._verify_files(view['folder'], view['receipt'])
        for variant in view['variants'].values():
            if variant['prepared']:
                marker = play._source(Path(variant['prepared']) / 'grid.json')
                if file_sha256(marker, maximum=play.LIMIT) != variant['grid_sha256']:
                    raise ValueError('Grille de jeu modifiée pendant la relecture')
    campaign_inputs.verify(inputs)
    if _modules() != _LOADED:
        raise ValueError('Sources du bilan modifiées')


def report(*, comparison=None, grids=(), results=(), attempts=(), inventory=None,
           policy='complete', order=None, caps=None, retry_attempts=False):
    """Read exactly the declared native folders. Never create a job or run a player."""
    inputs = campaign_inputs.resolve(comparison=comparison, grids=grids, results=results,
                                     attempts=attempts, inventory=inventory)
    view = _prepare_view(inputs)
    studies, evidence, history = _read(view, inputs)
    result = _summary(view, studies, policy, order=order, caps=caps,
                      attempts=history, retry_attempts=retry_attempts)
    _verify(view, inputs, evidence, history)
    return dict(result, inventory=inputs['source'], evidence=evidence, attempts=history,
                retry_attempts=retry_attempts, usage=_usage(evidence, history))


def _consumption(counts):
    return (f"ajustements lancés {counts['fits']} · trajectoires lancées {counts['trajectories']} "
            f"· pas débités {counts['steps_charged']} · pas acceptés {counts['accepted_steps']}")


def render(value):
    lines = []
    for row in value['settings']:
        settings = ', '.join(f"{d['id']} = {d['value_mm']:.10g} mm ({d['change_mm']:+.9g} mm)"
                             for d in row['dimensions'])
        lines.append(f"{row['id']} · {row['alternative']} · {settings or 'cotes figées'}")
    for row in value['skipped']:
        lines.append(f"{row['id']} écarté avant audit · {row['reason']} · {row['detail']}")
    lines.append(comparison.render(value['decision']))
    if 'usage' in value and value['usage']['total']['runs']:
        lines.append('Consommation des dossiers fournis · ' + _consumption(value['usage']['total']))
    if value.get('attempts'):
        lines.append('Tentatives partielles · ' + _consumption(value['usage']['partial']))
        for row in value['attempts']:
            lines.append(f"{row['candidate']} / {row['point']} · " + _consumption(row['usage']))
            lines.append(assembly_attempts.render_attempts(row['diagnostic']).strip())
        if value['retry_attempts']:
            lines.append('Les points déjà tentés peuvent de nouveau être proposés, '
                         'sous réserve de la politique et des plafonds.')
        elif value['budget']['held']['candidates']:
            lines.append('Points en attente après tentative partielle. Pour les reproposer, '
                         'utiliser --retry-attempts après examen de la cause.')
    lines.append(campaign_budget.render(value['budget']))
    action = value['next_action']
    if action:
        hint = 'préparer la grille' if action['operation'] == 'prepare' else 'examiner le point'
        lines.append(f"Suite proposée · {action['candidate']} · {action['point']} · {hint} "
                     f"avec {action['module']} {action['operation']} dans un nouveau dossier.")
    elif value['budget']['queue']:
        lines.append('Aucun point supplémentaire dans les plafonds demandés.')
    elif value['budget'].get('held', {}).get('candidates'):
        lines.append('Aucun autre point disponible sans nouvelle tentative ou changement de politique.')
    else:
        lines.append('Aucun autre point prévu avec cette politique.')
    lines.append('Bilan en lecture seule. Aucun calcul de jeu lancé.')
    return '\n'.join(lines)
