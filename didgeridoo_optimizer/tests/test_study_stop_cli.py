"""Close and replay a real static rejection with mandatory study stopping."""
from didgeridoo_optimizer.tests.test_assembly_play import read, save
from didgeridoo_optimizer.tests.test_assembly_play_cli import invoke, fixed_job
from didgeridoo_optimizer.tests.test_assembly_study import load
from didgeridoo_optimizer.tests.test_assembly_study_cli import cli


def test_rejected_geometry_never_claims_a_played_witness(tmp_path):
    args = fixed_job(tmp_path)
    program = read(tmp_path / 'program.json')
    program.update(witness_policy='study', study='study.json')
    program['search']['stop_on_witness'] = True
    program['bindings'][0]['windows'] = ['early', 'late']
    save(tmp_path / 'program.json', program)
    spec = load('fixed_study')
    spec['registers'] = [dict(binding='solo', register='drone')]
    spec['repeats'] = spec['repeats'][:1]
    for point in spec['repeats'][0]['points']:
        point['binding'] = 'solo'
    source = save(tmp_path / 'study.json', spec)
    folder, out = tmp_path / 'prep', tmp_path / 'out'
    prep = invoke('prepare', *args, '--output-dir', folder)
    assert prep['witness_policy'] == 'study'
    common = ['--prepared', folder, '--study', source]
    assert cli('check', *common)['study_sha256'] == prep['study_source']['sha256']
    execution = invoke('run', '--prepared', folder, '--output-dir', out)
    assert execution['program_conforming'] is None
    counters = execution['native']['counters']
    assert counters['candidates'] == 1 and counters['fits'] == counters['trajectories'] == 0
    program_report = invoke('report', '--prepared', folder, '--result-dir', out)
    assert not program_report['study_conforming'] and not program_report['program_conforming']
    assert program_report['candidates'][0]['mandatory_repeats'] == {'tenue': 'unresolved'}
    assert not program_report['candidates'][0]['verified_scenarios']
    common += ['--result-dir', out]
    report = cli('report', *common)
    assert report['program'] == program_report
    assert not report['study_witnesses'] and not report['physical_validation']
    assert report['decisions'][0]['status'] == 'violated'
    assert any(r['kind'] == 'repeat' for r in report['decisions'][0]['unresolved'])
    diagnostic = report['progress']
    assert diagnostic['first_native'] is diagnostic['first_complete'] is None
    assert diagnostic['counts']['examined'] == 1
    text = cli('report', *common, '--text')
    assert 'indéterminée' in text and 'Inconnues' in text and 'tenue' in text
    spec['repeats'][0]['max_spread_cents'] = 7
    save(source, spec)
    assert cli('report', *common, code=2)['status'] == 'refused'
