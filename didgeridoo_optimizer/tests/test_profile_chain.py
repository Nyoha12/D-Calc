"""Classic search: the evaluated instrument must be the one selected for the trial."""
import copy
from pathlib import Path

import pytest
import yaml

from didgeridoo_optimizer.materials import MaterialDatabase
from didgeridoo_optimizer.optimization.search_space import SearchSpace, search_space_errors


SPECS = Path(__file__).resolve().parents[2] / "project_specs"
MULTI = "multisegment_body_plus_optional_bell"


@pytest.fixture(scope="module")
def db():
    return MaterialDatabase.from_yaml(SPECS / "materials_base_v1.yaml", auto_load_variant_rules=False)


def segment(length, start, end, kind="cone", material="pvc_pressure", **params):
    return dict(kind=kind, length_cm=length, d_in_cm=start, d_out_cm=end,
                material_id=material, profile_params=params)


def check_trial(space, genome):
    expected = copy.deepcopy(genome)
    state = space.rng.getstate()
    assert space.repair_genome(genome) == genome
    design = space.decode(genome)
    assert space.decode(genome) == design
    assert space.rng.getstate() == state
    assert genome == expected
    assert design["segments"] == genome["body_segments"] + ([genome["bell"]] if genome["bell"] else [])
    assert design["id"] == genome["id"]
    assert space.validator.validate(space.builder.build(design), space.config) == []
    return design


def test_t26_distinct_constrictions_keep_their_positions_without_a_bell(db):
    cfg = yaml.safe_load((SPECS / "CONFIG_TEMPLATE_V1.yaml").read_text())
    space = SearchSpace(cfg, db)
    for position in (30, 90):
        segments = [segment(position, 3.8, 3.1), segment(120-position, 3.1, 5.), segment(30, 5., 7.)]
        genome = dict(id="family", topology=MULTI, body_segments=segments, bell=None)
        before = copy.deepcopy(genome)
        state = space.rng.getstate()
        assert space.decode(genome)["segments"] == segments
        assert space.decode(space.repair_genome(genome))["segments"] == segments
        assert genome == before and space.rng.getstate() == state


@pytest.mark.parametrize("count", [1, 6, 12])
@pytest.mark.parametrize("with_bell", [False, True])
def test_one_attainable_layout_through_all_operators(db, count, with_bell):
    length = 10 * count + (7 if with_bell else 0)
    cfg = dict(
        geometry_constraints=dict(
            total_length_cm=dict(min=length, max=length),
            body_segments=dict(min_count=count, max_count=count, min_length_cm=8, max_length_cm=10),
            diameter_cm=dict(min=3.24, max=5.1, step=.25),
            allow_steps=False, allow_reverse_taper=False,
        ),
        topology=dict(allow_bell=with_bell, allow_bell_types=["powerlaw"]),
        bell=dict(geometry_constraints=dict(
            length_cm=dict(min=7, max=7),
            throat_diameter_cm=dict(min=3.4, max=3.6),
            exit_diameter_cm=dict(min=4.9, max=5.1),
            flare_parameter=dict(min=1.5, max=1.6),
        )),
        materials=dict(allowed_materials=["pvc_pressure", "oak"], max_distinct_materials_per_design=1),
    )
    space = SearchSpace(cfg, db, rng_seed=27)
    for _ in range(12):
        a, b = space.sample_random(), space.sample_random()
        for g in (a, space.mutate(a), space.crossover(a, b)):
            design = check_trial(space, g)
            assert len(g["body_segments"]) == count
            entries = design["segments"]
            assert len({s["material_id"] for s in entries}) == 1
            assert sum(s["length_cm"] for s in entries) == length
            assert all(s["length_cm"] == 10 for s in g["body_segments"])
            assert all(a["d_out_cm"] == b["d_in_cm"] for a, b in zip(entries, entries[1:]))
            assert all((s[k] * 4).is_integer() for s in entries for k in ("d_in_cm", "d_out_cm"))
            assert all(s["kind"] != "cylinder" or s["d_in_cm"] == s["d_out_cm"] for s in entries)
            if with_bell:
                bell = entries[-1]
                assert bell["kind"] == "flare_powerlaw"
                assert 1.5 <= bell["profile_params"]["power"] <= 1.6
                assert (bell["d_in_cm"], bell["d_out_cm"]) == (3.5, 5.)
            else:
                assert g["bell"] is None


@pytest.mark.parametrize("filename", ["CONFIG_TEMPLATE_V1.yaml", "CONFIG_STARTER_EXAMPLE.yaml"])
def test_repeatable_trials_and_lineage(db, filename):
    cfg = yaml.safe_load((SPECS / filename).read_text())
    first, second = SearchSpace(cfg, db), SearchSpace(cfg, db)
    a, b = first.sample_random(), first.sample_random()
    assert a == second.sample_random() and b == second.sample_random()
    saved = copy.deepcopy([a, b])
    for _ in range(20):
        mutant = first.mutate(a)
        child = first.crossover(a, b)
        assert mutant == second.mutate(a)
        assert child == second.crossover(a, b)
        assert len({g["id"] for g in (a, b, mutant, child)}) == 4
        assert mutant["metadata"]["parent_ids"] == [a["id"]]
        assert set(child["metadata"]["parent_ids"]) == {a["id"], b["id"]}
        check_trial(first, mutant)
        check_trial(first, child)
    assert [a, b] == saved


