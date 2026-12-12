"""Read-only, pre-science cost estimates for admitted PLAYED-SEARCH plans."""


def _candidate_bound(plan):
    """Count initial points and poll proposals before bounds, duplicates and early stops."""
    native = plan['native_plan']
    static = native['request']['criteria'] if plan['kind'] == 'fixed' else native['criteria']
    hard = any(c['role'] == 'hard' for c in static) or any(
        c['role'] == 'hard' for s in plan['scenarios'] for c in s['template']['criteria'])
    search = plan['job']['search']
    if 'starts' in plan:
        anchors = len({tuple(s['variables_si']) for s in plan['starts']['selected']})
        poll = search['starts']['mode'] == 'poll'
    else:
        anchors = len(plan['alternatives'])
        poll = True
    proposals = 0
    if hard and poll and plan['variables']:
        axes = len(plan['variables']) + len(plan.get('coupled_directions', {}).get('directions', []))
        proposals = axes * len(search['directions']) * len(search['normalized_steps'])
    return min(plan['job']['budgets']['candidates'], anchors * (1 + proposals))


def _scenario_cost(scenario):
    template = scenario['template']
    steps = sum(p['steps'] for p in template['plateaus'])
    # "saved" launches once. Only "saved_state" splits work across children.
    quota = steps
    if template['case']['kind'] == 'saved_state':
        quota = scenario.get('steps_per_call', template['budgets']['chunk_steps'])
    calls = (steps + quota - 1) // quota
    return dict(id=scenario['id'], configuration=scenario['configuration'], steps=steps,
                steps_per_call=quota, trajectories=calls, last_call_steps=steps - (calls-1)*quota)


def estimate_played_budget(plan):
    """Report nominal counts for full passes. Input is the plan from load_inputs.

    A fit belongs to the generated DESIGN of a configuration, even if several
    scenarios use it. Assume no reuse across designs or candidates. Scenarios
    are capped per JOB declaration, not as a cumulative launch counter.
    """
    if plan['schema'] != 'dcalc.played_search.plan.v1':
        raise ValueError('Expected an admitted PLAYED-SEARCH v1 plan')
    limits = dict(plan['job']['budgets'])
    details = [_scenario_cost(s) for s in plan['scenarios']]
    one = dict(candidates=1, scenarios=len(details), fits_no_cache=len(plan['configurations']),
               trajectories=sum(s['trajectories'] for s in details),
               steps=sum(s['steps'] for s in details))
    candidates = _candidate_bound(plan)
    total = {k: v*candidates for k, v in one.items()}
    counters = {'fits': 'fits_no_cache', 'trajectories': 'trajectories', 'steps': 'steps'}

    def insufficient(counts):
        return [limit for limit, key in counters.items() if counts[key] > limits[limit]]

    capacity = min(limits[k] // one[v] for k, v in counters.items())
    return dict(
        per_candidate=one, at_maximum=total, limits=limits, scenario_details=details,
        max_fit_mesh_segments=plan['max_fit_mesh_segments'],
        insufficient_for_one=insufficient(one), insufficient_for_maximum=insufficient(total),
        full_candidates_by_counts=min(candidates, capacity),
        assumptions=[
            'Passages complets prescrits, un ajustement par configuration et candidat sans réemploi entre eux.',
            'Trajectoires comptées en appels, pas prescrits distincts des pas effectivement acquis.',
            'Maximum avant filtrage, limites de domaine, doublons et arrêt anticipé.',
            'Temps, mémoire et stockage restent contrôlés à l’exécution. Aucune garantie de résultat.',
        ])
