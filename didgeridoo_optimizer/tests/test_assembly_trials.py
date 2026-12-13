"""Exercise native trial plans with a deterministic candidate producer."""
from copy import deepcopy
from fractions import Fraction
import hashlib
import json

import pytest

from didgeridoo_optimizer.geometry.assemblies import digest, field_info
from didgeridoo_optimizer.pipeline import assembly_trials as bridge
from didgeridoo_optimizer.pipeline import tolerance_audit as audit
from didgeridoo_optimizer.tests.test_assemblies import q
from didgeridoo_optimizer.tests.test_assembly_contract import EXAMPLE, fixed_inputs
from didgeridoo_optimizer.tests.test_assembly_path import files
from didgeridoo_optimizer.tests.test_assembly_selection import _kit_data, _played, _run
from didgeridoo_optimizer.tests.test_assembly_tolerances import BODY, TUBE, study, write


def _search(folder, variable):
    path = folder / 'search.json'
    direction = dict(id='shift', offsets={variable: q(1, 'mm')})
    spec = dict(sampling='axes', directions=[direction], levels=[-1, 1], max_candidates=3)
    path.write_text(json.dumps(dict(schema='dcalc.assembly_robust.v1', search=spec)))
    return path


def _draw(contract, selected, search):
    """Stand in only for candidate generation. Validate actual stock natively."""
    choice = selected['origin']['selection']
    alternative = (next(a for a in contract.catalogue if a['id'] == choice['alternative']) if choice
                   else dict(id='nominal', base=contract.base, lock_mask=contract.lock_mask))
    name, = search['directions'][0]['offsets']
    index = next(i for i, v in enumerate(contract.variables) if v['id'] == name)
    rows, skipped = [], []
    for i, level in enumerate([0] + search['levels'], 1):
        key = f'candidate_{i:03d}'
        stock = selected['assembly']
        values = [field_info(stock, v['fields'][0])[0] for v in contract.variables]
        values[index] = float(Fraction(str(values[index])) + Fraction(level, 1000))
        if not contract.variables[index]['low'] <= values[index] <= contract.variables[index]['high']:
            skipped.append(dict(id=key, levels={'shift': level}, reason='bounds', detail=name))
            continue
        if level:
            stock = contract.generate(values, alternative).raw
        rows.append(dict(id=key, levels={'shift': level}, variables_si=values,
                         assembly=stock, assembly_sha256=digest(stock), alternative=alternative['id']))
    return dict(candidates=rows, skipped=skipped)


@pytest.fixture(autouse=True, scope='module')
def generator():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(bridge, '_neighborhood', _draw)
        yield


def _fixed(folder):
    data = fixed_inputs()
    data[2]['variables'] = [dict(id='length', fields=[BODY + 'length'], unit='cm', bounds=[20, 21])]
    data[2]['projections'][0]['request']['criteria'].append(_played('hard'))
    return (*files(folder, data), write(folder, study(BODY + 'length')), _search(folder, 'length'))


def _stage(folder, contents):
    folder.mkdir()
    for name, data in contents.items():
        path = folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)


