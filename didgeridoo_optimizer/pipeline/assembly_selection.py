"""Preserve an assembly search or freeze the verified native witness for play.

This bridge checks physical identity and structural coverage. It neither runs a
spectrum nor infers musical conformity from completion of an assembly search.
"""
from __future__ import annotations

import json

from ..geometry.assemblies import Assembly
from ..optimization.assembly_contract import AssemblyContract
from ..reporting import assembly_path as report
from ..reporting.regime_reference import read_json_source, safe_path
from .assembly_path import load_inputs


def _same(actual, expected, label):
    # JSON identity also distinguishes true from 1, unlike Python equality.
    if report.fingerprint(actual) != report.fingerprint(expected):
        raise ValueError(f'Identité du résultat assembly_path incohérente : {label}')


def _check_plans(plan, parent, worker):
    # Parent, worker and reader can have different imported modules. Only the
    # native checked source sets and the actual calculation declarations bind.
    expected = {k: v for k, v in plan.items() if k != 'provenance'}
    _same({k: v for k, v in parent.items() if k != 'provenance'}, expected, 'plan')
    sources = parent['provenance']['loaded_sources_sha256']
    core = {'didgeridoo_optimizer/' + name for name in (
        'geometry/assemblies.py', 'optimization/assembly_contract.py',
        'pipeline/assembly_path.py', 'reporting/assembly_path.py')}
    if (not core <= sources.keys() or not core <= worker['provenance']['loaded_sources_sha256'].keys()
            or parent['provenance']['versions'] != plan['provenance']['versions']):
        raise ValueError('Provenance du plan assembly_path incomplète')
    _same({k: v for k, v in worker.items() if k != 'provenance'},
          dict(expected, parent_sources_checked_sha256=sources), 'plan exécuté')


def _check_history(result, contract):
    best = result['best']
    if (result['schema_version'] != 'dcalc.assembly_result.v1'
            or result['termination'] != 'catalogue_exhausted'
            or result['discrete_catalogue_exhausted'] is not True
            or result['status'] not in {'conforming', 'hard_conforming_partial_coverage',
                                        'not_fully_covered', 'violated'}
            or not best or best.get('verified') is not True
            or best.get('partial') or best.get('reason') or not best.get('assembly')):
        raise ValueError('Résultat assembly_path partiel ou sans montage final vérifié')
    _same([a['id'] for a in result['alternatives']], [a['id'] for a in contract.catalogue], 'catalogue')
    history = result['history']
    if (len(history) < 2 or best['global_evaluation'] != len(history)
            or result['counters']['evaluations'] != len(history)
            or sum(a['evaluations'] for a in result['alternatives']) + 1 != len(history)
            or result['counters']['candidates'] != len(contract.catalogue)):
        raise ValueError('Historique de vérification incomplet')
    omitted = {'assembly', 'projections', 'bom', 'positions', 'geometry_certificate'}
    _same(history[-1], {k: v for k, v in best.items() if k not in omitted}, 'vérification finale')
    witness = result['search_witness']
    index = witness['global_evaluation']
    if type(index) is not int or not 1 <= index < len(history) or witness['verified'] is not False:
        raise ValueError('Témoin de recherche absent ou ambigu')
    for key in ('global_evaluation', 'alternative', 'variables_si', 'verified', 'criteria'):
        _same(history[index - 1][key], witness[key], 'historique du montage')
    for key in ('alternative', 'variables_si', 'assembly', 'geometry_certificate'):
        _same(witness[key], best[key], 'montage retenu')
    # A played obligation may still be unsupported in this *static* result.
    # Require its original identity, role and target, not a satisfied verdict.
    fields = ('id', 'projection', 'role', 'observable', 'target_si', 'lower_si',
              'upper_si', 'tolerance_si', 'tolerance_dimension')
    _same([[c[k] for k in fields] for c in best['criteria']],
          [[c[k] for k in fields] for c in contract.criteria], 'critères')
    hard = [c for c in best['criteria'] if c['role'] == 'hard']
    resolved = [c['status'] in ('satisfied', 'violated') for c in best['criteria']]
    sampled = all(c['status'] == 'satisfied' for c in hard) and any(resolved)
    discrete = contract.coverage['kind'] == 'discrete'
    conforming = sampled and discrete
    covered = conforming and all(resolved)
    violated = any(c['status'] == 'violated' for c in hard)
    status = ('conforming' if covered else 'hard_conforming_partial_coverage' if conforming
              else 'violated' if violated else 'not_fully_covered')
    expected = dict(status=status, sampled_hard_conforming=sampled,
                    request_fully_covered=covered, hard_conforming=conforming)
    _same(best['search_feasible'], sampled, 'admissibilité du témoin')
    _same({k: result[k] for k in expected}, expected, 'couverture et statut statiques')
    return best


