"""Report one verified assembly search, keeping native rows and verdicts intact.

Like reporting.played_search.read_result, the public reader must run inside
a supervised, resource-bounded process. It never schedules a fit or trajectory.
"""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

from ..nonlinear.passive_resonator import digest
from ..optimization import played_search as core
from ..pipeline import played_search as workflow
from . import played_search as native
from .regime_reference import read_json_source


def _same(actual, expected, message):
    # JSON identities must distinguish True, 1 and 1.0.
    if digest(actual) != digest(expected):
        raise ValueError(message)


def _calculation(plan):
    """Compare every declaration, independently of CLI/API ambient imports."""
    if plan['kind'] != 'assembly':
        raise ValueError('Un assemblage natif est requis')
    calculation = dict(plan)
    calculation.pop('context_sha256')
    calculation.pop('producer')
    calculation['native_plan'] = dict(plan['native_plan'])
    provenance = calculation['native_plan'].pop('provenance')
    if not provenance['loaded_sources_sha256'] or provenance['versions'] != native.versions():
        raise ValueError('Provenance du plan d’assemblage incomplète')
    native.verify_sources(provenance['loaded_sources_sha256'])
    return calculation


def _check_links(contract, plan, links):
    if type(links) is not list:
        raise ValueError('Liste de liaisons requise')
    projections = {p['id']: p for p in contract.projections}
    scenarios = {s['id']: s for s in plan['scenarios']}
    ids, sources = set(), set()
    for link in links:
        sid, ident = link['scenario'], link['id']
        source = link['projection'], link['criterion']
        if sid not in scenarios or source[0] not in projections:
            raise ValueError('Projection ou scénario de liaison absent')
        projection, scenario = projections[source[0]], scenarios[sid]
        if (ident in ids or source in sources or link['configuration'] != projection['configuration']
                or scenario['configuration'] != link['configuration']
                or any(c['id'] == source[1] for c in projection['template'].criteria)):
            raise ValueError('Liaison de jeu dupliquée ou mal attribuée')
        ids.add(ident)
        sources.add(source)
        target = {key: link[key] for key in ('id', 'windows', 'role', 'target', 'tolerance')}
        definitions = [c for c in scenario['template']['criteria'] if c['id'] == ident]
        _same(definitions, [dict(target, observable='played_frequency')],
              'La cible, les fenêtres ou le rôle de la liaison diffèrent')


def _check_search(contract, plan, result):
    """Replay only the declared order and selection on the stored summaries."""
    search = result['search']
    history = search['history']
    limit = plan['job']['budgets']['candidates']
    if not 1 <= len(history) <= limit or result['counters']['candidates'] != len(history):
        raise ValueError('Inventaire des candidats incohérent')

    def recorded(values, alternative, index, stage):
        identity = dict(candidate=index, alternative=alternative, variables_si=values,
                        file=f'candidate-{index:03d}/candidate.json', stage=stage)
        row = history[index - 1]
        _same({key: row[key] for key in identity}, identity, 'Identité du candidat incohérente')
        return dict(row)

    descriptive = not any(c['role'] == 'hard' for c in contract.criteria) and not any(
        c['role'] == 'hard' for s in plan['scenarios'] for c in s['template']['criteria'])
    replay = core.poll(plan['variables'], plan['initial'], plan['alternatives'],
                       plan['job']['search'], limit, recorded, descriptive=descriptive)
    _same(replay, search, 'Historique, alternatives ou témoin incohérents')
    if result['conforming'] is not (replay['witness'] is not None):
        raise ValueError('Le verdict global diffère du témoin')


