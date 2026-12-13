"""Ordering of checks on the same finite grid for every admitted candidate.

Only the observed prefix is available. The tail is a projection assuming
no change of evidence class. Rebuild the plan after reading each point.
"""
from __future__ import annotations

from .design_contract import integer


ORDERS = ('interleaved', 'grouped', 'focus')


def pairs(points, pending, failed, unresolved, policy, order):
    """Return all scheduled pairs. Inputs are checked by campaign_budget.

    points starts with the nominal. Dict order is the original stock order.
    Only confirmed hard failures can defer work under stop_on_violation.
    """
    if policy not in ('complete', 'stop_on_violation'):
        raise ValueError('Politique de campagne inconnue')
    if order not in ORDERS:
        raise ValueError('Ordre de campagne inconnu')
    active = [k for k in pending if policy == 'complete' or k not in failed]
    if order == 'interleaved':
        return [(k, p) for p in points for k in active if p in pending[k]]
    if order == 'grouped':
        return [(k, p) for k in active for p in points if p in pending[k]]

    center = points[0]
    queue = [(k, center) for k in active if center in pending[k]]

    def priority(k):
        evidence = 2 if k in failed else 1 if k in unresolved else 0
        # After the nominal round, prefer the shortest remaining grid.
        return evidence, len(pending[k]) - int(center in pending[k])

    # Python's stable sort retains source order on exact ties.
    queue.extend((k, p) for k in sorted(active, key=priority) for p in points[1:] if p in pending[k])
    return queue


_COUNTERS = dict(points='candidates', fits='fits_no_cache', trajectories='trajectories', steps='steps')
_LABELS = dict(interleaved='alterner les variantes', grouped='finir une variante à la fois',
               focus='tour nominal puis priorité aux grilles sans échec ni résultat non résolu')
_UNITS = dict(points='points', fits='ajustements sans cache', trajectories='appels de trajectoire', steps='pas')


def _coverage(variants, prefix):
    """Project coverage only. No verdict is inferred from planned work."""
    added = {k: [] for k in variants}
    for key, point in prefix:
        added[key].append(point)
    return dict(touched=[k for k, item in variants.items() if item['examined'] or added[k]],
                nominals=[k for k, item in variants.items()
                          if item['nominal'] in item['examined'] or item['nominal'] in added[k]],
                finished=[k for k, item in variants.items() if len(added[k]) == len(item['pending'])])


def plan(points, variants, unresolved, policy, order, caps, unit, *, attempted=None):
    """Return a full queue and an optional cumulative budget projection."""
    pending = {k: set(v['pending']) for k, v in variants.items()}
    failed = {k for k, v in variants.items() if v['counterexamples']}
    held = {(key, point) for key, item in variants.items() for point in item.get('held_points', ())}

    def schedule(mode):
        # Rank the original pending grids first. A hold cannot improve the
        # priority of a variant or make it look complete in the projection.
        sequence = pairs(points, pending, failed, unresolved, policy, mode)
        return [pair for pair in sequence if pair not in held]

    if order is None and caps is None:
        return schedule('interleaved'), None
    if caps is not None and (type(caps) is not dict or not caps or caps.keys() - _COUNTERS.keys()):
        raise ValueError('Plafonds de campagne invalides')
    caps = dict(caps or {})
    for name, value in caps.items():
        integer(value, 0, 2**53 - 1, name)
    order = 'interleaved' if order is None else order
    queue = schedule(order)
    examined = sum(len(v['examined']) for v in variants.values())
    # Subtract exact debits before rounding down to additional full points.
    capacity = {k: (limit - (attempted[k] if attempted else 0)) // unit[_COUNTERS[k]]
                for k, limit in caps.items()}
    size = max(0, min([len(queue)] + [n - examined for n in capacity.values()]))

    def cost(n):
        return {key: n * count for key, count in unit.items()}

    comparison = {}
    for mode in ORDERS:
        sequence = queue if mode == order else schedule(mode)
        comparison[mode] = _coverage(variants, sequence[:size])
    window = dict(order=order, caps=caps, examined=cost(examined), within=cost(size),
                  beyond=cost(len(queue) - size), by_order=comparison,
                  already_exceeded=[k for k, n in capacity.items() if n < examined],
                  blocking_next=[k for k, n in capacity.items() if size < len(queue) and n <= examined + size])
    if attempted:
        window['attempted'] = dict(attempted)
    return queue, window


def render(window):
    """Human-readable comparison at the same cumulative cost."""
    def labels(keys):
        return ', '.join(_UNITS[k] for k in keys)

    lines = ['Ordre choisi · ' + _LABELS[window['order']]]
    if window['caps']:
        limits = ', '.join(f"{_UNITS[k]} {n}" for k, n in window['caps'].items())
        lines.append('Plafonds cumulés · ' + limits + ' · études complètes incluses au coût prescrit')
    if 'attempted' in window:
        paid = window['attempted']
        lines.append(f"Tentatives partielles débitées · passages {paid['points']} · ajustements {paid['fits']} "
                     f"· appels de trajectoire {paid['trajectories']} · pas {paid['steps']}")
    n = window['within']
    lines.append(f"Points relus · {window['examined']['candidates']} · supplémentaires prévus · {n['candidates']} "
                 f"· hors enveloppe · {window['beyond']['candidates']}")
    lines.append(f"Travail supplémentaire · ajustements sans cache {n['fits_no_cache']} "
                 f"· appels de trajectoire {n['trajectories']} · pas {n['steps']}")
    if window['already_exceeded']:
        lines.append('Plafonds déjà dépassés · ' + labels(window['already_exceeded']))
    if window['blocking_next']:
        lines.append('Plafonds empêchant un point de plus · ' + labels(window['blocking_next']))
    lines.append('Couverture projetée, dossiers relus inclus. Refaire le bilan après chaque résultat.')
    for mode, counts in window['by_order'].items():
        finished = ', '.join(counts['finished']) or 'aucune'
        lines.append(f"{mode} · variantes abordées {len(counts['touched'])} · nominaux {len(counts['nominals'])} "
                     f"· grilles entièrement examinées · {finished}")
    lines.append('Une grille examinée en entier peut rester non résolue ou comporter un échec.')
    return lines
