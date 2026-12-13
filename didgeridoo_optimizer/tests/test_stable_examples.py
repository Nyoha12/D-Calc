"""Logique musicale des exemples sur fenêtres synthétiques, sans lancer la recherche."""
from shutil import copyfile

from didgeridoo_optimizer.nonlinear.register_target import evaluate_criteria
from didgeridoo_optimizer.optimization.assembly_repeats import repeat_evidence
from didgeridoo_optimizer.optimization.design_contract import read_request
from didgeridoo_optimizer.optimization.played_intervals import compare_intervals
from didgeridoo_optimizer.optimization.played_search import played_rows
from didgeridoo_optimizer.pipeline import assembly_play as play, assembly_study as study
from didgeridoo_optimizer.tests.test_assembly_play import FIXED, PLANS, kit, result, save


def _prepare(tmp_path, inputs, name, original, study_file):
    program = read_request(PLANS / name)[0]
    reference = read_request(PLANS / original)[0]
    reference.update(witness_policy='study', study=study_file)
    reference['search']['stop_on_witness'] = True
    assert program == reference  # Contrôles, liaisons, tolérances et budgets inchangés.
    assert program['mode'] == 'search' and program['search']['stop_on_witness'] is True

    # Vérifier la même partition en mode sans arrêt anticipé, sur une copie temporaire.
    path = PLANS / program.pop('study')
    del program['witness_policy']
    program['search']['stop_on_witness'] = False
    for template in {s['template'] for s in program['scenarios']}:
        copyfile(PLANS / template, tmp_path / template)
    folder = tmp_path / 'prepared'
    play.prepare(*inputs, save(tmp_path / 'program.json', program), output_dir=folder)
    plan, manifest = play._checked(folder)
    spec, _, ranges = study._study(path, plan, manifest)
    assert ranges and any(g['role'] == 'hard' for g in spec['repeats'])
    return plan, manifest, spec


def _relations(prepared, **frequencies):
    """Tester les relations entre hauteurs jouées, sans supposer de résultat passif."""
    plan, manifest, spec = prepared
    rows = []
    scenarios = [s['id'] for s in plan['scenarios']]
    assert set(frequencies) == set(scenarios)
    controls = dict(activity_rms_pa=200., pressure_max_pa=2000., duration_s=.5)
    for scenario in plan['scenarios']:
        sid, template = scenario['id'], scenario['template']
        windows = {key: dict(controls, frequency_hz=hz)
                   for key, hz in zip(('early', 'late'), frequencies[sid], strict=True)}
        native = evaluate_criteria(template, windows)
        rows.extend(played_rows(template, native['criteria'], scenario['configuration'], sid))
    assert all(r['status'] == 'pass' for r in rows)
    candidate = dict(candidate=1, criteria=rows, verified_scenarios=scenarios, units_complete=True)
    intervals = compare_intervals(manifest['comparisons'], manifest['links'], candidate)
    report = dict(ok=True, status='complete', physical_validation=False, candidates=[candidate])
    repeats = repeat_evidence(spec['repeats'], spec['registers'], plan, manifest, report)
    groups = repeats['candidates'][0]['groups']
    return {r['id']: (r['role'], r['status']) for r in intervals + groups}


def test_fixed_drift_and_pressure_change_have_different_roles(tmp_path):
    inputs = FIXED / 'config.yaml', FIXED / 'assembly.yaml', PLANS / 'fixed_request.yaml'
    fixed = _prepare(tmp_path, inputs, 'fixed_stable.yaml', 'fixed_repeat.yaml', 'fixed_study.yaml')
    # Chaque hauteur reste dans ±10 cents. Seule la tenue à pression constante est requise.
    assert _relations(fixed, essai=(70, 70.3), pression_basse=(70, 70)) == {
        'tenue': ('hard', 'violated'), 'variation_pression': ('observe', 'satisfied')}
    assert _relations(fixed, essai=(69.7, 69.7), pression_basse=(70.3, 70.3)) == {
        'tenue': ('hard', 'satisfied'), 'variation_pression': ('observe', 'violated')}


def test_slider_both_holds_and_late_octave(tmp_path):
    source = PLANS.parent / 'assembly_path'
    inputs = source / 'config.yaml', source / 'assembly.yaml', PLANS / 'slider_request.yaml'
    slider = _prepare(tmp_path, inputs, 'slider_stable.yaml', 'slider.yaml', 'slider_study.yaml')
    success = {key: ('hard', 'satisfied') for key in ('tenue_courte', 'tenue_longue', 'octave')}
    assert _relations(slider, position1=(140, 140), position2=(70, 70)) == success
    # Une octave finale exacte peut masquer la dérive de l'une ou l'autre position.
    failure = ('hard', 'violated')
    assert _relations(slider, position1=(140.6, 140), position2=(70, 70)) == dict(
        success, tenue_courte=failure)
    assert _relations(slider, position1=(140, 140), position2=(70.3, 70)) == dict(
        success, tenue_longue=failure)
    # Deux tenues parfaites dans les bandes de hauteur, mais une octave trop large.
    assert _relations(slider, position1=(140.6, 140.6), position2=(69.7, 69.7)) == dict(
        success, octave=failure)


def test_kit_short_toot_hold_and_directed_ratio(kit, tmp_path):
    prepared = _prepare(tmp_path, kit, 'kit_stable.yaml', 'guided.yaml', 'kit_stable_study.yaml')
    reference = read_request(PLANS / 'study.yaml')[0]
    reference['repeats'][0]['role'] = 'hard'
    assert prepared[2] == reference
    others = dict(longA=(125, 125), courtB=(147, 147), longB=(125, 210))
    # Les deux valeurs sont à ±12 cents de ré3. Seul 147 Hz satisfait le rapport
    # dirigé vers 125 Hz (5/6 ±40 cents). La tenue tolère 8 cents de dispersion.
    assert _relations(prepared, courtA=(147, 146), **others) == {
        'tenue_courte': ('hard', 'violated'), 'changement': ('hard', 'satisfied')}
    assert _relations(prepared, courtA=(146, 146), **others) == {
        'tenue_courte': ('hard', 'satisfied'), 'changement': ('hard', 'violated')}
    assert _relations(prepared, courtA=(147, 147), **others) == {
        'tenue_courte': ('hard', 'satisfied'), 'changement': ('hard', 'satisfied')}
