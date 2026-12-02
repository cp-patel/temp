"""Volume threshold maths (spec Subpart 3 / Requirement 2). See docs/03 sections 3-4."""
from __future__ import annotations

import numpy as np


def gamma(K, theta: float = 0.72):
    """Active-crane scaling gamma(K) = K**theta (theta<1 encodes RTG interference)."""
    return np.asarray(K, dtype=float) ** theta


def m_cap(c_move_per_hr: float, K, theta: float, dt_hr: float):
    """Safe window capacity M_cap = C_move(e) * gamma(K) * dt."""
    return c_move_per_hr * gamma(K, theta) * dt_hr


def v_min_win(mcap, alpha: float, v_floor: float):
    """Per-window volume gate V_min,win = max(V_floor, alpha * M_cap)."""
    return np.maximum(v_floor, alpha * np.asarray(mcap, dtype=float))


def rho_star(kappa: float) -> float:
    """Utilisation where the marginal queueing delay is kappa x its low-load value.

    For M/M/1 and for Kingman's G/G/1 approximation W_q ~ (rho/(1-rho)) * c / mu,
    dW/drho = c / (mu (1-rho)^2). Setting it equal to kappa * c / mu gives
    rho* = 1 - 1/sqrt(kappa). kappa=4 -> 0.50, kappa=6.25 -> 0.60.
    """
    return 1.0 - 1.0 / np.sqrt(kappa)


def kingman_wait(rho, mu_per_hr: float, ca2: float = 1.0, cs2: float = 1.0):
    """Kingman approximation of mean queueing delay (hours)."""
    rho = np.clip(np.asarray(rho, dtype=float), 0, 0.99)
    return (rho / (1 - rho)) * ((ca2 + cs2) / 2) / mu_per_hr


def fit_hinge(x, y, taus):
    """Segmented regression y = b0 + b1 x + b2 (x - tau)_+ ; tau chosen by least squares.

    Returns dict with tau, coefficients and the SSE profile over taus.
    """
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    sse = []
    best = None
    for tau in taus:
        X = np.column_stack([np.ones_like(x), x, np.clip(x - tau, 0, None)])
        coef, *_ = np.linalg.lstsq(X, y, rcond=None)
        r = y - X @ coef
        s = float(r @ r)
        sse.append(s)
        if best is None or s < best[0]:
            best = (s, tau, coef)
    return {"tau": best[1], "coef": best[2], "sse_profile": np.array(sse), "taus": np.asarray(taus)}


def bootstrap_hinge(x, y, taus, n_boot: int = 200, seed: int = 0):
    rng = np.random.default_rng(seed)
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    out = []
    for _ in range(n_boot):
        idx = rng.integers(0, len(x), len(x))
        out.append(fit_hinge(x[idx], y[idx], taus)["tau"])
    return np.array(out)


def wilson_interval(k, n, z: float = 1.96):
    """Wilson score interval for a binomial proportion (vectorised)."""
    k = np.asarray(k, float)
    n = np.asarray(n, float)
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.where(n > 0, k / n, 0.0)
        denom = 1 + z**2 / n
        centre = (p + z**2 / (2 * n)) / denom
        half = z * np.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / denom
    lo = np.where(n > 0, centre - half, 0.0)
    hi = np.where(n > 0, centre + half, 1.0)
    return np.clip(lo, 0, 1), np.clip(hi, 0, 1)


def n_required(half_width: float, p: float = 0.5, z: float = 1.96) -> int:
    """Anchor windows needed so a proportion has the given CI half-width: n = z^2 p(1-p) / h^2."""
    return int(np.ceil(z**2 * p * (1 - p) / half_width**2))
