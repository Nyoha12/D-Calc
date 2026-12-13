"""Cross the verified play, register and manufacturing views of one assembly."""
from __future__ import annotations

from . import assembly_play as play
from . import played_search
from ..optimization.assembly_repeats import repeat_evidence, render_repeats, validate_repeats
from ..optimization.design_contract import obj
from ..optimization.played_budget import estimate_played_budget
from ..reporting.study_progress import progress, render_progress
from ..reporting.assembly_registers import register_evidence, render_registers, validate_registers


SCHEMA = 'dcalc.assembly_study.v1'
FIELDS = {'schema', 'registers', 'repeats'}


def _study(study, plan, manifest):
    raw, source = played_search._source(play._source(study))
    obj(raw, FIELDS, 'étude', FIELDS)
    if raw['schema'] != SCHEMA:
        raise ValueError('Version de l’étude inconnue')
    guided = manifest.get('witness_policy') == 'study'
    if guided and (source != manifest['study_source'] or play._encode(raw) != play._encode(manifest['study'])):
        raise ValueError('Étude différente de celle qui pilote l’arrêt de la recherche')
    validate_registers(raw['registers'], manifest['links'])
    validate_repeats(raw['repeats'], raw['registers'], plan, manifest)
    if (not guided and any(g['role'] == 'hard' for g in raw['repeats']) and
            manifest['mode'] == 'search' and plan['job']['search']['stop_on_witness']):
        raise ValueError('Dispersion obligatoire en recherche, fixer stop_on_witness à false '
                         'ou préparer le programme avec witness_policy study et le fichier study.')
    ranges = play._pitch_ranges(plan, manifest, repeats=raw['repeats'])
    return raw, source, ranges


def check_study(prepared, study):
    """Report necessary pitch ranges and untested registers before any solver call."""
    folder = play._source(prepared)
    plan, manifest = play._checked(folder)
    raw, source, ranges = _study(study, plan, manifest)
    program = play._describe(folder, plan, manifest, 'checked')
    return dict(ok=True, status='checked', study=raw, study_sha256=source['sha256'],
                program=program, necessary_ranges=ranges, physical_validation=False)


def _verdict(candidate, groups):
    failed, unknown = [], []

    def record(kind, key, status):
        if status in ('pass', 'satisfied'):
            return
        target = failed if status in ('fail', 'violated', 'out_of_domain') else unknown
        target.append(dict(kind=kind, id=key, status=status))

    for i in candidate['blocking_rows']:
        # A played criterion can cover several windows. Keep the exact native
        # row number, including when a static failure prevented acquisition.
        record('criterion_index', i, candidate['criteria'][i]['status'])
    for kind, relations in (('comparison', candidate['comparisons']), ('repeat', groups)):
        for row in relations:
            if row['role'] == 'hard':
                record(kind, row['id'], row['status'])
    if not candidate['program_conforming'] and not (failed or unknown):
        record('program', candidate['candidate'], 'unresolved')
    status = 'violated' if failed else 'unresolved' if unknown else 'satisfied'
    return dict(candidate=candidate['candidate'], alternative=candidate['alternative'],
                status=status, violations=failed, unresolved=unknown)


def _evaluate(plan, manifest, report, raw, source):
    registers, repeats = raw['registers'], raw['repeats']
    evidence = register_evidence(registers, plan, manifest, report)
    dispersion = repeat_evidence(repeats, registers, plan, manifest, report)
    decisions = []
    for row, reg, rep in zip(report['candidates'], evidence['candidates'],
                             dispersion['candidates'], strict=True):
        if row['candidate'] != reg['candidate'] or row['candidate'] != rep['candidate']:
            raise ValueError('Identifiants de candidats incohérents')
        if [(g['id'], g['role']) for g in rep['groups']] != [(g['id'], g['role']) for g in repeats]:
            raise ValueError('Inventaire des répétitions incohérent')
        decisions.append(_verdict(row, rep['groups']))
    witnesses = [c['candidate'] for c in decisions if c['status'] == 'satisfied']
    if manifest.get('witness_policy') == 'study' and (
            report['study_witnesses'] != witnesses or report['study_sha256'] != source['sha256']):
        raise ValueError('Témoin ou étude différents de la condition d’arrêt relue')
    return dict(ok=True, status='complete', schema='dcalc.assembly_study.report.v1',
                study=raw, study_sha256=source['sha256'], context_sha256=report['context_sha256'],
                program=report, registers=evidence, repeats=dispersion, decisions=decisions,
                study_witnesses=witnesses, study_conforming=bool(witnesses),
                physical_validation=False, continuous_robustness_certified=False)


def _unchanged(prepared, plan, manifest):
    fresh, current = play._checked(prepared)
    if fresh['inputs'] != plan['inputs'] or play._encode(current) != play._encode(manifest):
        raise ValueError('Programme modifié pendant la relecture')