def _select_verified(out, contract, plan):
    bundle = report.read_result(out, contract)
    if not bundle['ok']:
        raise ValueError('Exécution assembly_path non confirmée')
    result, execution = bundle['result'], bundle['execution']
    # The required assembly producer sources always write a terminal marker.
    # The separate historical reader may accept a weaker closure for inspection.
    if execution['completion_assurance'] != 'terminal_commit':
        raise ValueError('Reçu historique sans preuve de clôture terminale')
    manifest, source = read_json_source(out / 'manifest.json')
    _same(source['sha256'], execution['manifest_sha256'], 'manifeste')
    if not {'assembly.json', 'pieces.csv', 'positions.csv', 'criteria.csv'} <= manifest.keys():
        raise ValueError('Livraison du montage incomplète')

    def read_export(name):
        data, info = read_json_source(out / name)
        _same(info['sha256'], manifest[name], name)
        return data

    _check_plans(plan, read_export('plan.json'), result['plan'])
    best = _check_history(result, contract)
    for k in ('status', 'sampled_hard_conforming', 'hard_conforming', 'request_fully_covered'):
        _same(result[k], execution[k], 'reçu de commande')

    # Regenerate from the original declarations, including their stock order.
    # Native JSON exports have sorted keys. Generation checks every lock,
    # linked field, exact derived relation and catalogue override before freeze.
    alternative = next(a for a in contract.catalogue if a['id'] == best['alternative'])
    physical = contract.generate(best['variables_si'], alternative)
    _same(best['assembly'], physical.raw, 'pièces')
    _same(read_export('assembly.json'), physical.raw, 'assemblage exporté')
    _same([p['id'] for p in best['projections']], [p['id'] for p in contract.projections], 'projections')
    certificates = {}
    for p, spec, model in zip(best['projections'], contract.projections, plan['effective_models'], strict=True):
        if p['projection_version'] != 'dcalc.assembly_projection.v1':
            raise ValueError('Version de projection inconnue')
        certificates[p['configuration']] = p['geometry']
        _same(p['effective_request'], spec['request'], 'demande projetée')
        _same(report.fingerprint(p['physical_design']), p['profile_sha256'], 'profil généré')
        _same(p['effective_models'], model, 'modèles')
        for prefix, field in (('design', 'physical_design'), ('request', 'effective_request')):
            name = f"{prefix}_{p['id']}.json"
            if p[prefix + '_file'] != name or name not in manifest:
                raise ValueError('Export manquant ou mal attribué : ' + name)
            _same(read_export(name), p[field], name)
    _same(best['geometry_certificate'],
          dict(configurations=list(certificates.values()), paths=physical.certify_paths()),
          'certificat géométrique')
    selection = dict(candidate=best['global_evaluation'], alternative=alternative['id'],
                     variables_si=best['variables_si'], source_status=result['status'],
                     result_sha256=manifest['result.json'], manifest_sha256=source['sha256'],
                     execution_sha256=report.file_sha256(out / 'execution.json'),
                     completion_assurance=execution['completion_assurance'])
    _same(report.file_sha256(out / 'result.json'), selection['result_sha256'], 'résultat modifié')
    _same(report.read_execution(out), execution, 'clôture modifiée pendant la sélection')
    return physical, selection


def _configurations(physical, request):
    rows = {}
    for cid, config in physical.configurations.items():
        generated = physical.generate(cid)
        rows[cid] = dict(mount=config.get('mount', {}), component_ids=physical.component_ids(cid),
                         positions=generated['positions'], deployed_length_m=generated['deployed_length_m'],
                         profile_sha256=generated['profile_sha256'],
                         projections=[p['id'] for p in request['projections'] if p['configuration'] == cid])
    return rows


def select_assembly(config, assembly, request, *, result_dir=None):
    """Read three native paths. Return detached JSON, without writing or searching.

    Search profiles describe the nominal input, before any catalogue choice.
    Selected profiles describe the verified assembly. A profile hash covers
    generated segments, not the full design with provenance metadata.
    """
    contract, plan = load_inputs(config, assembly, request)
    effective = contract.request
    out = None
    selection = None
    if result_dir is None:
        physical = Assembly(contract.base, contract.context['material_db'], contract.context['config'])
    else:
        out = safe_path(result_dir).resolve(strict=True)
        try:
            physical, selection = _select_verified(out, contract, plan)
        except (KeyError, IndexError, TypeError, AttributeError, StopIteration) as exc:
            raise ValueError('Résultat assembly_path incomplet ou invalide') from exc
        effective['variables'] = []
        effective.pop('catalogue', None)
        effective.pop('derived', None)
        AssemblyContract(effective, physical, contract.context)
    configurations = _configurations(physical, effective)
    inputs = {}
    for name, metadata in contract.input_files.items():
        path = contract.source_paths[name]
        if (report.file_sha256(path) if path.exists() else None) != metadata['sha256']:
            raise ValueError('Entrée modifiée pendant la sélection : ' + name)
        inputs[name] = dict(metadata, path=str(path))
    origin = dict(mode='search' if out is None else 'selected', inputs=inputs,
                  result_dir=None if out is None else str(out), selection=selection,
                  assembly_sha256=physical.sha256, parent_sha256=contract.parent_sha256)
    value = dict(assembly=physical.raw, request=effective, origin=origin,
                 configurations=configurations)
    json.dumps(value, allow_nan=False)
    return value
