"""Cross the direct nominal and per-stock grid verdicts from one campaign.

The caller authenticates the files, frozen controls, assignments and protocol
hashes. These views expose only a subset of the protocol. Check their shared
identities and verdicts without fitting a model or ranking the played studies.
"""
from __future__ import annotations

import math

from ..nonlinear.passive_resonator import digest, json_copy
from ..optimization import assembly_robustness
from . import assembly_comparison as nominal_view, play_grid, play_grid_variation, study_progress


def _require(ok, reason):
    if not ok:
        raise ValueError('Campagne de jeu incohérente · ' + reason)


def _same(actual, expected, reason):
    _require(digest(actual) == digest(expected), reason)


def _record(minima, point, axis, name, role, margin, unit, endpoints):
    """No pooling between roles, criteria or units. Retain all exact ties."""
    if margin is None:
        return
    _require(type(margin) in (float, int) and math.isfinite(margin) and type(unit) is str and unit
             and role in ('hard', 'observe'), 'marge de jeu')
    scope = endpoints[0]['scenario'] if axis in ('control', 'ratio') else None
    key = axis, name, scope, role, unit
    if key not in minima or margin < minima[key]['margin']:
        minima[key] = dict(axis=axis, id=name, role=role, margin=margin, unit=unit, locations=[])
    if margin == minima[key]['margin']:
        minima[key]['locations'].append(dict(point=point, endpoints=endpoints))


def _result(game, axis, name, role, status):
    """Match the displayed criterion with the authenticated ledger of reasons."""
    _require(role in ('hard', 'observe') and (role != 'hard' or game['mandatory_play']), 'rôle du critère')
    if role == 'observe':
        ledger = game['observations']
    elif status in ('satisfied', 'pass'):
        return
    else:
        ledger = game['violations'] if status in ('fail', 'violated') else game['unresolved']
    _require(any((r['axis'], r['id'], r['role'], r['status']) == (axis, name, role, status) for r in ledger),
             'critère absent du bilan')


def _measures(row, minima):
    """Return the common declarations visible in the study views."""
    sid, game = row['id'], row['game']
    labels, samples = play_grid_variation._windows(game)
    declarations = [game['study_sha256'], game['mandatory_play']]

    def endpoint(p):
        key = p['binding'], p['window']
        definition = labels[key]
        _same([p['scenario'], p['configuration'], p['hz']],
              [definition['scenario'], definition['configuration'], samples[key][1]], 'fenêtre de relation')
        return dict(binding=p['binding'], scenario=p['scenario'], window=p['window'])

    for pitch in game['pitches']:
        binding = pitch['binding']
        _result(game, 'pitch', binding, pitch['role'], pitch['status'])
        declarations.append(['pitch', pitch['target'], pitch['tolerance'],
                             [labels[binding, w['window']] for w in pitch['windows']]])
        statuses = set()
        for w in pitch['windows']:
            _require((w['evidence'] != 'not_acquired') == row['acquired']
                     and (w['hz'] is None) == (w['margin'] is None), 'acquisition ou marge de hauteur')
            if w['margin'] is not None:
                unit = 'cent' if pitch['tolerance']['unit'] == 'cent' else 'Hz'
                _require(w['margin_unit'] == unit and w['status'] == ('pass' if w['margin'] >= 0 else 'fail'),
                         'unité ou verdict local de hauteur')
            else:
                _require(w['status'] == ('unresolved' if row['acquired'] else 'not_evaluated'),
                         'verdict de fenêtre sans fréquence')
            statuses.add(w['status'])
            ref = dict(binding=binding, scenario=pitch['scenario'], window=w['window'])
            _record(minima, sid, 'pitch', binding, pitch['role'], w['margin'], w['margin_unit'], [ref])
        # Match the native priority in register_target.evaluate_criteria.
        # An unavailable window keeps the binding unresolved even if another misses its target.
        if not row['acquired']:
            expected = 'not_evaluated'
        elif 'unresolved' in statuses:
            expected = 'unresolved'
        else:
            expected = 'fail' if 'fail' in statuses else 'pass'
        _require(pitch['status'] == expected
                 and pitch['blocking'] is (pitch['role'] == 'hard' and expected != 'pass'),
                 'verdict de liaison différent de ses fenêtres')
    for key, axis in [('comparisons', 'comparison'), ('repeats', 'repeat')]:
        for item in game[key]:
            _result(game, axis, item['id'], item['role'], item['status'])
            margin = item['margin_cents']
            if margin is not None:
                _require(item['status'] == ('satisfied' if margin >= 0 else 'violated'), 'marge de relation')
            else:
                _require(item['status'] != 'satisfied', 'relation sans marge')
            if axis == 'comparison':
                refs = [endpoint(item[k]) for k in ('from', 'to')]
                definition = [item['target_fraction'], item['target_ratio'], item['tolerance_cents']]
            else:
                refs = [endpoint(p) for p in item['points']]
                definition = [item['register'], item['target_hz'], item['max_spread_cents'], item['basis'],
                              [[p['history'], p['start_step'], p['stop_step']] for p in item['points']]]
            declarations.append([axis, item['id'], item['role'], definition, refs])
            _record(minima, sid, axis, item['id'], item['role'], item['margin_cents'], 'cent', refs)
    for axis, items in [('ratio', game['ratios']), ('control', row['blocking_controls'])]:
        for item in items:
            ref = dict(scenario=item['scenario'], window=item['window'], binding=None)
            if axis == 'ratio':
                _result(game, axis, item['id'], item['role'], item['status'])
                declarations.append([axis, item['id'], item['role'], item['configuration'], item['target_si'], ref])
            # Successful free controls are absent from this view. Only
            # blocking scalar controls are described as such in the output.
            _record(minima, sid, axis, item['id'], item.get('role', 'hard'), item['margin'], item['margin_unit'], [ref])
    return digest(declarations)


