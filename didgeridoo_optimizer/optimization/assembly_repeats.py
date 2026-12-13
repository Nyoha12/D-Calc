"""Dispersion des fréquences jouées d'un montage sous des contrôles prescrits.

Les fonctions reçoivent le plan et les liaisons recompilés par assembly_play.
Seul read_program vérifie les artefacts. Aucune valeur n'est empruntée à un
autre candidat, aucun seuil de jeu ou de timbre n'est déduit de la dispersion.
"""
from __future__ import annotations

from ..nonlinear import register_target as rt
from . import played_bindings, played_intervals
from .design_contract import identifier, integer, number, target_quantity
from .played_search import LIMITS


def _labels(registers, links):
    if type(registers) is not list or len(registers) != len(links):
        raise ValueError('Un registre par liaison est requis')
    labels = {}
    for item in registers:
        rt.exact(item, {'binding', 'register'}, 'registre')
        key = identifier(item['binding'], 'liaison')
        if key not in links or key in labels:
            raise ValueError('Registre sans liaison ou liaison répétée')
        labels[key] = identifier(item['register'], 'registre')
    return labels


def repeat_declarations(repeats, registers, links):
    """Contrôles du JOB possibles avant le chargement des scénarios."""
    rt.unique(repeats, 'groupes de répétabilité', 64)
    links = played_intervals._index(links)
    labels = _labels(registers, links)
    groups, seen, count = [], set(), 0
    for spec in repeats:
        rt.exact(spec, {'id', 'role', 'max_spread_cents', 'points'}, 'groupe de répétabilité')
        name = spec['id']
        limit = number(spec['max_spread_cents'], 'étendue maximale en cents')
        if limit < 0 or spec['role'] not in ('hard', 'observe'):
            raise ValueError(f'{name} — limite négative ou rôle inconnu')
        if type(spec['points']) is not list or len(spec['points']) < 2:
            raise ValueError('Au moins deux points distincts requis')
        count += len(spec['points'])
        if count > 512:
            raise ValueError('Au plus 512 références aux fenêtres par étude')
        reference = None
        for point in spec['points']:
            rt.exact(point, {'binding', 'window'}, 'point de répétabilité')
            binding = identifier(point['binding'], 'liaison')
            window = identifier(point['window'], 'fenêtre')
            link = links.get(binding)
            if not link or window not in link['windows']:
                raise ValueError(f'{name} — liaison ou fenêtre non déclarée')
            identity = (link['configuration'], labels[binding], target_quantity(link['target'], 'frequency'))
            if reference is None:
                reference = identity
            if reference != identity:
                raise ValueError(f'{name} — montage, registre et hauteur cible communs requis')
        key = frozenset((p['binding'], p['window']) for p in spec['points'])
        if len(key) != len(spec['points']) or key in seen:
            raise ValueError('Point ou groupe de répétabilité répété')
        seen.add(key)
        groups.append(dict(spec, configuration=reference[0], register=reference[1],
                           target_hz=reference[2], max_spread_cents=limit))
    return links, groups


def _group(spec, links, scenarios, windows):
    """Une histoire tient compte des contrôles effectifs jusqu'à la fenêtre."""
    name = spec['id']
    points, tracks, ranges = [], {}, {}
    observation = None
    for point in spec['points']:
        link, window = links[point['binding']], point['window']
        sid = link['scenario']
        if (sid not in scenarios or scenarios[sid]['configuration'] != link['configuration']
                or window not in windows[sid]):
            raise ValueError(f'{name} — scénario, montage ou fenêtre incohérents')
        protocol = scenarios[sid]['template']['observation']
        if not points:
            observation = protocol
        if observation != protocol:
            raise ValueError(f'{name} — protocole commun requis')

        # L'horloge absolue et les contrôles natifs fusionnent les plateaux
        # identiques, même si les noms ou la suite du scénario diffèrent.
        track, start, stop = windows[sid][window]
        history = tracks.setdefault(track, len(tracks) + 1)
        intervals = ranges.setdefault(history, [])
        if any(start < right and left < stop for left, right in intervals):
            raise ValueError(f'{name} — échantillons de jeu réutilisés')
        intervals.append((start, stop))
        points.append(dict(point, history=history, start_step=start, stop_step=stop))

    same_scenario = len({links[p['binding']]['scenario'] for p in points}) == 1
    if same_scenario:
        basis = 'within_trajectory' if len(tracks) == 1 else 'trajectory_control_change'
    else:
        basis = 'shared_history' if len(tracks) == 1 else 'across_controls'
    return dict(id=name, role=spec['role'], configuration=spec['configuration'], register=spec['register'],
                target_hz=spec['target_hz'], max_spread_cents=spec['max_spread_cents'], points=points, basis=basis)


def _compile(repeats, registers, plan, manifest):
    links, groups = repeat_declarations(repeats, registers, manifest['links'])
    rt.unique(plan['scenarios'], 'scénarios', LIMITS['scenarios'], 1)
    scenarios = {s['id']: s for s in plan['scenarios']}
    windows = {sid: played_bindings._windows(s) for sid, s in scenarios.items()} if groups else {}
    return links, [_group(group, links, scenarios, windows) for group in groups]


def validate_repeats(repeats, registers, plan, manifest):
    """Contrôler le périmètre à partir du programme vérifié, avant tout calcul."""
    _compile(repeats, registers, plan, manifest)
    return repeats


