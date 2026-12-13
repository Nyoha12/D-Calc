"""Finite prescribed-scenario feasibility, with no physical model or player tuning."""
from __future__ import annotations

import copy
import math

from .design_contract import obj, number, integer, identifier
from .played_witness import validate_policy
from ..nonlinear import register_target as rt
from ..nonlinear.passive_fit import quality_gates, completion_spec
from ..pipeline.paired_onset import RECIPE

SCHEMA = 'dcalc.played_search.job.v1'
LIMITS = dict(candidates=16, scenarios=8, fits=32, trajectories=64, steps=2_000_000,
              seconds=3600, memory_mib=768, output_mib=800, child_seconds=180)
FIT_KEYS = RECIPE | {'gates', 'mesh_gate', 'seconds', 'fit_seconds', 'max_passes',
                     'signal_samples', 'flow_peak_m3_s'}


def validate_job(raw):
    obj(raw, {'schema', 'config', 'input', 'fit', 'scenarios', 'search', 'budgets', 'scope', 'metadata'},
        'JOB', {'schema', 'config', 'input', 'fit', 'scenarios', 'search', 'budgets', 'scope'})
    if raw['schema'] != SCHEMA:
        raise ValueError('Unsupported JOB version')
    entry = raw['input']
    obj(entry, {'kind', 'design', 'assembly', 'request'}, 'input', {'kind', 'request'})
    if entry['kind'] not in ('fixed', 'assembly'):
        raise ValueError('input.kind must be fixed or assembly')
    if set(entry) != {'kind', 'request', 'design' if entry['kind'] == 'fixed' else 'assembly'}:
        raise ValueError('Exactly one native geometry input required')
    b = obj(raw['budgets'], LIMITS, 'budgets', LIMITS)
    for k, hi in LIMITS.items():
        integer(b[k], 1, hi, k)
    if b['memory_mib'] != 768:
        raise ValueError('v1 child memory is explicitly 768 MiB')
    s = obj(raw['search'], {'normalized_steps', 'directions', 'stop_on_witness', 'starts', 'coupled_directions'}, 'search',
            {'normalized_steps', 'directions', 'stop_on_witness'})
    steps = s['normalized_steps']
    if type(steps) is not list or not 1 <= len(steps) <= 24:
        raise ValueError('1..24 normalized steps required')
    for x in steps:
        if not 0 < number(x, 'normalized step') <= 1:
            raise ValueError('Normalized step outside (0,1]')
    if any(a <= b for a, b in zip(steps, steps[1:])):
        raise ValueError('Steps must strictly decrease')
    if s['directions'] not in ([-1, 1], [1, -1]) or any(type(x) is not int for x in s['directions']):
        raise ValueError('Explicit direction order required')
    if type(s['stop_on_witness']) is not bool:
        raise ValueError('stop_on_witness boolean required')
    if 'starts' in s:
        starts = obj(s['starts'], {'include_initial', 'mode', 'profiles'}, 'starts',
                     {'include_initial', 'mode', 'profiles'})
        if raw['input']['kind'] != 'fixed':
            raise ValueError('starts requires fixed DESIGN; assembly with starts unsupported')
        if type(starts['include_initial']) is not bool:
            raise ValueError('starts.include_initial boolean required')
        if starts['mode'] not in ('evaluate_only', 'poll'):
            raise ValueError('starts.mode must be evaluate_only or poll')
        if type(starts['profiles']) is not list or not 1 <= len(starts['profiles']) <= 8:
            raise ValueError('starts.profiles requires 1..8 explicit profiles')
        ids = {'initial', 'nominal', 'coordinate_poll'}
        for profile in starts['profiles']:
            obj(profile, {'id', 'design'}, 'start profile', {'id', 'design'})
            ident = identifier(profile['id'], 'start.id')
            if ident in ids:
                raise ValueError('Duplicate or reserved start.id: '+ident)
            ids.add(ident)
            if type(profile['design']) is not str or not profile['design'].strip():
                raise ValueError('start.design requires a relative DESIGN path')
    if 'coupled_directions' in s:
        if type(s['coupled_directions']) is not str or s['coupled_directions'] != 'start_secants_v1':
            raise ValueError('coupled_directions must be start_secants_v1')
        if raw['input']['kind'] != 'fixed' or 'starts' not in s or s['starts']['mode'] != 'poll':
            raise ValueError('coupled_directions requires fixed / explicit starts / poll')
    scope = obj(raw['scope'], {'coverage', 'player_controls', 'objective', 'physiological_guarantee'},
                'scope', {'coverage', 'player_controls', 'objective', 'physiological_guarantee'})
    for k, choices in [('coverage', ('finite', 'continuous')), ('player_controls', ('prescribed', 'optimized')),
                       ('objective', ('feasibility', 'preference'))]:
        if scope[k] not in choices:
            raise ValueError('Unknown scope.' + k)
    if type(scope['physiological_guarantee']) is not bool:
        raise ValueError('Explicit physiological_guarantee boolean')
    unsupported = [k for k, expected in [('coverage', 'finite'), ('player_controls', 'prescribed'),
                   ('objective', 'feasibility'), ('physiological_guarantee', False)] if scope[k] != expected]
    scenarios = raw['scenarios']
    if type(scenarios) is not list or not 1 <= len(scenarios) <= b['scenarios']:
        raise ValueError('1..scenarios budget prescribed scenarios required')
    ids = set()
    for scenario in scenarios:
        obj(scenario, {'id', 'configuration', 'template', 'steps_per_call'}, 'scenario', {'id', 'configuration', 'template'})
        if 'steps_per_call' in scenario:
            integer(scenario['steps_per_call'], 1, rt.MAX_STEPS, 'steps_per_call')
            if type(raw['fit']) is not dict or raw['fit'].get('backend') != 'certified_scalar_v1':
                raise ValueError('steps_per_call requires certified_scalar_v1 / saved_state')
        ident = identifier(scenario['id'], 'scenario.id')
        identifier(scenario['configuration'], 'configuration')
        if ident in ids:
            raise ValueError('Duplicate scenario')
        ids.add(ident)
    validate_policy(raw)
    validate_fit(raw['fit'])
    return unsupported


