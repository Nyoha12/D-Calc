"""Contrast observations of a finite, confirmed assembly tolerance audit.

The caller supplies the native plan checked against the selected assembly and
runs the reader inside a bounded process. No profile, spectrum or played trial
is generated here. The native reader checks saved passive values against the
request, without independently solving for those values a second time.
"""
from __future__ import annotations

import json
import math

from . import tolerance_audit as native
from .regime_reference import read_json_source


_RESOLVED = ('satisfied', 'violated')
_FLAGS = ('status', 'execution_complete', 'sampled_hard_conforming',
          'request_fully_covered', 'counterexample_found')


def _check_passive(read, number, obs):
    # A marginal error alone cannot link a frequency to its requested mode.
    # Require the saved peak lists behind each *used* passive observation.
    request = obs['effective_request']
    resolved = [(spec, row) for spec, row in zip(request['criteria'], obs['criteria'], strict=True)
                if spec['observable'] in ('resonance_frequency', 'resonance_ratio')
                and row['status'] in _RESOLVED]
    if not resolved:
        return

    from ..pipeline.assembly_path import track_modes

    recorded = obs['acoustics']
    levels = recorded['refinement_levels']
    if len(levels) != 2:
        raise ValueError('Deux raffinements passifs sont requis')
    grid = request['spectrum']
    modes = {m['id']: m for m in request['modes']}
    initial = recorded['peaks']
    series = []
    for i in range(3):
        trace = read(f'spectrum_{number:04d}_{i + 1}.json')
        expected = dict(step_hz=grid['final_step_hz' if i else 'step_hz'],
                        h_cm=grid['h_cm'] / 2 if i == 2 else grid['h_cm'],
                        subdivision_uniform=i == 2, peaks=levels[i-1]['peaks'] if i else initial)
        if i:
            for key in ('mesh_sha256', 'segment_count'):
                expected[key] = levels[i-1][key]
        if native.fingerprint({k: trace[k] for k in expected}) != native.fingerprint(expected):
            raise ValueError('Acquisition passive différente de la projection')
        assigned = track_modes(trace['peaks'], modes, initial if i else None)
        if i and native.fingerprint(assigned) != native.fingerprint(levels[i-1]['selected_modes']):
            raise ValueError('Affectation de pic incohérente')
        series.append(assigned)
    for spec, row in resolved:
        names = ('mode',) if spec['observable'] == 'resonance_frequency' else ('numerator', 'denominator')
        values = []
        for name in names:
            key = spec[name]
            final = series[-1][key]
            if (any(s[key]['status'] != 'resolved' for s in series)
                    or native.fingerprint(final) != native.fingerprint(recorded['selected_modes'][key])):
                raise ValueError('Mode passif absent ou réattribué')
            values.append(final['peak']['frequency_hz'])
        if row['value_si'] != (values[0] if len(values) == 1 else values[0] / values[1]):
            raise ValueError('Valeur passive différente des pics retenus')


def _components(read, plan):
    # Exposed spans omit fully overlapped tubes. Use the nominal inventory
    # already bound to the preflight, including tubes, excluding spare bells.
    nominal = next(s['id'] for s in plan['parsed']['scenarios'] if s['nominal'])
    configurations = {p['id']: p['configuration'] for p in plan['native_request']['projections']}
    mounted = {}
    for g in plan['geometry']:
        if g['scenario'] != nominal:
            continue
        pid = g['projection']
        profile = read(native.profile_name(nominal, pid))
        if native.fingerprint(profile) != g['profile_sha256']:
            raise ValueError('Profil nominal différent du plan')
        mounted[configurations[pid]] = profile['metadata']['component_ids']
    return mounted


def _check_observations(read, plan, observations):
    # The producer numbers spectra in scenario-major, then projection order.
    projections = plan['native_request']['projections']
    expected = ((s, p) for s in plan['parsed']['scenarios'] for p in projections)
    for i, (obs, (s, p)) in enumerate(zip(observations, expected, strict=True), 1):
        if (obs['scenario'] != s['id'] or obs['projection'] != p['id']
                or native.fingerprint(obs['coefficients']) != native.fingerprint(s['coefficients'])
                or native.fingerprint(obs['effective_request']) != native.fingerprint(p['request'])):
            raise ValueError('Observation différente du scénario ou de la projection prévue')
        _check_passive(read, i, obs)