def _geometry(contract, row, static, read):
    """Bind the physical stock and every mounting, including hidden tube spans."""
    prefix = f"candidate-{row['candidate']:03d}/"
    try:
        physical, items = workflow.generated(contract, 'assembly', row['variables_si'], row['alternative'])
    except (workflow.InvalidAssembly, workflow.InvalidRequest) as exc:
        # A mechanically invalid alternative can be an acquired hard rejection.
        if (row['geometry_valid'] is not False or static.get('geometry_valid') is not False
                or row['configurations'] or static['configurations'] or static['assembly'] is not None
                or 'assembly_file' in row or static['details']):
            raise ValueError('Rejet mécanique incohérent') from exc
        failure = dict(id='native_geometry', kind='static', configuration='all', scenario=None,
                       window=None, observable='mechanics', role='hard', status='violated',
                       value_si=None, unit_si=None, residual_si=None, error_cents=None, margin=None,
                       margin_unit=None, violation_normalized=None, reason=str(exc))
        _same(static['rows'], [failure], 'Motif de rejet mécanique différent')
        return {}, {}
    if (row['geometry_valid'] is not True or static.get('geometry_valid', True) is not True
            or row['assembly_file'] != prefix + 'assembly.json'
            or set(row['configurations']) != set(items) or set(static['configurations']) != set(items)):
        raise ValueError('Inventaire des montages incohérent')
    _same(read(row['assembly_file']), physical.raw, 'Assemblage différent')
    _same(static['assembly'], physical.raw, 'Assemblage statique différent')
    configurations = {}
    for cid, item in items.items():
        path = prefix + f'design-{cid}.json'
        _same(row['configurations'][cid], dict(design=path), 'Montage réattribué')
        design = item['design'].as_dict()
        geometry = {k: v for k, v in item.items() if k != 'design'}
        _same(read(path), design, 'Profil différent')
        _same(read(prefix + f'geometry-{cid}.json'), geometry, 'Géométrie de montage différente')
        _same(static['configurations'][cid], dict(geometry, design=design), 'Montage statique différent')
        configurations[cid] = dict(component_ids=physical.component_ids(cid),
                                   deployed_length_m=item['deployed_length_m'],
                                   profile_sha256=item['profile_sha256'], positions=item['positions'])
    return configurations, items


def _static(contract, static, items):
    # The native scalar id is local. Two projections of the same configuration
    # may use it twice. Qualify by the declared order, never by id alone.
    if not static['configurations']:
        return [None]
    expected, projections = [], []
    if set(static['details']) != {p['id'] for p in contract.projections}:
        raise ValueError('Inventaire des projections différent')
    for projection in contract.projections:
        ident = projection['id']
        definitions = projection['template'].criteria
        details = static['details'][ident]['criteria']
        fields = ('id', 'observable', 'role', 'target_si', 'lower_si', 'upper_si',
                  'tolerance_si', 'tolerance_dimension')
        # Only evaluate geometric expressions on the generated design. Native
        # acquired spectra and trajectories remain the reader's responsibility.
        design = items[projection['configuration']]['design']
        geometry = SimpleNamespace(criteria=[d for d in definitions if d['observable'] == 'geometry'])
        checks = iter(workflow.fixed.criterion_rows(geometry, design, {}, estimates={}))
        for actual, definition in zip(details, definitions, strict=True):
            _same({k: actual[k] for k in fields}, {k: definition[k] for k in fields},
                  'Critère statique différent dans la projection ' + ident)
            if definition['observable'] == 'geometry':
                check = next(checks)
                _same({k: actual[k] for k in check}, check, 'Résultat géométrique différent')
        expected.extend(core.static_rows(details, definitions, projection['configuration']))
        projections.extend([ident] * len(details))
    _same(static['rows'], expected, 'Les lignes statiques diffèrent des projections')
    return projections


def _played(row, plan, static):
    # _unplayed constructs the native ordered inventory, including ratio rows
    # and unsupported observables. It reads no measurements.
    declared = workflow._unplayed(plan)
    observed = row['criteria'][len(static['rows']):]
    screened = any(r['role'] == 'hard' and r['status'] in ('violated', 'out_of_domain')
                   for r in static['rows'])
    complete = not screened
    if row['units_complete'] is not complete or row.get('stop_reason'):
        raise ValueError('Acquisition incomplète')
    if screened:
        _same(row['errors'], ['proved_static_violation; played_not_evaluated'],
              'Cause de non-acquisition différente du rejet statique')
        _same(row['units'], [], 'Unité de jeu après rejet statique')
        _same(observed, declared, 'Critères de jeu absents ou attribués après rejet statique')
        return []
    verified = []
    for unit, scenario in zip(row['units'], plan['scenarios'], strict=True):
        if (unit['verified'] is not True or unit['configuration'] != scenario['configuration']
                or unit['scenario'] != scenario['id']):
            raise ValueError('Unité non vérifiée ou mal attribuée')
        verified.append(unit['scenario'])
    fields = ('kind', 'id', 'configuration', 'scenario', 'window', 'role', 'observable',
              'target_si', 'unit_si')
    for actual, expected in zip(observed, declared, strict=True):
        _same({k: actual[k] for k in fields}, {k: expected[k] for k in fields},
              'Critère, unité, fenêtre ou cible de jeu différents')
        if actual['status'] not in ('pass', 'fail', 'unresolved', 'unsupported'):
            raise ValueError('Statut de jeu inconnu')
        if (actual['value_si'] is not None or actual['status'] in ('pass', 'fail')) and (
                type(actual['value_si']) not in (int, float)):
            raise ValueError('Résultat de jeu sans valeur numérique')
    return verified