def validate_steps_per_call(scenario, template):
    """Optional call quota only; never change the native scientific request."""
    if 'steps_per_call' not in scenario:
        return
    quota = scenario['steps_per_call']
    integer(quota, 1, rt.MAX_STEPS, 'steps_per_call')
    chunk = template['budgets']['chunk_steps']
    if template['case']['kind'] != 'saved_state' or quota < chunk or quota % chunk:
        raise ValueError('steps_per_call requires saved_state and a positive multiple of chunk_steps')


def validate_fit(fit):
    """Scalar native option domains only; actual CONFIG/mesh preflight follows."""
    if type(fit) is dict and 'backend' in fit:
        from ..pipeline.geometry_state import validate_recipe
        return validate_recipe(fit)
    obj(fit, FIT_KEYS, 'fit', FIT_KEYS)
    for k, lo, hi in [('sample_rate_hz', 1000, 12000), ('fit_points', 32, 8192),
                     ('guard_points', 32, 2048), ('audit_points', 32, 4096),
                     ('max_passes', 1, 10), ('signal_samples', 32, 12000)]:
        integer(fit[k], lo, hi, k)
    for k in ('fit_min_hz', 'fit_max_hz', 'guard_max_hz', 'h_cm', 'seconds', 'mesh_gate'):
        number(fit[k], k, True)
    if not 0 < fit['fit_min_hz'] < fit['fit_max_hz'] < fit['guard_max_hz'] < fit['sample_rate_hz']/2:
        raise ValueError('Native fit/guard/Nyquist domain')
    if not 0 < fit['h_cm'] <= 2 or not 0 < fit['seconds'] <= 180:
        raise ValueError('Native fit mesh/time domain')
    if not 0 <= number(fit['fit_seconds'], 'fit_seconds') <= fit['seconds']:
        raise ValueError('Native fit time domain')
    if number(fit['flow_peak_m3_s'], 'flow_peak_m3_s') < 0:
        raise ValueError('Nonnegative prescribed passive flow')
    quality_gates(fit['gates'])
    completion_spec(fit['basis_completion'], fit_max_hz=fit['fit_max_hz'],
                    fs=fit['sample_rate_hz'], domain='discrete_prewarped')
    if fit['R0'] is None:
        if fit['loss_model'] != 'zk' or fit['dc_origin'] is not None:
            raise ValueError('Native ZK DC or explicit R0/origin required')
    elif number(fit['R0'], 'R0') < 0 or not isinstance(fit['dc_origin'], str) or not fit['dc_origin'].strip():
        raise ValueError('Explicit nonnegative R0 with origin required')


def recipe(fit):
    if 'backend' in fit:
        from ..pipeline.geometry_state import state_recipe
        return state_recipe(fit)
    return {k: copy.deepcopy(fit[k]) for k in sorted(RECIPE)}