def _verified(output, plan):
    out = native.safe_path(output)
    if plan['job']['input']['kind'] != 'assembly':
        raise ValueError('Un plan d’assemblage est requis')
    execution = native.read_execution(out)
    if (execution.get('ok') is not True or execution.get('closure_confirmed') is not True
            or execution.get('execution_complete') is not True
            or any(execution['child'][key] is not True for key in ('created', 'collected', 'pipes_closed'))):
        raise ValueError('Audit incomplet ou sans clôture confirmée')

    # Use the same identity as the native worker. Parent/worker imports can
    # differ, while every input hash, field, model, assignment and budget binds.
    identity = native.fingerprint(native.identity_plan(plan))
    manifest, source = read_json_source(out / 'manifest.json')
    if source['sha256'] != execution['manifest_sha256']:
        raise ValueError('Manifeste différent de la clôture')

    def read(name):
        value, info = read_json_source(out / name)
        if info['sha256'] != manifest[name]:
            raise ValueError('Artefact modifié pendant la lecture de ' + name)
        return value

    if native.fingerprint(native.identity_plan(read('plan.json'))) != identity:
        raise ValueError('Le dossier provient d’un autre plan de fabrication')
    result = native.read_result(out)
    if any(result.get(key) is not True for key in
           ('ok', 'artifacts_verified', 'semantic_verified', 'execution_complete')):
        raise ValueError('Audit dimensionnel non confirmé')

    # Pin the actual observations read back by the native semantic verifier,
    # including JSON types (a numeric 1 must not replace a boolean).
    stored = read('result.json')
    if (native.fingerprint(native.identity_plan(stored['plan'])) != identity
            or native.fingerprint(result['plan']) != native.fingerprint(stored['plan'])
            or native.fingerprint(result['observations']) != native.fingerprint(stored['observations'])):
        raise ValueError('Observations ou plan du producteur différents')
    components = _components(read, plan)
    _check_observations(read, plan, result['observations'])
    flags = {key: result[key] for key in _FLAGS}
    if (native.fingerprint(flags) != native.fingerprint({k: execution[k] for k in _FLAGS})
            or native.fingerprint(result['execution']) != native.fingerprint(execution)
            or native.fingerprint(native.read_execution(out)) != native.fingerprint(execution)):
        raise ValueError('Verdict ou clôture de l’audit incohérent')
    return result, dict(flags, plan_sha256=identity, manifest_sha256=source['sha256']), components


def _grid(parsed):
    axes = {u['id']: dict(u, minus=[], plus=[]) for u in parsed['uncertainties']}
    scenarios = []
    for s in parsed['scenarios']:
        changes = []
        for key, axis in axes.items():
            coefficient = s['coefficients'][key]
            if coefficient:
                # Exact decimal stock shifts can exceed float precision.
                # A nonzero request must never be shown as an exact zero.
                shift = coefficient * axis['delta_si']
                changes.append(dict(uncertainty=key, coefficient=coefficient, shift_m=shift or None))
        if s['nominal']:
            kind = 'nominal'
        elif len(changes) == 1:
            kind = 'isolated'
            change = changes[0]
            direction = 'plus' if change['coefficient'] > 0 else 'minus'
            axes[change['uncertainty']][direction].append(s['id'])
        else:
            kind = 'joint'
        scenarios.append(dict(id=s['id'], kind=kind, changes=changes))
    return list(axes.values()), scenarios


def _difference(value, nominal):
    delta = value - nominal
    if not math.isfinite(delta):
        raise ValueError('Écart au nominal non représentable')
    return delta