def _check_game(row, contexts):
    game = row['game']
    _require(type(row['acquired']) is bool and type(row['blocking_controls']) is list, 'acquisition du point')
    if game is None:
        _require(row['status'] == 'unexamined' and not row['acquired'] and not row['blocking_controls'],
                 'point sans étude')
        return
    context = game['context_sha256']
    _require(nominal_view._hash(context) and context not in contexts and nominal_view._hash(game['study_sha256'])
             and type(game['mandatory_play']) is bool, 'étude ou contexte réutilisé')
    contexts.add(context)
    verdict = 'violated' if game['violations'] else 'unresolved' if game['unresolved'] else 'satisfied'
    status = 'descriptive' if verdict == 'satisfied' and not game['mandatory_play'] else verdict
    _require(row['status'] == status and game['status'] == verdict
             and (row['acquired'] or verdict == 'violated')
             and (verdict != 'satisfied' or game['conforming'] is True and game['program_conforming'] is True)
             and (not row['blocking_controls'] or verdict != 'satisfied'), 'verdict du point')


def _grid(nominal, item, grid, shared):
    stock, key = item['fabrication'], item['id']
    _require(grid['schema'] == 'dcalc.assembly_play_grid.v1' and grid['candidate'] == key
             and grid['plan_sha256'] == stock['plan_sha256']
             and grid['comparison_sha256'] == nominal['comparison_sha256']
             and grid['uncovered'] == nominal['uncovered'] and grid['accessibility'] is None
             and grid['physical_validation'] is False and grid['physiological_guarantee'] is False
             and grid['continuous_robustness_certified'] is False, 'identité ou portée de la grille')
    rows = grid['rows']
    centre, _ = play_grid._inventory(rows, stock)
    points = {r['id']: {k: r[k] for k in ('nominal', 'kind', 'coefficients', 'shifts_mm')} for r in rows}
    _same(points, shared.setdefault('points', points), 'écarts de fabrication différents')
    base = next(r for r in rows if r['nominal'])
    _same([grid['nominal'], grid['nominal_status'], item['status'], item['nominal_play']],
          [centre, base['status'], base['status'], base['game']], 'nominal différent de la comparaison')
    minima, issues = {}, []
    for row in rows:
        # Distinct centres in the same fixed catalogue alternative undergo
        # identical shifts. Overlap at *different* points remains possible.
        identity = row['id'], row['geometry_sha256']
        _require(identity not in shared['stocks'], 'géométrie du même point réutilisée')
        shared['stocks'].add(identity)
        _check_game(row, shared['contexts'])
        game = row['game']
        if game is None:
            continue
        signature = _measures(row, minima)
        _require(signature == shared.setdefault('signature', signature), 'protocoles de jeu différents')
        observed = [o for o in game['observations'] if o['status'] not in ('pass', 'satisfied')]
        if game['violations'] or game['unresolved'] or observed:
            issues.append(dict(point=row['id'], violations=game['violations'], unresolved=game['unresolved'],
                               observations=observed))
    examined = [r['id'] for r in rows if r['game'] is not None]
    pending = [r['id'] for r in rows if r['game'] is None]
    acquired = [r['id'] for r in rows if r['acquired']]
    failures = [r['id'] for r in rows if r['status'] == 'violated']
    unknown = [r['id'] for r in rows if r['game'] and r['game']['unresolved']]
    if failures:
        status = 'violated'
    elif not examined:
        status = 'unexamined'
    elif pending:
        status = 'partial'
    elif unknown:
        status = 'unresolved'
    elif all(r['status'] == 'descriptive' for r in rows):
        status = 'descriptive'
    else:
        _require(all(r['status'] == 'satisfied' and r['acquired'] for r in rows), 'grille sans preuve')
        status = 'satisfied'
    _same([grid[k] for k in ('status', 'examined', 'pending', 'acquired', 'counterexamples', 'unresolved',
                              'witness_on_tested_grid')],
          [status, examined, pending, acquired, failures, unknown, status == 'satisfied'], 'bilan de la grille')
    return dict(id=key, fabrication=stock, nominal_status=base['status'], status=status,
                examined=examined, pending=pending, acquired=acquired, counterexamples=failures, unresolved=unknown,
                point_status={r['id']: r['status'] for r in rows}, issues=issues, tightest_margins=list(minima.values()))


