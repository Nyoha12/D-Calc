"""Bind a common played protocol to every admissible frozen manufacturing trial.

The shortlist comes only from native, complete, replayed audits. A prepared
directory contains declarations, never a verdict. One explicit run launches
one frozen geometry. Reading a subset leaves the other trials unexamined.
"""
from __future__ import annotations

from pathlib import Path
import tempfile

from . import assembly_play as play
from . import assembly_robust as robust
from . import assembly_study as study
from . import played_search
from ..optimization import comparison_budget
from ..optimization.design_contract import obj
from ..reporting import assembly_comparison as comparison
from ..reporting import played_search as native


_ROOT = played_search.ROOT
_SCHEMA = 'dcalc.assembly_comparison.v1'
_PATHS = {'passive_prepared', 'passive_results', 'program', 'study'}


def _modules():
    paths = [Path(m.__file__).resolve() for m in (comparison_budget, comparison, study, play)]
    paths.extend([Path(__file__).resolve(), _ROOT / 'tools/assembly_comparison.py'])
    return {str(p.relative_to(_ROOT)): play._hash(p.read_bytes()) for p in paths}


_LOADED = _modules()


def _sources(passive_prepared, passive_results, program, study):
    return dict(passive_prepared=str(play._source(passive_prepared)),
                passive_results=str(play._source(passive_results)),
                program=str(play._source(program)), study=str(play._source(study)))


def _passive(paths):
    data = robust.shortlist(paths['passive_prepared'], paths['passive_results'])
    rows = data['decision']['candidates']
    names = [c['id'] for c in data['candidates']]
    allowed = [r['id'] for r in rows if r['passive_status'] == 'satisfied']
    if (data['decision']['execution_complete'] is not True or not 1 <= len(names) <= 16
            or names != [r['id'] for r in rows] or len(names) != len(set(names))
            or list(data['exports']) != allowed):
        raise ValueError('Inventaire des variantes de fabrication incohérent')
    return data


def _settings(data):
    """Use the verified physical dimensions, never the requested offsets."""
    initial = data['candidates'][0]['variables_si']
    rows = []
    for trial in data['candidates']:
        positions = [dict(id=v['id'], fields=v['fields'], value_mm=x * 1000.,
                          change_mm=(x - origin) * 1000.)
                     for v, x, origin in zip(data['variables'], trial['variables_si'], initial, strict=True)]
        rows.append(dict(id=trial['id'], alternative=trial['alternative'], dimensions=positions))
    return rows


def _contents(folder, expected):
    if not play._source(folder).is_dir() or {p.name for p in folder.iterdir()} != set(expected):
        raise ValueError('Arborescence de comparaison incomplète ou modifiée')


def _directory(folder, write):
    if write:
        folder.mkdir()
    elif not play._source(folder).is_dir():
        raise ValueError('Dossier de comparaison attendu')
    return folder


def _entries(folder, paths, data, *, write):
    """Compile and admit even the last JOB before making a single launch possible."""
    program, program_source = played_search._source(paths['program'])
    request, study_source = played_search._source(paths['study'])
    if program.get('mode') != 'search':
        raise ValueError('Programme de type search requis sur les dimensions déjà figées')
    plans, entries, protocol = {}, [], None
    for index, (ident, stock) in enumerate(data['exports'].items(), 1):
        # Paths are assigned by the reader, independent of all user identifiers.
        name = f'variant_{index:03d}'
        root = _directory(folder / name, write)
        frozen = _directory(root / 'stock', write)
        job = _directory(root / 'play', write)
        if write:
            play._write(frozen, stock)
        play._match(frozen, stock)
        inputs = play._inputs(data['config'], frozen / 'assembly.json', frozen / 'request.json',
                              paths['program'], None)
        files, manifest = play._compile(inputs, job)
        if (files['assembly.json'] != stock['assembly.json']
                or files['original_request.json'] != stock['request.json']
                or manifest['program'] != program_source):
            raise ValueError('Pièces, obligations ou programme différents après préparation')
        if write:
            play._write(job, files)
        plan = play._preflight(job, files)
        raw, source, _ = study._study(paths['study'], plan, manifest)
        if source != study_source or play._encode(raw) != play._encode(request):
            raise ValueError('Étude modifiée pendant la préparation')
        common = played_search.digest({k: manifest[k] for k in (
            'program', 'templates', 'links', 'intervals', 'comparisons')})
        if protocol is not None and protocol != common:
            raise ValueError('Liaisons ou objectifs différents entre les variantes')
        protocol = common
        _contents(root, {'stock', 'play'})
        plans[ident] = plan
        entries.append(dict(id=ident, directory=name, stock={k: play._hash(v) for k, v in stock.items()},
                            files={k: play._hash(v) for k, v in files.items()}))
    budget = comparison_budget.estimate(plans)
    # Pin the complete passive decision, including trials that did not pass.
    receipt = dict(schema=_SCHEMA, paths=paths, modules=_LOADED, study=study_source, program=program_source,
                   passive_sha256=data['search_sha256'], decision_sha256=played_search.digest(data['decision']),
                   bindings_sha256=protocol, protocol_sha256=budget['protocol_sha256'], entries=entries)
    if _modules() != _LOADED:
        raise ValueError('Sources de la comparaison modifiées')
    return receipt, plans, budget