def _criterion(definition, samples, nominal, axes):
    # A numerical estimate may coexist with an unresolved or out-of-domain
    # status. Retain the observation, exclude it from contrasts and extrema.
    observations = []
    reference = samples[nominal]
    for sid, row in samples.items():
        delta = margin_delta = None
        if sid != nominal and row['status'] in _RESOLVED and reference['status'] in _RESOLVED:
            if (row['unit_si'], row['margin_unit']) != (reference['unit_si'], reference['margin_unit']):
                raise ValueError('Unités différentes entre scénario et nominal')
            delta = _difference(row['value_si'], reference['value_si'])
            margin_delta = _difference(row['margin'], reference['margin'])
        observations.append(dict(scenario=sid, status=row['status'], reason=row.get('reason'),
                                 value_si=row['value_si'], unit_si=row['unit_si'],
                                 margin=row['margin'], margin_unit=row['margin_unit'],
                                 convergence_estimate=row.get('convergence_estimate'),
                                 delta_si=delta, delta_margin=margin_delta))

    resolved = [o for o in observations if o['status'] in _RESOLVED]
    comparable = [o for o in resolved if o['delta_si'] is not None]
    worst = min(resolved, key=lambda o: o['margin'], default=None)
    largest = max(comparable, key=lambda o: abs(o['delta_si']), default=None)
    # Each axis moves its entire field group. No joint point contributes to
    # these maxima, even when one of the moved pieces is hidden or unmounted.
    isolated = {axis['id']: max((o for o in comparable if o['scenario'] in axis['minus'] + axis['plus']),
                                key=lambda o: abs(o['delta_si']), default=None)
                for axis in axes}
    return dict(id=definition['id'], role=definition['role'], observable=definition['observable'],
                request=definition, observations=observations, resolved_count=len(resolved),
                worst_margin=worst, largest_change=largest, largest_isolated_changes=isolated)


def _summarize(result, flags, components):
    plan = result['plan']
    axes, scenarios = _grid(plan['parsed'])
    nominal = next(s['id'] for s in scenarios if s['kind'] == 'nominal')
    pairs = {(o['scenario'], o['projection']): o for o in result['observations']}
    expected = {(g['scenario'], g['projection']): g for g in plan['geometry']}
    projections = []
    configurations = {}
    for cid, pieces in components.items():
        fields = {a['id']: [path for path in a['fields'] if path.split('.')[1] in pieces] for a in axes}
        configurations[cid] = dict(id=cid, component_ids=pieces, mounted_fields=fields,
                                    projections=[], counterexamples=[], unresolved=[])
    for p in plan['native_request']['projections']:
        pid, cid = p['id'], p['configuration']
        config = configurations[cid]
        config['projections'].append(pid)
        geometry = []
        rows = {}
        for scenario in scenarios:
            sid = scenario['id']
            obs = pairs[sid, pid]
            planned = expected[sid, pid]
            issue = planned['issue']
            status = obs['geometry_status']
            reason = issue['reason'] if issue else obs['reason']
            metadata = obs['geometry'] if status == 'valid' else {}
            geometry.append(dict(scenario=sid, status=status, reason=reason,
                                 deployed_length_m=metadata.get('deployed_length_m'),
                                 profile_sha256=metadata.get('profile_sha256')))
            if status != 'valid':
                group = 'counterexamples' if status == 'geometry_violated' else 'unresolved'
                config[group].append(dict(projection=pid, scenario=sid, kind='geometry', criterion=None))
            rows[sid] = obs['criteria']
            for row in rows[sid]:
                if row['role'] == 'hard' and row['status'] != 'satisfied':
                    group = 'counterexamples' if row['status'] == 'violated' else 'unresolved'
                    config[group].append(dict(projection=pid, scenario=sid, kind='criterion', criterion=row['id']))
        criteria = [_criterion(c, {sid: items[i] for sid, items in rows.items()}, nominal, axes)
                    for i, c in enumerate(p['request']['criteria'])]
        projections.append(dict(id=pid, configuration=cid, geometry=geometry, criteria=criteria))
    return dict(schema='dcalc.assembly_sensitivity.v1', ok=True, **flags,
                continuous_robustness_certified=False, physical_validation=False,
                coverage=plan['job']['coverage'], uncovered=plan['uncovered'],
                nominal=nominal, uncertainties=axes, scenarios=scenarios,
                configurations=list(configurations.values()), projections=projections)


def read_sensitivity(output, plan):
    """Read the native result against a freshly prepared plan. Never run a job."""
    try:
        return _summarize(*_verified(output, plan))
    except (OSError, KeyError, TypeError, IndexError, AttributeError,
            ArithmeticError, StopIteration, RecursionError) as exc:
        raise ValueError('Audit de fabrication incohérent ou incomplet') from exc


