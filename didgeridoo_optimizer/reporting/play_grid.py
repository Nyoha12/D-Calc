"""Evaluate prescribed playing studies on the fabrication grid of one stock.

The caller reconstructs the complete point list from the audited stock, binds
each point to its own frozen program and authenticates each study. Only direct
returns are accepted here. No new solve, fit, score or frequency difference.
"""
from __future__ import annotations

from ..geometry.tolerance_scenarios import MAX_FIELDS, MAX_SCENARIOS, MAX_UNCERTAINTIES
from ..nonlinear.passive_resonator import digest, json_copy
from ..optimization.design_contract import identifier, number
from . import assembly_comparison as comparison, study_progress


def _require(ok, reason):
    if not ok:
        raise ValueError('Grille de jeu incohérente · ' + reason)


def _inventory(points, stock):
    """Check all declared axes or corners, irrespective of label or row order."""
    _require(type(points) is list and 1 <= len(points) <= MAX_SCENARIOS, 'liste des écarts')
    names = points[0]['coefficients']
    _require(type(names) is dict and 1 <= len(names) <= MAX_UNCERTAINTIES, 'incertitudes')
    axes = [identifier(k, 'incertitude') for k in names]
    ids, geometries, vectors, paths = set(), set(), set(), set()
    nominal = None
    isolated = joint = 0
    for point in points:
        sid = identifier(point['id'], 'point')
        geometry = point['geometry_sha256']
        _require(sid not in ids and comparison._hash(geometry) and geometry not in geometries,
                 'point ou géométrie absent ou répété')
        ids.add(sid)
        geometries.add(geometry)
        coefficients = point['coefficients']
        _require(type(coefficients) is dict and coefficients.keys() == names.keys(), 'axes différents')
        vector = tuple(number(coefficients[k], 'coefficient') for k in axes)
        _require(vector not in vectors and set(vector) <= {-1, 0, 1}, 'coefficients invalides ou répétés')
        vectors.add(vector)
        active = sum(v != 0 for v in vector)
        kind = 'nominal' if not active else 'isolated' if active == 1 else 'joint'
        _require(point['kind'] == kind and point['nominal'] is (not active), 'nature du point')
        if not active:
            nominal = sid
        elif active == 1:
            isolated += 1
        else:
            _require(active == len(axes), 'coin incomplet')
            joint += 1
        shifts = point['shifts_mm']
        _require(type(shifts) is dict and len(shifts) <= MAX_FIELDS, 'écarts de fabrication')
        for path, mm in shifts.items():
            _require(type(path) is str and path.strip(), 'chemin de cote')
            number(mm, 'écart de fabrication en mm')
            paths.add(path)
        _require(len(paths) <= MAX_FIELDS, 'trop de cotes')

    # With distinct vectors in {-1, 0, 1} these counts imply every sign is
    # present, including all corners when the declared sampling uses them.
    _require(nominal and (isolated or joint) and isolated in (0, 2 * len(axes))
             and joint in (0, 2 ** len(axes)), 'grille tronquée')
    # A linked cut can move several physical fields. Each field follows one
    # complete axis with a constant positive amplitude in mm.
    directions = set()
    for path in paths:
        column = [p['shifts_mm'].get(path, 0) for p in points]
        amplitude = max(map(abs, column))
        _require(amplitude and all(abs(v) in (0, amplitude) for v in column), 'amplitude de cote')
        directions.add(tuple((v > 0) - (v < 0) for v in column))
    _require(directions == {tuple(p['coefficients'][k] for p in points) for k in axes},
             'écarts différents des axes déclarés')
    _require(all(e['scenario'] == nominal for e in stock['nominal_limiting'])
             and all(e['scenario'] in ids for e in stock['worst_limiting']), 'scénarios passifs limitants')
    return nominal, ids


def _evidence(result, obligations):
    protocol, game = comparison._study(result, obligations)
    row, = result['program']['candidates']
    # Preserve the identity of all played controls, including template
    # observations with no named register, even when acquisition was screened.
    fields = ('configuration', 'scenario', 'id', 'window', 'role', 'observable', 'target_si', 'unit_si')
    criteria = [[r[k] for k in fields] for r in row['criteria'] if r['kind'] == 'played']
    signature = digest([protocol, criteria, game['mandatory_play']])
    status = game['status']
    if status == 'satisfied' and not game['mandatory_play']:
        status = 'descriptive'
    # Retain native scalar values of blocking controls (e.g. pressure) in
    # their own units. They never contribute to a new aggregate score.
    bound = {i for binding in row['bindings'] for i in binding['row_indices']}
    controls = [{k: r[k] for k in ('id', 'scenario', 'window', 'observable', 'status', 'value_si', 'unit_si',
                                    'margin', 'margin_unit')}
                for i, r in enumerate(row['criteria']) if r['kind'] == 'played' and r['role'] == 'hard'
                and i not in bound and r['observable'] != 'frequency_ratio' and r['status'] != 'pass']
    return signature, game, status, row['units_complete'], controls


