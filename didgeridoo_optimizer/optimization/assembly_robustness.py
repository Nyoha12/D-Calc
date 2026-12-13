"""Compare confirmed, finite T35 sensitivity grids for one T36 neighbourhood.

The caller supplies unmodified native plans, binds each to the candidate and
uses read_sensitivity for the numerical and provenance checks. This module
does not reload an artifact or generate a profile, peak, assignment or score.
"""
from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import math

from .design_contract import UNITS, quantity
from ..reporting import assembly_sensitivity as sensitivity
from ..reporting import tolerance_audit as native


_NATIVE_UNITS = {dimension: unit for unit, (dimension, factor) in UNITS.items() if factor == 1}


def _require(condition, label):
    if not condition:
        raise ValueError('Comparaison de fabrication incohérente · ' + label)


def _ids(rows):
    ids = [r['id'] for r in rows]
    _require(ids and all(isinstance(i, str) and i.strip() for i in ids) and len(ids) == len(set(ids)),
             'identifiants absents ou répétés')
    return ids


def _comparison_key(plan):
    """Only stock, its projections, file locations and their cost may vary."""
    job = plan['job']
    _require(job['input']['kind'] == 'assembly' and plan['schema_version'] == 'dcalc.tolerance_audit.v1'
             and plan['continuous_robustness_certified'] is False, 'plan natif requis')
    shared = {k: plan[k] for k in ('native_request', 'original_config', 'parsed', 'uncovered',
                                   'effective_models', 'expected_hard', 'budgets')}
    shared['job'] = {k: v for k, v in job.items() if k != 'input'}
    shared['inputs'] = {k: v['sha256'] for k, v in plan['input_files'].items() if k not in ('assembly', 'job')}
    return native.fingerprint(shared)


def _obligations(plan):
    projections = plan['native_request']['projections']
    _ids(projections)
    hard = {}
    obligations = []
    for p in projections:
        request = p['request']
        _ids(request['criteria'])
        hard[p['id']] = []
        for c in request['criteria']:
            if c['role'] == 'hard':
                hard[p['id']].append(c['id'])
                obligations.append(dict(projection=p['id'], configuration=p['configuration'],
                                        criterion=c['id'], request=deepcopy(c),
                                        passive_scope=not native._unsupported(c, request)))
    _require(hard == plan['expected_hard'], 'obligations du plan')
    return obligations


def _check_grid(plan, result, identity):
    _require(result['schema'] == 'dcalc.assembly_sensitivity.v1'
             and result['ok'] is True and result['execution_complete'] is True
             and result['physical_validation'] is False and result['continuous_robustness_certified'] is False
             and result['plan_sha256'] == identity, 'audit absent, incomplet ou étranger')
    axes, scenarios = sensitivity._grid(plan['parsed'])
    nominal, = (s['id'] for s in scenarios if s['kind'] == 'nominal')
    expected = dict(nominal=nominal, coverage=plan['job']['coverage'], uncovered=plan['uncovered'],
                    uncertainties=axes, scenarios=scenarios)
    _require(native.fingerprint({k: result[k] for k in expected}) == native.fingerprint(expected),
             'écarts, couverture ou scénario nominal')
    projections = plan['native_request']['projections']
    config = {}
    for p in projections:
        config.setdefault(p['configuration'], []).append(p['id'])
    _require([(c['id'], c['projections']) for c in result['configurations']] == list(config.items()),
             'montages / projections')
    scenarios = _ids(scenarios)
    geometry = {(g['scenario'], g['projection']): g['issue'] for g in plan['geometry']}
    _require(len(geometry) == len(plan['geometry']) == len(scenarios) * len(projections),
             'grille géométrique')
    return scenarios, geometry


def _observations(plan, result, identity):
    """Yield every hard observation and every physical failure, in source order."""
    scenarios, geometry = _check_grid(plan, result, identity)
    projections = plan['native_request']['projections']
    for p, report in zip(projections, result['projections'], strict=True):
        pid = p['id']
        _require((report['id'], report['configuration']) == (pid, p['configuration']), 'projection')
        for sid, g in zip(scenarios, report['geometry'], strict=True):
            issue = geometry[sid, pid]
            _require(g['scenario'] == sid and g['status'] == (issue['status'] if issue else 'valid'),
                     'géométrie du scénario')
            if issue:
                yield pid, None, g
        for c, row in zip(p['request']['criteria'], report['criteria'], strict=True):
            _require(all(c[k] == row[k] for k in ('id', 'role', 'observable'))
                     and native.fingerprint(row['request']) == native.fingerprint(c),
                     'critère, rôle, mode ou cible')
            unsupported = native._unsupported(c, p['request'])
            for sid, obs in zip(scenarios, row['observations'], strict=True):
                status = obs['status']
                _require(obs['scenario'] == sid and (status == 'unsupported') == unsupported
                         and status in ('satisfied', 'violated', 'unresolved', 'unsupported', 'out_of_domain')
                         and (not geometry[sid, pid] or status in ('unsupported', 'unresolved')),
                         'scénario ou statut du critère')
                if c['role'] == 'hard':
                    yield pid, c, obs


