"""Intervalles dirigés entre montages d'un seul candidat relu par assembly_performance."""
from __future__ import annotations

import math

from .design_contract import identifier, integer, number, obj


def _index(links):
    if type(links) is not list:
        raise ValueError('Liste de liaisons requise')
    by_id, scenarios, occupied = {}, {}, set()
    for link in links:
        if type(link) is not dict or link.get('role') not in ('hard', 'observe'):
            raise ValueError('Liaison attendue')
        name, config, scenario = (identifier(link.get(k), k) for k in ('id', 'configuration', 'scenario'))
        if name in by_id or scenarios.setdefault(scenario, config) != config:
            raise ValueError('Liaison ou montage du scénario ambigu')
        windows = link.get('windows')
        if type(windows) is not list or not windows:
            raise ValueError('Fenêtres de liaison requises')
        for window in windows:
            key = scenario, identifier(window, 'fenêtre')
            if key in occupied:
                raise ValueError('Fenêtre réutilisée par plusieurs liaisons')
            occupied.add(key)
        by_id[name] = link
    return by_id


def validate_intervals(specs, links):
    """Contrôler la déclaration sans déplacer une fenêtre ni transformer les rôles."""
    index = _index(links)
    if type(specs) is not list or len(specs) > 64:
        raise ValueError('Liste de 0 à 64 comparaisons requise')
    names, pairs = set(), set()
    fields = {'id', 'from', 'to', 'ratio', 'tolerance_cents', 'role'}
    for spec in specs:
        obj(spec, fields, 'comparaison', fields)
        name = identifier(spec['id'], 'comparaison')
        if spec['role'] not in ('observe', 'hard') or name in names:
            raise ValueError('Rôle invalide ou identifiant de comparaison répété')
        names.add(name)
        pair = []
        for side in ('from', 'to'):
            point = obj(spec[side], {'binding', 'window'}, side, {'binding', 'window'})
            key = identifier(point['binding'], 'liaison')
            window = identifier(point['window'], 'fenêtre')
            if key not in index or window not in index[key]['windows']:
                raise ValueError('Liaison ou fenêtre non déclarée')
            pair.append((key, window))
        if index[pair[0][0]]['configuration'] == index[pair[1][0]]['configuration'] or tuple(pair) in pairs:
            raise ValueError('Montages identiques ou intervalle dirigé répété')
        pairs.add(tuple(pair))
        if type(spec['ratio']) is not list or len(spec['ratio']) != 2:
            raise ValueError('Rapport attendu sous forme [numérateur, dénominateur]')
        for n in spec['ratio']:
            integer(n, 1, 10**100, 'terme du rapport')
        if number(spec['tolerance_cents'], 'tolérance en cents') < 0:
            raise ValueError('Tolérance négative')
    return specs


def _frequencies(candidate, index):
    """L'identité inclut le scénario car les autres gabarits peuvent réutiliser un nom."""
    rows = {}
    criteria = candidate.get('criteria', [])
    if type(criteria) is not list or any(type(r) is not dict for r in criteria):
        raise ValueError('Lignes natives attendues')
    for row in criteria:
        if row.get('kind') != 'played':
            continue
        key = identifier(row.get('id'), 'critère joué')
        link = index.get(key)
        if not link or row.get('scenario') != link['scenario']:
            continue
        window = identifier(row.get('window'), 'fenêtre')
        if window not in link['windows'] or (key, window) in rows:
            raise ValueError('Fenêtre inattendue ou ligne jouée répétée')
        if (row.get('configuration') != link['configuration'] or row.get('observable') != 'played_frequency'
                or row.get('unit_si') != 'Hz' or row.get('role') != link['role']):
            raise ValueError('La ligne ne correspond pas à la fréquence jouée de la liaison')
        if 'candidate' in row and (type(row['candidate']) is not int or row['candidate'] != candidate['candidate']):
            raise ValueError('Candidats mélangés')
        rows[key, window] = row
    return rows


def _acquired(row, link, rows):
    if row.get('value_si') is None:
        return False
    if row.get('status') in ('pass', 'fail'):
        return True
    # Une autre fenêtre de la même exigence peut rendre le statut agrégé
    # indéterminé. Ne libérer la valeur locale que dans ce cas natif précis.
    return (row.get('status') == 'unresolved'
            and row.get('reason') == 'requested_observable_unavailable'
            and any((link['id'], w) in rows and rows[link['id'], w].get('value_si') is None
                    for w in link['windows']))


