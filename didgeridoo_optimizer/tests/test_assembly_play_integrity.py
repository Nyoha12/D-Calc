"""A declaration is checked against its sources, not just its companion hashes."""
import hashlib
import json

import pytest

from didgeridoo_optimizer.pipeline import assembly_play as flow
from didgeridoo_optimizer.tests.test_assembly_play import read, save
from didgeridoo_optimizer.tests.test_assembly_play_cli import fixed_job


@pytest.fixture
def prepared(tmp_path):
    args = fixed_job(tmp_path)
    folder = tmp_path / 'ready'
    flow.prepare(*args[1::2], output_dir=folder)
    return folder


@pytest.mark.parametrize('name', [
    'original_request.json', 'assembly.json', 'static_request.json', 'scenario_1.json',
    'links.json', 'job.json',
])
def test_changed_documents_not_accepted_after_rehash(prepared, name):
    manifest = prepared / 'links.json'
    job = prepared / 'job.json'
    data = read(prepared / name)
    links = read(manifest)
    if name == 'job.json':
        data['search']['stop_on_witness'] = False
        save(job, data)
    else:
        if name == 'links.json':
            links['links'][0]['role'] = 'observe'
        else:
            if name == 'original_request.json':
                data['projections'][0]['request']['criteria'][1]['role'] = 'observe'
            elif name == 'static_request.json':
                data['projections'][0]['request']['criteria'][0]['target']['value'] = 120
            elif name == 'assembly.json':
                data['id'] = 'other'
            else:
                data['criteria'][-1]['windows'] = ['late']
            new = save(prepared / name, data)
            links['sha256'][name] = hashlib.sha256(new.read_bytes()).hexdigest()
        manifest.write_bytes(flow._encode(links))
        value = read(job)
        value['metadata']['assembly_play_sha256'] = hashlib.sha256(manifest.read_bytes()).hexdigest()
        job.write_bytes(flow._encode(value))
    with pytest.raises(ValueError):
        flow.check(prepared)


@pytest.mark.parametrize('name', ['control.json', 'program.json', 'request.json'])
def test_sources_are_byte_pinned(prepared, name):
    path = prepared.parent / name
    path.write_bytes(path.read_bytes() + b'\n')
    with pytest.raises(ValueError):
        flow.check(prepared)


def test_refuse_changed_inputs_between_preparation_check_and_execution(prepared, monkeypatch):
    folder = prepared.parent / 'refused'
    native = flow.played_search.run

    def change(job_path, *args, **kwargs):
        path = prepared / 'scenario_1.json'
        path.write_bytes(path.read_bytes() + b'\n')
        return native(job_path, *args, **kwargs)

    monkeypatch.setattr(flow.played_search, 'run', change)
    with pytest.raises(ValueError, match='inputs changed'):
        flow.execute(prepared, folder)
    assert not folder.exists()


def test_refuse_symlinked_template_or_extra_file(prepared):
    extra = save(prepared / 'extra.json', {})
    with pytest.raises(ValueError):
        flow.check(prepared)
    extra.unlink()
    src = prepared / 'scenario_1.json'
    other = src.rename(prepared.parent / 'copy.json')
    src.symlink_to(other)
    with pytest.raises(ValueError):
        flow.check(prepared)


def test_program_witness_is_one_candidate_not_a_union(monkeypatch):
    # Synthetic decision table only. Interval arithmetic is tested separately.
    def compare(specs, links, candidate):
        return [dict(role='hard', status=candidate['relation']),
                dict(role='observe', status='violated')]

    monkeypatch.setattr(flow, 'compare_intervals', compare)
    manifest = dict(mode='search', origin=dict(selection=None), intervals=[], comparisons=[], links=[])
    rows = [dict(candidate=i, conforming=passed, units_complete=complete, relation=relation)
            for i, (passed, complete, relation) in enumerate([
                (False, True, 'satisfied'), (True, True, 'violated'),
                (True, False, 'satisfied'), (True, True, 'unresolved'),
                (True, True, 'satisfied')])]
    report = flow._combine(dict(candidates=rows[:-1], conforming=True), manifest)
    assert report['conforming'] is True and not report['program_conforming']
    report = flow._combine(dict(candidates=rows, conforming=True), manifest)
    assert report['program_witnesses'] == [4]
    json.dumps(report, allow_nan=False)