def _candidate(contract, plan, links, summary, read):
    row = read(summary['file'])
    _same(native.summary(row), summary, 'Résumé du candidat différent')
    static = read(f"candidate-{row['candidate']:03d}/static.json")
    if static['ok'] is not True:
        raise ValueError('Évaluation statique non confirmée')
    configurations, items = _geometry(contract, row, static, read)
    projections = _static(contract, static, items)
    criteria = row['criteria']
    _same(criteria[:len(projections)], static['rows'], 'Obligation statique absente')
    verified = _played(row, plan, static)
    verdict = core.verdict(criteria, units_complete=row['units_complete'], unsupported=plan['unsupported'])
    _same({key: row[key] for key in verdict}, verdict, 'Verdict du candidat incohérent')
    bindings = []
    for link in links:
        indices = [i for i, r in enumerate(criteria)
                   if r['scenario'] == link['scenario'] and r['id'] == link['id']]
        if [criteria[i]['window'] for i in indices] != link['windows']:
            raise ValueError('Fenêtre de liaison absente ou déplacée')
        # Native status spans all prescribed windows of a criterion.
        statuses = {criteria[i]['status'] for i in indices}
        if len(statuses) != 1:
            raise ValueError('Statuts incohérents pour une même liaison')
        status = statuses.pop()
        bindings.append(dict(link, verified=link['scenario'] in verified, row_indices=indices,
                             status=status, blocking=link['role'] == 'hard' and status != 'pass'))
    return dict(candidate=row['candidate'], alternative=row['alternative'], variables_si=row['variables_si'],
                status=row['status'], conforming=row['conforming'], units_complete=row['units_complete'],
                verified_scenarios=verified, configurations=configurations, bindings=bindings,
                criteria=criteria, static_projections=projections, errors=row['errors'],
                blocking_rows=[i for i, r in enumerate(criteria) if r['role'] == 'hard'
                               and r['status'] not in ('pass', 'satisfied')],
                observation_rows=[i for i, r in enumerate(criteria) if r['role'] == 'observe'])


def _read(output, plan, links):
    out = native.safe_path(output)
    workflow.check_plan(plan)
    contract, fresh = workflow.load_inputs(plan['job_source']['path'])
    _same(_calculation(plan), _calculation(fresh), 'Déclarations du programme différentes du JOB')
    recorded = native.read_json(out / 'plan.json')
    _same(_calculation(recorded), _calculation(fresh), 'Dossier produit pour un autre programme')
    _check_links(contract, plan, links)
    closed = native.read_result(out, expected_context=recorded['context_sha256'])
    if closed.get('ok') is not True or closed.get('status') != 'complete':
        raise ValueError('Dossier de jeu non confirmé : ' + str(closed.get('reason', closed.get('status'))))
    result, execution = closed['result'], closed['execution']
    if (execution['ok'] is not True or execution['status'] != 'complete' or execution['cancelled'] is not False
            or result['physical_validation'] is not False):
        raise ValueError('Clôture du calcul de jeu incohérente')
    _same(result['plan'], recorded, 'Plan de jeu modifié pendant la lecture')
    _check_search(contract, plan, result)

    # Read each candidate from the exact bytes covered by the native closure.
    manifest, source = read_json_source(out / 'manifest.json')
    if source['sha256'] != execution['manifest_sha256']:
        raise ValueError('Manifeste modifié pendant la lecture')

    def read(name):
        value, info = read_json_source(native.local(out, name))
        if info['sha256'] != manifest[name]:
            raise ValueError('Artefact modifié pendant la lecture : ' + name)
        return value

    _same(read('plan.json'), recorded, 'Plan non rattaché à la clôture')
    _same(read('result.json'), result, 'Résultat non rattaché à la clôture')
    search = result['search']
    candidates = [_candidate(contract, plan, links, summary, read) for summary in search['history']]
    # Assembly searches do not have the seeded CSV check of fixed designs.
    history = [dict(s, criteria=c['criteria']) for s, c in zip(search['history'], candidates)]
    full = dict(result, search=dict(search, history=history))
    for name, rows, fields in native.export_tables(full):
        if hashlib.sha256(native.table_bytes(rows, fields)).hexdigest() != manifest[name]:
            raise ValueError('Tableau différent de la recherche : ' + name)
    workflow.check_plan(recorded)
    witness = search['witness']
    covered = bool(witness) and not recorded['unsupported'] and all(
        r['status'] in ('pass', 'satisfied', 'fail', 'violated')
        for r in candidates[witness['candidate'] - 1]['criteria'])
    if result['request_fully_covered'] is not covered:
        raise ValueError('Couverture annoncée incohérente')
    return dict(ok=True, status=result['status'], conforming=result['conforming'],
                context_sha256=recorded['context_sha256'], unsupported=recorded['unsupported'],
                witness=witness['candidate'] if witness else None, termination=search['termination'],
                candidates=candidates, request_fully_covered=covered, physical_validation=False)


