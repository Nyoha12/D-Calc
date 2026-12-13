"""An inventory binds references only. The directories need no generated files."""
from hashlib import sha256
import json

import pytest
import yaml

from didgeridoo_optimizer.pipeline import campaign_inputs as inputs


@pytest.fixture
def folders(tmp_path):
    for name in ('comparaison', 'grille A', 'résultat', 'autre', 'inventaires'):
        (tmp_path / name).mkdir()
    return tmp_path


def _inventory():
    return dict(schema='dcalc.assembly_campaign.v1', comparison='../comparaison',
                grids=[dict(candidate='A', prepared='../grille A')],
                results=[dict(candidate='B', point='centre', directory='../autre'),
                         dict(candidate='A', point='coupe_1', directory='../résultat')])


def _expected(root):
    return dict(comparison=str(root / 'comparaison'), grids={'A': str(root / 'grille A')},
                results={'B': {'centre': str(root / 'autre')}, 'A': {'coupe_1': str(root / 'résultat')}},
                source=None)


def test_direct_iterables_resolve_once_without_reading_directories(folders, monkeypatch):
    monkeypatch.chdir(folders)
    runs = [('B', 'centre', 'autre'), ['A', 'coupe_1', folders / 'résultat']]
    references = inputs.resolve(comparison='comparaison', grids={'A': 'grille A'}.items(), results=iter(runs))
    assert references == _expected(folders)
    assert list(references['results']) == ['B', 'A']
    monkeypatch.chdir(folders / 'autre')
    assert inputs.verify(references) is None
    assert all(not list(path.iterdir()) for path in folders.iterdir())


@pytest.mark.parametrize('suffix', ['json', 'yml', 'yaml'])
def test_portable_inventory_bytes_and_unchanged_references(folders, monkeypatch, suffix):
    data = _inventory()
    data['results'][0]['directory'] = str(folders / 'autre')
    text = json.dumps(data, ensure_ascii=False) if suffix == 'json' else yaml.safe_dump(data, allow_unicode=True)
    path = folders / 'inventaires' / ('choix.' + suffix)
    raw = text.encode('utf-8-sig')
    path.write_bytes(raw)
    monkeypatch.chdir(folders)
    references = inputs.resolve(inventory=path.relative_to(folders))
    assert references == dict(_expected(folders), source=dict(path=str(path), sha256=sha256(raw).hexdigest()))
    monkeypatch.chdir(folders / 'résultat')
    inputs.verify(references)
    path.write_bytes(raw + b'\n')
    with pytest.raises(ValueError, match='modifié'):
        inputs.verify(references)


def test_inventory_changed_during_resolution(folders, monkeypatch):
    file = folders / 'inventaires/choix.json'
    file.write_text(json.dumps(_inventory()))
    reader = inputs.read_request

    def change(path):
        result = reader(path)
        path.write_text(json.dumps(_inventory(), indent=2))
        return result

    monkeypatch.setattr(inputs, 'read_request', change)
    with pytest.raises(ValueError, match='modifié'):
        inputs.resolve(inventory=file)


def test_verify_rejects_reassigned_point_and_never_uses_changed_inventory(folders, monkeypatch):
    file = folders / 'inventaires/choix.json'
    file.write_text(json.dumps(_inventory()))
    value = inputs.resolve(inventory=file)
    value['results']['A']['coupe_1'] = str(folders)
    with pytest.raises(ValueError, match='affectations'):
        inputs.verify(value)
    current = inputs.resolve(inventory=file)
    file.write_text(json.dumps(dict(_inventory(), comparison='other')))
    monkeypatch.setattr(inputs, '_directory', lambda *args: pytest.fail('dossier modifié utilisé'))
    with pytest.raises(ValueError, match='modifié'):
        inputs.verify(current)


def test_no_mixing_even_with_a_generator(folders):
    path = folders / 'inventaires/début.yaml'
    path.write_text('schema: dcalc.assembly_campaign.v1\ncomparison: ../comparaison\n')
    value = inputs.resolve(inventory=path, grids=[], results=iter(()))
    assert value['grids'] == value['results'] == {}
    for extra in [dict(comparison=folders / 'comparaison'), dict(grids=[('A', folders / 'autre')]),
                  dict(results=iter([('B', 'centre', folders / 'résultat')]))]:
        with pytest.raises(ValueError, match='combinés'):
            inputs.resolve(inventory=path, **extra)


def test_inventory_structure_and_duplicates(folders):
    file = folders / 'inventaires/choix.json'
    data = _inventory()
    for changed in [dict(data, schema='unknown'), dict(data, summary={}), dict(data, grids={}),
                    dict(data, results=None), dict(data, grids=[dict(candidate='A')]),
                    dict(data, results=[dict(data['results'][0], status='satisfied')]),
                    dict(data, results=[*data['results'], data['results'][1]])]:
        file.write_text(json.dumps(changed))
        with pytest.raises(ValueError):
            inputs.resolve(inventory=file)
    file.write_text('{"comparison":"../résultat",' + json.dumps(data)[1:], encoding='utf-8')
    with pytest.raises(ValueError, match='duplicate'):
        inputs.resolve(inventory=file)
    file = file.with_suffix('.yaml')
    file.write_text(yaml.safe_dump(data).replace('point: centre', 'point: centre\n  point: autre'))
    with pytest.raises(ValueError, match='duplicate'):
        inputs.resolve(inventory=file)


