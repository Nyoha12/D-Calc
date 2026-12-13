"""Prescribed work for one checked comparison and its finite play grids.

No result is read here. File identities, protocol and physical offsets are
checked upstream. A reviewed point contributes no further prescribed work.
Its actual consumption cannot be inferred from its verdict.
"""
from __future__ import annotations

from itertools import islice
import re

from ..geometry.tolerance_scenarios import MAX_SCENARIOS
from ..nonlinear.passive_resonator import digest
from . import campaign_order
from .design_contract import identifier, integer
from .played_search import LIMITS


_QUOTAS = {'fits': 'fits_no_cache', 'trajectories': 'trajectories', 'steps': 'steps'}


def _require(ok, reason):
    if not ok:
        raise ValueError('Budget de campagne incohérent · ' + reason)


def _same(actual, expected, reason):
    # JSON equality distinguishes e.g. one candidate from a boolean flag.
    _require(digest(actual) == digest(expected), reason)


def _scale(one, n):
    return {key: n * count for key, count in one.items()}


def _unit(budget, grids, examined):
    """Check that the nominal declarations prescribe the same single pass."""
    costs, limits = budget['per_candidate'], budget['limits_per_job']
    _require(type(costs) is dict and list(costs) == list(grids), 'ordre ou variantes')
    _require(re.fullmatch('[a-f0-9]{64}', budget['protocol_sha256']), 'empreinte du protocole')
    _require(limits.keys() == LIMITS.keys() and limits['memory_mib'] == LIMITS['memory_mib'], 'plafonds')
    for key, upper in LIMITS.items():
        integer(limits[key], 1, upper, key)
    details = next(iter(costs.values()))['scenario_details']
    _require(type(details) is list and 1 <= len(details) <= limits['scenarios'], 'scénarios de jeu')
    names, configurations = set(), set()
    for part in details:
        names.add(identifier(part['id'], 'scénario'))
        configurations.add(identifier(part['configuration'], 'montage'))
        steps, chunk = part['steps'], part['steps_per_call']
        _require(all(type(v) is int and v > 0 for v in (steps, chunk)), 'pas du scénario')
        calls, last = divmod(steps - 1, chunk)
        _same([part['trajectories'], part['last_call_steps']], [calls + 1, last + 1], 'appels par scénario')
    _require(len(names) == len(details), 'scénario répété')
    one = dict(candidates=1, scenarios=len(details), fits_no_cache=len(configurations),
               trajectories=sum(s['trajectories'] for s in details), steps=sum(s['steps'] for s in details))
    missing = [k for k, counter in _QUOTAS.items() if one[counter] > limits[k]]
    for key, cost in costs.items():
        _same([cost['scenario_details'], cost['limits'], cost['per_candidate'], cost['at_maximum'],
               cost['insufficient_for_one'], cost['insufficient_for_maximum'], cost['full_candidates_by_counts']],
              [details, limits, one, one, missing, missing, int(not missing)], 'programme nominal de ' + key)
    pending = [key for key in grids if key not in examined]
    _same([budget['examined'], budget['pending'], budget['at_maximum'], budget['remaining'],
           budget['insufficient_for_one']],
          [examined, pending, _scale(one, len(grids)), _scale(one, len(pending)),
           {key: missing for key in grids if missing}], 'inventaire ou coûts au nominal')
    return one, missing


def _inventory(key, grid, prepared):
    """Only hard counterexamples in read studies can justify a deferral."""
    identifier(key, 'variante')
    rows, nominal = grid['rows'], grid['nominal']
    _require(grid['schema'] == 'dcalc.assembly_play_grid.v1' and grid['candidate'] == key
             and type(rows) is list and 1 <= len(rows) <= MAX_SCENARIOS, 'grille de ' + key)
    ids, failures, examined, pending = [], [], [], []
    for row in rows:
        point = identifier(row['id'], 'point')
        _require(point not in ids and row['nominal'] is (point == nominal), 'point dupliqué ou nominal différent')
        ids.append(point)
        game = row['game']
        if game is None:
            _require(row['status'] == 'unexamined', 'verdict sans étude')
            pending.append(point)
            continue
        _require(prepared or point == nominal, 'étude hors nominal sans grille vérifiée')
        examined.append(point)
        _require(type(game['mandatory_play']) is bool and type(game['unresolved']) is list, 'étude de jeu')
        hard = game['violations']
        _require(type(hard) is list and all(item['role'] == 'hard'
                 and item['status'] in ('violated', 'fail', 'out_of_domain') for item in hard),
                 'contre-exemple sans obligation en échec')
        if hard:
            failures.append(point)
        status = 'violated' if hard else 'unresolved' if game['unresolved'] else 'satisfied'
        displayed = 'descriptive' if status == 'satisfied' and not game['mandatory_play'] else status
        _require(game['status'] == status and row['status'] == displayed, 'verdict de point')
    _require(nominal in ids and grid['nominal_status'] == rows[ids.index(nominal)]['status'], 'nominal')
    if failures:
        statuses = ('violated',)
    elif not examined:
        statuses = ('unexamined',)
    elif pending:
        statuses = ('partial',)
    else:
        statuses = ('satisfied', 'descriptive', 'unresolved')
    _require(grid['examined'] == examined and grid['pending'] == pending
             and grid['counterexamples'] == failures and grid['status'] in statuses,
             'examens ou contre-exemples de ' + key)
    return [nominal] + [sid for sid in ids if sid != nominal]


