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


def _missing_call(root, row, unit, spec, plan, before, cost, child, manifest, read):
    """A legacy saved_state call can stop before its segment is appended."""
    segments = unit.get('segments', [])
    if (unit['verified'] or unit.get('status') not in (None, 'partial') or
            spec['template']['case']['kind'] != 'saved_state' or played_search.batched(plan) or
            before >= cost['steps'] or ('output' in unit) != bool(segments)):
        return False
    folder = f"candidate-{row['candidate']:03d}"
    sid = spec['id']
    request = f'{folder}/plan-{sid}.json'
    output = f'{folder}/experiment-{sid}'
    if segments:
        output += f'-resume-{len(segments):03d}'
    if output + '/plan.json' not in manifest or output + '/result.json' in manifest:
        return False
    # Match the exact scenario, invocation and quota. A spare receipt alone
    # cannot establish that an interrupted call was actually launched.
    rp = read(output + '/plan.json')
    design = row['configurations'][spec['configuration']]['design']
    expected = played_search.instantiate(spec['template'], plan['paths']['config'],
                                         native.local(root, design), native.local(root, unit['fit']) / 'model.json')
    source = dict(path=str(root / request), sha256=manifest[request])
    quota = min(cost['steps_per_call'], cost['steps'] - before)
    played_search.batch_receipt(child, 'trajectory', quota)
    size = sum(map(len, played_search._input_chunks(dict(plan=rp))))
    return (native.digest(read(request)) == native.digest(expected) and
            native.digest([rp['request'], rp['request_source'], rp['output'], rp['accepted_before'],
                           rp['steps_this_run'], child['input_bytes']]) ==
            native.digest([expected, source, str(root / output), before, quota, size]))


def _check_units(root, result, children, manifest, read):
    plan = result['plan']
    specs = {s['id']: s for s in plan['scenarios']}
    calls = [c for c in children if c['launched'] and c['kind'] == 'trajectory']
    trajectories = []
    remaining_fits = {native.digest(c): c['launched'] for c in children if c['kind'] == 'fit'}
    fits = {}
    accepted = 0
    for row in result['search']['history']:
        for unit in row['units']:
            if unit['fit'] not in fits:
                fit = native.digest(read(unit['fit'] + '/child.json'))
                if fit not in remaining_fits:
                    raise ValueError('Reçu d’ajustement absent ou déjà affecté')
                fits[unit['fit']] = remaining_fits.pop(fit)
            # A stop between reservation and process creation can leave a
            # rejected fit directory. Its cached references also cost zero.
            if not fits[unit['fit']] and (result['status'] != 'partial' or unit.get('status') != 'fit_rejected'):
                raise ValueError('Reçu d’ajustement non lancé incompatible avec cette unité')
            spec = specs[unit['scenario']]
            cost = _scenario_cost(spec)
            before = _unit_steps(unit, cost, manifest, read, trajectories)
            accepted += before
            index = len(trajectories)
            if (result['status'] == 'partial' and index < len(calls) and
                    _missing_call(root, row, unit, spec, plan, before, cost, calls[index], manifest, read)):
                trajectories.append(native.digest(calls[index]))
    if result['status'] == 'complete' and remaining_fits:
        raise ValueError('Reçu d’ajustement sans unité')
    if accepted != result['counters']['accepted_steps']:
        raise ValueError('Somme des pas acceptés incohérente')
    if trajectories != [native.digest(c) for c in calls]:
        raise ValueError('Appels de trajectoire différents des reçus')


def _read(root, context_sha256, execution_sha256, status, seen):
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
    assembly_attempts._receipts(plan, result, children, manifest)
    for child in children:
        played_search.batch_receipt(child, child['kind'], child['steps_charged'])
    _check_units(root, result, children, manifest, read)
    if seen is not None:
        # Keep the byte pin above for stability, but compare parsed receipts
        # across directories. A fresh launch of the same job has new receipts.
        identity = native.digest([context_sha256, children] if children else execution)
        if identity in seen:
            raise ValueError('Clôture de tentative répétée')
        seen.add(identity)
    return {key: result['counters'][key] for key in _FIELDS}


def read_usage(root, *, context_sha256, execution_sha256, status, seen=None):
    """Count launched work for a natively verified closure pinned by its marker SHA."""
    try:
        return _read(native.safe_path(root), context_sha256, execution_sha256, status, seen)
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Consommation du dossier non vérifiable') from exc
