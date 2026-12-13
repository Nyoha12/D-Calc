"""Lecture des passages effectivement examinés dans une étude déjà vérifiée.

Le lecteur de l'étude authentifie les fichiers. Ici on vérifie la cohérence
des vues et des décisions en mémoire, sans reclasser ni simuler de candidat.
"""
from __future__ import annotations

import math
import re

from ..nonlinear.passive_resonator import digest, json_copy
from ..optimization.played_search import LIMITS, verdict


_AXES = {'pitch': 'hauteur jouée', 'control': 'contrôle natif', 'static': 'statique',
         'ratio': 'rapport natif', 'comparison': 'intervalle entre montages',
         'repeat': 'tenue', 'program': 'programme'}
_STATES = {'pass': 'réussite', 'satisfied': 'réussite', 'fail': 'échec', 'violated': 'échec',
           'unresolved': 'résultat indéterminé', 'out_of_domain': 'hors domaine',
           'not_evaluated': 'sans évaluation', 'unsupported': 'hors périmètre',
           'conforming': 'conforme', 'descriptive': 'descriptif'}
_RELATIONS = ('satisfied', 'violated', 'unresolved')


def _same(actual, expected, what):
    # Les identités JSON distinguent notamment True, 1 et 1.0.
    if digest(actual) != digest(expected):
        raise ValueError(f'Étude incohérente — {what}')


def _criterion(index, row, acquired):
    if row['kind'] == 'static':
        axis = 'static'
        statuses = (*_RELATIONS, 'unsupported', 'out_of_domain')
    elif row['kind'] == 'played':
        axis = {'played_frequency': 'pitch', 'frequency_ratio': 'ratio'}.get(row['observable'], 'control')
        statuses = ('pass', 'fail', 'unresolved', 'unsupported') if acquired else ('not_evaluated', 'unsupported')
        value = row['value_si']
        if ((value is None and row['status'] in ('pass', 'fail')) or
                (value is not None and (not acquired or type(value) not in (int, float) or not math.isfinite(value)))):
            raise ValueError('Valeur native absente ou incohérente')
    else:
        raise ValueError('Origine du critère inconnue')
    if row['status'] not in statuses or row['role'] not in ('hard', 'observe', 'preference'):
        raise ValueError('Statut ou rôle natif incohérent')
    return dict(axis=axis, criterion_index=index, **{k: row[k] for k in (
        'id', 'status', 'role', 'observable', 'configuration', 'scenario', 'window')})


