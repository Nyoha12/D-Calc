"""Same prescribed play on a single, previously audited manufacturing grid.

The nominal job stays in its comparison folder. A non-nominal job uses
the original frozen musical request and the audited point's exact stock.
Only run() can launch the native player, one explicit point per call.
"""
from __future__ import annotations

from pathlib import Path
import tempfile

from . import assembly_comparison as nominal
from . import assembly_play as play
from . import assembly_robust as robust
from . import assembly_study as study
from . import play_grid_stock, played_search
from ..reporting import play_grid as decision
from ..reporting import play_grid_variation as variation
from ..reporting.played_search import file_sha256


_ROOT = played_search.ROOT
_SCHEMA = 'dcalc.assembly_play_grid.prepared.v1'
_COUNTS = ('candidates', 'scenarios', 'fits_no_cache', 'trajectories', 'steps')


def _modules():
    paths = [Path(m.__file__).resolve() for m in (nominal, play_grid_stock, decision, variation)]
    paths.extend([Path(__file__).resolve(), _ROOT / 'tools/assembly_play_grid.py'])
    return {str(p.relative_to(_ROOT)): play._hash(p.read_bytes()) for p in paths}


_LOADED = _modules()


def _base(comparison, candidate):
    folder = play._source(comparison)
    data, receipt, plans, budget = nominal._checked(folder)
    if type(candidate) is not str or candidate not in plans:
        raise ValueError('Variante inconnue ou non admise sur la grille passive')
    paths = receipt['paths']
    stock = data['exports'][candidate]
    grid = play_grid_stock.reconstruct(paths['passive_prepared'], candidate, data['search_sha256'], stock)
    ids = [p['id'] for p in grid['points']]
    center = grid['nominal']
    if (grid['candidate'] != candidate or not 1 <= len(ids) <= 65 or len(set(ids)) != len(ids)
            or set(grid['assemblies']) != set(ids) or grid['assemblies'][center] != stock['assembly.json']
            or [p['id'] for p in grid['points'] if p['nominal']] != [center]):
        raise ValueError('Grille de fabrication incohérente')
    return dict(folder=folder, candidate=candidate, data=data, receipt=receipt, grid=grid,
                job=nominal._locations(folder, receipt)[candidate], plan=plans[candidate],
                budget=budget['per_candidate'][candidate],
                protected=[folder, paths['passive_prepared'], paths['passive_results'], data['paths']['selected_dir']])


def _entry(job, plan, budget):
    return dict(job=job, inputs_sha256=played_search.digest(plan['inputs']),
                links_sha256=plan['job']['metadata']['assembly_play_sha256'], budget=budget)


def _compile(folder, source, *, write, sealed=False):
    data, comparison, grid = source['data'], source['receipt'], source['grid']
    candidate, center = source['candidate'], grid['nominal']
    request = data['exports'][candidate]['request.json']
    entries = {center: _entry(source['job'], source['plan'], source['budget'])}
    parts, directories = [], []
    ids = [p['id'] for p in grid['points'] if not p['nominal']]
    # The comparison compiler admits up to 16 frozen stocks at once. The
    # manufacturing contract can have 64 offsets plus the original nominal.
    for offset in range(0, len(ids), 16):
        name = f'series_{1 + offset // 16:03d}'
        directories.append(name)
        root = nominal._directory(folder / name, write)
        stocks = {key: {'assembly.json': grid['assemblies'][key], 'request.json': request}
                  for key in ids[offset:offset + 16]}
        compiled, plans, budget = nominal._entries(
            root, comparison['paths'], dict(data, exports=stocks), write=write)
        for k in ('study', 'program', 'bindings_sha256', 'protocol_sha256', 'passive_sha256', 'decision_sha256'):
            if compiled[k] != comparison[k]:
                raise ValueError('Protocole ou fabrication différents au point de contrôle')
        locations = nominal._locations(root, compiled)
        nominal._contents(root, {e['directory'] for e in compiled['entries']})
        for key in stocks:
            entries[key] = _entry(locations[key], plans[key], budget['per_candidate'][key])
        parts.append(played_search.digest(compiled))
    entries = {point['id']: entries[point['id']] for point in grid['points']}
    if len({v['links_sha256'] for v in entries.values()}) != len(entries):
        raise ValueError('Liaisons de jeu réutilisées entre points')
    receipt = dict(schema=_SCHEMA, comparison=str(source['folder']), candidate=candidate,
                   comparison_sha256=play._hash(play._encode(comparison)), plan_sha256=grid['plan_sha256'],
                   modules=_LOADED, nominal=center, points_sha256=played_search.digest(grid['points']),
                   series_sha256=parts)
    if sealed:
        marker = play._source(folder / 'grid.json')
        if file_sha256(marker, maximum=play.LIMIT) != play._hash(play._encode(receipt)):
            raise ValueError('Grille préparée différente de la comparaison ou des programmes')
        directories.append('grid.json')
    nominal._contents(folder, directories)
    if _modules() != _LOADED:
        raise ValueError('Sources de la grille de jeu modifiées')
    return dict(folder=folder, source=source, entries=entries, receipt=receipt)