def _normalized(c, obs):
    tolerance, dimension = quantity(c['tolerance'])
    _require(type(obs['value_si']) in (float, int) and math.isfinite(obs['value_si'])
             and obs['unit_si'] == _NATIVE_UNITS[UNITS[c['unit']][0]], 'valeur native du critère')
    margin = obs['margin']
    estimate = obs['convergence_estimate']
    _require(type(margin) in (float, int) and math.isfinite(margin) and obs['margin_unit'] == _NATIVE_UNITS[dimension]
             and (estimate is not None or c['observable'] == 'geometry')
             and (estimate is None or type(estimate) in (float, int) and math.isfinite(estimate)
                  and (estimate == 0 or 0 < estimate < abs(margin)))
             and (obs['status'] == 'satisfied') == (margin >= 0)
             and math.isfinite(tolerance) and tolerance > 0, 'marge déterminée ou tolérance')
    # Preserve ties and the ordering of distinct quotients of native scalars.
    # Fractions compare those inputs exactly, without changing solver precision.
    ratio = Fraction(margin) / Fraction(tolerance)
    _require(math.isfinite(float(ratio)) and (not ratio or float(ratio)), 'marge non représentable')
    return ratio, tolerance


class _Minimum:
    """One minimum over a fixed set of hard geometry/passive observations."""

    def __init__(self):
        self.value = None
        self.limiting = []
        self.incomplete = self.violated = False

    def add(self, event, ratio):
        self.violated |= event['status'] in ('violated', 'geometry_violated')
        if ratio is None:
            self.incomplete = True
        elif self.value is None or ratio < self.value:
            self.value, self.limiting = ratio, [event]
        elif ratio == self.value:
            self.limiting.append(event)

    def report(self, candidate, prefix):
        complete = not self.incomplete and self.value is not None
        status = 'violated' if self.violated else 'satisfied' if complete else 'unresolved'
        candidate[prefix + '_margin'] = float(self.value) if complete else None
        candidate[prefix + '_limiting'] = self.limiting if complete else []
        return status


def _candidate(entry):
    plan, result = entry['plan'], entry['result']
    identity = native.fingerprint(native.identity_plan(plan))
    out = dict(id=entry['id'], plan_sha256=identity, manifest_sha256=None,
               status='unexamined', passive_status='unexamined', nominal_status='unexamined',
               nominal_margin=None, worst_margin=None, nominal_limiting=[], worst_limiting=[],
               counterexamples=[], unresolved=[], request_fully_covered=False)
    if result is None:
        return out, None, None
    nominal, grid = _Minimum(), _Minimum()
    unsupported = False
    for pid, c, obs in _observations(plan, result, identity):
        status = obs['status']
        if status == 'unsupported':
            # Listed once for the common request, never substituted by a peak.
            unsupported = True
            continue
        event = dict(projection=pid, scenario=obs['scenario'], criterion=c['id'] if c else None,
                     status=status, reason=obs['reason'])
        ratio = None
        if status in ('satisfied', 'violated'):
            ratio, tolerance = _normalized(c, obs)
            event.update(value_si=obs['value_si'], unit_si=obs['unit_si'],
                         margin=obs['margin'], margin_unit=obs['margin_unit'],
                         tolerance=tolerance, normalized_margin=float(ratio))
        if status in ('violated', 'geometry_violated'):
            out['counterexamples'].append(event)
        elif status != 'satisfied':
            out['unresolved'].append(event)
        grid.add(event, ratio)
        if obs['scenario'] == result['nominal']:
            nominal.add(event, ratio)

    out['manifest_sha256'] = result['manifest_sha256']
    out['nominal_status'] = nominal.report(out, 'nominal')
    out['passive_status'] = grid.report(out, 'worst')
    out['status'] = 'unresolved' if unsupported and not grid.violated else out['passive_status']
    sampled = result['sampled_hard_conforming']
    verdict = 'counterexample' if grid.violated else 'sampled_conforming' if sampled else 'unresolved'
    _require(result['status'] == verdict and type(result['request_fully_covered']) is bool
             and result['counterexample_found'] is grid.violated and type(sampled) is bool
             and (not sampled or not (unsupported or grid.violated))
             and (out['status'] != 'satisfied' or sampled), 'verdict natif')
    out['request_fully_covered'] = result['request_fully_covered'] is True and not (
        unsupported or out['unresolved'] or plan['uncovered'])
    return out, nominal.value, grid.value


def _best(margins):
    best = max(margins.values(), default=None)
    return [k for k, v in margins.items() if v == best]


