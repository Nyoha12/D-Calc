"""Rare synthetic geometries at shortlist cutoffs; no acoustic simulation."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from didgeridoo_optimizer.optimization.profile_identity import profile_quota
from didgeridoo_optimizer.pipeline.run_optimizer import OptimizerRunner
from .test_profile_choice import result
from .test_required_objectives import config


def choose(pool, n, **settings):
    cfg = config(search_mode="coverage", **settings)
    return [c["design_id"] for c in profile_quota(pool, n, cfg)]


def trio():
    return [result("first", .9), result("close", .8, 31), result("extreme", .1, 100)]


@pytest.mark.parametrize("limit,expected", [
    (-1, []), (0, []), (1, ["first"]), (2, ["first", "extreme"]),
    (3, ["first", "close", "extreme"]), (50, ["first", "close", "extreme"]),
])
def test_one_family_keeps_winner_and_probes_far_position(limit, expected):
    pool = trio()
    before = deepcopy(pool)
    assert choose(pool, limit) == expected
    assert choose(pool, limit, diversify_profiles=True) == expected
    assert pool == before


def test_material_order_and_tie_break_by_rank_in_serialized_results():
    pool = trio()[:2] + [result("swap", .2, materials=("b", "a")),
                         result("swap2", .1, materials=("c", "a"))]
    for item in pool:
        item["design"] = item["design"].as_dict()
    assert choose(pool, 2) == ["first", "swap"]
    assert choose(pool[:2] + pool[:1:-1], 2) == ["first", "swap2"]


def test_families_first_if_requested_then_exploration_then_rank():
    pool = trio()[:2] + [result("bell", .7, flare=2), result("similar", .6, 32),
                         result("distant_bell", .5, 85, flare=3)]
    assert choose(pool, 2) == ["first", "distant_bell"]
    assert choose(pool, 2, diversify_profiles=True) == ["first", "bell"]
    assert choose(pool, 3, diversify_profiles=True) == ["first", "bell", "distant_bell"]
    assert choose(pool, 4, diversify_profiles=True) == ["first", "close", "bell", "distant_bell"]
    for classic in ({}, {"search_mode": "classic"}):
        assert profile_quota(pool, 2, config(**classic)) == pool[:2]
        assert profile_quota(pool, 3, config(diversify_profiles=True, **classic)) == [
            pool[0], pool[2], pool[1]]


def test_exploration_share_scales_without_reordering_the_winners():
    positions = [30, 31, 32, 33, 34, 100, 90]
    pool = [result(str(pos), 1 - index / 10, pos) for index, pos in enumerate(positions)]
    assert choose(pool, 5) == ["30", "31", "32", "100", "90"]


def test_never_reward_invalid_or_missing_obligations_even_with_spare_places():
    first = result("first", .6)
    pool = [first, result("over", .9, 118, hz=72),
            dict(result("reject", .4, 115), valid=False),
            dict(result("no_verdict", .2, 114), features={})]
    assert choose(pool, 2) == ["first"]
    assert choose(pool, 5, diversify_profiles=True) == ["first"]


@pytest.mark.parametrize("phase", ["run_robustness_phase", "run_nonlinear_phase"])
def test_late_check_reaches_rare_diameter_in_a_single_family(phase):
    pool = trio()[:2] + [result("wide", .2), result("outside", .1, hz=80)]
    for c, diameter in zip(pool[-2:], (9, 12)):
        c["design"] = c["design"].as_dict()
        c["design"]["segments"][-1]["d_out_cm"] = diameter
    pipeline = Mock()
    pipeline.evaluate.side_effect = lambda candidate, *_: candidate
    context = dict(robustness_pipeline=pipeline, nonlinear_pipeline=pipeline,
                   material_db={}, materials_path=None)
    cfg = config(search_mode="coverage", top_n_for_robustness=2, top_n_for_nonlinear=2)
    outcome = getattr(OptimizerRunner(), phase)(pool, cfg, context)
    assert outcome["selected_count"] == 2
    assert [call.args[0]["design_id"] for call in pipeline.evaluate.call_args_list] == [
        "first", "wide"]