def _checked(prepared):
    folder = play._source(prepared)
    declared, _ = played_search._source(folder / 'grid.json')
    if declared.get('schema') != _SCHEMA:
        raise ValueError('Version de grille de jeu inconnue')
    return _compile(folder, _base(declared['comparison'], declared['candidate']), write=False, sealed=True)


def _unchanged(state):
    current = _checked(state['folder'])
    if play._encode(current['receipt']) != play._encode(state['receipt']):
        raise ValueError('Grille de jeu modifiée pendant l’opération')


def _budget(entries, result):
    costs = {k: v['budget'] for k, v in entries.items()}
    if result['pending'] != [key for key in costs if key not in result['examined']]:
        raise ValueError('Inventaire des examens incohérent')

    def total(keys):
        return {k: sum(costs[key]['at_maximum'][k] for key in keys) for k in _COUNTS}

    limits = next(iter(costs.values()))['limits']
    return dict(at_maximum=total(costs), remaining=total(result['pending']),
                examined=result['examined'], pending=result['pending'], limits_per_job=limits,
                insufficient_for_one={key: c['insufficient_for_one'] for key, c in costs.items()
                                      if c['insufficient_for_one']},
                per_point=costs)


def _summary(state, status, studies):
    source, entries = state['source'], state['entries']
    receipt, grid = source['receipt'], source['grid']
    for key, result in studies.items():
        if (result['study_sha256'] != receipt['study']['sha256']
                or result['registers']['assembly_play_sha256'] != entries[key]['links_sha256']):
            raise ValueError('Étude attribuée à un autre point de fabrication')
    verdict = decision.evaluate(source['data']['decision'], source['candidate'], grid['points'], studies)
    if (verdict['examined'] != [key for key in entries if key in studies]
            or verdict['plan_sha256'] != grid['plan_sha256'] or verdict['nominal'] != grid['nominal']):
        raise ValueError('Résultats, plan et points de fabrication divergents')
    preview = status == 'preview'
    return dict(ok=True, status=status, schema='dcalc.assembly_play_grid.report.v1',
                candidate=source['candidate'], nominal=grid['nominal'], points=grid['points'],
                comparison=str(source['folder']), comparison_sha256=state['receipt']['comparison_sha256'],
                plan_sha256=grid['plan_sha256'], protocol_sha256=receipt['protocol_sha256'],
                prepared=None if preview else str(state['folder']),
                jobs={} if preview else {k: str(v['job']) for k, v in entries.items()},
                decision=verdict, variation=variation.analyze(verdict['rows']), budget=_budget(entries, verdict),
                physical_validation=False, continuous_robustness_certified=False, global_optimum_proven=False)


