"""Independent public oracles for the ideal, inward, conjugate flat-state port."""
from dataclasses import replace
import math

import numpy as np
import pytest

from didgeridoo_optimizer.nonlinear import state_local as local
from didgeridoo_optimizer.nonlinear.paired_onset import pressure_limit
from didgeridoo_optimizer.nonlinear.passive_state import PassiveState
from didgeridoo_optimizer.nonlinear.simultaneous_coupling import SimultaneousCoupling
from didgeridoo_optimizer.reporting.state_local import describe
from didgeridoo_optimizer.tests.test_paired_onset import P, RHO, modal
from didgeridoo_optimizer.tests.test_passive_state import modal_pair, relaxation
from didgeridoo_optimizer.tests.test_state_register import state_model

AXIS = 4003.21108643
FS = 12000


def _positive_pairs(modes, key):
    values = []
    for mode in modes:
        z = complex(*mode[key])
        values.append(z)
        if mode["multiplicity"] == 2:
            assert z.imag > 0
            values.append(z.conjugate())
    return np.array(values)


@pytest.mark.parametrize("pressure,expected", [(.58 * pressure_limit(P), "stable"),
                                                (AXIS, "marginal"),
                                                (.74 * pressure_limit(P), "unstable")])
def test_modal_quartic_both_sides_and_axis(pressure, expected):
    omega = math.tau * 70
    gamma = omega / 8
    gain = 1e7 * gamma
    model = modal_pair(FS, gain, gamma, omega, 0.)[1]
    result = local.diagnose(model, replace(P, mouth_pressure_kpa=pressure / 1000), RHO)
    # Independent static solution and polynomial, without any native tangent.
    mass, area = 1e-4, 3e-6
    stiffness, damping = mass * (math.tau * 80)**2, .4 * mass * math.tau * 80
    opening = .0008 - area * pressure / stiffness
    b = .72 * .012 * math.sqrt(2 * pressure / 1.204)
    c = opening * b / (2 * pressure)
    lips = np.poly1d([mass, damping, stiffness])
    load = np.poly1d([1., gamma, omega**2])
    s = np.poly1d([1., 0.])
    quartic = lips * load + gain * s * (c * lips + area**2 * s - area * b)
    roots = np.roots(quartic)
    a, b3, c2, d, e = quartic.c
    plus = b3 * c2 * d
    minus = a * d**2 + b3**2 * e
    h3 = (plus - minus) / (plus + minus)
    assert result["status"] == expected
    assert abs(result["equilibrium"]["h_m"] - opening) < 1e-12
    assert abs(result["equilibrium"]["flow_m3_s"] - opening * b) < 1e-12
    assert result["checks"]["relative_eigen_residual"] < 1e-9
    for key, oracle in (("continuous_pole_s_inv", roots),
                        ("multiplier", (2 * FS + roots) / (2 * FS - roots))):
        values = _positive_pairs(result["modes"], key)
        assert len(values) == 4
        assert max(min(abs(x - values)) for x in oracle) < 1e-7
    assert result["unstable_indices"] == ([0] if expected == "unstable" else [])
    assert result["marginal_indices"] == ([0] if expected == "marginal" else [])
    assert result["modes"][1]["status"] == "stable"
    if expected == "marginal":
        assert abs(h3) < 1e-8
        assert abs(result["modes"][0]["growth_s_inv"]) < 1e-8
        assert "Équilibre marginal ; signe indéterminé." in describe(result)
        assert "Mode local discret : 64,8551 Hz." in describe(result)
    else:
        assert (h3 > 0) == (expected == "stable")


