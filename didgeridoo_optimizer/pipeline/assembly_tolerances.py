"""Compile an explicit local manufacturing study on one native assembly.

Selection is optional, optimization is never performed. The tolerance JOB
retains the *original* physical links, including those frozen for played
search. Its input name binds the native plan to this exact selection.
"""
from __future__ import annotations

from itertools import product
import os
from pathlib import Path
import tempfile

from . import tolerance_audit as audit
from .assembly_play import _encode, _hash, _match, _source, _write
from .assembly_selection import select_assembly
from ..optimization.design_contract import identifier, integer, obj, read_request
from ..reporting.regime_reference import safe_path

SCHEMA = 'dcalc.assembly_tolerances.v1'
_FIELDS = {'schema', 'mode', 'sampling', 'coverage', 'uncertainties', 'budgets'}
_PATHS = {'config', 'assembly', 'request', 'tolerances', 'selected_dir'}


def _scenarios(spec):
    """Bound the Cartesian product before expansion. One dimension has only two ends."""
    mode = spec['sampling']
    if mode not in ('axes', 'corners', 'axes_and_corners'):
        raise ValueError('Échantillonnage attendu parmi axes, corners et axes_and_corners')
    budget = obj(spec['budgets'], audit.LIMITS, 'budgets', audit.LIMITS)
    limits = {k: integer(budget[k], 1, high, 'budgets.' + k) for k, high in audit.LIMITS.items()}
    us = spec['uncertainties']
    if not isinstance(us, list) or not 1 <= len(us) <= limits['uncertainties']:
        raise ValueError('Liste d’incertitudes vide ou hors budget')
    names = []
    for u in us:
        fields = {'id', 'fields', 'delta', 'origin'}
        obj(u, fields, 'incertitude', fields)
        names.append(identifier(u['id'], 'incertitude.id'))
    if len(set(names)) != len(names):
        raise ValueError('Identifiants d’incertitude répétés')
    n = len(names)
    axes = mode != 'corners'
    corners = mode == 'corners' or (mode == 'axes_and_corners' and n > 1)
    count = 1 + (2*n if axes else 0) + (2**n if corners else 0)
    if count > limits['scenarios']:
        raise ValueError(f'{count} scénarios dépassent le budget de {limits["scenarios"]}')

    def row(name, values):
        return dict(id=name, coefficients=dict(zip(names, values, strict=True)))

    rows = [row('nominal', [0]*n)]
    if axes:
        for i in range(n):
            for sign, value in (('minus', -1), ('plus', 1)):
                values = [0]*n
                values[i] = value
                rows.append(row(f'axis{i+1}_{sign}', values))
    if corners:
        for vector in product((-1, 1), repeat=n):
            suffix = ''.join('m' if x < 0 else 'p' for x in vector)
            rows.append(row('corner_' + suffix, vector))
    return rows


def _inputs(config, assembly, request, tolerances, selected_dir):
    paths = dict(config=config, assembly=assembly, request=request, tolerances=tolerances)
    resolved = {key: str(_source(path)) for key, path in paths.items()}
    resolved['selected_dir'] = None if selected_dir is None else str(_source(selected_dir))
    return resolved


def _compile(paths, folder):
    raw, source = read_request(paths['tolerances'])
    obj(raw, _FIELDS, 'tolérances', _FIELDS)
    if raw['schema'] != SCHEMA or raw['mode'] not in ('nominal', 'selected'):
        raise ValueError('Version ou mode des tolérances inconnu')
    if (paths['selected_dir'] is not None) != (raw['mode'] == 'selected'):
        raise ValueError('Le mode selected exige --selected-dir, le mode nominal l’exclut')
    scenarios = _scenarios(raw)
    original, request = read_request(paths['request'])
    selected = select_assembly(paths['config'], paths['assembly'], paths['request'],
                               result_dir=paths['selected_dir'])
    origin = selected['origin']
    if request['sha256'] != origin['inputs']['request']['sha256']:
        raise ValueError('Demande modifiée pendant la sélection')

    # Use the selected physical stock. Keep the historical REQUEST, so native
    # parse_scenarios checks equal fields and derived formulas on this stock.
    # No catalogue entry, search variable or q is optimized by tolerance_audit.
    stock, declaration = _encode(selected['assembly']), _encode(original)
    manifest = dict(schema='dcalc.assembly_tolerances.links.v1', paths=paths, origin=origin,
                    configurations=selected['configurations'], mode=raw['mode'], sampling=raw['sampling'],
                    tolerances=source, assembly_sha256=_hash(stock), request_sha256=_hash(declaration))
    links = _encode(manifest)
    # The native JOB has no metadata extension. Its reference to this filename
    # distinguishes even physically identical stock from a different selection.
    name = 'request_' + _hash(links) + '.json'
    job = dict(schema_version=audit.SCHEMA, scenarios=scenarios, uncertainties=raw['uncertainties'],
               coverage=raw['coverage'], budgets=raw['budgets'],
               input=dict(kind='assembly', config=os.path.relpath(paths['config'], folder),
                          assembly='assembly.json', assembly_request=name))
    files = {'assembly.json': stock, name: declaration, 'links.json': links, 'job.json': _encode(job)}
    return files, manifest