def test_optional_bell_can_be_added_or_removed(db):
    space = SearchSpace({}, db, rng_seed=12)
    start = space.repair_genome(dict(topology=MULTI, body_segments=[segment(55, 4, 3), segment(55, 3, 5)]))
    assert start["bell"] is None
    with_bell = next(g for g in (space.mutate(start) for _ in range(80)) if g["bell"])
    removed = next(g for g in (space.mutate(with_bell) for _ in range(80)) if not g["bell"])
    assert removed["body_segments"] == start["body_segments"]


@pytest.mark.parametrize("total", [90., 155., 239.99])
def test_length_projection_hits_the_fixed_total(db, total):
    cfg = dict(geometry_constraints=dict(
        body_segments=dict(min_count=6, max_count=12, min_length_cm=10, max_length_cm=40),
        total_length_cm=dict(min=total, max=total)))
    space = SearchSpace(cfg, db, rng_seed=2)
    for _ in range(24):
        g = space.sample_random()
        check_trial(space, g)
        assert all(10 <= s["length_cm"] <= 40 for s in g["body_segments"])


@pytest.mark.parametrize("section, needle", [
    ({"diameter_cm": dict(min=3.14, max=3.15, step=.1)}, "diameter_cm"),
    ({"diameter_cm": dict(step=0)}, "step"),
    ({"diameter_cm": dict(min=3, max=float("nan"))}, "diameter_cm"),
    ({"total_length_cm": dict(min=120, max=119)}, "total_length_cm"),
    ({"body_segments": dict(min_count=7, max_count=6)}, "body_segments"),
    ({"body_segments": dict(min_count=1.5)}, "min_count"),
    ({"body_segments": dict(max_count=1, max_length_cm=20)}, "total_length_cm"),
])
def test_preflight_and_constructor_agree_before_material_io(section, needle):
    cfg = dict(geometry_constraints=section, topology=dict(allow_bell=False))
    assert needle in search_space_errors(cfg)[0]
    with pytest.raises(ValueError, match=needle):
        SearchSpace(cfg, "not-loaded.yaml")


def test_outside_usual_dimensions_is_not_one_clamped_shape(db):
    cfg = dict(
        geometry_constraints=dict(
            total_length_cm=dict(min=130, max=170),
            body_segments=dict(min_count=1, max_count=1, min_length_cm=90, max_length_cm=99),
            diameter_cm=dict(min=10, max=30, step=.2),
        ),
        topology=dict(allow_bell_types=["powerlaw"]),
        bell=dict(geometry_constraints=dict(
            length_cm=dict(min=41, max=60),
            throat_diameter_cm=dict(min=10, max=15),
            exit_diameter_cm=dict(min=20, max=25),
            flare_parameter=dict(min=3, max=9),
        )),
    )
    space = SearchSpace(cfg, db, rng_seed=1)
    pairs = [check_trial(space, space.sample_random())["segments"] for _ in range(12)]
    assert len({body["d_in_cm"] for body, _ in pairs}) > 1
    assert len({body["length_cm"] for body, _ in pairs}) > 1
    assert len({bell["length_cm"] for _, bell in pairs}) > 1
    assert len({bell["d_out_cm"] for _, bell in pairs}) > 1
    assert len({bell["profile_params"]["power"] for _, bell in pairs}) > 1


@pytest.mark.parametrize("kind, high", [("powerlaw", .01), ("exponential", 1e-7), ("exponential", 800)])
def test_unsupported_flare_range_is_reported(kind, high):
    cfg = dict(topology=dict(allow_bell_types=[kind]),
               bell=dict(geometry_constraints=dict(flare_parameter=dict(min=high, max=high))))
    assert "flare_parameter" in search_space_errors(cfg)[0]


def test_fully_locked_float_mismatch_is_caught_before_search(db):
    cfg = dict(geometry_constraints=dict(
        body_segments=dict(min_count=3, max_count=3, min_length_cm=.1, max_length_cm=.1),
        total_length_cm=dict(min=.3, max=.3),
    ), topology=dict(allow_bell=False))
    assert "total_length_cm" in search_space_errors(cfg)[0]


def test_rounding_the_whole_profile_does_not_skip_the_exact_sum(db):
    cfg = dict(geometry_constraints=dict(total_length_cm=dict(min=242.943, max=242.943)))
    space = SearchSpace(cfg, db)
    lengths = [91.31644813125347, 89.45074637489881, 82.90747231851276]
    g = space.repair_genome(dict(body_segments=[segment(x, 4., 4.) for x in lengths]))
    check_trial(space, g)
    assert sum(s["length_cm"] for s in g["body_segments"]) == 242.943