def _evaluate(decision, candidate, points, studies):
    admitted, _ = comparison._grid(decision)
    _require(candidate in admitted, 'variante non admissible')
    stock = next(r for r in decision['candidates'] if r['id'] == candidate)
    nominal, ids = _inventory(points, stock)
    _require(type(studies) is dict and studies.keys() <= ids, 'étude hors grille')
    rows, examined, pending, acquired = [], [], [], []
    contexts = set()
    protocol = None
    for point in points:
        sid = point['id']
        status, game, verified, controls = 'unexamined', None, False, []
        if sid in studies:
            current, game, status, verified, controls = _evidence(studies[sid], decision['obligations'])
            _require(protocol is None or protocol == current, 'protocoles de jeu différents')
            protocol = current
            _require(game['context_sha256'] not in contexts, 'contexte de jeu réutilisé')
            contexts.add(game['context_sha256'])
            examined.append(sid)
            if verified:
                acquired.append(sid)
        else:
            pending.append(sid)
        rows.append(dict(id=sid, nominal=point['nominal'], kind=point['kind'], coefficients=point['coefficients'],
                         shifts_mm=point['shifts_mm'], geometry_sha256=point['geometry_sha256'],
                         status=status, game=game, acquired=verified, blocking_controls=controls))

    failures = [r['id'] for r in rows if r['status'] == 'violated']
    unknown = [r['id'] for r in rows if r['game'] and r['game']['unresolved']]
    if failures:
        verdict = 'violated'
    elif not examined:
        verdict = 'unexamined'
    elif pending:
        verdict = 'partial'
    elif unknown:
        verdict = 'unresolved'
    elif all(r['status'] == 'descriptive' for r in rows):
        verdict = 'descriptive'
    elif all(r['status'] == 'satisfied' and r['acquired'] for r in rows):
        verdict = 'satisfied'
    else:
        verdict = 'unresolved'
    return dict(schema='dcalc.assembly_play_grid.v1', candidate=candidate, status=verdict,
                nominal=nominal, nominal_status=next(r['status'] for r in rows if r['nominal']),
                rows=rows, examined=examined, pending=pending, acquired=acquired,
                counterexamples=failures, unresolved=unknown, witness_on_tested_grid=verdict == 'satisfied',
                comparison_sha256=decision['comparison_sha256'], plan_sha256=stock['plan_sha256'],
                uncovered=decision['uncovered'], physical_validation=False,
                continuous_robustness_certified=False, physiological_guarantee=False, accessibility=None)


def evaluate(decision, candidate, points, studies):
    """Combine the passive decision and a subset of read_study returns in plan order."""
    try:
        return json_copy(_evaluate(decision, candidate, points, studies))
    except (AttributeError, KeyError, TypeError, IndexError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Grille ou étude de jeu incomplète') from exc


_LABEL = dict(comparison._LABEL, partial='partiel', descriptive='observation seule')
_KIND = dict(nominal='nominal', isolated='écart isolé', joint='écarts conjoints')


def _pitches(game):
    for pitch in game['pitches']:
        role = 'obligation' if pitch['role'] == 'hard' else 'observation'
        yield (f"  Hauteur simulée {pitch['configuration']}/{pitch['register']} · scénario {pitch['scenario']} "
               f"· cible {pitch['target_hz']:.8g} Hz ({role}) · critère {_LABEL[pitch['status']]}")
        for point in pitch['windows']:
            hz = f"{point['hz']:.8g} Hz" if point['hz'] is not None else 'fréquence indisponible'
            margin = point['margin']
            shown = f"{margin:+.6g} {point['margin_unit']}" if margin is not None else 'indéterminée'
            yield f"    {point['window']} · {hz} · marge {shown} · verdict local {_LABEL[point['status']]}"


def render(value):
    """French summary of finite observations, with no interpolation or compensation."""
    lines = [f"Jeu à réglages fixes · {value['candidate']} · bilan {_LABEL[value['status']]}",
             f"Nominal {value['nominal']} · {_LABEL[value['nominal_status']]} "
             f"· points examinés {len(value['examined'])}/{len(value['rows'])} "
             f"· acquisitions de jeu {len(value['acquired'])}"]
    for row in value['rows']:
        shifts = [f"{path} {mm:+.9g} mm" for path, mm in row['shifts_mm'].items() if mm]
        lines.append(' · '.join([row['id'], _KIND[row['kind']], _LABEL[row['status']], *shifts]))
        game = row['game']
        if game is None:
            continue
        if not row['acquired']:
            lines.append('  Rejet statique avant acquisition du jeu.')
        if not game['mandatory_play']:
            lines.append('  Aucune obligation de jeu. Les observations seules ne constituent pas un témoin.')
        for control in row['blocking_controls']:
            number_si, margin = control['value_si'], control['margin']
            shown = f"{number_si:.8g} {control['unit_si']}" if number_si is not None else 'indisponible'
            gap = f"{margin:+.6g} {control['margin_unit']}" if margin is not None else 'indéterminée'
            lines.append(f"  Contrôle {control['scenario']}/{control['id']} · {control['window']} "
                         f"· {shown} · marge {gap} · critère {_LABEL[control['status']]}")
        lines.extend(_pitches(game))
        lines.extend(comparison._margins(dict(game, pitches=[])))
        for key, title in [('violations', 'Échecs'), ('unresolved', 'Inconnues'), ('observations', 'Observations')]:
            if game[key]:
                lines.append('  ' + title + ' · ' + ' · '.join(map(study_progress._describe, game[key])))
    for key, title in [('counterexamples', 'Contre-exemples'), ('unresolved', 'Obligations indéterminées'),
                       ('pending', 'Points non examinés')]:
        if value[key]:
            lines.append(title + ' · ' + ', '.join(value[key]))
    lines.extend('Hors du calcul passif initial · ' + name for name in value['uncovered'])
    lines.append('Témoin limité aux points de la grille examinée.' if value['witness_on_tested_grid']
                 else 'Aucun témoin établi pour la grille entière.')
    lines.append('Aucune garantie entre les points, aucune validation physique ou physiologique, '
                 'aucune preuve d’accès au toot.')
    return '\n'.join(lines)