def _preflight(folder, files, manifest):
    _match(folder, files)
    native, plan = audit.load_inputs(folder / 'job.json')
    # Bind the actual native read to both the published files and original
    # analysis context. Recreate selection and source identities after the read.
    wanted = {k: v['sha256'] for k, v in manifest['origin']['inputs'].items()
              if k not in ('assembly', 'request')}
    wanted.update(job=_hash(files['job.json']), assembly=manifest['assembly_sha256'],
                  assembly_request=manifest['request_sha256'])
    if {k: v['sha256'] for k, v in plan['input_files'].items()} != wanted:
        raise ValueError('Entrées du calcul différentes du montage retenu')
    if _compile(_inputs(**manifest['paths']), folder)[0] != files:
        raise ValueError('Sources modifiées pendant la préparation')
    _match(folder, files)
    unavailable = [dict(projection=p['id'], configuration=p['configuration'], id=c['id'],
                        role=c['role'], observable=c['observable'], reason=c['unsupported_reason'])
                   for p in native['projections'] for c in p['template'].criteria if c['unsupported_reason']]
    return plan, manifest, unavailable


def _admit(prepared):
    folder = _source(prepared)
    stored, _ = read_request(_source(folder / 'links.json'))
    if not isinstance(stored, dict):
        raise ValueError('Manifeste des tolérances absent ou incorrect')
    paths = obj(stored.get('paths'), _PATHS, 'sources', _PATHS)
    files, manifest = _compile(_inputs(**paths), folder)
    return _preflight(folder, files, manifest)


def _checked(prepared):
    plan, manifest, _ = _admit(prepared)
    return plan, manifest


def checked_tolerance(prepared):
    """Return a fresh native plan for the strict sensitivity reader."""
    return _checked(prepared)[0]


def _describe(folder, plan, manifest, unavailable, status):
    configurations = manifest['configurations']
    parsed = plan['parsed']
    # Membership is not a prediction of influence. Hidden stock is included.
    mounts = {field: [cid for cid, c in configurations.items() if field.split('.')[1] in c['component_ids']]
              for field in parsed['exposed_fields']}
    issues = [dict(scenario=g['scenario'], projection=g['projection'], **g['issue'])
              for g in plan['geometry'] if g['issue']]
    return dict(ok=True, status=status, mode=manifest['mode'], sampling=manifest['sampling'],
                job=None if folder is None else str(folder / 'job.json'),
                selection=manifest['origin']['selection'], configurations=configurations,
                coverage=plan['job']['coverage'], scenarios=parsed['scenarios'],
                uncertainties=parsed['uncertainties'], mounted_in=mounts,
                projections=len(plan['geometry']), minimum_grid_cost=plan['minimum_grid_cost'],
                budgets=plan['budgets'], uncovered=plan['uncovered'], unavailable=unavailable,
                geometry_issues=issues,
                continuous_robustness_certified=False, physical_validation=False)


def prepare_tolerance(config, assembly, request, tolerances, *, selected_dir=None, output_dir=None,
                      dry_run=False):
    """Validate all finite geometries before publication. Never run the audit."""
    paths = _inputs(config, assembly, request, tolerances, selected_dir)
    if output_dir is None and not dry_run:
        raise ValueError('Destination requise pour préparer les tolérances')
    dest = None if output_dir is None else safe_path(output_dir, exists=False)
    if dest is not None:
        if dest.exists() or dest.name in ('', '.', '..'):
            raise FileExistsError('Destination nouvelle requise')
        dest = dest.parent.resolve(strict=True) / dest.name
        if selected_dir is not None and dest.is_relative_to(paths['selected_dir']):
            raise ValueError('La préparation doit rester hors du résultat de sélection')
    with tempfile.TemporaryDirectory(dir=None if dest is None else dest.parent) as temp:
        stage = Path(temp).resolve()
        files, manifest = _compile(paths, stage)
        _write(stage, files)
        preview = _preflight(stage, files, manifest)
        if dry_run:
            return _describe(None, *preview, 'preview')
        # A sibling gives the same relative references. Publish job.json last.
        safe_path(dest, exists=False).mkdir()
        _write(dest, files)
    return _describe(dest, *_preflight(dest, files, manifest), 'prepared')


def check_tolerance(prepared):
    return _describe(_source(prepared), *_admit(prepared), 'checked')


def render_tolerance(result):
    source = ('assemblage nominal' if result['mode'] == 'nominal'
              else 'sélection ' + result['selection']['alternative'])
    cost = result['minimum_grid_cost']
    sampling = {'axes': 'axes séparés', 'corners': 'coins', 'axes_and_corners': 'axes et coins'}
    lines = [f"Tolérances de fabrication · {source} · nominal et {sampling[result['sampling']]}",
             'Positions fixes. Les écarts de fabrication peuvent sortir des bornes de recherche.',
             f"{len(result['scenarios'])} scénarios · {result['projections']} projections au total",
             f"Grilles minimales · {cost['spectral_calls']} appels spectraux · "
             f"{cost['frequencies']} fréquences · {cost['segments']} segments",
             'Préparation sans simulation. Aucune certification du continuum ni du jeu.']
    if result['job']:
        lines.append('JOB · ' + result['job'])
    for u in result['uncertainties']:
        lines.append(f"{u['id']} ±{u['delta']['value']} {u['delta']['unit']} · {u['origin']}")
        for field in u['fields']:
            names = ', '.join(result['mounted_in'][field]) or 'aucun montage'
            lines.append(f'  {field} · {names}')
    for g in result['geometry_issues']:
        lines.append(f"{g['scenario']} · {g['projection']} · {g['status']} · {g['reason']}")
    for c in result['unavailable']:
        role = 'Obligation' if c['role'] == 'hard' else 'Demande'
        lines.append(f"{role} non évaluée · {c['configuration']} · {c['projection']}:{c['id']} · "
                     f"{c['observable']} ({c['role']})")
    lines.extend('Portée non couverte · ' + text for text in result['uncovered'])
    return '\n'.join(lines) + '\n'
