"""Budget estimates must follow the optimizer without evaluating acoustics."""
from unittest.mock import patch

import pytest

from didgeridoo_optimizer.optimization.pareto import ParetoOptimizer
from didgeridoo_optimizer.optimization.runtime_estimator import RuntimeEstimator, linear_plan


class TinySpace:
    def sample_random(self):
        return {"id": "sample"}

    def mutate(self, parent):
        return dict(parent)

    def crossover(self, left, right):
        return dict(left)


@pytest.mark.parametrize("options, expected, retained", [
    ({"random_initial_population": 3}, 3, 3),
    ({"random_initial_population": 3, "generations": 2, "linear_budget": 99}, 6, 6),
    ({"random_initial_population": 3, "generations": 3, "linear_budget": 4,
      "keep_top_n_linear": 2}, 4, 2),
    ({"random_initial_population": 4, "linear_budget": 2, "keep_top_n_linear": 5}, 2, 2),
    ({"random_initial_population": 2, "generations": 2, "linear_budget": 0,
      "keep_top_n_linear": 0}, 4, 0),
    ({"random_initial_population": 0, "generations": 0, "linear_budget": None,
      "keep_top_n_linear": -1}, 1, 0),
])
def test_plan_counts_actual_linear_calls(options, expected, retained):
    calls = []

    def evaluate(genome):
        calls.append(genome)
        return {"valid": False, "aggregate_score": 0.0}

    config = {"optimization": options}
    ParetoOptimizer().run(evaluate, TinySpace(), config)
    plan = linear_plan(config)
    assert plan["linear_evaluations"] == len(calls) == expected
    assert plan["retained_linear"] == retained  # upper bound before filtering
    assert RuntimeEstimator().analytical_estimate(config)["cost_factors"]["n_eval"] == expected


def test_default_and_combined_estimate_exclude_extra_generation():
    assert linear_plan(None) == {
        "population": 200, "generations": 1, "linear_evaluations": 200, "retained_linear": 200,
    }
    estimator = RuntimeEstimator()
    sample = {"benchmark_ran": True, "mean_eval_ms": 5.0}
    with patch.object(estimator, "benchmark", return_value=sample):
        estimate = estimator.combined_estimate({}, None)
    assert estimate["components_seconds"]["linear_benchmark"] == pytest.approx(1.0)


@pytest.mark.parametrize("field, value", [
    ("random_initial_population", False), ("generations", 1.5),
    ("linear_budget", -1), ("linear_budget", False), ("linear_budget", "4"),
    ("keep_top_n_linear", True), ("keep_top_n_linear", None),
])
def test_invalid_count_names_the_option(field, value):
    with pytest.raises(ValueError, match=field):
        linear_plan({"optimization": {field: value}})