def read_performance(output, plan, links):
    """Require a complete native assembly result and the caller's verified JOB.

    The caller supplies links recompiled from the original projection requests.
    Invalid evidence is refused as a whole. A confirmed static rejection keeps
    all unevaluated scenario rows. Indices into criteria are zero-based.
    """
    try:
        return _read(output, plan, links)
    except (OSError, KeyError, TypeError, IndexError, AttributeError, StopIteration, ArithmeticError) as exc:
        raise ValueError('Dossier de jeu incohérent ou incomplet : ' + str(exc)) from exc


_STATUS = {
    'pass': 'respecté', 'satisfied': 'respecté', 'fail': 'en échec', 'violated': 'en échec',
    'unsupported': 'non pris en charge', 'not_evaluated': 'non évalué', 'unresolved': 'indéterminé',
    'out_of_domain': 'hors domaine', 'conforming': 'conforme', 'descriptive': 'descriptif',
}


def _status(value):
    return f"{_STATUS[value]} ({value})" if value in _STATUS else value


def _measurement(row):
    unit = row['unit_si']
    suffix = '' if unit in (None, '1') else ' ' + unit
    parts = ['indisponible' if row['value_si'] is None else f"{row['value_si']:.9g}{suffix}"]
    for field, name, suffix in (('target_si', 'cible', unit), ('residual_si', 'écart', unit),
                                ('error_cents', 'écart', 'cents'), ('margin', 'marge', row.get('margin_unit'))):
        if row.get(field) is not None:
            number = format(row[field], '.9g' if name == 'cible' else '+.9g')
            parts.append(f"{name} {number}" + ('' if suffix in (None, '1') else ' ' + suffix))
    if row.get('reason'):
        reasons = {'scenario_not_acquired': 'scénario non acquis',
                   'requested_observable_unavailable': 'grandeur demandée indisponible',
                   'unsupported_obligation': 'critère non pris en charge'}
        parts.append('motif ' + reasons.get(row['reason'], row['reason']))
    return ', '.join(parts)


def render_performance(report):
    """Show every scalar in order, even when one window is unavailable."""
    if report.get('ok') is not True:
        raise ValueError('Bilan non confirmé')
    witness = report['witness'] if report['witness'] is not None else 'aucun'
    lines = [f'Témoin conforme selon la recherche native — {witness}',
             'Scénarios prescrits uniquement. L’accès à un toot et la validation physique restent à établir.',
             'Le statut d’un critère joué porte sur toutes ses fenêtres.']
    lines.extend('Portée non couverte — ' + item for item in report['unsupported'])
    for candidate in report['candidates']:
        lines.append(f"\nCandidat {candidate['candidate']} · alternative {candidate['alternative']} · "
                     f"verdict natif {_status(candidate['status'])}")
        for cid, config in candidate['configurations'].items():
            pieces = ', '.join(config['component_ids'])
            lines.append(f"Montage {cid} · {pieces} · longueur {config['deployed_length_m']:.9g} m")
        for reason in candidate['errors']:
            if reason == 'proved_static_violation; played_not_evaluated':
                reason = 'obligation statique en échec, scénarios de jeu non évalués'
            lines.append('Motif — ' + reason)
        by_row = {i: link for link in candidate['bindings'] for i in link['row_indices']}
        for i, row in enumerate(candidate['criteria']):
            if row['kind'] == 'static':
                projection = candidate['static_projections'][i] or 'mécanique'
                origin = f"Statique · {row['configuration']} · {projection}/{row['id']}"
            else:
                origin = f"Joué · {row['configuration']} · {row['scenario']}/{row['window']} · {row['id']}"
                if i in by_row:
                    link = by_row[i]
                    origin += f" ← {link['projection']}/{link['criterion']}"
                    target, tolerance = link['target'], link['tolerance']
                    if 'note' in target:
                        origin += f" · {target['note']} ({target['cents']:+g} cents, La {target['reference_hz']:g} Hz)"
                    origin += f" · tolérance {tolerance['value']:g} {tolerance['unit']}"
            role = {'hard': 'obligation', 'observe': 'observation', 'preference': 'préférence'}[row['role']]
            if i in candidate['blocking_rows']:
                role += ' bloquante'
            lines.append(f"{origin} · {row['observable']} · {role} · "
                         f"{_status(row['status'])} · {_measurement(row)}")
    return '\n'.join(lines) + '\n'
