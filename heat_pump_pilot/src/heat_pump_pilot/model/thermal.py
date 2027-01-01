"""Single-zone 1R1C building model: Phase 3 foundation.

Discrete form (step h hours):
    T_in[k+1] = T_in[k] + h / C * ( Q_heat[k] + a * G[k] + Q_int - UA * (T_in[k] - T_out[k]) )

with UA in kW/K (reported as W/K), C in kWh/K, Q in kW, G irradiance proxy in kW/m2,
a an effective solar aperture (m2). The regression is linear in
(UA/C, 1/C, a/C, Q_int/C) so ordinary ridge least squares identifies it, with
a survey prior on UA when provided. This is deliberately interpretable; it is
not the final learner, but it is enough to validate against the simulator's
known parameters and to show what data variation is needed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np


@dataclass
class RCParameters:
    ua_w_per_k: float
    capacity_kwh_per_k: float
    solar_aperture_m2: float
    internal_gain_kw: float
    ua_ci_low: float | None = None
    ua_ci_high: float | None = None
    n_samples: int = 0
    rmse_c: float | None = None
    confidence: float = 0.0
    notes: list[str] | None = None
    r2: float | None = None  # share of the variation the fit explains


def survey_to_coefficient(design_kw: float, design_indoor_c: float, design_outdoor_c: float) -> float:
    """Convert a survey design heat loss to W/K."""
    dt = design_indoor_c - design_outdoor_c
    if dt <= 0:
        raise ValueError("design indoor temperature must exceed design outdoor temperature")
    return design_kw * 1000.0 / dt


def simulate_rc(p: RCParameters, t_in0: float, t_out: np.ndarray, q_heat_kw: np.ndarray,
                irradiance_kw_m2: np.ndarray | None = None, step_hours: float = 0.5) -> np.ndarray:
    n = len(t_out)
    g = irradiance_kw_m2 if irradiance_kw_m2 is not None else np.zeros(n)
    t = np.empty(n + 1)
    t[0] = t_in0
    ua_kw = p.ua_w_per_k / 1000.0
    for k in range(n):
        q = q_heat_kw[k] + p.solar_aperture_m2 * g[k] + p.internal_gain_kw - ua_kw * (t[k] - t_out[k])
        t[k + 1] = t[k] + step_hours / p.capacity_kwh_per_k * q
    return t[1:]


def fit_rc_model(
    t_in: np.ndarray,
    t_out: np.ndarray,
    q_heat_kw: np.ndarray,
    irradiance_kw_m2: np.ndarray | None = None,
    step_hours: float = 0.5,
    survey_ua_w_per_k: float | None = None,
    survey_weight: float = 0.05,
    ridge: float = 1e-6,
) -> RCParameters:
    """Fit UA, C, solar aperture and internal gain by regularised least squares.

    Rows where any input is NaN are dropped. ``survey_ua_w_per_k`` acts as a weak
    prior (pseudo-observation) so early estimates stay sensible with little data.
    """
    t_in = np.asarray(t_in, float)
    t_out = np.asarray(t_out, float)
    q = np.asarray(q_heat_kw, float)
    g = np.asarray(irradiance_kw_m2, float) if irradiance_kw_m2 is not None else np.zeros_like(t_in)
    n = len(t_in) - 1
    y = (t_in[1:] - t_in[:-1]) / step_hours  # degC per hour
    X = np.column_stack([-(t_in[:-1] - t_out[:-1]), q[:-1], g[:-1], np.ones(n)])  # theta = [UA/C, 1/C, a/C, Qint/C]
    ok = np.isfinite(y) & np.all(np.isfinite(X), axis=1)
    X, y = X[ok], y[ok]
    notes: list[str] = []
    if len(y) < 24:
        notes.append("fewer than 24 usable samples")
    if np.std(X[:, 0]) < 1.0:
        notes.append("little indoor/outdoor temperature variation; UA poorly identified")
    if np.std(X[:, 1]) < 0.1:
        notes.append("little heating variation; capacity poorly identified")

    A = X.T @ X + ridge * np.eye(4)
    b = X.T @ y
    theta = np.linalg.solve(A, b)
    # Weak survey prior on UA = theta0/theta1, applied iteratively as a pseudo-row.
    if survey_ua_w_per_k is not None and theta[1] > 0:
        for _ in range(3):
            inv_c = theta[1]
            w = survey_weight * len(y)
            row = np.array([1.0, 0.0, 0.0, 0.0])
            target = survey_ua_w_per_k / 1000.0 * inv_c
            A2 = A + w * np.outer(row, row)
            b2 = b + w * row * target
            theta = np.linalg.solve(A2, b2)
    ua_over_c, inv_c, a_over_c, qint_over_c = theta
    if inv_c <= 0:
        notes.append("capacity estimate non-physical; returning survey or NaN")
        return RCParameters(float(survey_ua_w_per_k or np.nan), np.nan, np.nan, np.nan, n_samples=len(y), notes=notes)
    C = 1.0 / inv_c
    ua_kw = ua_over_c * C
    resid = y - X @ theta
    dof = max(1, len(y) - 4)
    sigma2 = float(resid @ resid) / dof
    cov = sigma2 * np.linalg.inv(A)
    # Delta method for UA = theta0/theta1
    grad = np.array([C, -ua_over_c * C * C, 0.0, 0.0])
    ua_var = float(grad @ cov @ grad)
    ua_sd = np.sqrt(max(ua_var, 0.0))
    rmse = float(np.sqrt(np.mean((resid * step_hours) ** 2)))
    rel_ci = (1.96 * ua_sd) / max(ua_kw, 1e-6)
    confidence = float(np.clip(1.0 - rel_ci, 0.0, 1.0)) * (1.0 if not notes else 0.6)
    return RCParameters(
        ua_w_per_k=float(ua_kw * 1000.0),
        capacity_kwh_per_k=float(C),
        solar_aperture_m2=float(a_over_c * C),
        internal_gain_kw=float(qint_over_c * C),
        ua_ci_low=float((ua_kw - 1.96 * ua_sd) * 1000.0),
        ua_ci_high=float((ua_kw + 1.96 * ua_sd) * 1000.0),
        n_samples=len(y),
        rmse_c=rmse,
        confidence=confidence,
        notes=notes,
        r2=float(1.0 - (resid @ resid) / max(float(((y - y.mean()) ** 2).sum()), 1e-12)),
    )


def combine_estimates(a: RCParameters, b: RCParameters) -> RCParameters:
    """Two independent looks at the same heat loss: weight by precision, and widen the range by their disagreement."""
    sa, sb = max(a.ua_ci_high - a.ua_ci_low, 1e-6) / 2, max(b.ua_ci_high - b.ua_ci_low, 1e-6) / 2
    wa, wb = 1 / sa**2, 1 / sb**2
    ua = (a.ua_w_per_k * wa + b.ua_w_per_k * wb) / (wa + wb)
    half = float(np.hypot((wa + wb) ** -0.5, abs(a.ua_w_per_k - b.ua_w_per_k) / 2))
    return replace(a, ua_w_per_k=float(ua), ua_ci_low=float(ua - half), ua_ci_high=float(ua + half),
                   confidence=float(np.clip(1.0 - half / max(ua, 1e-6), 0.0, 1.0)))


MIN_BALANCE_DAYS = 7


def fit_daily_balance(dt_c: np.ndarray, q_heat_kw: np.ndarray, irradiance_kw_m2: np.ndarray | None = None,
                      drift_c_per_h: np.ndarray | None = None) -> RCParameters | None:
    """Heat loss from one energy balance per day: Q = UA * (T_in - T_out) + C * dT_in/dt - a * G - Q_int.

    ``fit_rc_model`` learns from how the room temperature moves each half hour. In a house held at a steady
    temperature those moves are mostly sensor rounding, and the answer can even come out negative. Over a whole
    day the heat a house needed against how cold it was gives the heat loss directly. *drift_c_per_h* is how much
    warmer or cooler the house ended each day: after a few days away or a change of setpoint it also shows how
    much heat the fabric holds, and leaving it out would count warming the house up as heat lost. Capacity is NaN
    when the house was too steady to tell. None when there is too little to go on.
    """
    dt, q = np.asarray(dt_c, float), np.asarray(q_heat_kw, float)
    g = np.asarray(irradiance_kw_m2, float) if irradiance_kw_m2 is not None else np.full_like(dt, np.nan)
    d = np.asarray(drift_c_per_h, float) if drift_c_per_h is not None else np.full_like(dt, np.nan)
    ok = np.isfinite(dt) & np.isfinite(q) & (q * 24.0 >= 1.0)  # a day without heating says little about the loss
    if np.sum(ok & np.isfinite(d)) >= max(MIN_BALANCE_DAYS, 0.8 * np.sum(ok)):
        ok &= np.isfinite(d)
    dt, q, g, d = dt[ok], q[ok], g[ok], d[ok]
    n = len(q)
    if n < MIN_BALANCE_DAYS or np.std(dt) < 1.0:
        return None

    def solve(cols: dict[str, np.ndarray]):
        X = np.column_stack(list(cols.values()))
        inv = np.linalg.inv(X.T @ X + 1e-9 * np.eye(X.shape[1]))
        theta = inv @ X.T @ q
        resid = q - X @ theta
        se = np.sqrt(np.diag(inv) * float(resid @ resid) / max(1, n - X.shape[1]))
        return dict(zip(cols, theta)), dict(zip(cols, se)), resid

    cols = {"ua": dt, "gain": -np.ones(n)}
    best = solve(cols)
    # each extra effect is kept only when it shows: positive and clear of its own uncertainty
    for name, x, enough in (("storage", d, n >= MIN_BALANCE_DAYS + 2 and np.all(np.isfinite(d)) and np.std(d) > 1e-3),
                            ("sun", -g, n >= 14 and np.all(np.isfinite(g)) and np.std(g) > 1e-3)):
        if enough:
            got = solve({**cols, name: x})
            if got[0][name] > got[1][name]:
                cols, best = {**cols, name: x}, got
    theta, se, resid = best
    # Days that follow each other err the same way, so they say less than as many separate days would.
    rho = float(np.clip(resid[1:] @ resid[:-1] / max(float(resid @ resid), 1e-12), 0.0, 0.6))
    widen = (1.96 if n >= 20 else 2.2 if n >= 12 else 2.5) * np.sqrt((1 + rho) / (1 - rho))  # wider too while there are few days
    ua, half = theta["ua"], widen * se["ua"]
    capacity = theta.get("storage", np.nan)
    if not (ua > 0 and np.isfinite(capacity) and capacity > widen * se["storage"]):
        capacity = np.nan
    return RCParameters(
        ua_w_per_k=float(ua * 1000.0), capacity_kwh_per_k=float(capacity), solar_aperture_m2=float(theta.get("sun", 0.0)), internal_gain_kw=float(theta["gain"]),
        ua_ci_low=float((ua - half) * 1000.0), ua_ci_high=float((ua + half) * 1000.0), n_samples=n,
        confidence=float(np.clip(1.0 - half / max(ua, 1e-6), 0.0, 1.0)), notes=[],
        r2=float(1.0 - (resid @ resid) / max(float(((q - q.mean()) ** 2).sum()), 1e-12)))