def prepare(comparison, candidate, *, output_dir=None, dry_run=False):
    """Check all declared points. Never infer a played verdict from a passive grid."""
    if type(dry_run) is not bool or not dry_run and not output_dir:
        raise ValueError('Destination nouvelle ou aperçu explicite requis')
    source = _base(comparison, candidate)
    dest = robust._new(output_dir, source['protected']) if output_dir else None
    if dry_run:
        with tempfile.TemporaryDirectory(dir=dest.parent if dest else None) as temp:
            state = _compile(Path(temp).resolve(), source, write=True)
            return _summary(state, 'preview', {})
    dest.mkdir()
    state = _compile(dest, source, write=True)
    summary = _summary(state, 'prepared', {})
    # The absolute stock paths in the native jobs must be their final paths.
    # Publish the completion marker only after checking all declarations.
    nominal._unchanged(source['folder'], source['receipt'])
    fresh = _compile(dest, source, write=False)
    if play._encode(fresh['receipt']) != play._encode(state['receipt']):
        raise ValueError('Grille modifiée pendant la préparation')
    play._write(dest, {'grid.json': play._encode(state['receipt'])})
    return summary


def check(prepared):
    return _summary(_checked(prepared), 'checked', {})


def run(prepared, point, output_dir):
    """Launch exactly one explicit, still-frozen point, including the nominal if requested."""
    state = _checked(prepared)
    if point not in state['entries']:
        raise ValueError('Point absent de la grille de fabrication')
    source = state['source']
    dest = robust._new(output_dir, [state['folder'], *source['protected']])
    entry = state['entries'][point]
    job = played_search.CheckedJob(entry['job'] / 'job.json', entry['inputs_sha256'])
    plan = played_search.preflight(job)
    played_search.check_plan(plan)
    answer = played_search.run(job, dest)
    _unchanged(state)
    return dict(ok=answer['ok'], status=answer['status'], candidate=source['candidate'], point=point,
                native=answer, study_conforming=None, physical_validation=False)


def report(prepared, *, results=()):
    """Only native result directories can populate points. Reuse an existing nominal run."""
    state = _checked(prepared)
    supplied, studies, evidence = {}, {}, {}
    for key, path in results:
        if key not in state['entries'] or key in supplied:
            raise ValueError('Point inconnu ou répété')
        root = play._source(path)
        if root in supplied.values():
            raise ValueError('Même résultat pour plusieurs points')
        supplied[key] = root
    for key, entry in state['entries'].items():
        if key not in supplied:
            continue
        root = supplied[key]
        closure = play._source(root / 'execution.completed.json')
        marker = file_sha256(closure, maximum=play.LIMIT)
        study_path = state['source']['receipt']['paths']['study']
        result = study.read_study(entry['job'], study_path, root)
        studies[key] = result
        evidence[key] = dict(path=str(root), execution_sha256=marker, context_sha256=result['context_sha256'])
    summary = _summary(state, 'report', studies)
    if evidence:
        _unchanged(state)
        for key, origin in evidence.items():
            path = play._source(supplied[key] / 'execution.completed.json')
            if file_sha256(path, maximum=play.LIMIT) != origin['execution_sha256']:
                raise ValueError('Clôture modifiée pendant la relecture')
    summary['evidence'] = evidence
    return summary


def render(value):
    if 'native' in value:
        hint = ('Relire le dossier avec report pour examiner les obligations.' if value['ok'] else
                'Point à examiner. Seuls les calculs terminés peuvent être joints au bilan.')
        return (f"{value['candidate']} · {value['point']} · calcul natif {value['status']} · "
                f"{value['native']['output']}\n{hint}")
    lines = [decision.render(value['decision']), variation.render(value['variation'])]
    budget = value['budget']
    for title, key in [('Ensemble de la grille', 'at_maximum'), ('Reste à examiner', 'remaining')]:
        counts = budget[key]
        lines.append(f"{title} · {counts['candidates']} point(s) · {counts['fits_no_cache']} ajustement(s) "
                     f"sans cache · {counts['trajectories']} appel(s) de trajectoire · {counts['steps']} pas")
    limits = budget['limits_per_job']
    lines.append(f"Plafonds par point · {limits['seconds']} s · {limits['memory_mib']} Mio de mémoire "
                 f"· {limits['output_mib']} Mio en sortie. La durée réelle reste inconnue.")
    for key, missing in budget['insufficient_for_one'].items():
        lines.append(f"{key} · quotas insuffisants pour un passage sans cache · {', '.join(missing)}")
    if value['status'] != 'report':
        lines.append('Aucun ajustement ni calcul de trajectoire lancé.')
    return '\n'.join(filter(None, lines))
