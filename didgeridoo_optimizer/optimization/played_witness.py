"""An opt-in constraint on early termination, independent of native scoring.

Only the assembly reader, after native verification, establishes programme
conformity. During the search, a rejection here just means "keep looking".
"""
from __future__ import annotations

from ..nonlinear.passive_resonator import digest
from .design_contract import identifier, obj
from .played_intervals import compare_intervals, validate_intervals


KEY = 'assembly_interval_stop'
_FIELDS = {'links', 'comparisons'}
_LINK = {'id', 'scenario', 'configuration', 'projection', 'criterion',
         'windows', 'role', 'target', 'tolerance'}


def enabled(job):
    return isinstance(job.get('metadata'), dict) and KEY in job['metadata']


def validate_policy(job):
    if not enabled(job):
        return
    metadata = job['metadata']
    if (job['input']['kind'] != 'assembly' or job['search']['stop_on_witness'] is not True
            or 'assembly_play_sha256' not in metadata):
        raise ValueError('Arrêt sur intervalles réservé à une recherche de témoin sur assemblage préparé')
    policy = obj(metadata[KEY], _FIELDS, KEY, _FIELDS)
    links = policy['links']
    if type(links) is not list or not 2 <= len(links) <= 512:
        raise ValueError('Deux à 512 liaisons requises entre montages')
    validate_intervals(policy['comparisons'], links)
    if not any(item['role'] == 'hard' for item in policy['comparisons']):
        raise ValueError('Une comparaison obligatoire au moins est requise')
    for link in links:
        obj(link, _LINK, 'liaison de jeu', _LINK)
        for key in ('projection', 'criterion'):
            identifier(link[key], key)


def check_links(contract, plan, links):
    if type(links) is not list:
        raise ValueError('Liste de liaisons requise')
    if enabled(plan['job']) and digest(links) != digest(plan['job']['metadata'][KEY]['links']):
        raise ValueError('Liaisons différentes de la condition d’arrêt')
    projections = {p['id']: p for p in contract.projections}
    scenarios = {s['id']: s for s in plan['scenarios']}
    ids, sources = set(), set()
    for link in links:
        sid, ident = link['scenario'], link['id']
        source = link['projection'], link['criterion']
        if sid not in scenarios or source[0] not in projections:
            raise ValueError('Projection ou scénario de liaison absent')
        projection, scenario = projections[source[0]], scenarios[sid]
        if (ident in ids or source in sources or link['configuration'] != projection['configuration']
                or scenario['configuration'] != link['configuration']
                or any(c['id'] == source[1] for c in projection['template'].criteria)):
            raise ValueError('Liaison de jeu dupliquée ou mal attribuée')
        ids.add(ident)
        sources.add(source)
        target = {key: link[key] for key in ('id', 'windows', 'role', 'target', 'tolerance')}
        definitions = [c for c in scenario['template']['criteria'] if c['id'] == ident]
        if digest(definitions) != digest([dict(target, observable='played_frequency')]):
            raise ValueError('La cible, les fenêtres ou le rôle de la liaison diffèrent')


def check_program(contract, plan, manifest, source):
    """Match the exact generated files, targets and oriented comparisons."""
    metadata = plan['job']['metadata']
    policy = metadata[KEY]
    if (source['sha256'] != metadata['assembly_play_sha256'] or type(manifest) is not dict
            or manifest.get('schema') != 'dcalc.assembly_play.links.v1'
            or manifest.get('mode') != 'search' or manifest.get('witness_policy') != 'program'
            or digest(policy) != digest({k: manifest.get(k) for k in _FIELDS})):
        raise ValueError('Arrêt sur intervalles différent du manifeste de recherche')
    files = manifest.get('sha256')
    inputs = plan['inputs']
    entry = plan['job']['input']
    names = [(entry['assembly'], 'assembly'), (entry['request'], 'request')]
    names.extend((s['template'], 'template_' + s['id']) for s in plan['job']['scenarios'])
    if type(files) is not dict or any(files.get(k) != inputs[v]['sha256'] for k, v in names):
        raise ValueError('Sources du calcul différentes du manifeste de recherche')
    check_links(contract, plan, policy['links'])
    if not any(c['role'] == 'hard' for c in contract.criteria) and not any(
            c['role'] == 'hard' for s in plan['scenarios'] for c in s['template']['criteria']):
        raise ValueError('Arrêt sur intervalles sans obligation native')


def interval_check(plan, *, acquire=None):
    """Use the same comparison on fresh full candidates and verified replay.

    A summary contains no criteria. Replay must reopen the candidate covered
    by the native closure, even when the recorded decision looks plausible.
    """
    if not enabled(plan['job']):
        return None
    policy = plan['job']['metadata'][KEY]
    required = [item for item in policy['comparisons'] if item['role'] == 'hard']
    expected = [(s['id'], s['configuration']) for s in plan['scenarios']]

    def check(summary):
        row = acquire(summary) if acquire is not None else summary
        if row.get('conforming') is not True or row.get('units_complete') is not True:
            return 'unresolved'
        units = row['units']
        if ([(u['scenario'], u['configuration']) for u in units] != expected
                or any(u['verified'] is not True for u in units)):
            raise ValueError('Scénarios de jeu non vérifiés ou réattribués')
        comparisons = compare_intervals(required, policy['links'],
                                        dict(row, verified_scenarios=[u['scenario'] for u in units]))
        statuses = {c['status'] for c in comparisons}
        if 'violated' in statuses:
            return 'violated'
        return 'satisfied' if statuses == {'satisfied'} else 'unresolved'

    return check
