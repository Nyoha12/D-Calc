"""Bounded references to one campaign. Only the native readers can establish evidence."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import stat

import yaml

from ..optimization.design_contract import identifier, obj, read_request
from ..reporting.regime_reference import file_sha256, safe_path


SCHEMA = 'dcalc.assembly_campaign.v1'
_MAX_CANDIDATES = 16
_MAX_POINTS = 65
_GRID = ('candidate', 'prepared')
_RESULT = ('candidate', 'point', 'directory')


def _path(value, parent):
    if not isinstance(value, (str, Path)) or not str(value).strip() or '\0' in str(value):
        raise ValueError('Chemin de campagne invalide')
    # Inspect the original components before resolving ".." or following links.
    try:
        return safe_path(parent / value).resolve(strict=True)
    except (ValueError, OSError) as exc:
        raise ValueError(f'Chemin absent ou non sûr · {value}') from exc


def _directory(value, parent, used):
    path = _path(value, parent)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f'Dossier attendu pour la campagne · {path}')
    key = info.st_dev, info.st_ino
    if key in used:
        raise ValueError(f'Dossier de campagne attribué plusieurs fois · {path}')
    used.add(key)
    return str(path)


def _rows(values, fields, from_file, label='results'):
    if fields == _GRID:
        label = 'grids'
    limit = _MAX_CANDIDATES if fields == _GRID else _MAX_CANDIDATES * _MAX_POINTS
    if from_file and not isinstance(values, list):
        raise ValueError('Liste attendue pour ' + label)
    if from_file and len(values) > limit:
        raise ValueError('Trop d’affectations pour ' + label)
    if isinstance(values, (str, bytes, Mapping)):
        raise ValueError('Série d’affectations attendue pour ' + label)
    try:
        rows = iter(values)
    except TypeError as exc:
        raise ValueError('Série d’affectations attendue pour ' + label) from exc
    for index, row in enumerate(rows):
        if index >= limit:
            raise ValueError('Trop d’affectations pour ' + label)
        if from_file:
            obj(row, fields, label, fields)
            yield tuple(row[k] for k in fields)
        elif isinstance(row, (tuple, list)) and len(row) == len(fields):
            yield row
        else:
            raise ValueError('Affectation invalide pour ' + label)


def _check_source(source):
    if file_sha256(source['path'], maximum=2 * 1024**2) != source['sha256']:
        raise ValueError('Inventaire modifié pendant la lecture')


def _resolve(comparison, grids, results, attempts, inventory):
    parent = Path.cwd()
    source = None
    if inventory is not None:
        if (comparison is not None or next(_rows(grids, _GRID, False), None) is not None
                or next(_rows(results, _RESULT, False), None) is not None
                or next(_rows(attempts, _RESULT, False, 'attempts'), None) is not None):
            raise ValueError('Inventaire et dossiers directs ne peuvent pas être combinés')
        path = _path(inventory, parent)
        data, info = read_request(path)
        obj(data, ('schema', 'comparison', 'grids', 'results', 'attempts'), 'inventaire', ('schema', 'comparison'))
        if data['schema'] != SCHEMA:
            raise ValueError('Schéma d’inventaire de campagne inconnu')
        source = dict(path=str(path), sha256=info['sha256'])
        parent = path.parent
        comparison, grids, results = data['comparison'], data.get('grids', []), data.get('results', [])
        attempts = data.get('attempts', [])

    if comparison is None:
        raise ValueError('Dossier de comparaison ou inventaire requis')
    used, prepared, runs = set(), {}, {}
    root = _directory(comparison, parent, used)
    for candidate, path in _rows(grids, _GRID, source is not None):
        identifier(candidate, 'grids.candidate')
        if candidate in prepared:
            raise ValueError('Grille répétée pour ' + candidate)
        prepared[candidate] = _directory(path, parent, used)

    declared = {k: set() for k in prepared}
    history = {}
    for label, rows in (('results', results), ('attempts', attempts)):
        for candidate, point, path in _rows(rows, _RESULT, source is not None, label):
            identifier(candidate, label + '.candidate')
            identifier(point, label + '.point')
            points = declared.setdefault(candidate, set())
            if len(declared) > _MAX_CANDIDATES:
                raise ValueError('Plus de 16 variantes dans la campagne')
            points.add(point)
            if len(points) > _MAX_POINTS:
                raise ValueError('Plus de 65 points pour ' + candidate)
            if label == 'results':
                group = runs.setdefault(candidate, {})
                if point in group:
                    raise ValueError('Point répété pour ' + candidate + ' / ' + point)
                group[point] = _directory(path, parent, used)
            else:
                # A subsequent successful run must not erase the cost of earlier attempts.
                batch = history.setdefault(candidate, {}).setdefault(point, [])
                batch.append(_directory(path, parent, used))

    if source is not None:
        _check_source(source)
    value = dict(comparison=root, grids=prepared, results=runs, source=source)
    if history:
        value['attempts'] = history
    return value


def resolve(*, comparison=None, grids=(), results=(), attempts=(), inventory=None):
    """Resolve either direct pairs/triples or one JSON/YAML file, without reading any run."""
    try:
        return _resolve(comparison, grids, results, attempts, inventory)
    except (OSError, RecursionError, yaml.YAMLError) as exc:
        raise ValueError('Inventaire ou chemin de campagne illisible') from exc


def verify(resolved):
    """Recheck the inventory bytes and directory references after native readback."""
    try:
        source = resolved['source']
        if source is not None:
            _check_source(source)  # Reject edited bytes before visiting any new references.
            current = resolve(inventory=source['path'])
        else:
            runs = ((c, p, path) for c, points in resolved['results'].items() for p, path in points.items())
            attempts = ((c, p, path) for c, points in resolved.get('attempts', {}).items()
                        for p, paths in points.items() for path in paths)
            current = resolve(comparison=resolved['comparison'], grids=resolved['grids'].items(),
                              results=runs, attempts=attempts)
    except (AttributeError, KeyError, OSError, TypeError) as exc:
        raise ValueError('Références de campagne incomplètes') from exc
    if current != resolved:
        raise ValueError('Inventaire ou affectations modifiés pendant la relecture')
