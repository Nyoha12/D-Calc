"""Compile and re-admit a bounded set of native manufacturing JOBs.

This module neither publishes the files nor evaluates a spectrum. Each JOB
retains the original assembly request and its historical links. The candidate
stock is its nominal point, not the assembly from which the search started.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import assembly_path, assembly_tolerances, tolerance_audit as audit
from .assembly_play import _encode, _hash, _match, _source
from .assembly_selection import select_assembly
from ..geometry.assemblies import digest, field_info
from ..optimization.design_contract import identifier, integer, number, obj, read_request
from ..reporting.regime_reference import file_sha256, safe_path

SCHEMA = 'dcalc.assembly_robust.v1'
LINKS = 'dcalc.assembly_robust.links.v1'
_PATHS = {'config', 'assembly', 'request', 'tolerances', 'search', 'selected_dir'}


def _neighborhood(contract, selected, search):
    from ..optimization.assembly_neighborhood import neighborhood
    return neighborhood(contract, selected, search)


def _declarations(paths):
    doc, search_source = read_request(paths['search'])
    obj(doc, {'schema', 'search'}, 'recherche', {'schema', 'search'})
    if doc['schema'] != SCHEMA:
        raise ValueError('Version de recherche robuste inconnue')
    raw, source = read_request(paths['tolerances'])
    fields = assembly_tolerances._FIELDS
    obj(raw, fields, 'tolérances', fields)
    if raw['schema'] != assembly_tolerances.SCHEMA or raw['mode'] not in ('nominal', 'selected'):
        raise ValueError('Version ou mode des tolérances inconnu')
    if (paths['selected_dir'] is not None) != (raw['mode'] == 'selected'):
        raise ValueError('Le mode selected exige --selected-dir, le mode nominal l’exclut')
    return doc['search'], search_source, raw, source, assembly_tolerances._scenarios(raw)


def _check_stock(contract, selected, rows):
    """Check stock against the original locks, not a new mask built on a trial."""
    choice = selected['origin']['selection']
    alternative = None
    if choice is not None:
        alternative = next(a for a in contract.catalogue if a['id'] == choice['alternative'])
    expected = 'nominal' if alternative is None else alternative['id']
    seen = set()
    for row in rows:
        key = identifier(row['id'], 'candidat')
        if key in seen or row['alternative'] != expected:
            raise ValueError('Identifiant de candidat répété ou alternative modifiée')
        seen.add(key)
        stock = row['assembly']
        contract.check_locks(stock, alternative)
        actual = [field_info(stock, v['fields'][0])[0] for v in contract.variables]
        values = [number(value, 'variable SI') for value in row['variables_si']]
        if values != actual or digest(stock) != row['assembly_sha256']:
            raise ValueError('Variables ou empreinte incohérentes avec les pièces du candidat')
    if (rows[0]['assembly_sha256'] != selected['origin']['assembly_sha256']
            or _encode(rows[0]['assembly']) != _encode(selected['assembly'])
            or any(rows[0]['levels'].values())):
        raise ValueError('Centre de recherche modifié')


def trials(config, assembly, request, tolerances, search, folder, *, selected_dir=None):
    """Return {relative path: bytes}, manifest. No destination need exist."""
    paths = assembly_tolerances._inputs(config, assembly, request, tolerances, selected_dir)
    paths['search'] = str(_source(search))
    folder = safe_path(folder, exists=False).resolve()
    if selected_dir is not None and folder.is_relative_to(paths['selected_dir']):
        raise ValueError('Les essais doivent rester hors du résultat de sélection')
    spec, search_source, raw, source, scenarios = _declarations(paths)
    args = paths['config'], paths['assembly'], paths['request']
    contract, _ = assembly_path.load_inputs(*args)
    selected = select_assembly(*args, result_dir=paths['selected_dir'])
    origin = selected['origin']
    inputs = {k: dict(v, path=str(contract.source_paths[k])) for k, v in contract.input_files.items()}
    if inputs != origin['inputs']:
        raise ValueError('Entrées modifiées pendant la sélection')
    # select_assembly freezes variables and removes derived links for played
    # search. Manufacturing requires the *unmodified* physical declaration.
    declaration = _encode(contract.request)
    result = _neighborhood(contract, selected, spec)
    rows = result['candidates']
    limit = integer(spec['max_candidates'], 1, 16, 'max_candidates')
    if not rows or len(rows) + len(result['skipped']) > limit:
        raise ValueError('Nombre de candidats hors budget')
    count = len(rows) * len(scenarios) * len(contract.projections)
    if count > audit.LIMITS['projections']:
        raise ValueError('Budget global de projections dépassé avant préparation des JOB')
    _check_stock(contract, selected, rows)

    files, candidates = {}, []
    for index, row in enumerate(rows, 1):
        directory = f'trial-{index:03d}/'
        stock = _encode(row['assembly'])
        files[directory + 'assembly.json'] = stock
        record = {k: row[k] for k in ('id', 'variables_si', 'alternative', 'levels', 'assembly_sha256')}
        candidates.append(dict(record, stock_sha256=_hash(stock), job=directory + 'job.json'))
    manifest = dict(schema=LINKS, paths=paths, origin=origin, mode=raw['mode'], sampling=raw['sampling'],
                    tolerances=source, search_source=search_source, search=spec,
                    request_sha256=_hash(declaration), candidates=candidates, skipped=result['skipped'])
    files['links.json'] = _encode(manifest)
    # Bind even byte-identical requests to their particular study and trial.
    # No extra metadata keys are added to the strict native JOB format.
    fingerprint = _hash(files['links.json'])
    for index, row in enumerate(candidates, 1):
        directory = Path(row['job']).parent
        name = f'request_{index:03d}_{fingerprint}.json'
        config_ref = os.path.relpath(paths['config'], folder / directory)
        job = dict(schema_version=audit.SCHEMA, scenarios=scenarios, uncertainties=raw['uncertainties'],
                   coverage=raw['coverage'], budgets=raw['budgets'],
                   input=dict(kind='assembly', config=config_ref,
                              assembly='assembly.json', assembly_request=name))
        files[(directory / name).as_posix()] = declaration
        files[row['job']] = _encode(job)
    return files, manifest


def _match_trials(folder, files, candidates):
    directories = {f'trial-{i:03d}' for i in range(1, len(candidates) + 1)}
    if not folder.is_dir() or {p.name for p in folder.iterdir()} != directories | {'links.json'}:
        raise ValueError('Contenu du dossier des essais différent de la préparation')
    links = files['links.json']
    if file_sha256(folder / 'links.json', maximum=len(links)) != _hash(links):
        raise ValueError('Manifeste des essais différent de la préparation')
    for name in directories:
        local = {key.split('/', 1)[1]: data for key, data in files.items() if key.startswith(name + '/')}
        directory = safe_path(folder / name)
        if not directory.is_dir():
            raise ValueError('Dossier d’essai attendu : ' + name)
        _match(directory, local)


def _check_plan(folder, native, plan, row, files, manifest):
    expected = {k: v for k, v in manifest['origin']['inputs'].items()
                if k not in ('assembly', 'request')}
    job = folder / row['job']
    references = [
        ('job', 'job', job.name, _hash(files[row['job']])),
        ('assembly', 'nominal', 'assembly.json', row['stock_sha256']),
        ('assembly_request', 'native_request', plan['job']['input']['assembly_request'],
         manifest['request_sha256']),
    ]
    for key, field, name, sha256 in references:
        if _hash(_encode(plan[field])) != sha256:
            raise ValueError('Déclaration du plan différente du candidat : ' + key)
        expected[key] = dict(path=str(job.parent / name), name=name, sha256=sha256, read=True)
    # Native plans retain basenames and hashes. Verify the absolute sources too,
    # including the database and optional variant rules resolved from CONFIG.
    actual = {k: dict(v, path=native['sources'][k]['path']) for k, v in plan['input_files'].items()}
    if actual != expected or native['job_path'] != job:
        raise ValueError('Entrées du calcul différentes du candidat')


def admit(folder, files, manifest):
    """Validate a staged or published study and return native plans in trial order."""
    folder = _source(folder)
    paths = obj(manifest.get('paths'), _PATHS, 'sources', _PATHS)
    rows = manifest['candidates']
    if not 1 <= len(rows) <= 16 or files.get('links.json') != _encode(manifest):
        raise ValueError('Manifeste des essais incohérent')
    _match_trials(folder, files, rows)
    plans, total = [], {}
    for index, row in enumerate(rows, 1):
        if row['job'] != f'trial-{index:03d}/job.json':
            raise ValueError('Ordre des JOB incohérent')
        native, plan = audit.load_inputs(folder / row['job'])
        _check_plan(folder, native, plan, row, files, manifest)
        for key, value in plan['minimum_grid_cost'].items():
            total[key] = total.get(key, 0) + value
            if total[key] > audit.LIMITS[key]:
                raise ValueError('Budget global des grilles minimales dépassé : ' + key)
        plans.append(plan)
    # Catch edits made while subsequent trials were being read, including
    # changes to the verified selection, its original inputs and the DB.
    if trials(**paths, folder=folder)[0] != files:
        raise ValueError('Sources modifiées pendant la préparation des essais')
    _match_trials(folder, files, rows)
    return plans