def test_native_plans_and_links_without_spectrum_or_writes(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('A trial preflight must not start a search or an acoustic evaluation')

    monkeypatch.setattr(audit, 'run', forbidden)
    monkeypatch.setattr(audit.ProjectionEvaluator, 'spectrum', forbidden)
    args = _fixed(tmp_path)
    dest = tmp_path / 'prepared'
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    contents, links = bridge.trials(*args, dest)
    assert not dest.exists() and {p: p.read_bytes() for p in tmp_path.iterdir()} == before
    assert (contents, links) == bridge.trials(*args, dest)
    assert links == json.loads(contents['links.json'])
    assert links['search'] == json.loads(args[-1].read_text())['search']
    assert links['paths']['selected_dir'] is None and links['origin']['selection'] is None
    assert [r['id'] for r in links['candidates']] == ['candidate_001', 'candidate_003']
    assert [r['id'] for r in links['skipped']] == ['candidate_002']
    assert len(contents) == 7
    _stage(dest, contents)
    plans = bridge.admit(dest, contents, links)
    fingerprint = hashlib.sha256(contents['links.json']).hexdigest()
    assert len(plans) == 2 and plans[0]['nominal'] == json.loads(args[1].read_text())
    for i, (row, plan) in enumerate(zip(links['candidates'], plans, strict=True), 1):
        assert row['job'] == f'trial-{i:03d}/job.json'
        assert plan['job']['input']['assembly_request'] == f'request_{i:03d}_{fingerprint}.json'
        assert plan['native_request'] == json.loads(args[2].read_text())
        assert plan['expected_hard']['nominal'][-1] == 'played'
        assert any('nominal:played' in value for value in plan['uncovered'])
        assert plan['input_files']['assembly']['sha256'] == row['stock_sha256']
        assert digest(plan['nominal']) == row['assembly_sha256']
        assert row['variables_si'] == [field_info(plan['nominal'], BODY + 'length')[0]]
        assert row['alternative'] == 'nominal' and len(plan['geometry']) == 3
        assert plan['minimum_grid_cost']['spectral_calls'] == 0
    assert plans[0]['nominal'] != plans[1]['nominal']
    assert plans[0]['parsed']['scenarios'] == plans[1]['parsed']['scenarios']


def test_selected_kit_keeps_catalogue_derived_links_and_mounts(tmp_path):
    paths, selected = _run(tmp_path, _kit_data())
    spec = write(tmp_path, study(TUBE, mode='selected'))
    search = _search(tmp_path, 'extension')
    dest = tmp_path / 'prepared'
    with pytest.raises(ValueError, match='hors du résultat'):
        bridge.trials(*paths, spec, search, selected / 'new', selected_dir=selected)
    contents, links = bridge.trials(*paths, spec, search, dest, selected_dir=selected)
    _stage(dest, contents)
    plans = bridge.admit(dest, contents, links)
    assert len(plans) >= 2 and plans[0]['nominal'] == json.loads((selected / 'assembly.json').read_text())
    assert links['origin']['selection']['alternative'] == 'selected'
    original = json.loads(paths[2].read_text())
    assert original['variables'] and original['derived'] and original['catalogue']
    for plan, row in zip(plans, links['candidates'], strict=True):
        assert plan['native_request'] == original and row['alternative'] == 'selected'
        assert len(plan['geometry']) == 12
        stock = plan['nominal']
        assert field_info(stock, 'pieces.small.segments.cone.length')[0] == row['variables_si'][0]
        assert field_info(stock, 'pieces.large.segments.bell.length')[0] == .35
        assert stock['blocks'][1]['orientation'] == 'inner_first'


def _slider(tmp_path, limits):
    raw = study(TUBE)
    raw['budgets'].update(limits)
    paths = [EXAMPLE / (name + '.yaml') for name in ('config', 'assembly', 'request')]
    return (*paths, write(tmp_path, raw), _search(tmp_path, 'inner_length'))


@pytest.mark.parametrize('key,cap', [('projections', 6), ('spectral_calls', 18)])
def test_bound_aggregate_cost_when_each_slider_job_fits(tmp_path, monkeypatch, key, cap):
    # A single JOB fits exactly. No partial collection of admitted plans is returned.
    monkeypatch.setitem(audit.LIMITS, key, cap)
    dest = tmp_path / 'prepared'
    args = _slider(tmp_path, {key: cap})
    if key == 'projections':
        with pytest.raises(ValueError, match='global de projections'):
            bridge.trials(*args, dest)
        assert not dest.exists()
    else:
        contents, links = bridge.trials(*args, dest)
        _stage(dest, contents)
        plan = audit.load_inputs(dest / links['candidates'][0]['job'])[1]
        assert plan['minimum_grid_cost'][key] == cap
        with pytest.raises(ValueError, match='global des grilles minimales'):
            bridge.admit(dest, contents, links)


@pytest.mark.parametrize('change', ['schema', 'extra', 'duplicate', 'mode', 'count'])
def test_exact_search_envelope_modes_and_bounds(tmp_path, change):
    args = _fixed(tmp_path)
    path = args[-1]
    raw = json.loads(path.read_text())
    if change == 'schema':
        raw['schema'] = 'another'
    elif change == 'extra':
        raw['other'] = True
    elif change == 'mode':
        write(tmp_path, study(BODY + 'length', mode='selected'))
    elif change == 'count':
        raw['search']['max_candidates'] = 2
    path.write_text(json.dumps(raw) if change != 'duplicate' else '{"search": {}, "search": {}}')
    with pytest.raises(ValueError):
        bridge.trials(*args, tmp_path / 'prepared')


@pytest.mark.parametrize('change', ['lock', 'values', 'fingerprint', 'alternative', 'center', 'id'])
def test_generator_cannot_override_stock_or_locks(tmp_path, monkeypatch, change):
    def forged(*args):
        value = deepcopy(_draw(*args))
        center, later = value['candidates']
        if change == 'lock':
            later['assembly']['pieces']['body']['segments'][1]['length'] = q(.41)
            later['assembly_sha256'] = digest(later['assembly'])
        elif change == 'values':
            later['variables_si'] = center['variables_si']
        elif change == 'fingerprint':
            later['assembly_sha256'] = center['assembly_sha256']
        elif change == 'alternative':
            later['alternative'] = 'other'
        elif change == 'center':
            value['candidates'].reverse()
        else:
            later['id'] = center['id']
        return value

    monkeypatch.setattr(bridge, '_neighborhood', forged)
    with pytest.raises(ValueError):
        bridge.trials(*_fixed(tmp_path), tmp_path / 'prepared')


@pytest.fixture(scope='module')
def sample(tmp_path_factory, generator):
    folder = tmp_path_factory.mktemp('sample')
    contents, links = bridge.trials(*_fixed(folder), folder / 'example')
    return folder, contents, links


@pytest.mark.parametrize('change', ['swap', 'request', 'extra', 'links', 'symlink', 'manifest'])
def test_preparation_admits_only_identical_files_and_inputs(sample, change):
    folder, contents, original = sample
    links = deepcopy(original)
    dest = folder / ('copy_' + change)
    _stage(dest, contents)
    first, second = dest / 'trial-001', dest / 'trial-002'
    if change == 'swap':
        (first / 'job.json').write_bytes((second / 'job.json').read_bytes())
    elif change == 'request':
        next(second.glob('request_*.json')).write_text('{}')
    elif change == 'extra':
        (first / 'other').write_text('unexpected')
    elif change == 'links':
        (dest / 'links.json').write_text('{}')
    elif change == 'symlink':
        backup = folder / 'copy'
        first.rename(backup)
        first.symlink_to(backup, target_is_directory=True)
    else:
        links['candidates'][1]['levels']['shift'] = True
    with pytest.raises(ValueError):
        bridge.admit(dest, contents, links)


@pytest.mark.parametrize('change', ['materials', 'reference', 'job', 'nominal', 'native_request'])
def test_native_read_must_match_each_candidate_and_original_sources(sample, monkeypatch, change):
    folder, contents, links = sample
    dest = folder / ('native_' + change)
    _stage(dest, contents)
    real = audit.load_inputs

    def stale(job):
        native, plan = real(job)
        if job.parent.name == 'trial-002':
            if change == 'reference':
                plan['input_files']['assembly_request']['name'] = 'another.json'
            elif change == 'materials':
                plan['input_files']['materials']['sha256'] = '0' * 64
            else:
                plan[change]['unexpected'] = True
        return native, plan

    monkeypatch.setattr(audit, 'load_inputs', stale)
    with pytest.raises(ValueError):
        bridge.admit(dest, contents, links)


@pytest.mark.parametrize('source', ['search', 'tolerances'])
def test_original_source_modified_during_final_read(tmp_path, monkeypatch, source):
    args = _fixed(tmp_path)
    dest = tmp_path / 'prepared'
    contents, links = bridge.trials(*args, dest)
    _stage(dest, contents)
    real = audit.load_inputs
    path = args[-1] if source == 'search' else args[-2]

    def changed(job):
        value = real(job)
        if job.parent.name == 'trial-002':
            path.write_bytes(path.read_bytes() + b'\n')
        return value

    monkeypatch.setattr(audit, 'load_inputs', changed)
    with pytest.raises(ValueError, match='Sources modifiées'):
        bridge.admit(dest, contents, links)