def _candidate(i, row, reg, rep, decision, program, scenarios, repeats, comparisons):
    from ..pipeline.assembly_study import _verdict

    _same([c['candidate'] for c in (row, reg, rep, decision)], [i] * 4, 'ordre des candidats')
    _same([reg['alternative'], reg['native_status'], reg['program_conforming']],
          [row['alternative'], row['status'], row['program_conforming']], 'registres du candidat')
    acquired = row['units_complete']
    criteria = row['criteria']
    screened = any(r['kind'] == 'static' and r['role'] == 'hard'
                   and r['status'] in ('violated', 'out_of_domain') for r in criteria)
    if type(acquired) is not bool or acquired == screened:
        raise ValueError('Acquisition incomplète sans rejet statique ou acquisition après rejet')
    _same(row['verified_scenarios'], [] if screened else list(scenarios), 'scénarios vérifiés')
    _same(row['errors'], ['proved_static_violation; played_not_evaluated'] if screened else [],
          'motif de non-acquisition')
    native = verdict(criteria, units_complete=acquired, unsupported=program['unsupported'])
    _same([row['conforming'], row['status']], [native['conforming'], native['status']], 'verdict natif')

    details = {}
    observations, blocking, observed = [], [], []
    for j, criterion in enumerate(criteria):
        item = _criterion(j, criterion, acquired)
        if (criterion['kind'] == 'played'
                and scenarios[item['scenario']]['configuration'] != item['configuration']):
            raise ValueError('Scénario attribué à un autre montage')
        details['criterion_index', j] = item
        if item['role'] != 'hard':
            observations.append(item)
            if item['role'] == 'observe':
                observed.append(j)
        elif item['status'] not in ('pass', 'satisfied'):
            blocking.append(j)
    _same(row['blocking_rows'], blocking, 'critères bloquants')
    _same(row['observation_rows'], observed, 'observations natives')
    for axis, relations, expected in (('comparison', row['comparisons'], comparisons),
                                      ('repeat', rep['groups'], repeats)):
        _same([(r['id'], r['role']) for r in relations], expected, _AXES[axis])
        for r in relations:
            if axis == 'comparison':
                _same(r['candidate'], i, 'candidat de l’intervalle')
            key = axis, r['id']
            if (key in details or r['role'] not in ('hard', 'observe')
                    or r['status'] not in _RELATIONS or (screened and r['status'] != 'unresolved')):
                raise ValueError('Relation dupliquée ou invalide')
            item = dict(axis=axis, id=r['id'], role=r['role'], status=r['status'])
            details[key] = item
            if r['role'] == 'observe':
                observations.append(item)

    # The native verdict spans all windows. Keep the separately verified
    # local result of each bound pitch without reclassifying the obligation.
    seen = set()
    for config in reg['configurations'].values():
        for group in config['registers'].values():
            for binding in group['bindings']:
                for point in binding['windows']:
                    index = point['row_index']
                    if type(index) is not int or index in seen:
                        raise ValueError('Fenêtre de registre mal attribuée')
                    seen.add(index)
                    item = details['criterion_index', index]
                    _same([item['axis'], item['id'], item['scenario'], item['window'],
                           item['status'], criteria[index]['value_si']],
                          ['pitch', binding['binding'], binding['scenario'], point['window'],
                           binding['status'], point['hz']], 'hauteur du registre')
                    if point['status'] not in ('pass', 'fail', 'unresolved', 'not_evaluated'):
                        raise ValueError('Statut de fenêtre inconnu')
                    item.update(status_scope='criterion', window_status=point['status'])

    # La tenue n'entre jamais dans le verdict du programme seul.
    intervals_ok = all(r['status'] == 'satisfied' for r in row['comparisons'] if r['role'] == 'hard')
    _same(row['program_conforming'], row['conforming'] and intervals_ok, 'verdict du programme')
    _same(decision, _verdict(row, rep['groups']), 'décision de l’étude')
    # Pas de réussite par défaut si une famille n'a aucune obligation.
    required = {}
    for item in details.values():
        if item['role'] == 'hard':
            required.setdefault(item['axis'], set()).add(item['status'])
    passed = [axis for axis, states in required.items() if states <= {'pass', 'satisfied'}]
    details['program', i] = dict(axis='program', id=i, role='hard', status='unresolved')

    def reasons(key):
        return [details[r['kind'], r['id']] for r in decision[key]]

    return dict(candidate=i, alternative=row['alternative'], native_status=row['status'],
                conforming=row['conforming'], program_conforming=row['program_conforming'],
                status=decision['status'], passed_axes=passed, violations=reasons('violations'),
                unresolved=reasons('unresolved'), observations=observations)


