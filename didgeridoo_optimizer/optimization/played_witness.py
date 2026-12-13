"""An opt-in constraint on early termination, independent of native scoring.

Only the assembly reader, after native verification, establishes programme
conformity. During the search, a rejection here just means "keep looking".
"""
from __future__ import annotations

from pathlib import Path
import re

from ..nonlinear.passive_resonator import digest
from .design_contract import identifier, obj
from .played_intervals import compare_intervals, validate_intervals


KEY = 'assembly_interval_stop'
STUDY_KEY = 'assembly_study_stop'
_FIELDS = {'links', 'comparisons'}
_STUDY_FIELDS = _FIELDS | {'study', 'study_source'}
_LINK = {'id', 'scenario', 'configuration', 'projection', 'criterion',
         'windows', 'role', 'target', 'tolerance'}


def enabled(job):
    return isinstance(job.get('metadata'), dict) and KEY in job['metadata']


def study_enabled(job):
    return isinstance(job.get('metadata'), dict) and STUDY_KEY in job['metadata']


def _policy_key(job):
    if study_enabled(job):
        if enabled(job):
            raise ValueError('Deux conditions d’arrêt incompatibles')
        return STUDY_KEY
    return KEY if enabled(job) else None


def _validate_study(policy, manifest_sha256):
    # assembly_repeats imports played_search, which imports this module.
    from .assembly_repeats import repeat_declarations

    source = obj(policy['study_source'], {'path', 'sha256'}, 'source de l’étude', {'path', 'sha256'})
    path = source['path']
    if (type(path) is not str or '\0' in path or not Path(path).is_absolute()
            or Path(path).suffix.lower() not in ('.yaml', '.yml', '.json')
            or any(type(h) is not str or not re.fullmatch('[0-9a-f]{64}', h)
                   for h in (source['sha256'], manifest_sha256))):
        raise ValueError('Chemin absolu de l’étude et empreintes SHA-256 requis')
    fields = {'schema', 'registers', 'repeats'}
    study = obj(policy['study'], fields, 'étude', fields)
    if study['schema'] != 'dcalc.assembly_study.v1':
        raise ValueError('Version de l’étude inconnue')
    repeat_declarations(study['repeats'], study['registers'], policy['links'])
    if not any(group['role'] == 'hard' for group in study['repeats']):
        raise ValueError('Au moins une dispersion obligatoire est requise')


def validate_policy(job):
    key = _policy_key(job)
    if key is None:
        return
    study = key == STUDY_KEY
    metadata = job['metadata']
    if (job['input']['kind'] != 'assembly' or job['search']['stop_on_witness'] is not True
            or 'assembly_play_sha256' not in metadata or (study and 'starts' in job['search'])):
        kind = 'étude' if study else 'intervalles'
        raise ValueError(f'Arrêt sur {kind} réservé à une recherche de témoin sur assemblage préparé')
    fields = _STUDY_FIELDS if study else _FIELDS
    policy = obj(metadata[key], fields, key, fields)
    links = policy['links']
    minimum = 1 if study else 2
    if type(links) is not list or not minimum <= len(links) <= 512:
        raise ValueError('Une à 512 liaisons requises' if study else 'Deux à 512 liaisons requises entre montages')
    validate_intervals(policy['comparisons'], links)
    if not study and not any(item['role'] == 'hard' for item in policy['comparisons']):
        raise ValueError('Une comparaison obligatoire au moins est requise')
    for link in links:
        obj(link, _LINK, 'liaison de jeu', _LINK)
        for key in ('projection', 'criterion'):
            identifier(link[key], key)
    if study:
        _validate_study(policy, metadata['assembly_play_sha256'])


def _check_targets(plan, links):
    scenarios = {s['id']: s for s in plan['scenarios']}
    for link in links:
        scenario = scenarios.get(link['scenario'])
        if scenario is None:
            raise ValueError('Projection ou scénario de liaison absent')
        if scenario['configuration'] != link['configuration']:
            raise ValueError('Liaison de jeu dupliquée ou mal attribuée')
        target = {key: link[key] for key in ('id', 'windows', 'role', 'target', 'tolerance')}
        definitions = [c for c in scenario['template']['criteria'] if c['id'] == link['id']]
        if digest(definitions) != digest([dict(target, observable='played_frequency')]):
            raise ValueError('La cible, les fenêtres ou le rôle de la liaison diffèrent')


def check_links(contract, plan, links):
    if type(links) is not list:
        raise ValueError('Liste de liaisons requise')
    job = plan['job']
    key = _policy_key(job)
    if key is not None and digest(links) != digest(job['metadata'][key]['links']):
        raise ValueError('Liaisons différentes de la condition d’arrêt')
    _check_targets(plan, links)
    projections = {p['id']: p for p in contract.projections}
    ids, sources = set(), set()
    for link in links:
        ident = link['id']
        source = link['projection'], link['criterion']
        if source[0] not in projections:
            raise ValueError('Projection ou scénario de liaison absent')
        projection = projections[source[0]]
        if (ident in ids or source in sources or link['configuration'] != projection['configuration']
                or any(c['id'] == source[1] for c in projection['template'].criteria)):
            raise ValueError('Liaison de jeu dupliquée ou mal attribuée')
        ids.add(ident)
        sources.add(source)


