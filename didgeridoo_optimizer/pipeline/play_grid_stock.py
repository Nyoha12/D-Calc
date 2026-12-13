"""Reconstruct the physical assemblies of one admitted finite manufacturing grid.

The caller supplies the in-memory export of a fresh assembly_robust.shortlist.
Only that reader authenticates passive execution and evidence. This module
binds the export back to its native inputs and reconstructs geometry only.
"""
from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import json
import math

from . import assembly_play as play, assembly_robust as robust, tolerance_audit as audit
from ..geometry import tolerance_scenarios as scenarios
from ..geometry.assemblies import field_info
from ..optimization import assembly_robustness
from ..reporting import assembly_comparison as comparison, tolerance_audit as native


def _check_choice(choice, plan_id, plan):
    obligations = assembly_robustness._obligations(plan)
    passive = {(c['projection'], c['criterion']) for c in obligations if c['passive_scope']}
    unsupported = len(passive) != len(obligations)
    if (choice['id'] != plan_id['id'] or choice['plan_sha256'] != plan_id['sha256']
            or not comparison._hash(choice['manifest_sha256'])
            or choice['passive_status'] != 'satisfied' or choice['nominal_status'] != 'satisfied'
            or choice['status'] != ('unresolved' if unsupported else 'satisfied')
            or type(choice['request_fully_covered']) is not bool
            or (choice['request_fully_covered'] and (unsupported or plan['uncovered']))
            or choice['counterexamples'] != [] or choice['unresolved'] != []
            or comparison._margin(choice, 'worst') > comparison._margin(choice, 'nominal')):
        raise ValueError('Variante étrangère ou non admise sur la grille passive')
    points = plan['parsed']['scenarios']
    for prefix in ('worst', 'nominal'):
        allowed = {p['id'] for p in points if prefix == 'worst' or p['nominal']}
        limits = [(e['scenario'], e['projection'], e['criterion']) for e in choice[prefix + '_limiting']]
        if len(set(limits)) != len(limits) or any(s not in allowed or (p, c) not in passive for s, p, c in limits):
            raise ValueError('Point ou obligation étrangère aux limites de fabrication')


def _check_export(export, row, plan_id, plan, search_sha256):
    # Compare canonical bytes, including declaration order and quantity notation.
    # A self-consistent set of digests from another stock would not suffice.
    frozen = deepcopy(plan['native_request'])
    frozen['variables'] = []
    frozen.pop('catalogue', None)
    frozen.pop('derived', None)
    files = {'assembly.json': play._encode(plan['nominal']), 'request.json': play._encode(frozen),
             'original_request.json': play._encode(plan['native_request'])}
    if (type(export) is not dict or set(export) != set(files) | {'selection.json'}
            or any(type(v) is not bytes or len(v) > play.LIMIT for v in export.values())):
        raise ValueError('Export de la variante incomplet ou inattendu')
    try:
        selection = json.loads(export['selection.json'])
        choice = selection['decision']
        execution = selection['execution_sha256']
        _check_choice(choice, plan_id, plan)
    except (KeyError, TypeError, RecursionError, ArithmeticError) as exc:
        raise ValueError('Sélection passive mal formée') from exc
    receipt = dict(schema='dcalc.assembly_robust.selection.v1', candidate=row, decision=choice,
                   search_sha256=search_sha256, plan=plan_id, execution_sha256=execution,
                   files={k: play._hash(v) for k, v in files.items()}, uncovered=plan['uncovered'],
                   physical_validation=False, continuous_robustness_certified=False)
    files['selection.json'] = play._encode(receipt)
    if not comparison._hash(execution) or files != export:
        raise ValueError('Export différent du plan ou de la variante figée')


def _millimetres(nominal, effective, fields, expected):
    """Check exact SI differences, including zero and every linked field."""
    changes = {}
    for path in fields:
        delta = field_info(effective, path, exact=True)[0] - field_info(nominal, path, exact=True)[0]
        if delta != expected.get(path, 0):
            raise ValueError('Écart physique différent du plan pour ' + path)
        if delta:
            mm = float(delta * 1000)
            if not math.isfinite(mm) or Fraction(str(mm)) != delta * 1000:
                raise ValueError('Écart non représentable en mm pour ' + path)
            changes[path] = mm
    if changes.keys() != expected.keys():
        raise ValueError('Champ étranger à la grille de fabrication')
    return changes