def _costs(budget, program, scenarios):
    one, maximum = budget['per_candidate'], budget['at_maximum']
    limit = maximum['candidates']
    rows = program['candidates']
    limits = budget['limits']
    if (any(type(limits[k]) is not int or not 1 <= limits[k] <= LIMITS[k]
            for k in ('candidates', 'scenarios', 'fits', 'trajectories', 'steps'))
            or type(limit) is not int or not len(rows) <= limit <= limits['candidates']
            or not 1 <= len(scenarios) <= limits['scenarios']
            or any(type(v) is not int or v <= 0 for v in one.values())):
        raise ValueError('Budget de candidats incohérent')
    details = budget['scenario_details']
    _same([(r['id'], r['configuration']) for r in details],
          [(sid, s['configuration']) for sid, s in scenarios.items()], 'scénarios du budget')
    _same(one, dict(candidates=1, scenarios=len(details),
                    fits_no_cache=len({s['configuration'] for s in details}),
                    trajectories=sum(s['trajectories'] for s in details),
                    steps=sum(s['steps'] for s in details)), 'coût par candidat')
    _same(maximum, {k: v * limit for k, v in one.items()}, 'maximum sans cache')
    keys = {'fits': 'fits_no_cache', 'trajectories': 'trajectories', 'steps': 'steps'}
    capacity = min(limits[k] // one[v] for k, v in keys.items())
    _same(budget['full_candidates_by_counts'], min(limit, capacity), 'capacité sans cache')
    _same(budget['insufficient_for_maximum'], [k for k, v in keys.items() if maximum[v] > limits[k]],
          'quotas du budget')
    acquired = sum(row['units_complete'] for row in rows)
    executed = dict(candidates=len(rows), acquired_candidates=acquired,
                    verified_scenarios=sum(len(row['verified_scenarios']) for row in rows))
    return dict(executed=executed, per_candidate=one, at_maximum=maximum,
                full_candidates_by_counts=budget['full_candidates_by_counts'],
                insufficient_for_maximum=budget['insufficient_for_maximum'])


def _progress(result, budget):
    program, registers, repeats = result['program'], result['registers'], result['repeats']
    if (result['schema'] != 'dcalc.assembly_study.report.v1'
            or result['study']['schema'] != 'dcalc.assembly_study.v1'
            or any(r['ok'] is not True or r['status'] != 'complete' for r in (result, program))
            or any(r['physical_validation'] is not False for r in (result, program, registers, repeats))
            or result['continuous_robustness_certified'] is not False
            or registers['accessibility'] is not None or repeats['independence_established'] is not False
            or type(program['unsupported']) is not list
            or program['termination'] not in ('poll_exhausted', 'evaluation_only', 'candidate_budget',
                                               'descriptive_initials_only', 'feasible_witness_found',
                                               'assembly_witness_found')
            or not re.fullmatch('[a-f0-9]{64}', result['context_sha256'])
            or not re.fullmatch('[a-f0-9]{64}', result['study_sha256'])
            or result['context_sha256'] != program['context_sha256']
            or result['context_sha256'] != registers['context_sha256']):
        raise ValueError('Rapport complet de la même étude requis')
    views = (program['candidates'], registers['candidates'], repeats['candidates'], result['decisions'])
    if any(type(view) is not list for view in views) or not 1 <= len(views[0]) <= LIMITS['candidates']:
        raise ValueError('Inventaire de candidats invalide')
    groups = [(g['id'], g['role']) for g in result['study']['repeats']]
    comparisons = [(g['id'], g['role']) for g in views[0][0]['comparisons']]
    scenarios = registers['scenarios']
    candidates = [_candidate(i, *items, program, scenarios, groups, comparisons)
                  for i, items in enumerate(zip(*views, strict=True), 1)]
    native = [c['candidate'] for c in candidates if c['conforming']]
    passing = [c['candidate'] for c in candidates if c['program_conforming']]
    complete = [c['candidate'] for c in candidates if c['status'] == 'satisfied']
    first = native[0] if native else None
    success = complete[0] if complete else None
    _same([program['witness'], program['conforming']], [first, bool(native)], 'premier témoin natif')
    _same([program['program_witnesses'], program['program_conforming']],
          [passing, bool(passing)], 'témoins du programme')
    _same([result['study_witnesses'], result['study_conforming']], [complete, bool(complete)], 'témoins de l’étude')
    n = len(candidates)
    policy = program.get('witness_policy')
    if policy in ('program', 'study'):
        stops = passing if policy == 'program' else complete
        if ((program['termination'] == 'assembly_witness_found') != bool(stops)
                or stops and stops != [n] or program['termination'] == 'feasible_witness_found'):
            raise ValueError('Arrêt incompatible avec le témoin déclaré')
    elif (policy is not None or program['termination'] == 'assembly_witness_found'
          or (program['termination'] == 'feasible_witness_found' and first != n)):
        raise ValueError('Arrêt de la recherche incohérent')

    counts = dict(examined=n, native=len(native), native_incomplete=len(native) - len(complete),
                  program=len(passing), complete=len(complete),
                  violated=sum(c['status'] == 'violated' for c in candidates),
                  unresolved=sum(c['status'] == 'unresolved' for c in candidates),
                  extra_after_native=(success or n) - first if first is not None else None,
                  after_complete=n - success if success is not None else None)
    return dict(first_native=first, first_complete=success, candidates=candidates, counts=counts,
                costs=_costs(budget, program, scenarios))


def progress(result, budget):
    """Résumer le retour complet de _evaluate et estimate_played_budget(plan)."""
    try:
        return json_copy(_progress(result, budget))
    except (TypeError, KeyError, AttributeError, IndexError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Étude ou budget incomplet') from exc


def _describe(item):
    title = _AXES[item['axis']]
    if 'criterion_index' in item:
        source = item['scenario'] or item['configuration']
        title += f" (ligne {item['criterion_index']}, {source})"
    if 'window_status' in item:
        local = {'pass': 'dans la tolérance', 'fail': 'hors tolérance',
                 'unresolved': 'indéterminée', 'not_evaluated': 'non évaluée'}
        return (f"{title} {item['id']} · critère entier — {_STATES[item['status']]} "
                f"· fenêtre {item['window']} {local[item['window_status']]}")
    if item['axis'] == 'repeat' and item['status'] == 'unresolved':
        return f"{title} {item['id']} · indéterminée"
    return f"{title} {item['id']} · {_STATES[item['status']]}"


def render_progress(value):
    """Rendre le diagnostic sur le seul historique vérifié, sans extrapolation."""
    first, success = value['first_native'], value['first_complete']
    counts, costs = value['counts'], value['costs']
    lines = [f"Candidats examinés — {counts['examined']} · premier témoin natif — {first or 'aucun'}"
             f" · premier témoin complet de l’étude — {success or 'aucun'}",
             f"Témoins natifs — {counts['native']} · du programme avec ses intervalles — {counts['program']}"
             f" · de l’étude avec ses tenues — {counts['complete']}"]
    for row in value['candidates']:
        lines.append(f"Candidat {row['candidate']} · verdict natif {_STATES[row['native_status']]}"
                     f" · étude {_STATES[row['status']]}")
        if row['passed_axes']:
            lines.append('  Obligations respectées — ' + ', '.join(_AXES[k] for k in row['passed_axes']))
        for key, label in (('violations', 'Échecs'), ('unresolved', 'Inconnues'),
                           ('observations', 'Observations non bloquantes')):
            if row[key]:
                lines.append('  ' + label + ' — ' + ' · '.join(map(_describe, row[key])))
    if first is not None and first == success:
        lines.append('Le premier témoin natif satisfait aussi l’étude. Aucun passage supplémentaire requis.')
    elif first is not None:
        end = ('jusqu’au premier témoin complet inclus' if success is not None
               else 'sans témoin complet dans cet historique')
        lines.append(f"Après le premier témoin natif, candidats supplémentaires examinés {end}"
                     f" — {counts['extra_after_native']}.")
    if success is not None:
        lines.append(f"Candidats déjà examinés après le premier témoin complet — {counts['after_complete']}.")
        if counts['after_complete']:
            lines.append("Un arrêt à ce témoin les aurait écartés. Ce décompte ne garantit aucun gain de temps.")
    actual, maximum = costs['executed'], costs['at_maximum']
    lines.append(f"Acquisitions vérifiées · candidats — {actual['acquired_candidates']}"
                 f" · scénarios — {actual['verified_scenarios']}.")
    lines.append(f"Maximum théorique sans cache · candidats — {maximum['candidates']}"
                 f" · ajustements — {maximum['fits_no_cache']} · appels de trajectoire — {maximum['trajectories']}"
                 f" · pas prescrits — {maximum['steps']}. Les appels exécutés ne se déduisent pas du budget.")
    if costs['insufficient_for_maximum']:
        lines.append("Passages complets sans cache permis par les quotas d’appels et de pas"
                     f" — {costs['full_candidates_by_counts']} au maximum.")
    return '\n'.join(lines)
