"""Signed changes across audited builds, at fixed played binding and window.

The caller supplies the rows of one already checked play grid. This diagnostic
does not authenticate studies, compare windows in time or assign verdicts.
"""
from __future__ import annotations

import math

from ..optimization.design_contract import identifier, number, target_quantity


_LABELS = ('configuration', 'register', 'scenario', 'projection', 'criterion', 'binding')
_MISSING = {'unexamined': 'non examiné', 'not_acquired': 'sans acquisition',
            'frequency_unavailable': 'fréquence inconnue'}


def _require(ok, reason):
    if not ok:
        raise ValueError('Variation de hauteur incohérente · ' + reason)


def _hz(value):
    _require(type(value) in (int, float), 'fréquence numérique requise')
    return number(value, 'fréquence en Hz', positive=True)


def _windows(game):
    """Align by native identifiers even if the presentation order changes."""
    pitches = game['pitches']
    _require(type(pitches) is list, 'liste des hauteurs')
    labels, observations = {}, {}
    bindings, acquired = set(), set()
    for pitch in pitches:
        fields = {k: identifier(pitch[k], k) for k in _LABELS}
        binding, role = fields['binding'], pitch['role']
        _require(binding not in bindings and role in ('hard', 'observe'), 'liaison répétée ou rôle inconnu')
        bindings.add(binding)
        target = _hz(pitch['target_hz'])
        _require(target == target_quantity(pitch['target'], 'frequency'), 'cible en Hz')
        windows = pitch['windows']
        _require(type(windows) is list and windows, 'fenêtres manquantes')
        for sample in windows:
            window = identifier(sample['window'], 'fenêtre')
            key = binding, window
            _require(key not in labels, 'fenêtre répétée')
            labels[key] = dict(fields, window=window, role=role, target_hz=target)
            evidence, hz = sample['evidence'], sample['hz']
            if evidence == 'simulated_frequency':
                hz = _hz(hz)
            else:
                _require(evidence in ('not_acquired', 'frequency_unavailable') and hz is None,
                         'fréquence incompatible avec son acquisition')
            acquired.add(evidence != 'not_acquired')
            observations[key] = evidence, hz
    _require(len(acquired) <= 1, 'acquisition contradictoire')
    return labels, observations


def _cents(hz, reference):
    # log1p preserves tiny changes. A log difference avoids a ratio outside
    # the representable range for widely separated positive finite inputs.
    if reference / 2 <= hz <= 2 * reference:
        return 1200 * math.log1p((hz - reference) / reference) / math.log(2)
    return 1200 * (math.log2(hz) - math.log2(reference))


def _extreme(compared, select):
    if not compared:
        return None
    # Use the actual frequencies, before rounding either difference for display.
    point = select(compared, key=lambda p: p['hz'])
    return dict(ids=[p['id'] for p in compared if p['hz'] == point['hz']],
                delta_hz=point['delta_hz'], delta_cents=point['delta_cents'])


def _variation(key, fields, games, nominal):
    absent = 'unexamined', None
    nominal_evidence, reference = games[nominal].get(key, absent)
    points, compared = [], []
    for sid, game in games.items():
        evidence, hz = game.get(key, absent)
        point = dict(id=sid, nominal=sid == nominal, evidence=evidence, hz=hz,
                     delta_hz=None, delta_cents=None)
        if sid != nominal and reference is not None and hz is not None:
            point.update(delta_hz=hz - reference, delta_cents=_cents(hz, reference))
            compared.append(point)
        points.append(point)
    return dict(fields, nominal_evidence=nominal_evidence, nominal_hz=reference,
                points=points, compared=len(compared),
                minimum=_extreme(compared, min), maximum=_extreme(compared, max))


def analyze(rows):
    """Return nominal ID, total, examined and pending IDs, and per-window tables.

    Each table retains the requested labels, target_hz and nominal_hz. Only
    non-nominal points with both frequencies contribute to compared, minimum
    and maximum. Missing deltas and empty extrema are null, never zero. All
    ties retain their manufacturing point IDs in grid order.
    """
    try:
        _require(type(rows) is list and rows, 'grille vide')
        games, examined, pending = {}, [], []
        nominal = labels = None
        for row in rows:
            sid = identifier(row['id'], 'point de fabrication')
            _require(sid not in games and type(row['nominal']) is bool, 'point répété ou indication du nominal')
            if row['nominal']:
                _require(nominal is None, 'plusieurs points nominaux')
                nominal = sid
            if row['game'] is None:
                pending.append(sid)
                games[sid] = {}
                continue
            examined.append(sid)
            current, games[sid] = _windows(row['game'])
            _require(labels is None or current == labels, 'liaisons, cibles ou fenêtres différentes')
            if labels is None or row['nominal']:
                labels = current
        _require(nominal is not None, 'point nominal absent de la grille')
        windows = [_variation(key, fields, games, nominal) for key, fields in (labels or {}).items()]
        return dict(nominal=nominal, total=len(rows), examined=examined, pending=pending, windows=windows)
    except (AttributeError, KeyError, TypeError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Données de variation de hauteur incomplètes ou incohérentes') from exc


def render(value):
    """Describe finite-grid shifts separately from targets and temporal spread."""
    total, nominal = value['total'], value['nominal']
    lines = [f"Hauteurs simulées · {len(value['examined'])}/{total} points de fabrication examinés",
             f"Référence nominale {nominal} · mêmes liaisons et fenêtres de jeu"]
    if value['pending']:
        lines.append('Points non examinés · ' + ', '.join(value['pending']))
    if not value['windows']:
        lines.append('Aucune fenêtre de hauteur à comparer.')
    for table in value['windows']:
        role = 'obligation' if table['role'] == 'hard' else 'observation'
        lines.append(f"Montage {table['configuration']} · registre {table['register']} · scénario {table['scenario']} "
                     f"· liaison {table['binding']} · fenêtre {table['window']} · {role}")
        hz = table['nominal_hz']
        ref = f'{hz:.9g} Hz' if hz is not None else _MISSING[table['nominal_evidence']]
        coverage = (f"{table['compared']}/{total - 1} points hors nominal comparés"
                    if total > 1 else 'aucun point hors nominal')
        lines.append(f"  Cible {table['target_hz']:.9g} Hz · nominal {ref} · {coverage}")
        for evidence in ('not_acquired', 'frequency_unavailable'):
            ids = [p['id'] for p in table['points'] if not p['nominal'] and p['evidence'] == evidence]
            if ids:
                lines.append('  ' + _MISSING[evidence].capitalize() + ' · ' + ', '.join(ids))
        if not table['compared']:
            lines.append('  Aucun écart au nominal calculable.')
            continue
        for key, title in [('minimum', 'minimal'), ('maximum', 'maximal')]:
            bound = table[key]
            lines.append(f"  Écart {title} au nominal · {bound['delta_hz']:+.9g} Hz · "
                         f"{bound['delta_cents']:+.9g} cents · " + ', '.join(bound['ids']))
    lines.append('Ces écarts entre points de fabrication ne décrivent pas la dispersion au cours de la tenue.')
    return '\n'.join(lines)
