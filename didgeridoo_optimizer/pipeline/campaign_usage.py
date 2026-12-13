"""Receipt accounting after the native study or partial-attempt reader has succeeded.

This reader checks the small records behind the counters. It cannot certify
a study on its own and never runs a fit, trajectory or scientific reader.
"""
from __future__ import annotations

from . import played_search
from ..optimization.played_budget import _scenario_cost
from ..reporting import assembly_attempts, played_search as native
from ..reporting.regime_reference import read_json_source


_FIELDS = ('fits', 'trajectories', 'steps_charged', 'accepted_steps')


def _pinned(root, name, expected):
    value, source = read_json_source(native.local(root, name))
    if source['sha256'] != expected:
        raise ValueError('Empreinte de consommation différente · ' + name)
    return value


def _unit_steps(unit, cost, manifest, read, trajectories):
    """Match calls to their quotas. A resumed result includes the earlier steps."""
    before = 0
    # Segmented units also point to the last output. Never count that twice.
    calls = unit.get('segments', [unit] if 'output' in unit else [])
    for call in calls:
        quota = min(cost['steps_per_call'], cost['steps'] - before)
        child = call['child']
        played_search.batch_receipt(child, 'trajectory', quota)
        if child['launched']:
            trajectories.append(native.digest(child))
        name = call['output'] + '/result.json'
        after = before
        if name in manifest:
            value = read(name)
            after = value['accepted_steps']
            if (not child['launched'] or value['schema'] != native.register_report.SCHEMA or
                    type(after) is not int or not before <= after <= before + quota or
                    type(value['new_steps_this_run']) is not int or value['new_steps_this_run'] != after - before or
                    native.digest([before, quota]) != native.digest([
                        value['plan']['accepted_before'], value['plan']['steps_this_run']])):
                raise ValueError('Pas de trajectoire incohérents')
        elif unit['verified']:
            raise ValueError('Trajectoire terminée sans résultat')
        if call is not unit and native.digest([before, after, quota]) != native.digest([
                call['accepted_before'], call['accepted_after'], call['quota']]):
            raise ValueError('Décompte de reprise incohérent')
        before = after
    if unit['verified'] and before != cost['steps']:
        raise ValueError('Trajectoire terminée avant le nombre de pas prescrit')
    return before


def _check_units(result, receipts, children, manifest, read):
    costs = {s['id']: _scenario_cost(s) for s in result['plan']['scenarios']}
    trajectories = []
    fits = set()
    accepted = 0
    for row in result['search']['history']:
        for unit in row['units']:
            if unit['fit'] not in fits:
                fit = read(unit['fit'] + '/child.json')
                if fit['kind'] != 'fit' or native.digest(fit) not in receipts:
                    raise ValueError('Ajustement absent des reçus')
                fits.add(unit['fit'])
            accepted += _unit_steps(unit, costs[unit['scenario']], manifest, read, trajectories)
    if accepted != result['counters']['accepted_steps']:
        raise ValueError('Somme des pas acceptés incohérente')
    if trajectories != [native.digest(c) for c in children if c['launched'] and c['kind'] == 'trajectory']:
        raise ValueError('Appels de trajectoire différents des reçus')


def _read(root, context_sha256, execution_sha256, status):
    if native.safe_path(root / 'execution.cancelled.json', exists=False).exists():
        raise ValueError('Clôture annulée')
    marker = _pinned(root, 'execution.completed.json', execution_sha256)
    execution = _pinned(root, 'execution.json', marker['execution_sha256'])
    closed = _pinned(root, 'execution.closed.json', marker['closure_sha256'])
    if (marker['schema'] != 'dcalc.played_search.completion.v1' or
            closed != dict(execution_sha256=marker['execution_sha256']) or
            status not in ('complete', 'partial') or execution['status'] != status or
            execution['ok'] is not (status == 'complete') or execution['cancelled'] is not False):
        raise ValueError('Clôture de consommation incohérente')
    manifest = _pinned(root, 'manifest.json', execution['manifest_sha256'])

    def read(name):
        return _pinned(root, name, manifest[name])

    result = read('result.json')
    plan = result['plan']
    if (result['schema'] != native.SCHEMA or result['status'] != status or
            plan['context_sha256'] != context_sha256 or plan['kind'] != 'assembly' or
            native.digest({k: v for k, v in plan.items() if k != 'context_sha256'}) != context_sha256 or
            native.digest(plan) != native.digest(read('plan.json'))):
        raise ValueError('Programme de consommation différent')
    children = execution['children']
    # Reuse the native launched/reserved ledger for both closure types.
    receipts = assembly_attempts._receipts(plan, result, children, manifest)
    for child in children:
        played_search.batch_receipt(child, child['kind'], child['steps_charged'])
    _check_units(result, receipts, children, manifest, read)
    return {key: result['counters'][key] for key in _FIELDS}


def read_usage(root, *, context_sha256, execution_sha256, status):
    """Count launched work for a natively verified closure pinned by its marker SHA."""
    try:
        return _read(native.safe_path(root), context_sha256, execution_sha256, status)
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Consommation du dossier non vérifiable') from exc
