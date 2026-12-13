"""One stopping policy from programme compilation through native replay.

Inputs to the poll below are synthetic scalar rows in memory. No trajectory
is generated, archived or presented to the scientific reader as a fit.
"""
from copy import deepcopy
from shutil import copyfile

import pytest

from didgeridoo_optimizer.nonlinear.register_target import evaluate_criteria
from didgeridoo_optimizer.optimization import played_search as core, played_witness as gate
from didgeridoo_optimizer.optimization.played_budget import estimate_played_budget
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_study as study, played_search
from didgeridoo_optimizer.reporting import assembly_performance as ledger, played_search as native
from didgeridoo_optimizer.reporting.study_progress import progress
from didgeridoo_optimizer.tests.test_assembly_play import FIXED, PLANS, kit, read, result, save
from didgeridoo_optimizer.tests.test_assembly_study import load


FIXED_INPUTS = FIXED / 'config.yaml', FIXED / 'assembly.yaml', PLANS / 'fixed_request.yaml'


def _prepare(folder, name, inputs):
    status = play.prepare(*inputs, PLANS / (name + '_stable.yaml'), output_dir=folder)
    assert status['witness_policy'] == 'study' and 'Tenue' in play.render(status)
    contract, plan = played_search.load_inputs(status['job'])
    manifest = read(folder / 'links.json')
    assert plan['inputs']['assembly_study'] == status['study_source'] == manifest['study_source']
    assert gate.study_enabled(plan['job']) and not gate.enabled(plan['job'])
    assert gate.interval_check(plan) is None
    played_search.check_plan(plan)
    return contract, plan, manifest


def _exercise(prepared, cases, *, geometry=False):
    contract, plan, manifest = prepared
    files = {}

    def evaluate(values, alternative, i, stage):
        rows, units = [], []
        prefix = f'candidate-{i:03d}/'
        row = dict(file=prefix + 'candidate.json', criteria=rows, units=units, units_complete=True)
        if geometry:
            # Only the fixed example has a real, purely geometric admission here.
            static = played_search.static_unit(dict(plan=plan, values=values, alternative=alternative))
            item = static['configurations']['nominal']
            rows.extend(static['rows'])
            row.update(geometry_valid=True, errors=[], assembly_file=prefix + 'assembly.json',
                       configurations=dict(nominal=dict(design=prefix + 'design-nominal.json')))
            files[prefix + 'static.json'] = static
            files[row['assembly_file']] = static['assembly']
            files[prefix + 'design-nominal.json'] = item['design']
            files[prefix + 'geometry-nominal.json'] = {k: v for k, v in item.items() if k != 'design'}
        for scenario in plan['scenarios']:
            template, sid = scenario['template'], scenario['id']
            windows = {key: dict(frequency_hz=hz, activity_rms_pa=200., pressure_max_pa=2000., duration_s=.5)
                       for key, hz in zip(('early', 'late'), cases[i-1][sid], strict=True)}
            criteria = evaluate_criteria(template, windows)['criteria']
            rows.extend(core.played_rows(template, criteria, scenario['configuration'], sid))
            units.append(dict(scenario=sid, configuration=scenario['configuration'], verified=True))
        row.update(core.verdict(rows, units_complete=True))
        files[row['file']] = row
        return row

    search = core.poll(plan['variables'], plan['initial'], plan['alternatives'], plan['job']['search'],
                       plan['job']['budgets']['candidates'], evaluate, study_check=gate.study_check(plan))
    assert search['termination'] == 'assembly_witness_found'
    assert search['best']['candidate'] == search['witness']['candidate'] == 1
    assert len(search['history']) == len(cases)
    assert all(r['conforming'] and r['max_violation_normalized'] == 0. for r in search['history'])
    saved = dict(search, history=[native.summary(r) for r in search['history']],
                 best=native.summary(search['best']), witness=native.summary(search['witness']))
    result = dict(conforming=True, search=saved, counters=dict(candidates=len(cases)))
    ledger._check_search(contract, plan, result, read=files.__getitem__)
    for key in ('mandatory_intervals', 'mandatory_repeats'):
        forged = deepcopy(result)
        del forged['search']['decisions'][0][key]
        with pytest.raises(ValueError, match='Historique'):
            ledger._check_search(contract, plan, forged, read=files.__getitem__)
    if geometry:
        rows = [ledger._candidate(contract, plan, manifest['links'], r, files.__getitem__)
                for r in saved['history']]
    else:
        rows = [dict(r, verified_scenarios=[u['scenario'] for u in r['units']]) for r in search['history']]
    report = dict(ok=True, status='complete', candidates=rows, witness=1, conforming=True,
                  physical_validation=False, unsupported=[], termination=search['termination'],
                  request_fully_covered=True, context_sha256=plan['context_sha256'])
    with pytest.raises(ValueError, match='Arrêt'):
        play._combine(dict(report, termination='candidate_budget'), manifest, plan=plan)
    combined = play._combine(report, manifest, plan=plan)
    assert combined['study_conforming'] and combined['study_witnesses'] == [len(cases)]
    decisions = [(d['mandatory_intervals'], d['mandatory_repeats'])
                 for d in search['decisions'] if 'candidate' in d]
    return combined, decisions