def check_program(contract, plan, manifest, source):
    """Match the exact generated files, targets and oriented comparisons."""
    job = plan['job']
    key = _policy_key(job)
    if key is None:
        raise ValueError('Condition d’arrêt absente')
    metadata, policy = job['metadata'], job['metadata'][key]
    if key == STUDY_KEY:
        validate_policy(job)
        if 'starts' in plan or plan.get('kind') != 'assembly':
            raise ValueError('Recherche sur assemblage sans départs imposés requise')
        fields, mode, kind = _STUDY_FIELDS, 'study', 'étude'
    else:
        fields, mode, kind = _FIELDS, 'program', 'intervalles'
    if (source['sha256'] != metadata['assembly_play_sha256'] or type(manifest) is not dict
            or manifest.get('schema') != 'dcalc.assembly_play.links.v1'
            or manifest.get('mode') != 'search' or manifest.get('witness_policy') != mode
            or digest(policy) != digest({k: manifest.get(k) for k in fields})):
        raise ValueError(f'Arrêt sur {kind} différent du manifeste de recherche')
    files = manifest.get('sha256')
    inputs = plan['inputs']
    entry = job['input']
    names = [(entry['assembly'], 'assembly'), (entry['request'], 'request')]
    names.extend((s['template'], 'template_' + s['id']) for s in job['scenarios'])
    if type(files) is not dict or any(files.get(k) != inputs[v]['sha256'] for k, v in names):
        raise ValueError('Sources du calcul différentes du manifeste de recherche')
    check_links(contract, plan, policy['links'])
    if not any(c['role'] == 'hard' for c in contract.criteria) and not any(
            c['role'] == 'hard' for s in plan['scenarios'] for c in s['template']['criteria']):
        raise ValueError(f'Arrêt sur {kind} sans obligation native')
    if key == STUDY_KEY:
        from .assembly_repeats import validate_repeats
        from ..pipeline.assembly_play import _pitch_ranges

        study = policy['study']
        validate_repeats(study['repeats'], study['registers'], plan, manifest)
        _pitch_ranges(plan, manifest, repeats=study['repeats'])


def _verified(row, expected):
    if row.get('conforming') is not True or row.get('units_complete') is not True:
        return None
    units = row.get('units')
    if (type(units) is not list or any(type(u) is not dict or u.get('verified') is not True for u in units)
            or [(u.get('scenario'), u.get('configuration')) for u in units] != expected):
        raise ValueError('Scénarios de jeu non vérifiés ou réattribués')
    return dict(row, verified_scenarios=[u['scenario'] for u in units])


def _status(results):
    statuses = {r['status'] for r in results}
    if 'violated' in statuses:
        return 'violated'
    return 'satisfied' if statuses == {'satisfied'} else 'unresolved'


def interval_check(plan, *, acquire=None):
    """Use the same comparison on fresh full candidates and verified replay.

    A summary contains no criteria. Replay must reopen the candidate covered
    by the native closure, even when the recorded decision looks plausible.
    """
    if _policy_key(plan['job']) != KEY:
        return None
    policy = plan['job']['metadata'][KEY]
    required = [item for item in policy['comparisons'] if item['role'] == 'hard']
    expected = [(s['id'], s['configuration']) for s in plan['scenarios']]

    def check(summary):
        row = _verified(acquire(summary) if acquire is not None else summary, expected)
        if row is None:
            return 'unresolved'
        return _status(compare_intervals(required, policy['links'], row))

    return check


def study_check(plan, *, acquire=None):
    """Judge both obligations on the same candidate, reacquired once on replay."""
    if _policy_key(plan['job']) != STUDY_KEY:
        return None
    from .assembly_repeats import repeat_checker

    validate_policy(plan['job'])
    policy = plan['job']['metadata'][STUDY_KEY]
    study = policy['study']
    _check_targets(plan, policy['links'])
    repeats = repeat_checker(study['repeats'], study['registers'], plan, policy, mandatory_only=True)
    required = [item for item in policy['comparisons'] if item['role'] == 'hard']
    expected = [(s['id'], s['configuration']) for s in plan['scenarios']]
    criteria = {(s['id'], c['id']) for s in plan['scenarios'] for c in s['template']['criteria']}

    def check(summary):
        row = acquire(summary) if acquire is not None else summary
        if acquire is not None:
            identity = ('candidate', 'file', 'alternative', 'variables_si', 'stage')
            if type(row) is not dict or any(digest(row.get(k)) != digest(summary[k]) for k in identity if k in summary):
                raise ValueError('Candidat réattribué pendant la relecture')
        row = _verified(row, expected)
        if row is None:
            return dict(mandatory_intervals='unresolved' if required else 'satisfied',
                        mandatory_repeats='unresolved')
        comparisons = compare_intervals(required, policy['links'], row)
        if any(c.get('kind') == 'played' and (identifier(c.get('scenario'), 'scénario'), c['id']) not in criteria
               for c in row.get('criteria', [])):
            raise ValueError('Critère de jeu réattribué')
        return dict(mandatory_intervals=_status(comparisons) if required else 'satisfied',
                    mandatory_repeats=_status(repeats(row)))

    return check