def _verify_files(folder, receipt):
    _contents(folder, ['comparison.json', *(e['directory'] for e in receipt['entries'])])
    marker = play._source(folder / 'comparison.json')
    if native.file_sha256(marker, maximum=play.LIMIT) != play._hash(play._encode(receipt)):
        raise ValueError('Comparaison différente des sources et des résultats de fabrication')
    for item in receipt['entries']:
        root = folder / item['directory']
        _contents(root, {'stock', 'play'})
        for sub, hashes in (('stock', item['stock']), ('play', item['files'])):
            _contents(root / sub, hashes)
            for name, value in hashes.items():
                if native.file_sha256(play._source(root / sub / name), maximum=play.LIMIT) != value:
                    raise ValueError('Déclaration de variante modifiée')
    for source in (receipt['study'], receipt['program']):
        if played_search._source(source['path'])[1] != source:
            raise ValueError('Étude ou programme modifié pendant le contrôle')
    if _modules() != _LOADED:
        raise ValueError('Sources de la comparaison modifiées')


def _checked(folder):
    declared, _ = played_search._source(folder / 'comparison.json')
    paths = obj(declared.get('paths'), _PATHS, 'sources de comparaison', _PATHS)
    paths = _sources(**paths)
    data = _passive(paths)
    if not data['exports']:
        raise ValueError('Aucune variante admissible pour cette préparation')
    receipt, plans, budget = _entries(folder, paths, data, write=False)
    _verify_files(folder, receipt)
    return data, receipt, plans, budget


def _locations(folder, receipt):
    return {item['id']: folder / item['directory'] / 'play' for item in receipt['entries']}


def _summary(status, folder, data, receipt, budget, studies=None):
    if studies:
        manifests = {e['id']: e['files']['links.json'] for e in receipt['entries']}
        for key, study in studies.items():
            if (study['registers']['assembly_play_sha256'] != manifests.get(key)
                    or study['study_sha256'] != receipt['study']['sha256']):
                raise ValueError('Étude ou programme attribué à une autre variante')
    decision = comparison.compare(data['decision'], studies or {})
    if decision['admitted'] != list(data['exports']):
        raise ValueError('Variantes de jeu et de fabrication divergentes')
    if budget and any(budget[k] != decision[k] for k in ('examined', 'pending')):
        raise ValueError('Dossiers relus et budget divergents')
    jobs = {} if folder is None else {k: str(v) for k, v in _locations(folder, receipt).items()}
    return dict(ok=status != 'no_admissible', schema='dcalc.assembly_comparison.report.v1',
                status=status, prepared=None if folder is None else str(folder),
                passive_sha256=data['search_sha256'], jobs=jobs, budget=budget, decision=decision,
                candidates=data['candidates'], settings=_settings(data), skipped=data['skipped'],
                physical_validation=False,
                continuous_robustness_certified=False, global_optimum_proven=False)


def prepare(passive_prepared, passive_results, program, study, *, output_dir=None, dry_run=False):
    """Freeze every admitted variant without launching any fit or player simulation."""
    paths = _sources(passive_prepared, passive_results, program, study)
    if type(dry_run) is not bool or not dry_run and not output_dir:
        raise ValueError('Destination nouvelle ou aperçu explicite requis')
    data = _passive(paths)
    protected = [passive_prepared, passive_results, data['paths']['selected_dir']]
    dest = robust._new(output_dir, [play._source(x) for x in protected if x]) if output_dir else None
    if not data['exports']:
        return _summary('no_admissible', None, data, None, None)
    with tempfile.TemporaryDirectory(dir=dest.parent if dest else None) as temp:
        staged = Path(temp).resolve()
        preview, _, budget = _entries(staged, paths, data, write=True)
        result = _summary('preview', None, data, preview, budget)
        if dry_run:
            return result
    # The native manifests include absolute paths of the stock. Regenerate
    # at final locations and publish the comparison marker last.
    dest.mkdir()
    receipt, _, budget = _entries(dest, paths, data, write=True)
    for key in ('study', 'program', 'bindings_sha256', 'protocol_sha256'):
        if receipt[key] != preview[key]:
            raise ValueError('Protocole modifié depuis l’aperçu')
    fresh = _passive(paths)
    if (fresh['search_sha256'] != receipt['passive_sha256']
            or played_search.digest(fresh['decision']) != receipt['decision_sha256']
            or data['exports'] != fresh['exports']):
        raise ValueError('Fabrication modifiée pendant la préparation')
    play._write(dest, {'comparison.json': play._encode(receipt)})
    _verify_files(dest, receipt)
    return _summary('prepared', dest, data, receipt, budget)