def test_fixed_native_then_steady_despite_observation(tmp_path):
    prepared = _prepare(tmp_path / 'fixed', 'fixed', FIXED_INPUTS)
    _, plan, manifest = prepared
    cases = [dict(essai=(70, 70.3), pression_basse=(70, 70)),
             dict(essai=(69.7, 69.7), pression_basse=(70.3, 70.3))]
    report, checks = _exercise(prepared, cases, geometry=True)
    assert checks == [('satisfied', 'violated'), ('satisfied', 'satisfied')]
    assert report['program_witnesses'] == [1, 2]
    assert 'tenue · en échec' in play.render(report)
    evidence = study._evaluate(plan, manifest, report, manifest['study'], manifest['study_source'])
    assert evidence['study_witnesses'] == [2]
    text = study.render_study(evidence)
    assert 'Programme hors contrôle de tenue — 1, 2' in text
    assert 'après contrôle des répétitions — 2' in text
    assert 'programme complet' not in text
    assert evidence['repeats']['candidates'][1]['groups'][1]['status'] == 'violated'
    progress_report = progress(evidence, estimate_played_budget(plan))
    assert (progress_report['first_native'], progress_report['first_complete']) == (1, 2)
    assert progress_report['counts']['extra_after_native'] == 1
    with pytest.raises(ValueError, match='Témoin'):
        study._evaluate(plan, manifest, dict(report, study_witnesses=[1]),
                        manifest['study'], manifest['study_source'])


def test_slider_both_holds_and_octave_are_needed(tmp_path):
    source = PLANS.parent / 'assembly_path'
    inputs = source / 'config.yaml', source / 'assembly.yaml', PLANS / 'slider_request.yaml'
    prepared = _prepare(tmp_path / 'slider', 'slider', inputs)
    good = dict(position1=(140, 140), position2=(70, 70))
    report, checks = _exercise(prepared, [
        dict(good, position1=(140.6, 140)), dict(good, position2=(70.3, 70)),
        dict(position1=(140.6, 140.6), position2=(69.7, 69.7)), good])
    assert checks == [('satisfied', 'violated')] * 2 + [('violated', 'satisfied'), ('satisfied', 'satisfied')]
    assert report['program_witnesses'] == [1, 2, 4]


def test_kit_separate_interval_and_repeat_veto(kit, tmp_path):
    prepared = _prepare(tmp_path / 'kit_stable', 'kit', kit)
    cases = [dict(longA=(125, 125), courtB=(147, 147), longB=(125, 210), courtA=pair)
             for pair in [(147, 146), (146, 146), (147, 147)]]
    report, checks = _exercise(prepared, cases)
    assert checks == [('satisfied', 'violated'), ('violated', 'satisfied'), ('satisfied', 'satisfied')]
    assert report['program_witnesses'] == [1, 3]


def _copy(tmp_path):
    spec = load('fixed_stable')
    for scenario in spec['scenarios']:
        name = scenario['template']
        copyfile(PLANS / name, tmp_path / name)
    source = copyfile(PLANS / spec['study'], tmp_path / spec['study'])
    return spec, source


@pytest.mark.parametrize('bad', ['stop_off', 'no_path', 'no_policy', 'program', 'absolute', 'observe_only'])
def test_partial_or_ambiguous_study_stop_refused(tmp_path, bad):
    spec, source = _copy(tmp_path)
    if bad == 'stop_off':
        spec['search']['stop_on_witness'] = False
    elif bad == 'no_path':
        del spec['study']
    elif bad == 'no_policy':
        del spec['witness_policy']
    elif bad == 'program':
        spec['witness_policy'] = 'program'
    elif bad == 'absolute':
        spec['study'] = str(source)
    else:
        raw = load('fixed_study')
        raw['repeats'][0]['role'] = 'observe'
        save(source, raw)
    folder = tmp_path / 'out'
    with pytest.raises(ValueError):
        play.prepare(*FIXED_INPUTS, save(tmp_path / 'p.json', spec), output_dir=folder)
    assert not folder.exists()


def test_native_preflight_cannot_drop_the_study_policy(tmp_path):
    folder = tmp_path / 'prepared'
    _prepare(folder, 'fixed', FIXED_INPUTS)
    path = folder / 'job.json'
    job = read(path)
    del job['metadata'][gate.STUDY_KEY]
    save(path, job)
    with pytest.raises(ValueError, match='policy'):
        played_search.preflight(path)


def test_study_bytes_path_and_producer_are_part_of_the_calculation(tmp_path):
    spec, source = _copy(tmp_path)
    folder = tmp_path / 'prepared'
    play.prepare(*FIXED_INPUTS, save(tmp_path / 'program.json', spec), output_dir=folder)
    plan, manifest = play._checked(folder)
    check = study.check_study(folder, source)
    assert check['necessary_ranges'] == check['program']['necessary_ranges']
    with pytest.raises(ValueError, match='Étude différente'):
        study._study(copyfile(source, tmp_path / 'other.yaml'), plan, manifest)
    for name in ('optimization/assembly_repeats.py', 'optimization/played_bindings.py',
                 'pipeline/assembly_play.py', None):
        forged = deepcopy(plan)
        if name:
            del forged['producer']['loaded_sources_sha256']['didgeridoo_optimizer/' + name]
        else:
            del forged['inputs']['assembly_study']
        forged['context_sha256'] = played_search.digest({k: v for k, v in forged.items() if k != 'context_sha256'})
        with pytest.raises(ValueError, match='producer sources|assembly study source'):
            played_search.check_plan(forged)
    source.write_bytes(source.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='study'):
        played_search.preflight(folder / 'job.json')
    with pytest.raises(ValueError, match='input bytes'):
        played_search.check_plan(plan)
    with pytest.raises(ValueError, match='régénérer'):
        play.check(folder)