@pytest.mark.parametrize("kind", ["zero", "resistance", "relaxation", "modal", "scaled", "strong"])
def test_fixed_point_and_port_derivatives_against_native_steps(kind):
    if kind == "scaled":
        model = relaxation(4000, omega_ref=3., Zscale=7.)
    elif kind == "strong":
        model = modal_pair(FS, 5.5e8, 55., 440., 100.)[1]
    else:
        model = state_model(kind, FS)
    rho, params = 1.2046925976462561, replace(P, mouth_pressure_kpa=3.5)
    model.initialize(np.full(model.state_count, 1e-8), last_dissipation_w=1.)
    before = model.state
    row = local.diagnose(model, params, rho)
    assert row["status"] in {"stable", "unstable"}
    assert row["checks"]["uniqueness_margin"] > row["checks"]["uniqueness_roundoff_guard"]
    eq = row["equilibrium"]
    flow = eq["flow_m3_s"]
    y = -np.linalg.solve(model.A, model.B * flow)
    center = np.r_[eq["x_m"], 0., y]
    scales = np.r_[.0008, .4, np.full(len(y), .00025)]
    pscale = max(1., model.Zscale * (sum(abs(model.C)) + model.D) * .00025)
    out = np.r_[scales, pscale, .00025, .00025, .4]

    def native(state):
        solver = SimultaneousCoupling(model, params=params, rho=rho, v2_port_model="conjugate",
                                      initial_state=state)
        step = solver.step()
        assert step["ok"] and not step["non_regular_reasons"]
        return np.r_[solver.state, step["pressure_pa"], step["jet_m3_s"],
                     step["downstream_flow_m3_s"], step["velocity_mid_m_s"]]

    fixed = np.r_[center, eq["downstream_pa"], flow, flow, 0.]
    assert max(abs((native(center) - fixed) / out)) < 1e-9
    _, derivative = local._tangent(model, params, rho, dict(eq, status="equilibrium_solved"), {})
    expected = derivative * scales / out[:, None]
    errors = []
    for h in (.02, .005, .00125, .0003125):
        actual = np.column_stack([(native(center + h * d) - native(center - h * d)) / (2 * h * out)
                                  for d in np.diag(scales)])
        errors.append(np.max(abs(expected - actual)))
    assert max(errors[-2:]) < 1e-6
    assert errors[-1] < max(1e-8, errors[0] / 4)
    assert abs(expected[-3, 1] - actual[-2, 1]) > 1e-4  # omission detectable
    discrete = np.linalg.eigvals(actual[:-4])
    roots = _positive_pairs(row["modes"], "multiplier")
    assert max(min(abs(z - discrete)) for z in roots) < 1e-5
    assert (max(abs(discrete)) > 1) == (row["status"] == "unstable")
    assert np.array_equal(model.state, before) and model.last_dissipation_w == 1.
    if kind == "zero":
        mechanical = np.roots([1., .4 * math.tau * 80, (math.tau * 80)**2])
        assert max(min(abs(z - roots)) for z in (2 * FS + mechanical) / (2 * FS - mechanical)) < 1e-9
        assert eq["downstream_pa"] == 0.


@pytest.mark.parametrize("pressure,load,status", [
    (0., 0., "boundary"), (pressure_limit(P), 0., "boundary"),
    (7000., 0., "contact"), (7000., 1e8, "ambiguous"),
])
def test_no_branch_selection_or_attribution(pressure, load, status, monkeypatch):
    model = PassiveState([], [], [[math.sqrt(load)]], omega_ref=1., Zscale=1.,
                         coefficient_origin="synthetic", sample_rate_hz=FS)
    monkeypatch.setattr(local, "_tangent", lambda *a: pytest.fail("No tangency on this branch"))
    row = local.diagnose(model, replace(P, mouth_pressure_kpa=pressure / 1000), RHO)
    assert row["status"] == status and row["modes"] is None
    assert row["dominant_index"] is None and row["unstable_indices"] is None


def test_margin_not_established(monkeypatch):
    monkeypatch.setattr(SimultaneousCoupling, "_feedback", lambda self, *args: self.M)
    row = local.diagnose(state_model("zero"), P, RHO)
    assert row["status"] == "unresolved" and row["reason"] == "uniqueness_not_established"
    assert row["modes"] is None


def test_near_axis_and_all_unstable_poles():
    rates = np.array([-.005, .005, 3., 20., -120.])
    result = local._spectrum(np.diag(rates), np.diag((2 * FS + rates) / (2 * FS - rates)), FS, {})
    assert result["unstable_indices"] == [0, 1]
    assert result["marginal_indices"] == [2, 3]
    assert result["oscillatory_index"] is None
    assert all(m["discrete_frequency_hz"] is None for m in result["modes"])


def test_refuse_substitution_domains_and_nonfinite():
    model = state_model("zero")
    with pytest.raises(ValueError, match="PassiveState"):
        local.diagnose(modal(), P, RHO)
    for invalid in [math.inf, math.nan, -1.]:
        with pytest.raises(ValueError):
            local.diagnose(model, replace(P, mouth_pressure_kpa=invalid), RHO)
        with pytest.raises(ValueError):
            local.diagnose(model, P, invalid)
    for unsupported in (local.diagnose(model, P, RHO, port_model="jet-only"),
                        local.diagnose(model, P, RHO, source="upstream"),
                        local.diagnose(model, replace(P, pressure_force_sign=1.), RHO),
                        local.diagnose(state_model("zero", 48000), P, RHO)):
        assert unsupported["status"] == "unsupported" and unsupported["modes"] is None