def test_invalid_direct_assignments(folders):
    one, two = folders / 'autre', folders / 'résultat'
    for grids, runs in [
        ('', []), ({}, []), (['AB'], []), ([], 'ABC'), ([], [('A', one)]), ([], None),
        ([('A', one), ('A', two)], []), ([('A', one), ('B', one)], []),
        ([], [('A', 'n', one), ('A', 'n', two)]),
        ([], [('A', 'n', one), ('B', 'n', folders / 'inventaires/../autre')]),
        ([('A', one)], [('B', 'n', one)]),
        ([('../A', one)], []), ([(False, one)], []), ([], [('A', 'bad.point', one)]),
        ([], [('A' * 65, 'n', one)]), ([], [('A', None, one)]),
    ]:
        with pytest.raises(ValueError):
            inputs.resolve(comparison=folders / 'comparaison', grids=grids, results=runs)


def test_only_regular_inventory_and_existing_directories(folders):
    file = folders / 'déclaration.json'
    file.write_text('{}')
    for bad in [None, '', '  ', 1, 'a\0b', folders / 'missing', file]:
        with pytest.raises(ValueError):
            inputs.resolve(comparison=bad)
    file.write_bytes(b' ' * (2 * 1024**2 + 1))
    with pytest.raises(ValueError, match='2 Mio'):
        inputs.resolve(inventory=file)
    with pytest.raises(ValueError):
        inputs.resolve(inventory=folders)


def test_symlinks_refused_before_normalization_and_again_on_verify(folders):
    file = folders / 'inventaires/choix.json'
    file.write_text(json.dumps(_inventory()))
    alias = folders / 'alias'
    alias.symlink_to(folders / 'inventaires', target_is_directory=True)
    linked = folders / 'choix.json'
    linked.symlink_to(file)
    for path in [linked, alias / 'choix.json']:
        with pytest.raises(ValueError):
            inputs.resolve(inventory=path)
    with pytest.raises(ValueError):
        inputs.resolve(comparison=alias / '../comparaison')
    direct = inputs.resolve(comparison=folders / 'comparaison', results=[('A', 'coupe_1', folders / 'résultat')])
    via_file = inputs.resolve(inventory=file)
    original = folders / 'résultat'
    original.rename(folders / 'déplacé')
    original.symlink_to(folders / 'déplacé', target_is_directory=True)
    for value in (direct, via_file):
        with pytest.raises(ValueError):
            inputs.verify(value)


def test_limits_count_union_and_per_candidate_before_visiting_extra_path(tmp_path):
    grids, runs = [], []
    for i in range(16):
        folder = tmp_path / f'g{i}'
        folder.mkdir()
        grids.append((f'c{i}', folder))
    for j in range(65):
        folder = tmp_path / f'p{j}'
        folder.mkdir()
        runs.append(('c0', f'p{j}', folder))
    value = inputs.resolve(comparison=tmp_path, grids=grids, results=runs)
    assert len(value['grids']) == 16 and len(value['results']['c0']) == 65
    with pytest.raises(ValueError, match='16 variantes'):
        inputs.resolve(comparison=tmp_path, grids=grids, results=[('c16', 'center', None)])
    with pytest.raises(ValueError, match='65 points'):
        inputs.resolve(comparison=tmp_path, results=[*runs, ('c0', 'plus', None)])

    def overflow():
        yield from grids
        yield 'c16', None
        pytest.fail('lecture après dépassement')

    with pytest.raises(ValueError, match='Trop'):
        inputs.resolve(comparison=tmp_path, grids=overflow())


def test_prior_attempts_and_one_result_share_a_point_but_never_a_directory(folders):
    first, second = folders / 'essai1', folders / 'essai2'
    first.mkdir()
    second.mkdir()
    data = _inventory()
    data['attempts'] = [dict(candidate='A', point='coupe_1', directory='../' + d.name)
                        for d in (first, second)]
    file = folders / 'inventaires/suivi.json'
    file.write_text(json.dumps(data))
    value = inputs.resolve(inventory=file)
    assert value['attempts'] == {'A': {'coupe_1': [str(first), str(second)]}}
    assert value['results'] == _expected(folders)['results']
    assert inputs.verify(value) is None
    with pytest.raises(ValueError, match='combinés'):
        inputs.resolve(inventory=file, attempts=iter([('A', 'coupe_1', first)]))
    for bad in (None, {}, [dict(data['attempts'][0], fits=100)],
                [*data['attempts'], data['attempts'][1]], [data['results'][0]]):
        file.write_text(json.dumps(dict(data, attempts=bad)))
        with pytest.raises(ValueError):
            inputs.resolve(inventory=file)
    opts = dict(comparison=folders / 'comparaison', results=[('A', 'coupe_1', folders / 'résultat')])
    direct = inputs.resolve(**opts, attempts=(('A', 'coupe_1', d) for d in [first, second]))
    assert direct['attempts'] == value['attempts']
    assert inputs.verify(direct) is None
    first.rename(folders / 'déplacé')
    first.symlink_to(folders / 'déplacé', target_is_directory=True)
    with pytest.raises(ValueError):
        inputs.verify(direct)


def test_attempt_counts_are_bounded_with_results(tmp_path):
    runs = []
    for i in range(65):
        path = tmp_path / str(i)
        path.mkdir()
        runs.append(('A', f'p{i}', path))
    with pytest.raises(ValueError, match='65 points'):
        inputs.resolve(comparison=tmp_path, results=runs[:60], attempts=runs[60:] + [('A', 'extra', None)])
    with pytest.raises(ValueError, match='16 variantes'):
        inputs.resolve(comparison=tmp_path, results=[(f'v{i}', 'point', line[2])
                                                     for i, line in enumerate(runs[:16])],
                       attempts=[('extra', 'point', None)])
    with pytest.raises(ValueError, match='Trop'):
        list(inputs._rows([{}] * 1041, inputs._RESULT, True, 'attempts'))
