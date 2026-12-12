"""Local rest-state diagnostic for a flat passive realization, never a trajectory.

The midpoint Jacobian is obtained by differentiating the native affine port.
A separate continuous elimination supplies a numerical cross-check, not an
onset threshold. The returned rates belong to the discrete experiment.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np

from . import onset_stability as onset
from .paired_onset import AXIS_TOLERANCE_S
from .passive_state import PassiveState
from .simultaneous_coupling import SimultaneousCoupling

_LOADED_SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
RATE_GUARD = 0.01  # s^-1, reporting guard, not a physical damping coefficient
GAP_FACTOR = 100


class _Unresolved(ArithmeticError):
    """No defensible numerical sign. Input/provenance errors must propagate."""


def _tangent(model, params, rho, branch, checks):
    """Return J and the derivative of (next state, p, jet, U_down, v_mid)."""
    A, B, C = model.A, model.B, model.C
    w, Z = model.omega_ref, model.Zscale
    x, flow = branch["x_m"], branch["flow_m3_s"]
    y = -np.linalg.solve(A, B * flow)
    coupling = SimultaneousCoupling(model, params=params, rho=rho, v2_port_model="conjugate",
                                    initial_state=np.r_[x, 0., y])
    tau, m, K, r, a = coupling.tau, coupling.m, coupling.K, coupling.r, coupling.Ad
    ph, dh = coupling._backend.affine_port()
    pressure, jet, delta, _ = coupling._port(0., x, ph)
    feedback = coupling._feedback(x, ph)
    margin = coupling.M - feedback
    guard = 64 * np.finfo(float).eps * (coupling.M + abs(feedback))
    checks.update(coupling._boundaries(x, x, 0., delta, ph))
    checks.update(uniqueness_margin=float(margin), uniqueness_roundoff_guard=float(guard),
                  affine_feedthrough_pa_s_m3=dh)
    if checks["non_regular_reasons"]:
        raise _Unresolved("native_boundary")
    if margin <= guard:
        raise _Unresolved("uniqueness_not_established")
    p_dc = Z * (C @ y + model.D * flow)
    checks.update(state_balance=float(np.linalg.norm(A @ y + B * flow)),
                  closure_error_pa=float(abs(p_dc - branch["downstream_pa"])),
                  midpoint_error_pa=float(abs(pressure - p_dc)),
                  jet_error_m3_s=float(abs(jet - flow)))
    if (checks["state_balance"] >= 1e-12 or checks["closure_error_pa"] >= 1e-7
            or checks["midpoint_error_pa"] >= 1e-7 or checks["jet_error_m3_s"] >= 1e-12):
        raise _Unresolved("equilibrium_residual")

    b, c = onset.free_tangent(params, rho, branch)
    n = model.state_count
    basis = np.eye(n + 2)
    dx, dv = basis[:2]
    dy = basis[2:]
    # Continuous elimination: dq = b dx - c dp - Ad dv, including feedthrough.
    direct = model.feedthrough_pa_s_m3
    dp = (Z * (C @ dy) + direct * (b * dx - a * dv)) / (1 + c * direct)
    dq = b * dx - c * dp - a * dv
    J = np.vstack((dv, (a * dp - K * dx - r * dv) / m,
                   w * (A @ dy + np.outer(B, dq))))

    # Independent implicit midpoint elimination. dh is NOT Z*D in general.
    solve = np.linalg.solve(np.eye(n) - tau * w * A, np.eye(n))
    history = Z * (C @ solve)
    err = abs(dh - (direct + tau * w * (history @ B))) / max(1., abs(dh))
    checks["affine_relative_error"] = float(err)
    if err >= 1e-7:
        raise _Unresolved("affine_port_residual")
    p_fixed = (history @ dy + dh * b * dx) / (1 + c * dh)
    p_velocity = dh * (tau * b - a) / (1 + c * dh)
    denom = coupling.M - tau * a * p_velocity
    if denom <= guard:
        raise _Unresolved("singular_midpoint")
    v_mid = (m * dv - tau * K * dx + tau * a * p_fixed) / denom
    p_mid = p_fixed + p_velocity * v_mid
    jet_mid = b * (dx + tau * v_mid) - c * p_mid
    down_mid = jet_mid - a * v_mid
    y_mid = solve @ (dy + tau * w * np.outer(B, down_mid))
    derivative = np.vstack((dx + 2 * tau * v_mid, 2 * v_mid - dv, 2 * y_mid - dy,
                            p_mid, jet_mid, down_mid, v_mid))
    if not np.isfinite(derivative).all() or not np.isfinite(J).all():
        raise _Unresolved("nonfinite_tangent")
    return J, derivative


def _spectrum(J, transition, fs, checks):
    """Match both spectra one-to-one; retain every pole, including real poles."""
    I = np.eye(len(J))
    H = J / (2 * fs)
    mapped_matrix = np.linalg.solve(I - H, I + H)
    relative = np.linalg.norm(transition - mapped_matrix) / np.linalg.norm(mapped_matrix)
    poles = np.linalg.eigvals(J)
    roots, vectors = np.linalg.eig(transition)
    if not np.isfinite(roots).all() or not np.isfinite(poles).all():
        raise _Unresolved("nonfinite_spectrum")
    mapped = (2 * fs + poles) / (2 * fs - poles)
    defects = np.linalg.norm(transition @ vectors - roots * vectors, axis=0)
    scales = (np.linalg.norm(transition) + abs(roots)) * np.linalg.norm(vectors, axis=0)
    residual = float(max(defects / scales))

    # Do not let two roots borrow the same nearest neighbour. A poor pairing
    # fails closed, even if a different assignment might have passed.
    distances = abs(roots[:, None] - mapped)
    available = set(range(len(roots)))
    allocation = np.empty(len(roots), dtype=int)
    for i in np.argsort(distances.min(axis=1)):
        j = min(available, key=lambda k: distances[i, k])
        available.remove(j)
        allocation[i] = j
    gap = float(max(abs(roots - mapped[allocation])))
    checks.update(relative_map_error=float(relative), spectral_gap=gap,
                  relative_eigen_residual=residual, rate_guard_s_inv=RATE_GUARD,
                  gap_factor=GAP_FACTOR, continuous_axis_guard_s_inv=AXIS_TOLERANCE_S)
    if not (relative < 1e-8 and gap < 1e-7 and residual < 1e-9):
        raise _Unresolved("spectral_residual")
    poles = poles[allocation]
    # Real arithmetic gives exact conjugates in NumPy's real eigensolver.
    positive = np.flatnonzero(roots.imag > 0)
    negative = np.flatnonzero(roots.imag < 0)
    if (len(positive) != len(negative)
            or not np.array_equal(np.sort_complex(roots[positive]),
                                  np.sort_complex(roots[negative].conj()))):
        raise _Unresolved("conjugacy")
    modes = []
    for z, s in zip(roots, poles):
        if z.imag < 0:
            continue
        if np.sign(s.imag) != np.sign(z.imag):
            raise _Unresolved("ambiguous_real_pair")
        radius = float(abs(z))
        if not radius:
            raise _Unresolved("zero_multiplier")
        rate = fs * math.log(radius)
        sign = "unstable" if rate > 0 else "stable"
        if (abs(rate) <= RATE_GUARD or abs(radius - 1) <= GAP_FACTOR * gap
                or abs(s.real) <= AXIS_TOLERANCE_S or np.sign(rate) != np.sign(s.real)):
            sign = "marginal"
        oscillatory = bool(z.imag)
        modes.append(dict(
            kind="oscillatory" if oscillatory else "real", multiplicity=2 if oscillatory else 1,
            status=sign, growth_s_inv=rate, modulus=radius,
            multiplier=[float(z.real), float(z.imag)], continuous_pole_s_inv=[float(s.real), float(s.imag)],
            continuous_frequency_hz=float(s.imag / math.tau),
            discrete_frequency_hz=float(np.angle(z) * fs / math.tau) if oscillatory else None))
    modes.sort(key=lambda mode: -mode["growth_s_inv"])
    unstable = [i for i, mode in enumerate(modes) if mode["status"] == "unstable"]
    marginal = [i for i, mode in enumerate(modes) if mode["status"] == "marginal"]
    oscillating = next((i for i, mode in enumerate(modes) if mode["kind"] == "oscillatory"), None)
    return dict(status="unstable" if unstable else "marginal" if marginal else "stable",
                modes=modes, dominant_index=0, oscillatory_index=oscillating,
                unstable_indices=unstable, marginal_indices=marginal)


def diagnose(model, params, rho, *, source="ideal", port_model="conjugate"):
    """Diagnose one fixed rest state. No file admission is implied by this API.

    For plans and acquired experiments use pipeline.state_local.analyze.
    The input model's current state and dissipation are deliberately ignored.
    """
    if type(model) is not PassiveState:
        raise ValueError("A native PassiveState is required")
    model.verify_file_unchanged()
    onset.validate_parameters(params, rho)
    pressure = params.mouth_pressure_kpa * 1000.
    if not math.isfinite(pressure):
        raise ValueError("Nonfinite command")
    checks = {}
    out = dict(status="unsupported", reason=None, sample_rate_hz=model.sample_rate_hz,
               command_pa=pressure, dc_pa_s_m3=model.dc_pa_s_m3,
               feedthrough_pa_s_m3=model.feedthrough_pa_s_m3,
               equilibrium=None, checks=checks, modes=None, dominant_index=None,
               oscillatory_index=None, unstable_indices=None, marginal_indices=None)
    if source != "ideal" or port_model != "conjugate" or params.pressure_force_sign != -1:
        return dict(out, reason="requires_ideal_conjugate_inward")
    if not 1000 <= model.sample_rate_hz <= 12000:
        return dict(out, reason="sample_rate_outside_register_domain")

    with np.errstate(over="raise", divide="raise", invalid="raise"):
        result = onset.equilibria(params, rho, pressure, closure="fir_dc", dc=model.dc_pa_s_m3)
        out["branch_count"] = result["branch_count"]
        if result["ambiguous_roots"] or result["branch_count"] > 1:
            return dict(out, status="ambiguous", reason="equilibrium_not_unique")
        if result["status"] != "equilibrium_solved" or result["branch_count"] != 1:
            return dict(out, status="unresolved", reason="equilibrium_not_established")
        branch = result["branches"][0]
        out["equilibrium"] = {k: branch[k] for k in (
            "x_m", "h_m", "delta_pa", "downstream_pa", "flow_m3_s", "residuals",
            "regular_free", "mechanical_branch", "boundary_status", "non_regular_reasons")}
        if branch["mechanical_branch"] == "contact":
            return dict(out, status="contact", reason="not_free")
        if not branch["regular_free"]:
            return dict(out, status="boundary", reason="non_regular_equilibrium")
        try:
            J, derivative = _tangent(model, params, rho, branch, checks)
            out.update(_spectrum(J, derivative[:len(J)], model.sample_rate_hz, checks))
        except _Unresolved as exc:
            out.update(status="boundary" if str(exc) == "native_boundary" else "unresolved",
                       reason=str(exc))
    model.verify_file_unchanged()
    return out
