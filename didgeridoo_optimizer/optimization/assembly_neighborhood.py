"""Finite physical changes around a nominal or verified assembly.

Only original request variables can move. Levels are design choices, distinct
from subsequent fabrication errors. No file I/O, spectra or search here.
"""
from __future__ import annotations

from copy import deepcopy
from itertools import product

from ..geometry.assemblies import (
    Assembly, InvalidAssembly, digest, exact_quantity, field_info, set_field)
from .assembly_contract import bounds, physical_expression
from .design_contract import InvalidRequest, identifier, integer, obj


def _directions(search, variables):
    fields = {'sampling', 'directions', 'levels', 'max_candidates'}
    obj(search, fields, 'search', fields)
    budget = integer(search['max_candidates'], 1, 16, 'max_candidates')
    mode, directions, levels = search['sampling'], search['directions'], search['levels']
    if mode not in ('axes', 'grid'):
        raise InvalidRequest('sampling: axes ou grid requis')
    if not isinstance(directions, list) or not directions or not isinstance(levels, list) or not levels:
        raise InvalidRequest('directions et levels: listes non vides requises')
    # Even duplicates, collisions and out-of-bounds points cost a slot. Check
    # the linear lower bound before raising a possibly large number to a power.
    n, m = len(directions), len(levels)
    if 1 + n*m > budget or (mode == 'grid' and (1 + m)**n > budget):
        raise InvalidRequest('budget max_candidates dépassé, centre compris')
    if any(type(x) is not int or x == 0 for x in levels) or len(set(levels)) != m:
        raise InvalidRequest('levels: entiers distincts non nuls requis')

    names = [v['id'] for v in variables]
    vectors = {}
    for direction in directions:
        obj(direction, {'id', 'offsets'}, 'direction', {'id', 'offsets'})
        name = identifier(direction['id'], 'direction.id')
        if name in vectors:
            raise InvalidRequest('direction dupliquée: ' + name)
        offsets = obj(direction['offsets'], names, 'offsets')
        delta = {key: exact_quantity(q, 'length')[0] for key, q in offsets.items()}
        if not any(delta.values()):
            raise InvalidRequest('direction vide ou nulle: ' + name)
        vectors[name] = tuple(delta.get(k, 0) for k in names)
    return vectors


def _levels(search, vectors):
    levels = search['levels']
    if search['sampling'] == 'grid':
        for row in product([0, *levels], repeat=len(vectors)):
            yield dict(zip(vectors, row, strict=True))
    else:
        centre = dict.fromkeys(vectors, 0)
        yield centre
        for direction in vectors:
            for level in levels:
                yield {**centre, direction: level}


def _assembly(contract, raw):
    return Assembly(raw, contract.context['material_db'], contract.context['config'])


def _geometry(assembly):
    # Construction alone does not check fit, spare stock or native CONFIG.
    for cid in assembly.configurations:
        assembly.generate(cid)
    assembly.certify_paths()


def _centre(contract, selected):
    """Bind the in-memory centre to the inputs already read by select_assembly."""
    origin = selected['origin']
    inputs = {k: dict(v, path=str(contract.source_paths[k])) for k, v in contract.input_files.items()}
    if origin['parent_sha256'] != contract.parent_sha256 or origin['inputs'] != inputs:
        raise InvalidRequest('sources du centre différentes de la demande')
    selection = origin['selection']
    if origin['mode'] == 'search' and selection is None:
        # A catalogue may have no neutral entry. Never choose its first item.
        alternative = None
        physical = _assembly(contract, contract.base)
    elif origin['mode'] == 'selected' and isinstance(selection, dict):
        alternative = next((a for a in contract.catalogue if a['id'] == selection['alternative']), None)
        if alternative is None:
            raise InvalidRequest('alternative du centre inconnue')
        physical = contract.generate(selection['variables_si'], alternative)
    else:
        raise InvalidRequest('mode du centre incohérent')
    if origin['assembly_sha256'] != physical.sha256 or digest(selected['assembly']) != physical.sha256:
        raise InvalidRequest('assemblage du centre incohérent')
    contract.check_locks(physical.raw, alternative)
    _geometry(physical)
    return physical, alternative


def _shift(contract, raw, point):
    # The native decimal setter preserves unchanged quantities (including
    # their units), tries m/cm/mm exactly and rejects unrepresentable values.
    shifted = deepcopy(raw)
    for variable, value in zip(contract.variables, point, strict=True):
        for path in variable['fields']:
            set_field(shifted, path, value)
    for relation in contract.derived:  # already in dependency order
        value, _, _ = physical_expression(relation['expression'], shifted)
        lo, hi, _ = bounds(relation)
        if not lo <= value <= hi:
            raise InvalidRequest('relation dérivée hors bornes: ' + relation['id'])
        set_field(shifted, relation['field'], value)
    return shifted


def neighborhood(contract, selected, search):
    """Enumerate a bounded, ordered set. The first row is always the exact centre.

    Use the *original* assembly_path contract even for a frozen selection.
    Stable IDs denote attempted positions, so exclusions never shift later IDs.
    """
    vectors = _directions(search, contract.variables)
    try:
        centre, alternative = _centre(contract, selected)
    except (KeyError, TypeError, AttributeError) as exc:
        raise InvalidRequest('centre incomplet') from exc
    raw = centre.raw
    start = tuple(field_info(raw, v['fields'][0], exact=True)[0] for v in contract.variables)
    limits = [bounds(v)[:2] for v in contract.variables]
    candidates, skipped, seen = [], [], {}
    for index, levels in enumerate(_levels(search, vectors), 1):
        row = dict(id=f'candidate_{index:03d}', levels=levels)
        # With one frozen alternative, the exact independent coordinates
        # uniquely determine all physical fields, regardless of notation.
        point = tuple(x + sum(levels[k] * d[i] for k, d in vectors.items())
                      for i, x in enumerate(start))
        if point in seen:
            skipped.append(dict(row, reason='duplicate', detail=seen[point]))
            continue
        physical = centre
        if index != 1:
            outside = [v['id'] for v, x, (lo, hi) in zip(contract.variables, point, limits, strict=True)
                       if not lo <= x <= hi]
            if outside:
                skipped.append(dict(row, reason='outside_bounds', detail=', '.join(outside)))
                continue
            try:
                shifted = _shift(contract, raw, point)
            except (InvalidAssembly, OverflowError) as exc:
                skipped.append(dict(row, reason='unrepresentable', detail=str(exc)))
                continue
            except InvalidRequest as exc:
                skipped.append(dict(row, reason='invalid_relation', detail=str(exc)))
                continue
            # Any remaining lock mismatch is an internal inconsistency, not
            # an ordinary rejected point. Fail closed instead of hiding it.
            contract.check_locks(shifted, alternative)
            try:
                physical = _assembly(contract, shifted)
                _geometry(physical)
            except ValueError as exc:
                skipped.append(dict(row, reason='invalid_geometry', detail=str(exc)))
                continue
        seen[point] = row['id']
        candidates.append(dict(row, assembly=physical.raw, assembly_sha256=physical.sha256,
                               variables_si=list(map(float, point)),
                               alternative='nominal' if alternative is None else alternative['id']))
    return dict(candidates=candidates, skipped=skipped)