def read_attempted_program(prepared, result_dir):
    """Separate diagnostic. Never use as a fallback on a failed scientific read."""
    from ..reporting.assembly_attempts import read_attempts

    plan, manifest = play._checked(prepared)
    play._pitch_ranges(plan, manifest)
    result = read_attempts(play._source(result_dir), plan, manifest['links'])
    _unchanged(prepared, plan, manifest)
    return result


def read_audit(prepared, result_dir, *, selected=None):
    """Read an audit on its own or bind it to one frozen assembly selection."""
    from . import assembly_tolerances
    from ..reporting.assembly_sensitivity import read_sensitivity
    from ..reporting.tolerance_audit import identity_plan

    plan, manifest = assembly_tolerances._checked(prepared)
    if selected is not None:
        if manifest['mode'] != 'selected' or selected['mode'] != 'selected':
            raise ValueError('Le bilan croisé exige deux préparations sur sélection figée')
        for key in ('origin', 'configurations'):
            if play._encode(selected[key]) != play._encode(manifest[key]):
                raise ValueError('Origine, sélection ou montage différent pour les tolérances')
        if (selected['sha256']['assembly.json'] != manifest['assembly_sha256']
                or selected['sha256']['original_request.json'] != manifest['request_sha256']):
            raise ValueError('Pièces ou demande différentes pour la sélection')
    result = read_sensitivity(play._source(result_dir), plan)
    fresh, current = assembly_tolerances._checked(prepared)
    if (played_search.digest(identity_plan(fresh)) != played_search.digest(identity_plan(plan))
            or played_search.digest(current) != played_search.digest(manifest)):
        raise ValueError('Préparation des tolérances modifiée pendant la relecture')
    result.update(selection=manifest['origin']['selection'], sampling=manifest['sampling'])
    return result


def read_study(prepared, study, result_dir, *, tolerance_prepared=None, tolerance_result_dir=None):
    """Reconstruct primary evidence. Run in a fresh bounded process like tools.assembly_study."""
    from ..reporting.assembly_performance import read_performance

    if (tolerance_prepared is None) != (tolerance_result_dir is None):
        raise ValueError('Préparation et résultat des tolérances requis ensemble')
    plan, manifest = play._checked(prepared)
    raw, source, _ = _study(study, plan, manifest)
    native = read_performance(play._source(result_dir), plan, manifest['links'])
    result = _evaluate(plan, manifest, play._combine(native, manifest, plan=plan), raw, source)
    result['progress'] = progress(result, estimate_played_budget(plan))
    if tolerance_prepared is not None:
        # Evidence on the same stock, with separate scopes. The tolerance
        # solver cannot establish played pitches on the perturbed assemblies.
        result['manufacturing'] = read_audit(tolerance_prepared, tolerance_result_dir, selected=manifest)
    _unchanged(prepared, plan, manifest)
    if played_search._source(play._source(study))[1] != source:
        raise ValueError('Étude modifiée pendant la relecture')
    return result


def render_study(result):
    if result['status'] == 'checked':
        lines = [play.render(result['program'], within_study=True), 'Registres demandés par liaison']
        for link in result['study']['registers']:
            lines.append(f"{link['binding']} · {link['register']}")
        for group in result['study']['repeats']:
            role = 'obligation' if group['role'] == 'hard' else 'observation'
            lines.append(f"{group['id']} · {len(group['points'])} fenêtres · étendue maximale "
                         f"{group['max_spread_cents']:g} cents · {role}")
        lines.append('Plages nécessaires après prise en compte des obligations')
        for item in result['necessary_ranges']:
            lines.append(f"{item['scenario']}/{item['window']} · "
                         f"{item['minimum_hz']:.9g} à {item['maximum_hz']:.9g} Hz")
        return '\n'.join(lines)
    labels = {'satisfied': 'respectée', 'violated': 'en échec', 'unresolved': 'indéterminée'}
    ids = ', '.join(map(str, result['study_witnesses'])) or 'aucun'
    lines = [f"Témoins de jeu après contrôle des répétitions — {ids}"]
    for row in result['decisions']:
        lines.append(f"Candidat {row['candidate']} · demande de jeu {labels[row['status']]} · "
                     f"{len(row['violations'])} ligne(s) en échec · "
                     f"{len(row['unresolved'])} ligne(s) indéterminée(s)")
    if 'progress' in result:
        lines.append(render_progress(result['progress']))
    lines += [render_registers(result['registers']), render_repeats(result['repeats']),
              play.render(result['program'], within_study=True)]
    if 'manufacturing' in result:
        from ..reporting.assembly_sensitivity import render_sensitivity

        lines.extend(['Même sélection, audit de fabrication séparé. '
                      'La hauteur jouée sur les variantes de fabrication reste inconnue.',
                      render_sensitivity(result['manufacturing'])])
    return '\n'.join(lines)