def _endpoint(point, link, rows, verified):
    row = rows.get((point['binding'], point['window']))
    info = dict(point, configuration=link['configuration'], scenario=link['scenario'],
                status=row.get('status') if row else None, hz=None, reason=None)
    if not row:
        info['reason'] = 'missing_row'
    elif link['scenario'] not in verified:
        info['reason'] = 'unverified_scenario'
    elif not _acquired(row, link, rows):
        info['reason'] = 'frequency_unavailable'
    else:
        info['hz'] = number(row['value_si'], 'fréquence jouée', positive=True)
    return info


def _cents(value, reference):
    if reference / 2 < value < reference * 2:
        return 1200 * math.log1p((value - reference) / reference) / math.log(2)
    quotient = value / reference
    if 0 < quotient < math.inf:
        return 1200 * math.log2(quotient)
    return 1200 * (math.log2(value) - math.log2(reference))


def _measure(ratio, target, tolerance):
    # Même convention que tools.position_intervals. La décision appartient
    # aux bornes inclusives avant logarithme, sans epsilon ni repli à l'octave.
    low = target * 2**(-tolerance / 1200)
    try:
        high = target * 2**(tolerance / 1200)
    except OverflowError:
        high = math.inf
    inside = low <= ratio <= high
    error = _cents(ratio, target)
    margin = tolerance - abs(error)
    if ratio != target:
        if ratio == (low if ratio < target else high):
            error, margin = math.copysign(tolerance, error), 0.
        elif margin == 0 or (margin > 0) != inside:
            margin = _cents(ratio, low) if ratio < target else _cents(high, ratio)
    return dict(status='satisfied' if inside else 'violated',
                reason='within_tolerance' if inside else 'outside_tolerance',
                ratio=ratio, error_cents=error, margin_cents=margin)


def compare_intervals(specs, links, candidate):
    """Comparer après relecture native. Ne jamais modifier le verdict ni le classement."""
    validate_intervals(specs, links)
    index = {link['id']: link for link in links}
    if type(candidate) is not dict:
        raise ValueError('Un seul candidat relu requis')
    cid = integer(candidate.get('candidate'), 1, 16, 'candidat')
    verified = candidate.get('verified_scenarios', [])
    if type(verified) is not list or len({identifier(k, 'scénario') for k in verified}) != len(verified):
        raise ValueError('Liste des scénarios vérifiés ambiguë')
    rows = _frequencies(candidate, index)
    results = []
    for spec in specs:
        points = {k: _endpoint(spec[k], index[spec[k]['binding']], rows, verified) for k in ('from', 'to')}
        target = spec['ratio'][0] / spec['ratio'][1]
        tolerance = spec['tolerance_cents']
        result = dict(points, candidate=cid, id=spec['id'], role=spec['role'], target_ratio=target,
                      target_fraction=list(spec['ratio']), tolerance_cents=tolerance,
                      status='unresolved', reason='endpoint_not_established',
                      ratio=None, error_cents=None, margin_cents=None)
        if points['from']['hz'] is not None and points['to']['hz'] is not None:
            if candidate.get('units_complete') is not True:
                result['reason'] = 'incomplete_candidate'
            else:
                ratio = number(points['to']['hz'] / points['from']['hz'], 'rapport joué', positive=True)
                result.update(_measure(ratio, target, tolerance))
        results.append(result)
    return results


def render_intervals(rows):
    """Détailler l'orientation et l'écart sans conclure à l'accès à un registre."""
    states = {'satisfied': 'respecté', 'violated': 'hors tolérance', 'unresolved': 'indéterminé'}
    missing = {'missing_row': 'ligne absente', 'unverified_scenario': 'scénario non vérifié',
               'frequency_unavailable': 'fréquence indisponible'}

    def point(p):
        value = f"{p['hz']} Hz" if p['hz'] is not None else missing[p['reason']]
        return f"{p['configuration']} ({p['scenario']}/{p['binding']}/{p['window']}, {value})"

    lines = []
    for row in rows:
        role = 'obligatoire' if row['role'] == 'hard' else 'observation'
        num, den = row['target_fraction']
        line = (f"Candidat {row['candidate']} · {row['id']} ({role}) · {point(row['from'])} → {point(row['to'])}"
                f" · cible {num}/{den} ± {row['tolerance_cents']} cents · {states[row['status']]}")
        if row['ratio'] is not None:
            line += f" · rapport {row['ratio']} · écart {row['error_cents']:+} cents"
        elif row['reason'] == 'incomplete_candidate':
            line += ' · candidat incomplet'
        lines.append(line)
    return '\n'.join(lines)
