"""Bounded local design search over identical, independently verified manufacturing grids."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from fractions import Fraction
import math
import os
from pathlib import Path
import tempfile

from . import assembly_tolerances, assembly_trials, tolerance_audit as audit
from .assembly_play import _encode, _hash, _match, _source, _write
from .assembly_selection import select_assembly
from ..geometry.assemblies import exact_quantity
from ..optimization import assembly_neighborhood, assembly_robustness
from ..optimization.design_contract import integer, obj, read_request
from ..reporting import tolerance_audit as native
from ..reporting import assembly_sensitivity as sensitivity
from ..reporting.regime_reference import safe_path

_PATHS = {'config', 'assembly', 'request', 'tolerances', 'search', 'selected_dir'}
_ROOT = Path(__file__).resolve().parents[2]


def _modules():
    paths = [Path(m.__file__).resolve() for m in (assembly_trials, assembly_neighborhood, assembly_robustness)]
    paths.extend([Path(__file__).resolve(), _ROOT / 'tools/assembly_robust.py'])
    return {str(p.relative_to(_ROOT)): _hash(p.read_bytes()) for p in paths}


_LOADED = _modules()


def _new(output_dir, protected=()):
    if not output_dir:
        raise ValueError('Destination nouvelle requise')
    raw = safe_path(output_dir, exists=False)
    if raw.exists() or raw.name in ('', '.', '..'):
        raise FileExistsError('Destination déjà occupée')
    dest = raw.parent.resolve(strict=True) / raw.name
    if any(p and dest.is_relative_to(Path(p)) for p in protected):
        raise ValueError('Destination à placer hors des dossiers sources')
    return dest


def _stage(folder, files):
    for name in sorted(files, key=lambda x: x == 'links.json'):
        path = folder / name
        if path.parent != folder and not path.parent.exists():
            path.parent.mkdir()
        _write(path.parent, {path.name: files[name]})


def _checked(folder):
    manifest, _ = read_request(_source(folder / 'links.json'))
    if not isinstance(manifest, dict):
        raise ValueError('Manifeste de campagne invalide')
    paths = obj(manifest.get('paths'), _PATHS, 'sources', _PATHS)
    files, rebuilt = assembly_trials.trials(folder=folder, **paths)
    plans = assembly_trials.admit(folder, files, rebuilt)
    if _modules() != _LOADED:
        raise ValueError('Sources de la recherche modifiées')
    return rebuilt, plans


def _describe(status, folder, manifest, plans):
    rows = manifest['candidates']
    costs = {k: sum(p['minimum_grid_cost'][k] for p in plans) for k in plans[0]['minimum_grid_cost']}
    issues = [dict(candidate=c['id'], scenario=g['scenario'], projection=g['projection'], **g['issue'])
              for c, p in zip(rows, plans, strict=True) for g in p['geometry'] if g['issue']]
    return dict(ok=True, status=status, prepared=str(folder) if folder else None,
                mode=manifest['mode'], sampling=manifest['sampling'], search=manifest['search'],
                candidates=rows, skipped=manifest['skipped'], scenarios=plans[0]['parsed']['scenarios'],
                variables=plans[0]['native_request']['variables'],
                projections=sum(len(p['geometry']) for p in plans), minimum_grid_cost=costs,
                budgets_per_candidate=plans[0]['budgets'], geometry_issues=issues,
                uncovered=plans[0]['uncovered'], continuous_robustness_certified=False, physical_validation=False)


def prepare(config, assembly, request, tolerances, search, *, selected_dir=None, output_dir=None, dry_run=False):
    """Compile and admit every native job before publishing anything."""
    selected = _source(selected_dir) if selected_dir is not None else None
    dest = None if dry_run and output_dir is None else _new(output_dir, [selected])
    with tempfile.TemporaryDirectory(dir=dest.parent if dest else None) as temporary:
        stage = Path(temporary).resolve()
        files, manifest = assembly_trials.trials(config, assembly, request, tolerances, search, stage,
                                                 selected_dir=selected)
        _stage(stage, files)
        plans = assembly_trials.admit(stage, files, manifest)
        if dry_run:
            return _describe('preview', None, manifest, plans)
        dest.mkdir()
        _stage(dest, files)
    return _describe('prepared', dest, *_checked(dest))


def check(prepared):
    folder = _source(prepared)
    return _describe('checked', folder, *_checked(folder))


def _identity(manifest, plans):
    return dict(schema='dcalc.assembly_robust.run.v1', links_sha256=_hash(_encode(manifest)),
                modules=_LOADED, plans=[dict(id=c['id'], sha256=native.fingerprint(native.identity_plan(p)))
                                       for c, p in zip(manifest['candidates'], plans, strict=True)])


@contextmanager
def _locked(folder, write=False):
    """One writer or several readers. No stale lock file after interruption."""
    if os.name != 'posix':
        raise ValueError('Exécution et lecture supervisées sous POSIX')
    import fcntl
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_NB | (fcntl.LOCK_EX if write else fcntl.LOCK_SH))
        except BlockingIOError as exc:
            raise ValueError('Campagne déjà utilisée') from exc
        yield
    finally:
        os.close(fd)


def _slot(root, candidate):
    return root / Path(candidate['job']).parent.name


def _prefix(root, manifest, identity):
    data = _encode(identity)
    marker = _source(root / 'search.json')
    if not marker.is_file() or marker.stat().st_size != len(data) or marker.read_bytes() != data:
        raise ValueError('Campagne étrangère ou modifiée')
    names = {p.name for p in root.iterdir()} - {'search.json'}
    if names != {_slot(root, c).name for c in manifest['candidates'][:len(names)]}:
        raise ValueError('Ordre discontinu ou contenu inattendu de la campagne')
    return len(names)


def _check_precision(observation):
    """Check the existing ProjectionEvaluator estimate on the three assigned peaks.

    This is a replay of recorded scalars, without re-running a spectral solve.
    The sensitivity reader has already checked the assignments and values.
    """
    from .assembly_path import track_modes

    request = observation['effective_request']
    resolved = [(spec, row) for spec, row in zip(request['criteria'], observation['criteria'], strict=True)
                if spec['observable'] in ('resonance_frequency', 'resonance_ratio')
                and row['status'] in ('satisfied', 'violated')]
    if not resolved:
        return
    recorded = observation['acoustics']
    initial = track_modes(recorded['peaks'], {m['id']: m for m in request['modes']})
    first, last = recorded['refinement_levels']
    series = [initial, first['selected_modes'], last['selected_modes']]

    def error(mode):
        peaks = [s[mode]['peak'] for s in series]
        for peak in peaks:
            lo, hi = peak['refinement_interval_hz']
            radius = peak['frequency_estimate_hz']
            if (type(radius) not in (int, float) or not math.isfinite(radius) or radius < 0
                    or radius != (hi - lo) / 2 or not lo <= peak['frequency_hz'] <= hi):
                raise ValueError('Intervalle de raffinement incohérent')
        a, b, c = [p['frequency_hz'] for p in peaks]
        return max(abs(b - a), abs(c - b)) + sum(p['frequency_estimate_hz'] for p in peaks)

    for spec, row in resolved:
        if spec['observable'] == 'resonance_frequency':
            expected = error(spec['mode'])
        else:
            top, bottom = spec['numerator'], spec['denominator']
            expected = abs(row['value_si']) * (
                error(top) / series[-1][top]['peak']['frequency_hz']
                + error(bottom) / series[-1][bottom]['peak']['frequency_hz'])
        if spec['tolerance']['unit'] == 'cent':
            expected = 1200 * expected / (math.log(2) * row['value_si'])
        estimate = row.get('convergence_estimate')
        if type(estimate) not in (float, int) or estimate != expected:
            raise ValueError('Estimation de convergence différente des raffinements')


def _confirmed(output, plan):
    # Use the same verified bytes for the sensitivity report and extra check.
    try:
        result, flags, components = sensitivity._verified(output, plan)
        for observation in result['observations']:
            _check_precision(observation)
        return sensitivity._summarize(result, flags, components)
    except (OSError, KeyError, TypeError, IndexError, AttributeError,
            ArithmeticError, StopIteration, RecursionError) as exc:
        raise ValueError('Audit de fabrication incohérent ou incomplet') from exc


def _read(root, manifest, plans, identity):
    # A missing suffix means "unexamined". A partial trial is never a missing
    # suffix, a counterexample, or an invitation to overwrite its traces.
    count = _prefix(root, manifest, identity)
    entries = []
    for i, (c, plan) in enumerate(zip(manifest['candidates'], plans, strict=True)):
        result = _confirmed(_source(_slot(root, c)), plan) if i < count else None
        entries.append(dict(id=c['id'], plan=plan, result=result))
    return entries, count


def _contrasts(entries):
    """Match the same hard requirement at the same point, including linked corners."""
    comparisons = []
    reference = {}
    for i, entry in enumerate(entries):
        result = entry['result']
        if result is None:
            continue
        kinds = {s['id']: s['kind'] for s in result['scenarios']}
        counts = {kind: dict(satisfied=0, violated=0, unknown=0) for kind in dict.fromkeys(kinds.values())}
        changes, nominal = [], []
        for p in result['projections']:
            for c in p['criteria']:
                if c['role'] != 'hard':
                    continue
                for obs in c['observations']:
                    sid = obs['scenario']
                    key = (p['id'], c['id'], sid)
                    state = obs['status']
                    group = counts[kinds[sid]]
                    group[state if state in ('satisfied', 'violated') else 'unknown'] += 1
                    if i == 0:
                        reference[key] = obs
                    old = reference[key]
                    if state != old['status'] or kinds[sid] == 'nominal':
                        contrast = dict(projection=p['id'], configuration=p['configuration'],
                                        criterion=c['id'], scenario=sid, kind=kinds[sid],
                                        before=old, after=obs)
                        if state != old['status']:
                            changes.append(contrast)
                        if kinds[sid] == 'nominal':
                            nominal.append(contrast)
        comparisons.append(dict(id=entry['id'], reference=entries[0]['id'],
                                hard_criteria=counts, nominal=nominal, changes=changes))
    return comparisons


def _summary(folder, root, manifest, entries, count):
    decision = assembly_robustness.decide(entries)
    plans = [entry['plan'] for entry in entries]
    complete = count == len(entries)
    answer = _describe('completed' if complete else 'partial', folder, manifest, plans)
    answer.update(ok=complete, result_dir=str(root), confirmed=count, remaining=len(entries)-count,
                  decision=decision, comparisons=_contrasts(entries))
    return answer


def run(prepared, output_dir, *, resume=False, limit=None):
    """Run at most limit NEW trials serially. Only a verified prefix can be reused."""
    if limit is not None:
        integer(limit, 1, 16, 'limit')
    folder = _source(prepared)
    manifest, plans = _checked(folder)
    identity = _identity(manifest, plans)
    if resume:
        root = _source(output_dir)
    else:
        root = _new(output_dir, [folder, manifest['paths']['selected_dir']])
        root.mkdir()
    with _locked(root, write=True):
        if not resume:
            _write(root, {'search.json': _encode(identity)})
        _, start = _read(root, manifest, plans, identity)
        end = min(len(plans), start + (limit or len(plans)))
        for candidate in manifest['candidates'][start:end]:
            reply = audit.run(folder / candidate['job'], _slot(root, candidate))
            if not (reply.get('ok') and reply.get('execution_complete') and reply.get('closure_confirmed')):
                raise ValueError('Audit non confirmé pour ' + candidate['id'] + ' — ' + str(reply.get('reason')))
        # Never rank a worker response. Reconstruct the campaign from primary
        # inputs after the last computation, then read the terminal evidence.
        fresh, latest = _checked(folder)
        if _identity(fresh, latest) != identity:
            raise ValueError('Plan modifié pendant les calculs')
        entries, count = _read(root, fresh, latest, identity)
        if count != end:
            raise ValueError('Nombre inattendu d’audits terminés')
        return _summary(folder, root, fresh, entries, count)


def _report(folder, root):
    manifest, plans = _checked(folder)
    identity = _identity(manifest, plans)
    entries, count = _read(root, manifest, plans, identity)
    return _summary(folder, root, manifest, entries, count), manifest, plans, identity


def report(prepared, result_dir):
    folder, root = _source(prepared), _source(result_dir)
    with _locked(root):
        return _report(folder, root)[0]


def _frozen_files(root, row, plan, choice, plan_id, search_sha256):
    """Serialize a single admitted stock exactly as for export and verification."""
    if choice['passive_status'] != 'satisfied':
        raise ValueError('Candidat absent ou non admissible sur la grille passive')
    if row['id'] != choice['id'] or plan_id != dict(id=row['id'], sha256=choice['plan_sha256']):
        raise ValueError('Attribution du candidat incohérente')
    trial = _source(_slot(root, row))
    marker = trial / 'execution.completed.json'
    execution_sha256 = native.file_sha256(marker)
    receipt = native.read_execution(trial)
    if (receipt.get('ok') is not True or receipt.get('manifest_sha256') != choice['manifest_sha256']
            or native.file_sha256(marker) != execution_sha256):
        raise ValueError('Clôture différente du candidat relu')
    frozen = deepcopy(plan['native_request'])
    frozen['variables'] = []
    frozen.pop('catalogue', None)
    frozen.pop('derived', None)
    files = {'assembly.json': _encode(plan['nominal']), 'request.json': _encode(frozen),
             'original_request.json': _encode(plan['native_request'])}
    provenance = dict(schema='dcalc.assembly_robust.selection.v1', candidate=row, decision=choice,
                      search_sha256=search_sha256, plan=plan_id, execution_sha256=execution_sha256,
                      files={k: _hash(v) for k, v in files.items()}, uncovered=plan['uncovered'],
                      physical_validation=False, continuous_robustness_certified=False)
    files['selection.json'] = _encode(provenance)
    return files


def _selection(folder, root, candidate):
    answer, manifest, plans, identity = _report(folder, root)
    if not answer['ok']:
        raise ValueError('Recherche incomplète')
    for i, row in enumerate(manifest['candidates']):
        if row['id'] == candidate:
            files = _frozen_files(root, row, plans[i], answer['decision']['candidates'][i],
                                  identity['plans'][i], _hash(_encode(identity)))
            return answer, manifest, plans[i], identity, files
    raise ValueError('Candidat absent ou non admissible sur la grille passive')


def shortlist(prepared, result_dir):
    """Read the entire passive grid once and return the eligible exports in memory.

    Keep declaration order, including candidates behind the passive optimum.
    All candidates remain in the decision, even if none can advance to play.
    """
    folder, root = _source(prepared), _source(result_dir)
    with _locked(root):
        answer, manifest, plans, identity = _report(folder, root)
        if not answer['ok']:
            raise ValueError('Recherche incomplète')
        decision, rows = answer['decision'], manifest['candidates']
        search_sha256 = _hash(_encode(identity))
        exports = {}
        for row, plan, choice, plan_id in zip(rows, plans, decision['candidates'], identity['plans'], strict=True):
            if choice['passive_status'] == 'satisfied':
                exports[row['id']] = _frozen_files(root, row, plan, choice, plan_id, search_sha256)
        if _identity(*_checked(folder)) != identity or _prefix(root, manifest, identity) != len(rows):
            raise ValueError('Campagne modifiée pendant la sélection')
        return dict(config=manifest['paths']['config'], search_sha256=search_sha256, paths=manifest['paths'],
                    decision=decision, candidates=rows, exports=exports,
                    variables=answer['variables'], skipped=answer['skipped'])


def export(prepared, result_dir, candidate, output_dir):
    """Explicit, verified passive shortlist only. Preserve the full contract separately."""
    folder, root = _source(prepared), _source(result_dir)
    with _locked(root):
        answer, manifest, plan, identity, files = _selection(folder, root, candidate)
        dest = _new(output_dir, [folder, root, manifest['paths']['selected_dir']])
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            _write(Path(tmp), files)
            paths = manifest['paths']
            selected = select_assembly(paths['config'], Path(tmp)/'assembly.json', Path(tmp)/'request.json')
            if _encode(selected['assembly']) != _encode(plan['nominal']):
                raise ValueError('Géométrie modifiée au gel')
        if _identity(*_checked(folder)) != identity:
            raise ValueError('Plan modifié pendant le gel')
        dest.mkdir()
        _write(dest, files)
        _match(dest, files)
        answer.update(status='exported', output_dir=str(dest), selected=candidate)
        return answer


def _shifts(parsed):
    """Physical shifts in SI, independent of labels, grouping, notation and order."""
    rows = {}
    for scenario in parsed['scenarios']:
        values = {}
        for axis in parsed['uncertainties']:
            coef = scenario['coefficients'][axis['id']]
            if coef:
                delta = Fraction(str(coef)) * exact_quantity(axis['delta'], 'length')[0]
                values.update(dict.fromkeys(axis['fields'], delta))
        rows[scenario['id']] = tuple(sorted(values.items()))
    return rows


def _additional(candidate, plan, exported, prepared, result_dir):
    """Separate evidence about this stock only, never re-rank the initial grid."""
    other, links = assembly_tolerances._checked(prepared)
    paths = links['paths']
    if (paths['assembly'] != str(exported / 'assembly.json')
            or paths['request'] != str(exported / 'original_request.json') or links['mode'] != 'nominal'):
        raise ValueError('Le contrôle supplémentaire doit porter sur l’export et ses liaisons d’origine')
    keys = ('nominal', 'native_request', 'original_config', 'effective_models', 'expected_hard')
    if any(native.fingerprint(plan[key]) != native.fingerprint(other[key]) for key in keys):
        raise ValueError('Montage, demande ou modèle différent de la recherche')
    for key in ('config', 'materials', 'variant_rules'):
        if plan['input_files'].get(key) != other['input_files'].get(key):
            raise ValueError('Source différente de la recherche — ' + key)
    result = _confirmed(_source(result_dir), other)
    evidence = assembly_robustness.decide([dict(id=candidate, plan=other, result=result)])
    known = set(_shifts(plan['parsed']).values())
    offsets = _shifts(other['parsed'])
    return dict(decision=evidence, scenarios=result['scenarios'],
                new_scenarios=[k for k, v in offsets.items() if v not in known],
                repeated_scenarios=[k for k, v in offsets.items() if v in known])


def verify(prepared, result_dir, candidate, export_dir, *, audit_prepared=None, audit_result_dir=None):
    """Rebuild the export from the ranked campaign, optionally read an independent grid."""
    if (audit_prepared is None) != (audit_result_dir is None):
        raise ValueError('Préparation et résultat du contrôle supplémentaire requis ensemble')
    folder, root, dest = _source(prepared), _source(result_dir), _source(export_dir)
    with _locked(root):
        answer, _, plan, identity, files = _selection(folder, root, candidate)
        _match(dest, files)
        if audit_prepared is not None:
            answer['additional'] = _additional(candidate, plan, dest, audit_prepared, audit_result_dir)
            _match(dest, files)
        if _identity(*_checked(folder)) != identity:
            raise ValueError('Plan modifié pendant la vérification')
        answer.update(status='verified', output_dir=str(dest), selected=candidate)
        return answer


def _value(obs):
    if obs['status'] in ('satisfied', 'violated'):
        return f"{obs['value_si']:.9g} {obs['unit_si']}"
    return {'unresolved': 'indéterminé', 'unsupported': 'non pris en charge',
            'out_of_domain': 'hors domaine'}[obs['status']]


def render(answer):
    rows = answer['candidates']
    lines = [f"Recherche · {len(rows)} candidat(s) · {len(answer['skipped'])} écarté(s) · "
             f"{answer['projections']} projections prévues",
             'Coût minimal des grilles · ' + ', '.join(
                 f'{key} = {value}' for key, value in answer['minimum_grid_cost'].items())]
    for row in rows:
        positions = ', '.join(f"{v['id']} = {x * 1000:.10g} mm"
                              for v, x in zip(answer['variables'], row['variables_si'], strict=True))
        lines.append(f"{row['id']} · {row['alternative']} · {positions}")
    for c in answer['skipped']:
        lines.append(f"{c['id']} écarté · {c['reason']} · {c['detail']}")
    if 'decision' in answer:
        if answer['remaining']:
            lines.append(f"Provisoire · {answer['remaining']} candidat(s) non examiné(s) · export bloqué")
        lines.append(assembly_robustness.render_decision(answer['decision']))
        kinds = {'nominal': 'nominal', 'isolated': 'écarts isolés', 'joint': 'écarts conjoints'}
        for comp in answer['comparisons']:
            lines.append(f"{comp['id']} · critères obligatoires par groupe")
            for key, counts in comp['hard_criteria'].items():
                lines.append(f"  {kinds[key]} · {counts['satisfied']} respectés · "
                             f"{counts['violated']} en échec · {counts['unknown']} inconnus")
            if comp['id'] == comp['reference']:
                continue
            lines.append('  Évolution depuis ' + comp['reference'])
            for row in comp['nominal'] + [r for r in comp['changes'] if r['kind'] != 'nominal']:
                old, new = row['before'], row['after']
                if old['status'] == new['status'] == 'unsupported':
                    continue
                label = ''
                if old['status'] != new['status']:
                    label = {'satisfied': ' · désormais respecté', 'violated': ' · nouvel échec'}.get(
                        new['status'], ' · devenu indéterminé')
                lines.append(f"    {row['projection']}/{row['criterion']} · {row['scenario']} · "
                             f"{_value(old)} → {_value(new)}{label}")
    if 'selected' in answer:
        lines.append(f"Export passif · {answer['selected']} · {answer['output_dir']}")
    if 'additional' in answer:
        extra = answer['additional']
        lines.append(f"Contrôle supplémentaire séparé · {len(extra['new_scenarios'])} écart(s) nouveau(x) "
                     f"· {len(extra['repeated_scenarios'])} déjà demandé(s)")
        lines.append(assembly_robustness.render_decision(extra['decision']))
    return '\n'.join(lines)
