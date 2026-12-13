"""Confirm every eligible fixed stock from real geometric audits, without a played simulation."""
import hashlib
import json
from shutil import copytree

import pytest
import yaml

from didgeridoo_optimizer.pipeline import assembly_robust as robust
from didgeridoo_optimizer.tests.test_assembly_robust import AP, inputs


def _campaign(folder, bounds):
    options = inputs()
    request = yaml.safe_load((AP / 'fixed_request.yaml').read_text())
    length = request['projections'][0]['request']['criteria'][0]
    length['bounds'] = [dict(value=v, unit='cm') for v in bounds]
    options['request'] = folder / 'request.json'
    options['request'].write_text(json.dumps(request))
    jobs, results = folder / 'jobs', folder / 'results'
    preview = robust.prepare(**options, output_dir=jobs)
    assert preview['minimum_grid_cost']['frequencies'] == 0
    answer = robust.run(jobs, results)
    assert answer['ok'] and answer['confirmed'] == 3
    return jobs, results, answer, request


@pytest.fixture(scope='module')
def campaign(tmp_path_factory):
    # The three nominal lengths differ from 120 cm by +1.604, +0.004
    # and +3.204 mm. With +/-1 mm cuts only the first two fit +/-3 mm.
    return _campaign(tmp_path_factory.mktemp('stocks'), (119.7, 120.3))


def test_shortlist_reads_all_once_and_keeps_nonwinning_stock(campaign, monkeypatch):
    jobs, results, answer, _ = campaign
    calls = []
    confirm = robust._confirmed

    def counted(path, plan):
        calls.append(path.name)
        return confirm(path, plan)

    monkeypatch.setattr(robust, '_confirmed', counted)
    monkeypatch.setattr(robust.audit, 'run', lambda *a: pytest.fail('calcul inattendu'))
    monkeypatch.setattr(robust, '_write', lambda *a: pytest.fail('écriture inattendue'))
    value = robust.shortlist(jobs, results)
    assert calls == ['trial-001', 'trial-002', 'trial-003']
    assert value['candidates'] == answer['candidates']
    decision = value['decision']
    assert decision == answer['decision']
    assert [c['passive_status'] for c in decision['candidates']] == ['satisfied', 'satisfied', 'violated']
    assert decision['passive_best'] == ['candidate_002']
    assert list(value['exports']) == ['candidate_001', 'candidate_002']
    assert decision['witnesses'] == [] and decision['request_fully_covered'] is False
    assert decision['candidates'][2]['counterexamples']
    assert value['paths'] == json.loads((jobs / 'links.json').read_bytes())['paths']
    assert value['config'] == str(inputs()['config'].resolve())
    assert value['search_sha256'] == hashlib.sha256((results / 'search.json').read_bytes()).hexdigest()


def test_frozen_bytes_match_each_export_and_preserve_played_obligations(campaign, tmp_path):
    jobs, results, _, request = campaign
    value = robust.shortlist(jobs, results)
    for i, key in enumerate(('candidate_001', 'candidate_002'), 1):
        chosen = tmp_path / key
        robust.export(jobs, results, key, chosen)
        files = value['exports'][key]
        assert files == {file.name: file.read_bytes() for file in chosen.iterdir()}
        assert files['assembly.json'] == (jobs / f'trial-{i:03d}/assembly.json').read_bytes()
        assert json.loads(files['original_request.json']) == request
        frozen = json.loads(files['request.json'])
        assert frozen == dict(request, variables=[])
        assert [(c['id'], c['role']) for c in frozen['projections'][0]['request']['criteria']
                if c['observable'] == 'played_frequency'] == [('drone', 'hard'), ('drone_doux', 'observe')]
        selection = json.loads(files['selection.json'])
        assert selection['candidate'] == value['candidates'][i-1]
        assert selection['decision'] == value['decision']['candidates'][i-1]
        assert selection['decision']['status'] == 'unresolved'
        assert selection['search_sha256'] == value['search_sha256']
        marker = results / f'trial-{i:03d}/execution.completed.json'
        assert selection['execution_sha256'] == hashlib.sha256(marker.read_bytes()).hexdigest()


def test_no_passive_candidate_is_a_valid_empty_shortlist(tmp_path):
    jobs, results, answer, _ = _campaign(tmp_path, (119.95, 120.05))
    value = robust.shortlist(jobs, results)
    assert value['exports'] == {}
    assert value['decision'] == answer['decision']
    assert len(value['candidates']) == 3 and not value['decision']['witnesses']
    assert all(c['passive_status'] == 'violated' for c in value['decision']['candidates'])


def test_partial_campaign_never_releases_the_completed_prefix(campaign, tmp_path):
    jobs, results, _, _ = campaign
    subset = tmp_path / 'partial'
    copytree(results, subset, ignore=lambda directory, names: {'trial-003'})
    with pytest.raises(ValueError, match='incomplète'):
        robust.shortlist(jobs, subset)


@pytest.mark.parametrize('name', ['search.json', 'trial-001/execution.completed.json',
                                  'trial-002/manifest.json', 'trial-003/result.json'])
def test_tamper_even_in_rejected_candidate_invalidates_shortlist(campaign, tmp_path, name):
    jobs, results, _, _ = campaign
    changed = copytree(results, tmp_path / 'edited')
    (changed / name).write_bytes(b'{}')
    with pytest.raises(ValueError):
        robust.shortlist(jobs, changed)


def test_selection_rechecks_inputs_inside_the_read_lock(campaign, monkeypatch):
    jobs, results, _, _ = campaign
    with robust._locked(results, write=True), pytest.raises(ValueError, match='déjà utilisée'):
        robust.shortlist(jobs, results)

    checked = robust._checked
    readings = []

    def changes(folder):
        manifest, plans = checked(folder)
        readings.append(folder)
        if len(readings) == 2:
            manifest['search_source']['sha256'] = '0' * 64
        return manifest, plans

    monkeypatch.setattr(robust, '_checked', changes)
    with pytest.raises(ValueError, match='modifiée'):
        robust.shortlist(jobs, results)


def test_cannot_attach_a_different_receipt_after_replay(campaign, tmp_path, monkeypatch):
    jobs, results, _, _ = campaign
    changed = copytree(results, tmp_path / 'changed')
    report = robust._report

    def swap(folder, root):
        checked = report(folder, root)
        marker = 'execution.completed.json'
        (root / 'trial-001' / marker).write_bytes((root / 'trial-002' / marker).read_bytes())
        return checked

    monkeypatch.setattr(robust, '_report', swap)
    with pytest.raises(ValueError, match='Clôture différente'):
        robust.shortlist(jobs, changed)
