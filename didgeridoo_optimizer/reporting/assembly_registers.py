"""Registres *demandés* et hauteurs simulées dans un bilan ASSEMBLY-PLAY relu.

Calcul en mémoire. L'authentification des entrées relève de read_program.
Un nom de registre ne constitue ni une identification modale ni un test d'accès.
"""
from __future__ import annotations

import re

from ..nonlinear import register_target as rt
from ..nonlinear.passive_resonator import digest, json_copy
from ..optimization import played_search as core
from ..optimization.design_contract import identifier, number
from ..pipeline.assembly_play import _encode, _hash


def validate_registers(registers, links):
    """Chaque liaison reçoit exactement un nom. Un même nom peut revenir."""
    remaining = rt.unique(links, 'liaisons', 512)
    if type(registers) is not list or len(registers) != len(remaining):
        raise ValueError('Un registre demandé par liaison est requis')
    for item in registers:
        rt.exact(item, {'binding', 'register'}, 'registre')
        key = identifier(item['binding'], 'liaison')
        identifier(item['register'], 'registre')
        if key not in remaining:
            raise ValueError('Liaison inconnue ou répétée dans les registres')
        remaining.remove(key)
    return registers


def _same(actual, expected, message):
    if digest(actual) != digest(expected):
        raise ValueError(message)


def _controls(scenario):
    """Localiser les fenêtres sur toute la trajectoire, y compris après un palier."""
    template = scenario['template']
    fs = rt.sample_rate(template)
    offsets, cursor = {}, 0
    for p in template['plateaus']:
        offsets[p['id']] = cursor
        cursor += p['steps']
    windows = {}
    for w in template['windows']:
        base = offsets[w['plateau']]
        windows[w['id']] = dict(plateau=w['plateau'], start_s=(base + w['start_step']) / fs,
                                stop_s=(base + w['stop_step']) / fs)
    return dict(configuration=scenario['configuration'], template_sha256=scenario['source']['sha256'],
                sample_rate_hz=fs, plateaus=template['plateaus'], windows=windows,
                band_hz=template['observation']['band_hz'])


def _binding(candidate, link, binding, scenario, indices):
    """Contrôler la ligne native agrégée, puis décrire chaque fenêtre isolément."""
    sid, cid, key = link['scenario'], link['configuration'], link['id']
    template = scenario['template']
    definition = {k: link[k] for k in ('id', 'windows', 'role', 'target', 'tolerance')}
    definition['observable'] = 'played_frequency'
    _same([c for c in template['criteria'] if c['id'] == key], [definition],
          'Définition de hauteur jouée différente')
    rows = [candidate['criteria'][i] for i in indices]
    _same([r['window'] for r in rows], link['windows'], 'Fenêtres de registre différentes')
    acquired = candidate['units_complete']
    observed = {}
    for row in rows:
        hz = row['value_si']
        if hz is not None:
            number(hz, 'fréquence jouée', positive=True)
            if not acquired:
                raise ValueError('Fréquence sans acquisition')
        observed[row['window']] = dict(frequency_hz=hz)

    # Une seule observable déléguée. Les critères de pression, d'activité,
    # les rapports et les autres registres gardent leurs propres verdicts.
    request = dict(criteria=[definition])
    native = rt.evaluate_criteria(request, observed)['criteria']
    expected = core.played_rows(request, native, cid, sid)
    if not acquired:
        for item in expected:
            item.update(status='not_evaluated', reason='scenario_not_acquired')
    _same(rows, expected, 'Lignes de hauteur jouée incohérentes')
    status = expected[0]['status']
    blocking = link['role'] == 'hard' and status != 'pass'
    _same(binding, dict(link, row_indices=indices, verified=acquired, status=status, blocking=blocking),
          'Liaison réattribuée ou verdict différent')

    windows = []
    for i, row in zip(indices, rows, strict=True):
        local = dict(criteria=[dict(definition, windows=[row['window']])])
        single = rt.evaluate_criteria(local, observed)['criteria'][0]
        hz = row['value_si']
        evidence = ('not_acquired' if not acquired else
                    'frequency_unavailable' if hz is None else 'simulated_frequency')
        windows.append(dict(window=row['window'], row_index=i, evidence=evidence, hz=hz,
                            status=single['status'] if acquired else 'not_evaluated',
                            reason=single['reason'] if acquired else row['reason'],
                            error_cents=row['error_cents'], residual_hz=row['residual_si'],
                            margin=row['margin'], margin_unit=row['margin_unit']))
    return dict(binding=key, projection=link['projection'], criterion=link['criterion'],
                scenario=sid, target=link['target'], target_hz=rows[0]['target_si'],
                tolerance=link['tolerance'], role=link['role'], status=status,
                blocking=blocking, windows=windows)