def _attempts(attempts, variants, points, limits, one):
    """Count each checked folder once, but hold a pending pair at most once."""
    _require(type(attempts) in (list, tuple) and len(attempts) <= 16 * MAX_SCENARIOS,
             'liste de tentatives ou nombre de dossiers')
    pairs = set()
    charged = dict(points=len(attempts), fits=0, trajectories=0, steps=0)
    for row in attempts:
        _require(type(row) is dict and row.keys() == {'candidate', 'point', 'usage'}, 'tentative')
        key, point, usage = row['candidate'], row['point'], row['usage']
        _require(type(key) is str and key in variants and type(point) is str and point in points,
                 'variante ou point de tentative inconnu')
        _require(variants[key]['prepared'] or variants[key]['nominal'] == point,
                 'tentative hors nominal sans grille vérifiée')
        _require(type(usage) is dict and usage.keys() == {'fits', 'trajectories', 'steps_charged', 'accepted_steps'},
                 'compteurs de tentative')
        for field, prescribed in _QUOTAS.items():
            value = usage['steps_charged' if field == 'steps' else field]
            charged[field] += integer(value, 0, min(one[prescribed], limits[field]), field)
        integer(usage['accepted_steps'], 0, usage['steps_charged'], 'pas acceptés')
        _require(usage['steps_charged'] >= usage['trajectories']
                 and bool(usage['steps_charged']) == bool(usage['trajectories']), 'pas débités et appels')
        pairs.add((key, point))
    return pairs, charged if attempts else None


def _estimate(budget, grids, prepared, policy, strategy, caps, attempts, retry_attempts):
    _require(type(retry_attempts) is bool, 'option de reprise des tentatives')
    _require(policy in ('complete', 'stop_on_violation'), 'politique de poursuite')
    _require(type(grids) is dict and 1 <= len(grids) <= 16, 'une à seize variantes requises')
    _require(not isinstance(prepared, (str, bytes)), 'liste de grilles préparées')
    ready = list(islice(prepared, len(grids) + 1))
    _require(len(set(ready)) == len(ready) and set(ready) <= grids.keys(), 'grille inconnue ou répétée')
    order = None
    reviewed = []
    for key, grid in grids.items():
        current = _inventory(key, grid, key in ready)
        _require(order is None or order == current, 'ordre ou points de fabrication différents')
        order = current
        if grid['nominal'] in grid['examined']:
            reviewed.append(key)
    one, missing = _unit(budget, grids, reviewed)
    queue, variants = [], {}
    for key, grid in grids.items():
        variants[key] = dict(nominal=grid['nominal'], prepared=key in ready,
                             examined=list(grid['examined']), pending=list(grid['pending']),
                             planned_points=[], deferred_points=[], counterexamples=list(grid['counterexamples']))

    attempted, charges = _attempts(attempts, variants, order, budget['limits_per_job'], one)
    for key, item in variants.items():
        pending = [point for point in order if point in item['pending']]
        if policy == 'stop_on_violation' and item['counterexamples']:
            item['deferred_points'] = pending
        if charges:
            item['held_points'] = [] if retry_attempts or item['deferred_points'] else [
                point for point in pending if (key, point) in attempted]

    unresolved = {key for key, grid in grids.items() if any(r['status'] == 'unresolved' for r in grid['rows'])}
    schedule, window = campaign_order.plan(order, variants, unresolved, policy, strategy, caps, one,
                                           attempted=charges)
    for key, point in schedule:
        item = variants[key]
        item['planned_points'].append(point)
        queue.append(dict(candidate=key, point=point,
                          needs_preparation=point != item['nominal'] and not item['prepared']))

    categories = ('planned', 'deferred', 'held') if charges else ('planned', 'deferred')
    for item in variants.values():
        item['at_maximum'] = _scale(one, len(order))
        item['remaining'] = _scale(one, len(item['pending']))
        for label in categories:
            item[label] = _scale(one, len(item[label + '_points']))
        _require(sum(item[k]['candidates'] for k in categories) == len(item['pending']),
                 'répartition des points en attente')
    totals = {k: _scale(one, sum(v[k]['candidates'] for v in variants.values()))
              for k in ('at_maximum', 'remaining', *categories)}
    if window is not None:
        totals['window'] = window
    return dict(totals, policy=policy, protocol_sha256=budget['protocol_sha256'], per_point=one,
                limits_per_job=dict(budget['limits_per_job']),
                insufficient_for_one={key: list(missing) for key in grids if missing},
                per_candidate=variants, queue=queue)