def _decide(entries):
    _require(isinstance(entries, list) and 1 <= len(entries) <= 16, '1 à 16 candidats requis')
    _ids(entries)
    plan = entries[0]['plan']
    common = _comparison_key(plan)
    obligations = _obligations(plan)
    candidates, nominal, worst = [], {}, {}
    for entry in entries:
        _require(_comparison_key(entry['plan']) == common, 'plans non comparables')
        candidate, n, w = _candidate(entry)
        candidates.append(candidate)
        if candidate['nominal_status'] == 'satisfied':
            nominal[entry['id']] = n
        if candidate['passive_status'] == 'satisfied':
            worst[entry['id']] = w

    def dominates(a, b):
        return (nominal[a] >= nominal[b] and worst[a] >= worst[b]
                and (nominal[a] > nominal[b] or worst[a] > worst[b]))

    return dict(schema='dcalc.assembly_robustness.v1', comparison_sha256=common,
                candidates=candidates, obligations=obligations, uncovered=list(plan['uncovered']),
                execution_complete=all(c['status'] != 'unexamined' for c in candidates),
                request_fully_covered=all(c['request_fully_covered'] for c in candidates),
                nominal_best=_best(nominal), passive_best=_best(worst),
                pareto=[b for b in worst if not any(dominates(a, b) for a in worst)],
                witnesses=[c['id'] for c in candidates if c['status'] == 'satisfied'],
                physical_validation=False, continuous_robustness_certified=False,
                global_optimum_proven=False)


def decide(entries):
    """Compare confirmed candidates only. A missing result stays unexamined."""
    try:
        return _decide(entries)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Comparaison de fabrication incomplète ou incohérente') from exc


_LABEL = dict(satisfied='respecté', violated='écarté', unresolved='indéterminé',
              out_of_domain='hors domaine')


def _where(event):
    return f"{event['projection']} / {event['criterion'] or 'géométrie'} / {event['scenario']}"


def render_decision(result):
    """French summary of a fresh decision. No file or solver access."""
    lines = [
        'Comparaison de fabrication · grille finie des candidats examinés',
        'Marge normalisée = marge native / tolérance dans la même unité.',
        'Le classement passif maximise le minimum de toutes les obligations calculables '
        'de géométrie et de résonance passive. Le nominal seul ignore les écarts de fabrication.',
        'Aucune garantie entre les points, aucun optimum global démontré, aucune validation physique.',
        'Les résonances passives ne démontrent ni le jeu ni l’accès aux toots.',
    ]
    if not result['execution_complete']:
        lines.append('Classement provisoire · des candidats restent à examiner.')
    if not result['request_fully_covered']:
        lines.append('Demande partiellement couverte.')
    if not any(o['passive_scope'] for o in result['obligations']):
        lines.append('Classement indisponible · aucune obligation calculable de géométrie ou de résonance.')
    for item in result['uncovered']:
        lines.append('Portée non couverte · ' + item)
    for o in result['obligations']:
        if not o['passive_scope']:
            lines.append(f"Obligation non prise en charge · {o['projection']} / {o['criterion']} "
                         f"· {o['request']['observable']}")
    lines.append('Références des limites · projection / critère / scénario')
    for c in result['candidates']:
        if c['status'] == 'unexamined':
            lines.append(f"\n{c['id']} · non examiné")
            continue
        lines.append(f"\n{c['id']} · passif sur grille {_LABEL[c['passive_status']]} "
                     f"· ensemble des obligations sur grille {_LABEL[c['status']]}")
        for key, label in [('nominal', 'Nominal passif'), ('worst', 'Pire marge passive sur grille')]:
            margin = c[key + '_margin']
            value = 'indéterminée' if margin is None else f'{margin:+.12g}'
            if key == 'nominal':
                label += ' ' + _LABEL[c['nominal_status']]
            lines.append(f"  {label} · {value}")
            for event in c[key + '_limiting']:
                lines.append(f"    Limite · {_where(event)} · marge {event['margin']:+.9g} "
                             f"{event['margin_unit']} · tolérance {event['tolerance']:.9g} {event['margin_unit']}")
        for event in c['counterexamples'] + c['unresolved']:
            detail = event['reason'] or ''
            if event['status'] == 'violated':
                detail = f"marge {event['margin']:+.9g} {event['margin_unit']}"
            label = ('Contre-exemple' if event['status'] in ('violated', 'geometry_violated')
                     else _LABEL[event['status']])
            lines.append(f"  {label} · {_where(event)}" + (f" · {detail}" if detail else ''))
    for key, label in [('nominal_best', 'Meilleur nominal passif seul'),
                       ('passive_best', 'Meilleure pire marge passive sur grille'),
                       ('pareto', 'Front non dominé passif nominal / grille'),
                       ('witnesses', 'Témoins de toutes les obligations sur grille')]:
        lines.append(f"{label} · {', '.join(result[key]) or 'aucun'}")
    return '\n'.join(lines) + '\n'