def _candidate(candidate, labels, manifest, scenarios):
    acquired = candidate['units_complete']
    actual = candidate['configurations']
    declared = manifest['configurations']
    if (type(acquired) is not bool or (not actual and acquired)
            or (actual and actual.keys() != declared.keys())):
        raise ValueError('Couverture des montages incohérente')
    _same(candidate['verified_scenarios'], list(scenarios) if acquired else [],
          'Scénarios vérifiés différents des scénarios prescrits')
    if (type(candidate['program_conforming']) is not bool
            or (candidate['program_conforming'] and (not acquired or candidate['conforming'] is not True))):
        raise ValueError('Verdict du programme de jeu incohérent')
    # Un rejet mécanique peut laisser tous les profils absents. Ne jamais
    # utiliser le profil nominal pour décrire une alternative de recherche.
    configs = {cid: dict(geometry=actual.get(cid), projections=spec['projections'],
                         scenarios={}, registers={}) for cid, spec in declared.items()}
    for sid, scenario in scenarios.items():
        configs[scenario['configuration']]['scenarios'][sid] = dict(
            verified=acquired, blocking_rows=[], blocking_criteria={}, unassigned_pitch_rows=[])

    indices = {}
    for i, row in enumerate(candidate['criteria']):
        if row['kind'] != 'played':
            continue
        sid, key = row['scenario'], row['id']
        trace = configs[row['configuration']]['scenarios'][sid]
        if row['role'] == 'hard' and row['status'] != 'pass':
            trace['blocking_rows'].append(i)
            trace['blocking_criteria'][key] = row['status']
        if row['observable'] == 'played_frequency':
            indices.setdefault((sid, key), []).append(i)
    for link, binding in zip(manifest['links'], candidate['bindings'], strict=True):
        cid, sid, key = link['configuration'], link['scenario'], link['id']
        config = configs[cid]
        if sid not in config['scenarios'] or link['projection'] not in config['projections']:
            raise ValueError('Projection ou scénario attribué au mauvais montage')
        point = _binding(candidate, link, binding, scenarios[sid], indices.pop((sid, key)))
        group = config['registers'].setdefault(labels[key], dict(
            bindings=[], blocking_bindings=[], windows=0, simulated_frequencies=0))
        group['bindings'].append(point)
        if point['blocking']:
            group['blocking_bindings'].append(key)
        group['windows'] += len(point['windows'])
        group['simulated_frequencies'] += sum(w['hz'] is not None for w in point['windows'])
    # Une fréquence présente dans le gabarit d'origine n'a pas forcément de
    # liaison. La signaler sans lui attribuer un registre d'après son nom.
    for (sid, _), ids in indices.items():
        config = configs[scenarios[sid]['configuration']]
        config['scenarios'][sid]['unassigned_pitch_rows'].extend(ids)
    return dict(candidate=candidate['candidate'], alternative=candidate['alternative'],
                configurations=configs, program_conforming=candidate['program_conforming'],
                native_status=candidate['status'], errors=candidate['errors'])