def played_rows(template, native_rows, configuration, scenario):
    """Export scalar margins; native verdict stays authoritative (including null)."""
    definitions = {c['id']: c for c in template['criteria']}
    rows = []
    for native in native_rows:
        c = definitions[native['id']]
        dim = rt.DIMENSIONS.get(c['observable'], ('scalar', '1'))[0]
        values = native['values_si']
        windows = ['/'.join(c['windows'])] if c['observable'] == 'frequency_ratio' else c['windows']
        if len(values) != len(windows):
            values = [None] * len(windows)
        for window, value in zip(windows, values):
            row = dict(id=c['id'], kind='played', configuration=configuration, scenario=scenario,
                       window=window, observable=c['observable'], role=c['role'], status=native['status'],
                       value_si=value, unit_si=native['unit_si'], target_si=None, residual_si=None,
                       error_cents=None, margin=None, margin_unit=None, normalization_scale=None,
                       violation_normalized=None, reason=native.get('reason'))
            if 'target' in c:
                row['target_si'] = rt.metric_target(c['target'], dim)
            # An unresolved aggregate may still expose scalar evidence in acquired windows.
            if value is not None:
                margins = []
                if 'target' in c:
                    target = row['target_si']; tol, tdim = rt.metric_quantity(c['tolerance'])
                    row['residual_si'] = value-target
                    if value > 0 and target > 0 and dim in ('frequency', 'scalar'):
                        row['error_cents'] = 1200*math.log2(value/target)
                    residual = row['error_cents'] if tdim == 'cent' else row['residual_si']
                    if residual is not None:
                        margins.append((tol-abs(residual), tol, 'cent' if tdim == 'cent' else row['unit_si']))
                for key, sign in [('minimum', 1), ('maximum', -1)]:
                    if key in c:
                        bound = rt.metric_quantity(c[key], dim)[0]
                        # Explicit dimensional normalization: |bound|, or one SI unit for zero.
                        margins.append((sign*(value-bound), abs(bound) or 1., row['unit_si']))
                if margins:
                    # A zero tolerance is an exact condition: do not invent a smooth penalty.
                    ranked = [(max(0., -m)/scale if scale > 0 else None, m, scale, unit)
                              for m, scale, unit in margins]
                    usable = [r for r in ranked if r[0] is not None]
                    if usable:
                        violation, margin, scale, unit = max(usable, key=lambda x: x[0])
                        row.update(margin=margin, margin_unit=unit, normalization_scale=scale,
                                   violation_normalized=violation)
                    if any(r[0] is None for r in ranked):
                        row['violation_normalized'] = None
            rows.append(row)
    return rows


def static_rows(rows, definitions, configuration):
    result = []
    for r, c in zip(rows, definitions):
        row = dict(r, kind='static', configuration=configuration, scenario=None, window=None,
                   target_si=c['target_si'], residual_si=None, normalization_scale=c['tolerance_si'],
                   violation_normalized=None)
        if r['value_si'] is not None and c['target_si'] is not None:
            row['residual_si'] = r['value_si']-c['target_si']
        if r.get('margin') is not None and c['tolerance_si'] is not None and c['tolerance_si'] > 0:
            row['violation_normalized'] = max(0., -r['margin'])/c['tolerance_si']
        result.append(row)
    return result


def verdict(rows, *, units_complete, unsupported=()):
    hard = [r for r in rows if r['role'] == 'hard']
    failed = any(r['status'] in ('fail', 'violated', 'out_of_domain') for r in hard)
    known = all(r['status'] in ('pass', 'satisfied', 'fail', 'violated') and
                r.get('violation_normalized') is not None for r in hard)
    score = max((r['violation_normalized'] for r in hard), default=0.) if known and units_complete else None
    conforming = bool(hard) and units_complete and not unsupported and all(r['status'] in ('pass', 'satisfied') for r in hard)
    comparable = [r for r in hard if r['status'] in ('pass','satisfied','fail','violated') and r.get('violation_normalized') is not None]
    lower = max((r['violation_normalized'] for r in comparable), default=None)
    signature = sorted([r.get('kind',''),r.get('configuration',''),r.get('scenario') or '',r.get('window') or '',r['id']] for r in comparable)
    return dict(conforming=conforming, max_violation_normalized=score,
                observed_violation_lower_bound=lower, comparable_hard_rows=signature,
                status='conforming' if conforming else 'violated' if failed else
                       'unsupported' if unsupported or any(r['status']=='unsupported' for r in hard) else
                       'partial' if not units_complete else 'descriptive' if not hard else 'unresolved')