def check(prepared):
    folder = play._source(prepared)
    data, receipt, _, budget = _checked(folder)
    return _summary('checked', folder, data, receipt, budget)


def _unchanged(folder, receipt):
    _, current, _, _ = _checked(folder)
    if play._encode(current) != play._encode(receipt):
        raise ValueError('Préparation modifiée pendant l’opération')


def run(prepared, candidate, output_dir):
    """Explicit, single-candidate launch. The receipt is never a study verdict."""
    folder = play._source(prepared)
    data, receipt, plans, _ = _checked(folder)
    if candidate not in plans:
        raise ValueError('Variante inconnue ou non admissible')
    paths = receipt['paths']
    dest = robust._new(output_dir, [folder, paths['passive_prepared'], paths['passive_results'],
                                    data['paths']['selected_dir']])
    plan = plans[candidate]
    played_search.check_plan(plan)
    _verify_files(folder, receipt)
    job = played_search.CheckedJob(_locations(folder, receipt)[candidate] / 'job.json',
                                   played_search.digest(plan['inputs']))
    native_result = played_search.run(job, dest)
    _unchanged(folder, receipt)
    return dict(ok=native_result['ok'], status=native_result['status'], candidate=candidate,
                native=native_result, physical_validation=False, study_conforming=None)


def report(prepared, *, results=()):
    """Reacquire a supplied subset of closed played runs, never a summary alone."""
    folder = play._source(prepared)
    data, receipt, plans, _ = _checked(folder)
    locations = _locations(folder, receipt)
    supplied, studies, origins = {}, {}, {}
    for key, path in results:
        if key not in plans or key in supplied:
            raise ValueError('Variante non admissible, inconnue ou répétée')
        root = play._source(path)
        if root in supplied.values():
            raise ValueError('Dossier de résultat réutilisé')
        supplied[key] = root
    for key in plans:
        if key not in supplied:
            continue
        root = supplied[key]
        closure = play._source(root / 'execution.completed.json')
        digest = native.file_sha256(closure, maximum=play.LIMIT)
        result = study.read_study(locations[key], receipt['paths']['study'], root)
        if result['study_sha256'] != receipt['study']['sha256']:
            raise ValueError('Étude différente de la comparaison')
        studies[key] = result
        origins[key] = dict(path=str(root), execution_sha256=digest, context_sha256=result['context_sha256'])
    budget = comparison_budget.estimate(plans, examined=list(studies))
    result = _summary('report', folder, data, receipt, budget, studies)
    if studies:
        _unchanged(folder, receipt)
        for key, source in origins.items():
            path = play._source(supplied[key] / 'execution.completed.json')
            if native.file_sha256(path, maximum=play.LIMIT) != source['execution_sha256']:
                raise ValueError('Clôture du jeu modifiée pendant la relecture')
    result['evidence'] = origins
    return result


def render(value):
    if 'native' in value:
        return (f"Variante {value['candidate']} · calcul natif {value['status']} · {value['native']['output']}\n"
                "La commande report vérifie ensuite les acquisitions et les obligations de jeu.")
    lines = ['Réglages et écarts par rapport à la première variante']
    for row in value['settings']:
        settings = ', '.join(f"{d['id']} = {d['value_mm']:.10g} mm ({d['change_mm']:+.9g} mm)"
                             for d in row['dimensions'])
        lines.append(f"{row['id']} · {row['alternative']} · {settings or 'cotes figées'}")
    for row in value['skipped']:
        lines.append(f"{row['id']} écarté avant audit · {row['reason']} · {row['detail']}")
    lines.append(comparison.render_comparison(value['decision']))
    if value['budget'] is None:
        lines.append('Aucune variante admissible sur la grille passive. Aucun programme de jeu préparé.')
    else:
        lines.append(comparison_budget.render_budget(value['budget']))
        for ident, path in value['jobs'].items():
            lines.append(f"{ident} · programme figé · {path}")
    if value['status'] != 'report':
        lines.append('Aucun ajustement ni calcul de trajectoire lancé.')
    return '\n'.join(lines)