def _span(points, limit):
    known = sorted((p for p in points if p['hz'] is not None), key=lambda p: p['hz'])
    if len(known) < 2:
        return dict(observed_count=len(known), observed_spread_cents=None, extremes=None,
                    observed_exceeds_limit=None, margin_cents=None)
    low, high = known[0], known[-1]
    # Même convention inclusive que les intervalles. On applique la borne
    # directement en Hz pour éviter l'arrondi préalable du quotient.
    result = played_intervals._measure(high['hz'], low['hz'], limit)
    extremes = {key: dict(binding=p['binding'], window=p['window']) for key, p in (('low', low), ('high', high))}
    return dict(observed_count=len(known), observed_spread_cents=result['error_cents'],
                extremes=extremes, observed_exceeds_limit=result['status'] == 'violated',
                margin_cents=result['margin_cents'])


def _evaluate(group, links, rows, verified, complete):
    points = [played_intervals._endpoint(p, links[p['binding']], rows, verified) for p in group['points']]
    limit = group['max_spread_cents']
    span = _span(points, limit)
    missing = len(points) - span['observed_count']
    # Un point supplémentaire ne peut réduire l'étendue déjà observée.
    if not complete:
        status, reason = 'unresolved', 'incomplete_candidate'
    elif span['observed_exceeds_limit']:
        status, reason = 'violated', 'observed_spread_exceeds_limit'
    elif missing:
        status, reason = 'unresolved', 'missing_frequency'
    else:
        status, reason = 'satisfied', 'within_limit'
    if missing:
        span['margin_cents'] = None  # La marge finale reste inconnue.

    tracks = {}
    for point in points:
        tracks.setdefault(point['history'], []).append(point)
    histories = []
    for history, members in tracks.items():
        local = _span(members, limit)
        histories.append(dict(history=history, scenarios=list(dict.fromkeys(p['scenario'] for p in members)),
                              point_count=len(members), observed_count=local['observed_count'],
                              observed_spread_cents=local['observed_spread_cents']))
    return dict(group, points=points, histories=histories, status=status, reason=reason,
                missing_count=missing, **span)


def repeat_checker(repeats, registers, plan, manifest, *, mandatory_only=False):
    """Compiler tout le protocole une fois, puis juger un candidat à la fois."""
    links, groups = _compile(repeats, registers, plan, manifest)
    if mandatory_only:
        groups = [g for g in groups if g['role'] == 'hard']

    def check(candidate):
        verified = candidate['verified_scenarios']
        if type(verified) is not list or len({identifier(k, 'scénario') for k in verified}) != len(verified):
            raise ValueError('Liste des scénarios vérifiés ambiguë')
        complete = candidate['units_complete'] is True
        rows = played_intervals._frequencies(candidate, links)
        for (binding, _), row in rows.items():
            target = target_quantity(links[binding]['target'], 'frequency')
            if number(row.get('target_si'), 'cible jouée') != target:
                raise ValueError('Cible de jeu incohérente')
        return [_evaluate(g, links, rows, verified if complete else [], complete) for g in groups]

    return check


def repeat_evidence(repeats, registers, plan, manifest, report):
    """Résumer les points déclarés d'un rapport complet déjà relu par read_program."""
    check = repeat_checker(repeats, registers, plan, manifest)
    if (type(report) is not dict or report.get('ok') is not True or report.get('status') != 'complete'
            or report.get('physical_validation') is not False):
        raise ValueError('Rapport de jeu confirmé requis')
    candidates = report.get('candidates')
    if type(candidates) is not list or not 1 <= len(candidates) <= LIMITS['candidates']:
        raise ValueError('Inventaire des candidats invalide')
    results = []
    for position, candidate in enumerate(candidates, 1):
        cid = integer(candidate['candidate'], position, position, 'numéro du candidat')
        results.append(dict(candidate=cid, groups=check(candidate)))
    return dict(candidates=results, physical_validation=False, independence_established=False)


def render_repeats(result):
    """Détailler les fenêtres et les écarts, sans promettre une répétabilité humaine."""
    states = {'satisfied': 'respecté', 'violated': 'hors limite', 'unresolved': 'indéterminé'}
    bases = {'within_trajectory': 'même trajectoire, contrôles inchangés entre les fenêtres',
             'trajectory_control_change': 'commandes successives sur une trajectoire',
             'shared_history': 'même histoire de contrôle sous plusieurs noms',
             'across_controls': 'plusieurs histoires de contrôle'}
    reasons = {'missing_row': 'ligne absente', 'unverified_scenario': 'scénario non vérifié',
               'frequency_unavailable': 'fréquence indisponible'}
    lines = []
    for candidate in result['candidates']:
        for group in candidate['groups']:
            role = 'obligation' if group['role'] == 'hard' else 'observation'
            lines.append(f"Candidat {candidate['candidate']} · {group['configuration']} · {group['register']} "
                         f"({group['target_hz']} Hz) · {group['id']} ({role}) · {bases[group['basis']]}")
            span = group['observed_spread_cents']
            extent = 'indisponible' if span is None else f'{span} cents'
            if span is not None and group['missing_count']:
                extent = 'au moins ' + extent
            lines.append(f"  {group['observed_count']}/{len(group['points'])} fréquences · étendue {extent} "
                         f"· maximum {group['max_spread_cents']} cents · {states[group['status']]}")
            for point in group['points']:
                value = f"{point['hz']} Hz" if point['hz'] is not None else reasons[point['reason']]
                lines.append(f"  H{point['history']} · {point['scenario']}/{point['binding']}/"
                             f"{point['window']} · {value}")
    if lines:
        lines.append('H désigne une histoire de contrôle dans le groupe. '
                     'L’indépendance des essais et l’accès au registre restent à établir.')
    return '\n'.join(lines)