def better(a, b):
    if b is None:
        return True
    if a['conforming'] != b['conforming']:
        return a['conforming']
    x, y = a['max_violation_normalized'], b['max_violation_normalized']
    if x is not None or y is not None:
        return x is not None and (y is None or x < y)
    # Compare the same acquired obligations only. This lower bound cannot certify feasibility.
    ax, bx = a.get('observed_violation_lower_bound'), b.get('observed_violation_lower_bound')
    return (a.get('comparable_hard_rows') == b.get('comparable_hard_rows') and
            ax is not None and bx is not None and ax < bx)


def build_coupled_directions(variables, starts):
    """Exact ordered secants of admitted SELECTED starts in normalized space.

    Numeric equality deduplicates profiles/directions, as in the native poll;
    source encodings and the original start sequence are never rewritten.
    """
    lows, widths = [], []
    for variable in variables:
        low, high = variable['low'], variable['high']
        number(low, 'coupled low'); number(high, 'coupled high')
        width = high-low
        number(width, 'coupled variable scale', True)
        lows.append(low); widths.append(width)
    selected = starts['selected']
    if not 1 <= len(selected) <= 9:
        raise ValueError('coupled directions require 1..9 selected starts')
    points, seen = [], set()
    for start in selected:
        values = start['variables_si']
        if len(values) != len(variables):
            raise ValueError('coupled start dimension differs')
        for x in values: number(x, 'coupled start value')
        values = tuple(values)
        if any(not low <= x <= v['high'] for x, low, v in zip(values, lows, variables)):
            raise ValueError('coupled start outside variable bounds')
        if values in seen:
            continue
        seen.add(values)
        normalized = [(x-low)/width for x, low, width in zip(values, lows, widths)]
        if not all(math.isfinite(x) for x in normalized):
            raise ValueError('coupled normalized start must be finite')
        points.append((start['origin']['id'], normalized))
    directions, seen = [], set()
    for i, (first, a) in enumerate(points):
        for second, b in points[i+1:]:
            delta = [y-x for x, y in zip(a, b)]
            if sum(x != 0 for x in delta) < 2:
                continue
            scale = max(map(abs, delta))
            direction = [x/scale for x in delta]
            orientation = 1 if next(x for x in direction if x != 0) > 0 else -1
            direction = tuple(0. if x == 0 else orientation*x for x in direction)
            if direction in seen:
                continue
            seen.add(direction)
            directions.append(dict(id=f'secant-{len(directions)+1:03d}', source_pair=[first, second],
                                   components_normalized=list(direction)))
    if not directions:
        raise ValueError('Selected starts provide no coupled direction')
    return dict(method='start_secants_v1', variable_order=[v['id'] for v in variables], directions=directions)