def estimate(nominal_budget, grids, *, prepared=(), policy='complete', order=None, caps=None,
             attempts=(), retry_attempts=False):
    """Plan candidate-point pairs from comparison_budget.estimate and play_grid.evaluate.

    The counter 'candidates' counts frozen programs, one per pair. All nominal
    programs already exist. Other points on unprepared grids are projections.
    Only the optional stop_on_violation policy can defer pending points.
    An explicit order or cumulative caps adds a window over the full queue.
    Every supplied study counts as one prescribed point, regardless of caches.
    Distinct partial runs count separately against caps at their charged cost.
    Each attempt supplies candidate, point and usage from the receipt reader.
    Holds apply only to pending points. Retrying lifts the hold without
    refunding past charges or overriding a stop_on_violation deferral.
    """
    try:
        return _estimate(nominal_budget, grids, prepared, policy, order, caps, attempts, retry_attempts)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Inventaire de campagne incomplet ou incohérent') from exc


def actionable(value):
    """Number of scheduled checks inside the optional cumulative envelope."""
    return value['window']['within']['candidates'] if 'window' in value else len(value['queue'])


def render(value):
    """French summary. Keep the full queue, even beyond an explicit cap."""
    def quantity(count, word):
        return f"{count} {word}" + ('s' if count > 1 else '')

    policy = ('tous les points' if value['policy'] == 'complete'
              else 'report après un échec obligatoire confirmé')
    lines = ['Plan de calcul · ' + policy]
    titles = dict(at_maximum='Ensemble', remaining='Sans dossier relu', planned='Planifiés', deferred='Différés')
    if 'held' in value:
        titles['remaining'] = 'Sans étude complète'
        titles['held'] = 'Suspendus après tentative'
    for label, title in titles.items():
        counts = value[label]
        lines.append(f"{title} · {quantity(counts['candidates'], 'couple')} variante-point "
                     f"· {quantity(counts['scenarios'], 'scénario')} "
                     f"· {quantity(counts['fits_no_cache'], 'ajustement')} sans cache "
                     f"· {quantity(counts['trajectories'], 'appel')} de trajectoire · {counts['steps']} pas")
    for key, item in value['per_candidate'].items():
        scope = 'grille préparée et vérifiée' if item['prepared'] else 'écarts projetés, grille non préparée'
        lines.append(f"{key} · {scope} · {len(item['examined'])}/{item['at_maximum']['candidates']} points relus "
                     f"· {quantity(item['planned']['candidates'], 'planifié')} "
                     f"· {quantity(item['deferred']['candidates'], 'différé')}")
        if item.get('held_points'):
            lines.append(f"{key} · points suspendus · " + ', '.join(item['held_points']))
    limits = value['limits_per_job']
    lines.append(f"Quotas par point · {quantity(limits['fits'], 'ajustement')} "
                 f"· {quantity(limits['trajectories'], 'appel')} de trajectoire · {limits['steps']} pas")
    lines.append(f"Plafonds par point · {limits['seconds']} s · {limits['child_seconds']} s par processus enfant "
                 f"· {limits['memory_mib']} Mio de mémoire · {limits['output_mib']} Mio de sortie")
    labels = dict(fits='ajustements', trajectories='appels de trajectoire', steps='pas')
    for key, missing in value['insufficient_for_one'].items():
        lines.append(key + ' · quotas insuffisants pour un passage sans cache · '
                     + ', '.join(labels[k] for k in missing))
    if 'window' in value:
        lines.extend(campaign_order.render(value['window']))
    if actionable(value):
        first = value['queue'][0]
        action = 'préparer la grille' if first['needs_preparation'] else 'programme disponible'
        lines.append(f"Prochain point · {first['candidate']} / {first['point']} · {action}")
    lines.append('Les coûts prescrits par point ne permettent pas de déduire la consommation réelle.')
    return '\n'.join(lines)