def register_evidence(registers, plan, manifest, report):
    """Projeter le plan et manifeste vérifiés et le retour direct de read_program.

    Les indices commencent à zéro dans les critères du candidat. Le contexte
    d'exécution conservé est celui du producteur, qui peut avoir chargé d'autres
    modules que le lecteur. Cette fonction ne lit aucun dossier de preuve.
    """
    try:
        labels = {item['binding']: item['register']
                  for item in validate_registers(registers, manifest['links'])}
        assembly = plan['job']['metadata']['assembly_play_sha256']
        if (report['ok'] is not True or report['status'] != 'complete'
                or report['physical_validation'] is not False or report['mode'] != manifest['mode']
                or assembly != _hash(_encode(manifest)) or plan['kind'] != 'assembly'
                or not re.fullmatch('[0-9a-f]{64}', report['context_sha256'])
                or not 1 <= len(report['candidates']) <= plan['job']['budgets']['candidates']):
            raise ValueError('Programme de jeu non confirmé ou différent')
        if digest({k: v for k, v in plan.items() if k != 'context_sha256'}) != plan['context_sha256']:
            raise ValueError('Plan modifié')
        scenarios = {s['id']: s for s in plan['scenarios']}
        if (len(scenarios) != len(plan['scenarios'])
                or {s['configuration'] for s in scenarios.values()} != manifest['configurations'].keys()):
            raise ValueError('Couverture des scénarios incohérente')
        candidates = []
        for i, candidate in enumerate(report['candidates'], 1):
            _same(candidate['candidate'], i, 'Ordre des candidats différent')
            candidates.append(_candidate(candidate, labels, manifest, scenarios))
        return json_copy(dict(context_sha256=report['context_sha256'], assembly_play_sha256=assembly,
                              scenarios={sid: _controls(s) for sid, s in scenarios.items()},
                              candidates=candidates, accessibility=None, physical_validation=False))
    except (TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Bilan de registres incomplet ou incohérent') from exc


def render_registers(result):
    """Séparer résultat de fenêtre, résultat de liaison et verdict du programme."""
    status = {'pass': 'dans la tolérance', 'fail': 'hors tolérance',
              'unresolved': 'indéterminé', 'not_evaluated': 'non évalué'}
    blocked = dict(status, fail='en échec', unsupported='non pris en charge')
    lines = ['Registres demandés sous contrôles prescrits',
             'Les fréquences simulées ne démontrent ni le registre atteint ni son accessibilité.']
    for sid, control in result['scenarios'].items():
        lines.append(f"Scénario {sid} · {control['configuration']}")
        for p in control['plateaus']:
            lines.append(f"  Palier {p['id']} · {p['pressure_pa']} Pa · résonance des lèvres "
                         f"{p['resonance_hz']} Hz · amortissement {p['damping_ratio']}")
    for candidate in result['candidates']:
        verdict = ('conforme' if candidate['program_conforming'] else
                   'en échec' if candidate['native_status'] == 'violated' else 'conformité non établie')
        lines.append(f"Candidat {candidate['candidate']} · {candidate['alternative']} · programme de jeu {verdict}")
        for cid, config in candidate['configurations'].items():
            lines.append(f"Montage {cid}" + (' · profil indisponible' if config['geometry'] is None else ''))
            for sid, trace in config['scenarios'].items():
                acquired = 'acquisition vérifiée' if trace['verified'] else 'sans acquisition'
                lines.append(f"  {sid} · {acquired}")
                for key, state in trace['blocking_criteria'].items():
                    lines.append(f"    Critère obligatoire {key} · {blocked[state]}")
                if trace['unassigned_pitch_rows']:
                    lines.append('  Hauteur du gabarit sans attribution à un registre')
            if not config['registers']:
                lines.append('  Aucun registre demandé par liaison')
            for name, group in config['registers'].items():
                lines.append(f"  {name} · fenêtres avec fréquence simulée "
                             f"{group['simulated_frequencies']}/{group['windows']}")
                for b in group['bindings']:
                    sid, tol = b['scenario'], b['tolerance']
                    role = 'obligation' if b['role'] == 'hard' else 'observation'
                    note = b['target'].get('note', '')
                    target = (note + ' · ' if note else '') + f"{b['target_hz']:.9g} Hz"
                    lines.append(f"    {b['projection']}/{b['criterion']} → {sid}/{b['binding']} · {role} · "
                                 f"cible {target} ± {tol['value']} {tol['unit']} · liaison {status[b['status']]}")
                    for row in b['windows']:
                        when = result['scenarios'][sid]['windows'][row['window']]
                        detail = status[row['status']]
                        if row['hz'] is not None:
                            detail = f"{row['hz']:.9g} Hz · écart {row['error_cents']:+.9g} cents · {detail}"
                        elif row['evidence'] == 'frequency_unavailable':
                            detail = 'fréquence indisponible'
                        lines.append(f"      {row['window']} · {when['plateau']} · "
                                     f"{when['start_s']:.9g}–{when['stop_s']:.9g} s · {detail}")
    return '\n'.join(lines)