def poll(variables, initial, alternatives, search, maximum, evaluate, *, descriptive=False, checkpoint=None,
         starts=None, interval_check=None, study_check=None):
    """Native poll with optional start secants; unknown evidence has no invented penalty."""
    if interval_check is not None and (not search['stop_on_witness'] or descriptive or starts is not None):
        raise ValueError('Interval stop requires a non-descriptive assembly witness search')
    if study_check is not None and (interval_check is not None or not search['stop_on_witness']
                                    or descriptive or starts is not None or 'starts' in search):
        raise ValueError('Study stop requires an exclusive non-descriptive assembly witness search')
    coupled = []
    if 'coupled_directions' in search:
        if (search['coupled_directions'] != 'start_secants_v1' or starts is None or
                search.get('starts', {}).get('mode') != 'poll'):
            raise ValueError('coupled_directions requires start_secants_v1 / explicit starts / poll')
        coupled = build_coupled_directions(variables, starts)['directions']
    history, decisions, seen = [], [], {}
    seeded = starts is not None
    origin = None
    visited = set()
    best = witness = None
    termination = 'poll_exhausted'

    def trace(**entry):
        if seeded:
            entry.update(start_origin=copy.deepcopy(origin))
        decisions.append(entry)

    def call(point, alternative, stage, coupled_direction=None):
        nonlocal best, witness
        extra = {} if coupled_direction is None else dict(coupled_direction=copy.deepcopy(coupled_direction))
        key = (alternative, tuple(point))
        if key in seen:
            trace(action='skip_duplicate', alternative=alternative, variables_si=list(point),
                  **extra,
                  **(dict(stage=stage, duplicate_of=seen[key]['candidate'], reason='already_evaluated') if seeded else {}))
            return seen[key] if seeded else None
        if len(history) >= maximum:
            raise StopIteration('candidate_budget')
        if seeded and checkpoint: checkpoint(history, best, witness, decisions)
        row = evaluate(list(point), alternative, len(history)+1, stage,
                       **extra,
                       **(dict(start_origin=copy.deepcopy(origin)) if seeded else {}))
        if seeded: row['start_origin'] = copy.deepcopy(origin)
        row.update(extra)
        seen[key] = row
        row.update(candidate=len(history)+1, variables_si=list(point), alternative=alternative, stage=stage)
        history.append(row)
        selected = better(row, best)
        if selected: best = row
        if row['conforming'] and witness is None: witness = row
        # Keep the first native witness even when it cannot stop this programme.
        if row['conforming'] and not row.get('stop_reason'):
            if study_check is not None:
                decision = study_check(row)
                if (type(decision) is not dict or set(decision) != {'mandatory_intervals', 'mandatory_repeats'}
                        or any(v not in ('satisfied', 'violated', 'unresolved') for v in decision.values())):
                    raise ValueError('Invalid study decision')
                extra.update(decision)
            elif interval_check is not None:
                extra['mandatory_intervals'] = interval_check(row)
        trace(candidate=row['candidate'], action='select' if selected else 'retain_incumbent',
              score=row['max_violation_normalized'], status=row['status'],
              **extra,
              **(dict(alternative=alternative, variables_si=list(point), stage=stage) if seeded else {}))
        if checkpoint: checkpoint(history, best, witness, decisions)
        if row.get('stop_reason'): raise StopIteration(row['stop_reason'])
        if row['conforming'] and search['stop_on_witness']:
            if interval_check is None and study_check is None:
                raise StopIteration('feasible_witness_found')
            if (extra['mandatory_intervals'] == 'satisfied'
                    and (study_check is None or extra['mandatory_repeats'] == 'satisfied')):
                raise StopIteration('assembly_witness_found')
        return row

    def coordinates(center, current, alternative):
        for step in search['normalized_steps']:
            # Fixed anchor and native variable/direction order, shared across starts.
            anchor = list(center); winner = current
            for vector in coupled:
                for direction in search['directions']:
                    identity = dict(id=vector['id'], source_pair=list(vector['source_pair']),
                                    sign=direction, step=step)
                    point = [x+direction*step*(v['high']-v['low'])*d for x, v, d in
                             zip(anchor, variables, vector['components_normalized'])]
                    if any(not v['low'] <= x <= v['high'] for x, v in zip(point, variables)):
                        trace(action='skip_bounds', alternative=alternative, variables_si=point,
                              step=step, reason='outside_variable_bounds', stage='coupled_poll',
                              coupled_direction=identity)
                        continue
                    row = call(point, alternative, 'coupled_poll', identity)
                    if row is not None and better(row, winner): winner = row
            for j, variable in enumerate(variables):
                for direction in search['directions']:
                    point = list(anchor)
                    point[j] += direction*step*(variable['high']-variable['low'])
                    if not variable['low'] <= point[j] <= variable['high']:
                        trace(action='skip_bounds', alternative=alternative,
                              variables_si=point, variable=variable['id'], step=step,
                              **(dict(reason='outside_variable_bounds', stage='coordinate_poll') if seeded else {}))
                        continue
                    row = call(point, alternative, 'coordinate_poll')
                    if row is not None and better(row, winner): winner = row
            if winner is not None:
                current = winner; center = list(winner['variables_si'])

    try:
        if seeded:
            if not search['starts']['include_initial']:
                origin = starts['initial']['origin']
                trace(action='not_attempted', reason='initial_excluded', alternative='nominal',
                      variables_si=list(initial), stage='initial')
            anchors = []
            for start in starts['selected']:
                origin = start['origin']
                current = call(start['variables_si'], 'nominal', start['stage'])
                visited.add(origin['id'])
                anchors.append((start, current))
            if not descriptive and variables and search['starts']['mode'] == 'poll':
                for start, current in anchors:
                    origin = start['origin']
                    coordinates(start['variables_si'], current, 'nominal')
            if search['starts']['mode'] == 'evaluate_only': termination = 'evaluation_only'
        else:
            for alternative in alternatives:
                center = list(initial)
                current = call(center, alternative, 'initial')
                if not descriptive and variables:
                    coordinates(center, current, alternative)
        if not variables: termination = 'evaluation_only'
        if descriptive: termination = 'descriptive_initials_only'
    except StopIteration as exc:
        termination = str(exc)
        if seeded:
            for start in starts['selected']:
                # The stopping evaluation is already acquired even when call raised.
                if start['origin']['id'] not in visited and not any(
                        r.get('start_origin') == start['origin'] for r in history):
                    origin = start['origin']
                    trace(action='not_attempted', reason=termination, alternative='nominal',
                          variables_si=list(start['variables_si']), stage=start['stage'])
    return dict(history=history, best=best, witness=witness, decisions=decisions, termination=termination,
                global_optimum_proven=False, infeasibility_proven=False)
