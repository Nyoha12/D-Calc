"""Diagnostic only for interrupted assembly programs, never a performance report.

A native terminal receipt may describe a partial run. Without a terminal
publication we expose only which expected paths exist, never their contents.
Like the native reader, call inside a fresh resource-bounded process.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..optimization import played_search as core
from ..pipeline import played_search as workflow
from . import assembly_performance as ledger
from . import played_search as native
from .regime_reference import read_json_source


_SCHEMA = 'dcalc.assembly_attempts.v1'
_REASONS = {
    'unconfirmed': 'inventaire de fichiers non confirmé',
    'before_static': 'évaluation statique non enregistrée',
    'static_unconfirmed': 'évaluation statique non confirmée',
    'screened': 'jeu écarté après rejet statique',
    'not_reached': 'aucune unité de jeu enregistrée',
    'fit_rejected': 'ajustement indiqué comme refusé',
    'fit_reader_unconfirmed': 'relecture de l’ajustement non confirmée',
    'interrupted': 'unité commencée, sans trajectoire confirmée',
    'trajectory_unconfirmed': 'trajectoire ou relecture incomplète',
    'recorded': 'unité enregistrée, exécution globale incomplète',
}
_STOPS = {
    'child_does_not_fit_remaining_wall_budget': 'temps restant insuffisant pour l’opération suivante',
    'child_does_not_fit_remaining_storage': 'espace restant insuffisant pour l’opération suivante',
    'child_timeout': 'durée maximale d’une opération atteinte',
    'total_fits': 'budget d’ajustements atteint',
    'total_trajectories': 'budget de trajectoires atteint',
    'total_steps_charged': 'budget de pas insuffisant',
    'total_output': 'volume maximal atteint',
    'total_seconds': 'durée maximale atteinte',
    'signal_interrupted': 'interruption demandée',
}


def _scenario(spec, links, reason, **extra):
    """Expand from the prescription, not the possibly missing played rows."""
    sid = spec['id']
    windows = []
    for window in spec['template']['windows']:
        wid = window['id']
        requested = [c['id'] for c in spec['template']['criteria'] if wid in c['windows']]
        bindings = [dict(id=link['id'], projection=link['projection'], criterion=link['criterion'], role=link['role'])
                    for link in links if link['scenario'] == sid and wid in link['windows']]
        windows.append(dict(id=wid, plateau=window['plateau'], criteria=requested, bindings=bindings))
    return dict(scenario=sid, configuration=spec['configuration'], reason=reason, windows=windows, **extra)


def _present(path, *, folder=False):
    path = native.safe_path(path, exists=False)
    if not path.exists():
        return False
    if not (path.is_dir() if folder else path.is_file()):
        raise ValueError('Type de trace inattendu')
    return True


def _inventory(out, plan, links):
    # Fixed lookup budget even for an arbitrary directory with many entries.
    # No checkpoint, log, candidate JSON or unclosed result is parsed.
    candidates = []
    for i in range(1, plan['job']['budgets']['candidates'] + 1):
        folder = out / f'candidate-{i:03d}'
        if not _present(folder, folder=True):
            continue
        scenarios = []
        for spec in plan['scenarios']:
            sid = spec['id']
            scenarios.append(_scenario(
                spec, links, 'unconfirmed', request_file_present=_present(folder / f'plan-{sid}.json'),
                experiment_directory_present=_present(folder / f'experiment-{sid}', folder=True)))
        candidates.append(dict(candidate=i, alternative=None, scenarios=scenarios,
                               static_file_present=_present(folder / 'static.json'),
                               candidate_file_present=_present(folder / 'candidate.json')))
    return candidates


def _check_unit(unit, spec, row, plan, out, read, children):
    sid, cid = spec['id'], spec['configuration']
    if (unit['scenario'] != sid or unit['configuration'] != cid
            or type(unit['verified']) is not bool):
        raise ValueError('Unité réattribuée ou état de vérification inconnu')
    # A cached fit may belong to a prior candidate or another configuration
    # only when the design bytes are identical.
    fit = unit['fit']
    origins = {f'candidate-{i:03d}/fit-{c}': f'candidate-{i:03d}/design-{c}.json'
               for i in range(1, row['candidate'] + 1) for c in plan['configurations']}
    if (fit not in origins or native.file_sha256(native.local(out, origins[fit])) !=
            native.file_sha256(native.local(out, row['configurations'][cid]['design']))):
        raise ValueError('Ajustement attribué à un autre profil')
    child = read(fit + '/child.json')
    if child['kind'] != 'fit' or native.digest(child) not in children:
        raise ValueError('Reçu d’ajustement absent')
    if unit.get('status') in ('fit_rejected', 'fit_reader_unconfirmed'):
        if unit['status'] == 'fit_reader_unconfirmed' and 'backend' not in plan['job']['fit']:
            raise ValueError('Relecture d’ajustement non prévue')
        if unit['verified'] or 'output' in unit or unit.get('segments') or 'child' in unit:
            raise ValueError('Trajectoire après refus de l’ajustement')
        return unit['status']
    if 'output' not in unit:
        if unit['verified'] or ('status' in unit and unit['status'] != 'partial'):
            raise ValueError('Trajectoire déclarée sans dossier')
        return 'interrupted'

    folder = f"candidate-{row['candidate']:03d}/experiment-{sid}"
    for i, segment in enumerate(unit.get('segments', [])):
        expected = folder if not i else f'{folder}-resume-{i:03d}'
        if segment['output'] != expected or native.digest(segment['child']) not in children:
            raise ValueError('Segment de trajectoire réattribué')
    if 'backend' not in plan['job']['fit']:
        if (unit['output'] != folder or unit['child']['kind'] != 'trajectory'
                or native.digest(unit['child']) not in children):
            raise ValueError('Trajectoire réattribuée')
    elif unit['output'] not in {s['output'] for s in unit['segments']}:
        raise ValueError('Trajectoire sans segment associé')
    context = read(unit['output'] + '/plan.json')
    expected = workflow.instantiate(spec['template'], plan['paths']['config'],
                                    native.local(out, row['configurations'][cid]['design']),
                                    native.local(out, fit) / 'model.json')
    ledger._same(context['request'], expected, 'Protocole ou contrôle réattribué')
    if context['context_sha256'] != unit['context_sha256']:
        raise ValueError('Contexte de trajectoire différent')
    return 'recorded' if unit['verified'] else 'trajectory_unconfirmed'


def _missing_rows(plan, spec, unit, rows, out):
    expected = [r for r in workflow._unplayed(plan) if r['scenario'] == spec['id']]
    if native.digest(rows) == native.digest(expected):
        return
    # A legacy reader can return criteria on a confirmed *partial* native
    # trajectory. Require the exact native export and still withhold all values.
    if unit and unit.get('output') and 'backend' not in plan['job']['fit']:
        partial = native.register_report.read_result(native.local(out, unit['output']), unit['context_sha256'])
        if partial['ok'] is False and 'result' in partial:
            expected = core.played_rows(spec['template'], partial['result']['analysis']['criteria'],
                                        spec['configuration'], spec['id'])
    ledger._same(rows, expected, 'Critères de jeu absents, modifiés ou sans preuve')


def _candidate(contract, plan, links, summary, read, manifest, out, children):
    row = read(summary['file'])
    ledger._same(native.summary(row), summary, 'Résumé du candidat modifié')
    verdict = core.verdict(row['criteria'], units_complete=row['units_complete'], unsupported=plan['unsupported'])
    ledger._same({k: row[k] for k in verdict}, verdict, 'Verdict du candidat incohérent')
    stop = row.get('stop_reason')
    if (type(row['errors']) is not list or type(row['units']) is not list
            or ('stop_reason' in row and (stop not in _STOPS or row['errors'] != [stop]))):
        raise ValueError('Motif d’arrêt incohérent')
    name = f"candidate-{row['candidate']:03d}/static.json"
    static = read(name) if name in manifest else None
    if static is None or static['ok'] is not True:
        if (static is not None and static['ok'] is not False or row['geometry_valid'] is not False
                or row['configurations'] or row['units'] or row['units_complete'] is not False
                or 'assembly_file' in row or not row['errors']):
            raise ValueError('Acquisition annoncée sans statique')
        placeholders = [] if static is None else [
            dict(id=c['id'], kind='static', configuration=c.get('projection', 'nominal'),
                 scenario=None, role=c['role'], status='unresolved', reason='static_not_acquired',
                 violation_normalized=None) for c in contract.criteria]
        ledger._same(row['criteria'], placeholders + workflow._unplayed(plan),
                     'Critères acquis avant contrôle statique')
        reason = 'before_static' if static is None else 'static_unconfirmed'
    elif row['units_complete'] is True or any(
            r['role'] == 'hard' and r['status'] in ('violated', 'out_of_domain') for r in static['rows']):
        ledger._candidate(contract, plan, links, summary, read)
        reason = 'recorded' if row['units_complete'] else 'screened'
    else:
        _, items = ledger._geometry(contract, row, static, read)
        projections = ledger._static(contract, static, items)
        ledger._same(row['criteria'][:len(projections)], static['rows'], 'Obligation statique absente')
        if any(r['kind'] != 'played' for r in row['criteria'][len(projections):]):
            raise ValueError('Critère statique surnuméraire')
        if not row['errors'] and len(row['units']) < len(plan['scenarios']):
            raise ValueError('Scénario manquant sans interruption')
        reason = 'not_reached'

    scenarios = []
    units = row['units']
    if len(units) > len(plan['scenarios']):
        raise ValueError('Unité hors programme')
    for i, spec in enumerate(plan['scenarios']):
        unit = units[i] if i < len(units) else None
        state = reason if unit is None else _check_unit(unit, spec, row, plan, out, read, children)
        if state != 'recorded':
            rows = [r for r in row['criteria'] if r['scenario'] == spec['id']]
            _missing_rows(plan, spec, unit, rows, out)
        scenarios.append(_scenario(spec, links, state))
    if row['units_complete'] is not all(s['reason'] == 'recorded' for s in scenarios):
        raise ValueError('Décompte des acquisitions incohérent')
    return dict(candidate=row['candidate'], alternative=row['alternative'], scenarios=scenarios,
                reported_stop_reason=stop), row


def _receipts(plan, result, children, manifest):
    # The native reader already handles trajectory batches. Legacy partial
    # runs also need to reconcile the attempts and the child receipts.
    counts = result['counters']
    for i, child in enumerate(children, 1):
        if (type(child['launched']) is not bool or type(child['steps_charged']) is not int
                or child['steps_charged'] < 0 or child['kind'] not in ('fit', 'static', 'trajectory', 'read')
                or child['log'] != f'child-{i:04d}.log'
                or (child['launched'] and child['log'] not in manifest)
                or child['steps_charged'] and (not child['launched'] or child['kind'] != 'trajectory')):
            raise ValueError('Reçu d’exécution incohérent')
    launched = [child for child in children if child['launched']]
    expected = dict(children=len(launched), steps_charged=sum(c['steps_charged'] for c in launched),
                    candidates=len(result['search']['history']))
    for kind, field in (('static', 'static_units'), ('fit', 'fits'),
                        ('trajectory', 'trajectories'), ('read', 'reader_units')):
        expected[field] = sum(child['kind'] == kind for child in launched)
    ledger._same({k: counts[k] for k in expected}, expected, 'Compteurs et reçus différents')
    limits = plan['job']['budgets']
    reserved = counts['reserved']
    reservations = dict(children=len(children), fits=sum(c['kind'] == 'fit' for c in children),
                        trajectories=sum(c['kind'] == 'trajectory' for c in children))
    ledger._same({k: reserved[k] for k in reservations}, reservations, 'Réservations sans reçus')
    statics = sum(f"candidate-{i:03d}/static.json" in manifest for i in range(1, expected['candidates'] + 1))
    if statics > sum(c['kind'] == 'static' for c in children):
        raise ValueError('Reçu statique absent')
    for key in ('fits', 'trajectories'):
        if (reserved[key] > limits[key] or
                result['search']['termination'] == 'total_' + key and reserved[key] != limits[key]):
            raise ValueError('Budget de calcul incohérent')
    if (type(counts['accepted_steps']) is not int or type(reserved['steps_charged']) is not int
            or not 0 <= counts['accepted_steps'] <= expected['steps_charged'] <= reserved['steps_charged'] <= limits['steps']
            or (expected['trajectories'] == reserved['trajectories']
                and expected['steps_charged'] != reserved['steps_charged'])):
        raise ValueError('Compteurs de pas incohérents')
    return {native.digest(child) for child in children}


def _partial(out, contract, plan, links):
    closed = native.read_result(out, expected_context=plan['context_sha256'])
    if closed.get('status') == 'complete':
        raise ValueError('Dossier complet, utiliser le rapport de jeu')
    if closed.get('status') != 'partial' or closed.get('ok') is not False:
        raise ValueError('Clôture partielle non confirmée')
    result, execution = closed['result'], closed['execution']
    if (execution['status'] != 'partial' or execution['cancelled'] is not False
            or result['physical_validation'] is not False):
        raise ValueError('État de clôture incohérent')
    manifest, source = read_json_source(out / 'manifest.json')
    if source['sha256'] != execution['manifest_sha256']:
        raise ValueError('Manifeste modifié pendant la lecture')

    def read(name):
        data, info = read_json_source(native.local(out, name))
        if manifest[name] != info['sha256']:
            raise ValueError('Artefact modifié pendant la lecture')
        return data

    ledger._same(read('plan.json'), plan, 'Plan différent de la clôture')
    ledger._same(read('result.json'), result, 'Résultat différent de la clôture')
    ledger._same(result['plan'], plan, 'Plan du résultat différent')
    options = dict(read=read) if 'assembly_interval_stop' in (plan['job'].get('metadata') or {}) else {}
    ledger._check_search(contract, plan, result, **options)
    children = _receipts(plan, result, execution['children'], manifest)
    pairs = [_candidate(contract, plan, links, summary, read, manifest, out, children)
             for summary in result['search']['history']]
    candidates, history = zip(*pairs)
    witness = result['search']['witness']
    covered = bool(witness) and not plan['unsupported'] and all(
        r['status'] in ('pass', 'satisfied', 'fail', 'violated')
        for r in history[witness['candidate'] - 1]['criteria'])
    if result['request_fully_covered'] is not covered:
        raise ValueError('Couverture annoncée incohérente')
    if not any(s['reason'] not in ('screened', 'recorded') for c in candidates for s in c['scenarios']):
        raise ValueError('Aucune tentative incomplète')
    full = dict(result, search=dict(result['search'], history=history))
    for name, rows, fields in native.export_tables(full):
        if hashlib.sha256(native.table_bytes(rows, fields)).hexdigest() != manifest[name]:
            raise ValueError('Tableau différent de la recherche')
    return list(candidates)


def _read(out, plan, links):
    workflow.check_plan(plan)
    contract, fresh = workflow.load_inputs(plan['job_source']['path'])
    recorded, source = read_json_source(out / 'plan.json')
    ledger._same(ledger._calculation(plan), ledger._calculation(fresh), 'Programme préparé incohérent')
    ledger._same(ledger._calculation(recorded), ledger._calculation(fresh), 'Dossier d’un autre programme')
    workflow.check_plan(recorded)
    ledger._check_links(contract, plan, links)
    if not workflow._assembly_play(plan):
        raise ValueError('Programme de jeu préparé requis')
    mapping, info = read_json_source(Path(plan['job_source']['path']).with_name('links.json'))
    if info['sha256'] != plan['job']['metadata']['assembly_play_sha256']:
        raise ValueError('Manifeste du programme modifié')
    ledger._same(mapping['links'], links, 'Liaisons différentes du programme')

    def terminal():
        if _present(out / 'execution.cancelled.json') or _present(out / 'session.json'):
            raise ValueError('Annulation ou session non prise en charge')
        if _present(out / 'execution.completed.json'):
            return tuple(native.file_sha256(out / name, maximum=4*1024**2) for name in (
                'execution.completed.json', 'execution.closed.json', 'execution.json', 'manifest.json'))
        if any(_present(out / name) for name in ('execution.closed.json', 'execution.json', 'manifest.json')):
            raise ValueError('Clôture endommagée ou en cours')
        return False

    pins = terminal()
    confirmed = bool(pins)
    candidates = (_partial(out, contract, recorded, links) if confirmed else _inventory(out, recorded, links))
    workflow.check_plan(recorded)
    if (terminal() != pins or native.file_sha256(out / 'plan.json') != source['sha256']
            or native.file_sha256(info['path']) != info['sha256']):
        raise ValueError('Dossier modifié pendant la lecture')
    return dict(schema=_SCHEMA, ok=False, status='partial' if confirmed else 'unconfirmed',
                closure_confirmed=confirmed, diagnostic_only=True, physical_validation=False,
                context_sha256=recorded['context_sha256'], candidates=candidates)


def read_attempts(output, plan, links):
    """Inspect only incomplete attempts against the freshly checked assembly program."""
    try:
        return _read(native.safe_path(output), plan, links)
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError, StopIteration) as exc:
        raise ValueError('Diagnostic des tentatives refusé') from exc


def render_attempts(result):
    """Render a read_attempts diagnostic, without disclosing paths or raw worker errors."""
    confirmed = result['closure_confirmed']
    if (result['schema'] != _SCHEMA or result['diagnostic_only'] is not True or result['ok'] is not False
            or type(confirmed) is not bool or result['status'] != ('partial' if confirmed else 'unconfirmed')):
        raise ValueError('Diagnostic des tentatives attendu')
    lines = ['Diagnostic des tentatives · aucune conclusion sur le jeu ou l’accès aux toots.',
             'Clôture partielle contrôlée.' if confirmed else
             'Sans clôture · inventaire non confirmé des chemins attendus, contenu ignoré.']
    if not result['candidates']:
        lines.append('Aucun dossier candidat repéré.')
    for candidate in result['candidates']:
        lines.append(f"Candidat {candidate['candidate']}" + (
            f" · alternative {candidate['alternative']}" if confirmed else ' · dossier repéré'))
        if candidate.get('reported_stop_reason'):
            lines.append('Arrêt signalé · ' + _STOPS[candidate['reported_stop_reason']])
        for spec in candidate['scenarios']:
            lines.append(f"Montage {spec['configuration']} · {spec['scenario']} · {_REASONS[spec['reason']]}")
            if not confirmed:
                lines.append('Fichier de demande ' + ('présent' if spec['request_file_present'] else 'absent')
                             + ' · dossier d’essai ' + ('présent' if spec['experiment_directory_present'] else 'absent'))
            for win in spec['windows']:
                targets = [f"{b['projection']}/{b['criterion']} ({b['id']})" for b in win['bindings']]
                lines.append(f"  {win['plateau']}/{win['id']} · " + (', '.join(win['criteria']) or 'sans critère')
                             + (' · ' + ', '.join(targets) if targets else ''))
    return '\n'.join(lines) + '\n'