def _projections(inputs, assembly, sid, geometry_sha256):
    # The audit fingerprints the complete native design, whereas the played
    # program's profile_sha256 describes only its segments.
    rows = audit.geometries('assembly', assembly, inputs['context'], inputs['projections'])
    for p, design, metadata, issue in rows:
        if issue is not None or design is None:
            raise ValueError('Géométrie indisponible pour ' + sid + ' / ' + p['id'])
        yield dict(scenario=sid, projection=p['id'], issue=None, geometry_sha256=geometry_sha256,
                   piece_order=list(assembly['pieces']), profile_sha256=native.fingerprint(design.as_dict()),
                   metadata_sha256=native.fingerprint(metadata))


def _grid(plan, inputs):
    nominal, parsed = plan['nominal'], plan['parsed']
    shifts = robust._shifts(parsed)
    points, assemblies, fingerprints, geometry = [], {}, set(), []
    nominal_id = None
    for scenario in parsed['scenarios']:
        sid, coefficients = scenario['id'], scenario['coefficients']
        count = sum(value != 0 for value in coefficients.values())
        if sid in assemblies or scenario['nominal'] is not (count == 0):
            raise ValueError('Identifiant répété ou point nominal incohérent')
        try:
            effective = scenarios.perturb(nominal, parsed, scenario, 'assembly')
        except scenarios.ScenarioUnavailable as exc:
            raise ValueError('Écart de fabrication non représentable pour ' + sid) from exc
        scenarios.check_mask(nominal, effective, parsed, 'assembly')
        changes = _millimetres(nominal, effective, parsed['exposed_fields'], dict(shifts[sid]))
        fingerprint = native.fingerprint(effective)
        if fingerprint in fingerprints:
            raise ValueError('Géométrie répétée sur la grille de fabrication')
        fingerprints.add(fingerprint)
        geometry.extend(_projections(inputs, effective, sid, fingerprint))
        assemblies[sid] = play._encode(effective)
        if scenario['nominal']:
            if nominal_id is not None or assemblies[sid] != play._encode(nominal):
                raise ValueError('Assemblage nominal répété ou différent')
            nominal_id = sid
        kind = 'nominal' if not count else 'isolated' if count == 1 else 'joint'
        points.append(dict(id=sid, nominal=scenario['nominal'], kind=kind, coefficients=dict(coefficients),
                           shifts_mm=changes, geometry_sha256=fingerprint))
    if nominal_id is None or geometry != plan['geometry']:
        raise ValueError('Ordre, projections ou empreintes différents de la grille passive')
    return dict(nominal=nominal_id, points=points, assemblies=assemblies)


def reconstruct(passive_prepared, candidate, search_sha256, export):
    """Replay the audited points in declaration order, without search or simulation."""
    folder = play._source(passive_prepared)
    manifest, plans = robust._checked(folder)
    identity = robust._identity(manifest, plans)
    if search_sha256 != play._hash(play._encode(identity)):
        raise ValueError('Campagne passive étrangère ou modifiée')
    indices = [i for i, row in enumerate(manifest['candidates']) if row['id'] == candidate]
    if len(indices) != 1:
        raise ValueError('Variante absente ou répétée')
    index = indices[0]
    row, plan, plan_id = manifest['candidates'][index], plans[index], identity['plans'][index]
    _check_export(export, row, plan_id, plan, search_sha256)
    # Reopen only this JOB for the material context and native projections.
    inputs, reopened = audit.load_inputs(folder / row['job'])
    if inputs['kind'] != 'assembly' or native.fingerprint(native.identity_plan(reopened)) != plan_id['sha256']:
        raise ValueError('Plan natif modifié pendant la relecture')
    return dict(candidate=candidate, plan_sha256=plan_id['sha256'], **_grid(plan, inputs))