def _compare(nominal, grids):
    items = nominal['candidates']
    _require(nominal['schema'] == 'dcalc.assembly_comparison.v1' and nominal_view._hash(nominal['comparison_sha256'])
             and nominal['physical_validation'] is False and nominal['continuous_robustness_certified'] is False
             and nominal['global_optimum_proven'] is False and type(items) is list and 1 <= len(items) <= 16,
             'comparaison nominale')
    admitted = [i['id'] for i in items if i['fabrication']['passive_status'] == 'satisfied']
    _require(type(grids) is dict and list(grids) == nominal['admitted'] == admitted,
             'une grille par variante admissible, dans l’ordre de fabrication')
    shared = dict(stocks=set(), contexts=set())
    candidates, plans, seen, worst = [], set(), set(), {}
    for item in items:
        key, stock = item['id'], item['fabrication']
        plan = stock['plan_sha256']
        _require(key == stock['id'] and key not in seen and nominal_view._hash(plan) and plan not in plans
                 and nominal_view._hash(stock['manifest_sha256']), 'identité de variante')
        seen.add(key)
        plans.add(plan)
        if key in grids:
            worst[key] = nominal_view._margin(stock, 'worst')
            candidates.append(_grid(nominal, item, grids[key], shared))
        else:
            _require(item['status'] == 'not_admitted' and item['nominal_play'] is None
                     and stock['passive_status'] in ('violated', 'unresolved'), 'variante non admissible')
            candidates.append(dict(id=key, fabrication=stock, status='not_admitted', nominal_status='not_admitted',
                                   examined=[], pending=[], acquired=[], counterexamples=[], unresolved=[],
                                   point_status={}, tightest_margins=[], issues=[]))
    examined = [k for k in admitted if grids[k]['nominal_status'] != 'unexamined']
    witnesses = [k for k in admitted if grids[k]['nominal_status'] == 'satisfied']
    _same([nominal['examined'], nominal['pending'], nominal['witnesses_nominal_play_and_passive_grid'],
           nominal['passive_best']], [examined, [k for k in admitted if k not in examined], witnesses,
                                    assembly_robustness._best(worst)], 'bilan nominal ou meilleur passif')
    return dict(schema='dcalc.assembly_campaign.v1', comparison_sha256=nominal['comparison_sha256'],
                candidates=candidates, admitted=admitted, passive_best=nominal['passive_best'],
                points=shared.get('points', {}), witnesses_nominal_play_and_passive_grid=witnesses,
                witnesses_on_tested_grid=[r['id'] for r in candidates if r['status'] == 'satisfied'],
                uncovered=nominal['uncovered'], physical_validation=False, continuous_robustness_certified=False,
                global_optimum_proven=False, physiological_guarantee=False, accessibility=None)