_STATUS = {
    'satisfied': 'respecté', 'violated': 'en échec', 'unsupported': 'non pris en charge',
    'unresolved': 'indéterminé', 'out_of_domain': 'hors domaine',
    'counterexample': 'contre-exemple trouvé', 'sampled_conforming': 'obligations respectées sur la grille',
}


def _reading(o):
    text = _STATUS[o['status']]
    if o['status'] in _RESOLVED:
        text += f" · {o['value_si']:.9g} {o['unit_si']} · marge {o['margin']:+.9g} {o['margin_unit']}"
        if o['delta_si'] is not None:
            text += (f" · écart {o['delta_si']:+.9g} {o['unit_si']}"
                     f" · variation de marge {o['delta_margin']:+.9g} {o['margin_unit']}")
    elif o['reason']:
        text += ' · ' + str(o['reason'])
    return text


def render_sensitivity(result):
    """Render a fresh read_sensitivity result, without further file access."""
    if result.get('ok') is not True:
        raise ValueError('Audit de fabrication non confirmé')
    lines = [
        f"Fabrication · {_STATUS[result['status']]} · référence « {result['nominal']} »",
        'Écarts au nominal sur les seuls scénarios calculés. Aucune garantie entre les points.',
        'Les résonances passives ne démontrent ni le jeu, ni l’accès aux toots, ni la validation physique.',
        'Les variations conjointes restent collectives. Chaque groupe déplace ensemble tous ses champs.',
    ]
    lines.extend('Portée non couverte · ' + item for item in result['uncovered'])
    for axis in result['uncertainties']:
        lines.append(f"Groupe {axis['id']} · ±{axis['delta']['value']} {axis['delta']['unit']} · "
                     f"{', '.join(axis['fields'])} · origine {json.dumps(axis['origin'], ensure_ascii=False)}")
        for key, label in (('minus', 'négatif'), ('plus', 'positif')):
            if not axis[key]:
                lines.append(f"  Aucun écart isolé {label} prescrit")
    for s in result['scenarios']:
        if s['kind'] == 'nominal':
            continue
        shifts = ', '.join(f"{c['uncertainty']} {c['shift_m']:+.9g} m" if c['shift_m'] is not None
                           else f"{c['uncertainty']} × {c['coefficient']:+.9g}" for c in s['changes'])
        lines.append(f"{s['id']} · {'isolé' if s['kind'] == 'isolated' else 'conjoint'} · {shifts}")
    group_fields = {a['id']: a['fields'] for a in result['uncertainties']}
    for c in result['configurations']:
        lines.append(f"Pièces montées pour {c['id']} · {', '.join(c['component_ids'])}")
        for key, fields in c['mounted_fields'].items():
            if not fields:
                lines.append(f"  {key} · aucune des pièces concernées n’est montée")
            elif len(fields) != len(group_fields[key]):
                lines.append(f"  {key} · champs montés · {', '.join(fields)}")
    roles = {'hard': 'obligation', 'observe': 'observation', 'preference': 'préférence'}
    for projection in result['projections']:
        lines.append(f"\nMontage {projection['configuration']} · projection {projection['id']}")
        for g in projection['geometry']:
            if g['status'] != 'valid':
                label = 'en échec' if g['status'] == 'geometry_violated' else 'indéterminée'
                lines.append(f"  {g['scenario']} · géométrie {label} · {g['reason']}")
        for c in projection['criteria']:
            lines.append(f"{c['id']} · {c['observable']} · {roles[c['role']]} · "
                         f"{c['resolved_count']}/{len(c['observations'])} déterminés")
            for o in c['observations']:
                lines.append(f"  {o['scenario']} · {_reading(o)}")
            if c['worst_margin']:
                lines.append(f"  Marge minimale déterminée · {c['worst_margin']['scenario']}")
            peak = c['largest_change']
            maximum = (f"{peak['scenario']} · {abs(peak['delta_si']):.9g} {peak['unit_si']}"
                       if peak else 'indéterminé')
            lines.append('  Plus grand écart absolu · ' + maximum)
            for name, effect in c['largest_isolated_changes'].items():
                if effect is not None:
                    lines.append(f"  {name} seul · plus forte variation en valeur absolue "
                                 f"sur {effect['scenario']} · {effect['delta_si']:+.9g} {effect['unit_si']}")
    return '\n'.join(lines) + '\n'
