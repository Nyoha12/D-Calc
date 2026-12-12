"""Light native assembly searches. No spectra, fitting or played simulations."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

import pytest

from didgeridoo_optimizer.pipeline import assembly_path as pipeline
from didgeridoo_optimizer.pipeline.assembly_selection import select_assembly
from didgeridoo_optimizer.reporting import assembly_path as report
from didgeridoo_optimizer.tests.test_assemblies import q, specimen
from didgeridoo_optimizer.tests.test_assembly_contract import fixed_inputs, geometry_request, make
from didgeridoo_optimizer.tests.test_assembly_path import files
from didgeridoo_optimizer.tests.test_interchangeable import kit


def _played(role):
    return dict(id='played', observable='played_frequency', target=q(140, 'Hz'), unit='Hz',
                tolerance=q(1, 'Hz'), level='played', scope={}, role=role)


def _kit_data():
    context, _, request = fixed_inputs()
    raw, bell = specimen(), kit()
    raw['pieces']['inner']['length'] = q(.55)
    for name in ('large', 'small'):
        raw['pieces'][name] = bell['pieces'][name]
    raw['blocks'].append(bell['blocks'][-1])
    raw['pieces']['small']['segments'][0]['length'] = q(30, 'cm')
    raw['configurations'] = {
        'short': dict(q={'slide': q(0)}, mount={'outlet': 'large'}),
        'long': dict(q={'slide': q(.3)}, mount={'outlet': 'large'}),
        'other': dict(q={'slide': q(300, 'mm')}, mount={'outlet': 'small'}),
    }
    linked = ['configurations.long.q.slide', 'configurations.other.q.slide']
    request.update(
        metadata={'case': 'two bells, linked positions'},
        catalogue=[
            dict(id='collision', values={'pieces.outer.inner_diameter': q(31, 'mm')}),
            dict(id='selected', values={'pieces.large.segments.bell.length': q(.35)},
                 orientations={'slide': 'inner_first'}),
        ],
        variables=[dict(id='extension', fields=linked, unit='m', bounds=[.25, .4])],
        derived=[dict(id='small_length', field='pieces.small.segments.cone.length',
                      expression={'field': linked[0]}, unit='m', bounds=[.25, .4])],
        projections=[dict(id=pid, configuration=cid, request=geometry_request(length))
                     for pid, cid, length in [('base', 'short', .93), ('high', 'long', 1.28),
                                              ('other', 'other', 1.28), ('again', 'short', .93)]])
    request['projections'][-1]['request']['criteria'].append(_played('observe'))
    return context, raw, request


def _run(folder, data):
    paths = files(folder, data)
    out = folder / 'out'
    assert pipeline.run(*paths, out)['ok']
    return paths, out


@pytest.fixture(scope='module')
def solved(tmp_path_factory):
    return _run(tmp_path_factory.mktemp('selection'), _kit_data())


def test_search_keeps_full_native_inputs_and_nominal_mounts(tmp_path, monkeypatch):
    data = _kit_data()
    paths = files(tmp_path, data)
    snapshot = {p: p.read_bytes() for p in paths}

    def unexpected(*args, **kwargs):
        pytest.fail('A selection cannot start a simulation or a search')

    monkeypatch.setattr(pipeline, 'search', unexpected)
    monkeypatch.setattr(pipeline.ProjectionEvaluator, 'spectrum', unexpected)
    selected = select_assembly(*paths)
    assert selected['assembly'] == data[1] and selected['request'] == data[2]
    assert selected['configurations']['short']['projections'] == ['base', 'again']
    assert selected['configurations']['long']['positions'][0]['q_m'] == .3
    assert selected['origin']['mode'] == 'search'
    assert selected['origin']['selection'] is selected['origin']['result_dir'] is None
    for name, source in selected['origin']['inputs'].items():
        assert Path(source['path']).is_absolute()
        assert report.file_sha256(source['path']) == source['sha256']
    assert selected == json.loads(json.dumps(selected, allow_nan=False)) == select_assembly(*paths)
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == snapshot


def test_freeze_linked_positions_relations_mounts_and_coverage(solved, monkeypatch):
    paths, out = solved
    source = _kit_data()

    def unexpected(*args, **kwargs):
        pytest.fail('Selection must never recalculate a spectrum')

    monkeypatch.setattr(pipeline.ProjectionEvaluator, 'spectrum', unexpected)
    selected = select_assembly(*paths, result_dir=out)
    result = report.read_json(out / 'result.json')
    best = result['best']
    assert result['counters']['spectral_calls'] == 0
    assert best['verified'] and not result['request_fully_covered']
    assert selected['assembly'] == best['assembly']
    assert list(selected['assembly']['pieces']) == list(source[1]['pieces'])
    assert selected['assembly']['blocks'][1]['orientation'] == 'inner_first'
    expected = deepcopy(source[2])
    expected.update(variables=[])
    del expected['derived'], expected['catalogue']
    assert selected['request'] == expected
    locked = make((source[0], selected['assembly'], selected['request']))
    assert not locked.fields and len(locked.catalogue) == 1
    assert locked.generate([], locked.catalogue[0]).raw == best['assembly']
    current = selected['configurations']
    assert set(current) == {'short', 'long', 'other'}
    assert current['short']['positions'][0]['q_m'] == 0
    assert current['short']['component_ids'] == ['prefix', 'inner', 'outer', 'large']
    assert current['other']['component_ids'] == ['prefix', 'inner', 'outer', 'small']
    assert current['other']['mount'] == {'outlet': 'small'}
    extension = best['variables_si'][0]
    assert extension == pytest.approx(.35, abs=.001)
    assert current['long']['positions'][0]['q_m'] == current['other']['positions'][0]['q_m'] == extension
    assert selected['assembly']['pieces']['small']['segments'][0]['length'] == q(extension)
    for p in best['projections']:
        row = current[p['configuration']]
        assert row['profile_sha256'] == p['physical_design']['metadata']['generated_profile_sha256']
        assert p['id'] in row['projections']
    origin = selected['origin']
    assert origin['mode'] == 'selected' and origin['result_dir'] == str(out)
    assert origin['selection']['alternative'] == 'selected'
    assert origin['selection']['candidate'] == best['global_evaluation']
    assert origin['selection']['completion_assurance'] == 'terminal_commit'
    assert origin['selection']['manifest_sha256'] == report.file_sha256(out / 'manifest.json')
    assert selected == json.loads(json.dumps(selected, allow_nan=False))
    assert selected == select_assembly(*paths, result_dir=out)


@pytest.mark.parametrize('observable', ['played', 'geometry'])
def test_verified_nonconforming_fixed_geometry_is_selectable(tmp_path, observable):
    data = fixed_inputs()
    local = data[2]['projections'][0]['request']
    if observable == 'played':
        local['criteria'].append(_played('hard'))
    else:
        local['criteria'][0]['target'] = q(.65)
    paths, out = _run(tmp_path, data)
    assert not report.read_result(out)['result']['hard_conforming']
    selected = select_assembly(*paths, result_dir=out)
    assert selected['request'] == data[2]
    assert selected['configurations']['nominal']['positions'] == []
    assert selected['assembly'] == data[1]


def test_continuous_coverage_kept_as_declared_without_claiming_acoustic_coverage(tmp_path):
    context, _, request = fixed_inputs()
    raw = specimen()
    request['coverage'] = dict(kind='continuous', path='travel')
    request['projections'] = [dict(id=cid, configuration=cid, request=geometry_request(length))
                              for cid, length in [('short', .591), ('long', 1.)]]
    paths, out = _run(tmp_path, (context, raw, request))
    selected = select_assembly(*paths, result_dir=out)
    assert selected['assembly']['paths'] == raw['paths']
    assert selected['request']['coverage'] == request['coverage']
    assert selected['origin']['selection']['source_status'] == 'not_fully_covered'


def test_native_partial_result_never_selected(tmp_path):
    data = fixed_inputs()
    data[2]['budgets']['evaluations'] = 1
    paths, out = _run(tmp_path, data)
    assert report.read_result(out)['result']['status'] == 'partial'
    with pytest.raises(ValueError, match='partiel'):
        select_assembly(*paths, result_dir=out)


def test_different_input_bytes_identical_meaning_rejected(tmp_path, solved):
    paths, out = solved
    changed = tmp_path / 'request.json'
    changed.write_bytes(paths[2].read_bytes() + b'\n')
    with pytest.raises(ValueError, match='contexte'):
        select_assembly(*paths[:2], changed, result_dir=out)


def _rewrite(path, update):
    value = report.read_json(path)
    update(value)
    path.write_text(json.dumps(value, allow_nan=False))


def _refresh_closure(out):
    digest = report.file_sha256(out / 'execution.json')
    _rewrite(out / 'execution.closed.json', lambda c: c.update(execution_sha256=digest))


def _rehash(out, filename):
    # Rebuild the checksum chain as well. Falsification must still fail
    # because the geometry, declarations and final history are linked.
    _rewrite(out / 'manifest.json', lambda m: m.update({filename: report.file_sha256(out / filename)}))
    digest = report.file_sha256(out / 'manifest.json')
    _rewrite(out / 'execution.json', lambda e: e.update(manifest_sha256=digest))
    _refresh_closure(out)
    (out / 'execution.completed.json').write_text(json.dumps(report.completion_record(out)))


@pytest.mark.parametrize('filename,change', [
    ('result.json', lambda r: r['best'].update(verified=False)),
    ('result.json', lambda r: r['best'].update(partial=True)),
    ('result.json', lambda r: r['best']['projections'].pop()),
    ('result.json', lambda r: r['best']['criteria'].pop()),
    ('result.json', lambda r: r['best']['geometry_certificate']['configurations'].pop()),
    ('result.json', lambda r: r['best']['positions'][0].update(q_m=.2)),
    ('result.json', lambda r: r['history'][-1].update(alternative='collision')),
    ('result.json', lambda r: r['search_witness'].update(variables_si=[.3])),
    ('result.json', lambda r: r['best']['projections'][0].update(design_file='design_other.json')),
    ('result.json', lambda r: r['best']['projections'][0].update(effective_models={})),
    ('result.json', lambda r: r['plan']['provenance']['loaded_sources_sha256'].pop(
        'didgeridoo_optimizer/pipeline/assembly_path.py')),
    ('plan.json', lambda p: p.update(alternatives=['selected'])),
    ('assembly.json', lambda a: a['configurations']['long']['mount'].update(outlet='small')),
    ('design_base.json', lambda d: d['segments'].pop()),
    ('request_other.json', lambda q: q['criteria'].clear()),
])
def test_rehashed_falsification_rejected(tmp_path, solved, filename, change):
    paths, original = solved
    out = shutil.copytree(original, tmp_path / 'copy')
    _rewrite(out / filename, change)
    _rehash(out, filename)
    assert report.read_execution(out)['ok']
    with pytest.raises(ValueError):
        select_assembly(*paths, result_dir=out)


def test_matching_receipt_and_result_cannot_promote_unsupported_toot(tmp_path, solved):
    paths, original = solved
    out = shutil.copytree(original, tmp_path / 'copy')
    for name in ('result.json', 'execution.json'):
        _rewrite(out / name, lambda item: item.update(status='conforming', request_fully_covered=True))
    _rehash(out, 'result.json')
    assert report.read_execution(out)['ok']
    with pytest.raises(ValueError, match='couverture et statut'):
        select_assembly(*paths, result_dir=out)


def test_unconfirmed_execution_rejected(tmp_path, solved):
    paths, original = solved
    missing = shutil.ignore_patterns('execution.completed.json')
    out = shutil.copytree(original, tmp_path / 'copy', ignore=missing)
    with pytest.raises(ValueError, match='non confirmée'):
        select_assembly(*paths, result_dir=out)


@pytest.mark.parametrize('drop_marker', [False, True])
def test_removing_completion_protocol_never_authorizes_selection(tmp_path, solved, drop_marker):
    paths, original = solved
    out = shutil.copytree(original, tmp_path / 'copy')
    _rewrite(out / 'execution.json', lambda e: e.pop('completion_protocol'))
    _refresh_closure(out)
    if drop_marker:
        (out / 'execution.completed.json').unlink()
    assert report.read_execution(out)['completion_assurance'] == 'legacy_closure'
    with pytest.raises(ValueError, match='historique'):
        select_assembly(*paths, result_dir=out)


def test_input_changed_after_native_read_is_rejected(tmp_path, solved, monkeypatch):
    paths, out = solved
    request = tmp_path / 'request.json'
    request.write_bytes(paths[2].read_bytes())
    original = report.read_result

    def change_source(*args, **kwargs):
        result = original(*args, **kwargs)
        request.write_bytes(request.read_bytes() + b'\n')
        return result

    monkeypatch.setattr(report, 'read_result', change_source)
    with pytest.raises(ValueError, match='modifiée'):
        select_assembly(*paths[:2], request, result_dir=out)