def compare(nominal, grids):
    """Compare every admitted stock. Keep failures even when some points are pending."""
    try:
        return json_copy(_compare(nominal, grids))
    except (AttributeError, KeyError, TypeError, IndexError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Campagne de jeu incomplète ou incohérente') from exc


_AXIS = dict(pitch='Hauteur', repeat='Tenue', comparison='Intervalle', ratio='Rapport', control='Contrôle bloquant')


def _show_margin(record):
    first, *ties = record['locations']
    refs = ' → '.join('/'.join(filter(None, (p['scenario'], p['binding'], p['window']))) for p in first['endpoints'])
    role = 'obligation' if record['role'] == 'hard' else 'observation'
    unit = 'cents' if record['unit'] == 'cent' else record['unit']
    extra = f' · {1 + len(ties)} occurrences ex æquo' if ties else ''
    return (f"  {_AXIS[record['axis']]} {record['id']} ({role}) · marge {record['margin']:+.7g} {unit} "
            f"· {first['point']} · {refs}{extra}")


def render(value):
    """Summarize verified evidence only. No competition between unlike musical objectives."""
    def names(ids):
        return ', '.join(ids) or 'aucun'

    label = play_grid._LABEL
    lines = ['Campagne de jeu à réglages fixes · grille finie',
             'Meilleure marge passive · ' + names(value['passive_best']),
             'Marges minimales disponibles par critère sur les seuls points examinés. '
             'Repères des fenêtres en ordre scénario / liaison / fenêtre.']
    for sid, point in value['points'].items():
        shifts = [f'{path} {mm:+.9g} mm' for path, mm in point['shifts_mm'].items() if mm]
        lines.append('  ' + sid + ' · ' + (' · '.join(shifts) or 'dimensions nominales'))
    for row in value['candidates']:
        key, stock = row['id'], row['fabrication']
        if row['status'] == 'not_admitted':
            lines.append(f"{key} · non admis au jeu · contrôle passif {label[stock['passive_status']]}")
            for event in stock['counterexamples'] + stock['unresolved']:
                detail = (f"marge {event['margin']:+.9g} {event['margin_unit']}" if event.get('margin') is not None
                          else event.get('reason') or 'indéterminé')
                lines.append(f"  {event['scenario']} · {event['projection']}/{event['criterion'] or 'géométrie'} · {detail}")
            continue
        lines.append(f"{key} · nominal {label[row['nominal_status']]} · grille {label[row['status']]} "
                     f"· {len(row['examined'])}/{len(value['points'])} points examinés")
        if row['pending']:
            lines.append('  Non examinés · ' + names(row['pending']))
        for issue in row['issues']:
            for axis, title in [('violations', 'Échecs'), ('unresolved', 'Inconnues'),
                                ('observations', 'Observations non bloquantes hors cible ou indéterminées')]:
                if issue[axis]:
                    details = dict.fromkeys(map(study_progress._describe, issue[axis]))
                    lines.append(f"  {issue['point']} · {title} · " + ' · '.join(details))
        lines.extend(map(_show_margin, row['tightest_margins']))
    winners = value['witnesses_on_tested_grid']
    missing = [k for k in value['passive_best'] if k not in winners]
    if missing and winners:
        lines.append('En tête sur la grille passive, sans réussite établie sur toute la grille de jeu · ' + names(missing))
    lines.append('Témoins de jeu au nominal avec grille passive respectée · '
                 + names(value['witnesses_nominal_play_and_passive_grid']))
    lines.append('Témoins de jeu sur tous les points de la grille · ' + names(winners))
    lines.extend('Hors du calcul passif initial · ' + item for item in value['uncovered'])
    lines.append('Aucune garantie entre les points, aucune validation physique ou physiologique, '
                 'aucune preuve d’accès au toot.')
    return '\n'.join(lines)
