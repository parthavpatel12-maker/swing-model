"""
ASAE stage 1 core: PCA eigenportfolio factors + Ornstein-Uhlenbeck residual model (Avellaneda & Lee 2010).
Everything here is deterministic and unit-tested (tests/test_asae.py).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def ou_fit(X: np.ndarray):
    """AR(1) fit per column of the cumulative-residual matrix X (T x N): X[n+1] = a + b X[n] + zeta.
    Returns dict of arrays: a, b, kappa (annualized), m, sigma_eq, var_zeta."""
    x0, x1 = X[:-1], X[1:]
    m0, m1 = x0.mean(0), x1.mean(0)
    d0 = x0 - m0
    var0 = (d0 * d0).sum(0)
    b = np.where(var0 > 0, (d0 * (x1 - m1)).sum(0) / np.where(var0 > 0, var0, 1), np.nan)
    a = m1 - b * m0
    z = x1 - a - b * x0
    vz = z.var(0, ddof=1) if len(z) > 1 else np.full(X.shape[1], np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        kappa = -np.log(b) * 252
        m = a / (1 - b)
        seq = np.sqrt(vz / (1 - b * b))
    return {"a": a, "b": b, "kappa": kappa, "m": m, "sigma_eq": seq, "var_zeta": vz}


def eigenportfolios(W: np.ndarray, k: int):
    """W: T x N returns (complete). Returns Q (N x k) eigenportfolio weights v_ij / sigma_i, and explained-variance shares."""
    mu, sd = W.mean(0), W.std(0, ddof=1)
    sd = np.where(sd > 0, sd, np.nan)
    Z = (W - mu) / sd
    C = np.nan_to_num(Z.T @ Z / (len(W) - 1))
    vals, vecs = np.linalg.eigh(C)
    order = np.argsort(vals)[::-1][:k]
    v = vecs[:, order]
    v = v * np.sign(v.sum(0, keepdims=True) + 1e-12)          # deterministic sign: first factor ~ long the market
    Q = np.nan_to_num(v / sd[:, None])
    return Q, vals[order] / vals.sum()


def residual_scores(Y: np.ndarray, F: np.ndarray):
    """Y: T x N stock returns (complete), F: T x k factor returns. OLS of each column on [1, F]; residual cumulated;
    OU fit. Returns (ou dict, residual matrix E)."""
    T = len(Y)
    Xd = np.column_stack([np.ones(T), F])
    beta, *_ = np.linalg.lstsq(Xd, Y, rcond=None)
    E = Y - Xd @ beta
    X = np.cumsum(E, axis=0)
    return ou_fit(X), E, beta


def s_scores(ou: dict, min_kappa: float = 252 / 30):
    """Avellaneda-Lee s-score: s = -(m - mean m) / sigma_eq over the valid stocks (0 < b < 1, kappa > min_kappa)."""
    b, kappa, m, seq = ou["b"], ou["kappa"], ou["m"], ou["sigma_eq"]
    valid = np.isfinite(b) & (b > 0) & (b < 1) & np.isfinite(kappa) & (kappa > min_kappa) & np.isfinite(seq) & (seq > 0)
    s = np.full(len(b), np.nan)
    if valid.any():
        mbar = m[valid].mean()
        s[valid] = -(m[valid] - mbar) / seq[valid]
    hl = np.where(valid, math.log(2) / (kappa / 252), np.nan)
    return s, hl, valid


def score_panel(R: pd.DataFrame, elig: pd.DataFrame, cfg: dict, start_i: int | None = None, log=print) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Daily s-scores and half-lives for every eligible stock (dates x tickers). Uses only data up to each close."""
    M = cfg["model"]
    W, k, L, refit = M["pca"]["window_days"], M["pca"]["factors"], M["residual"]["window_days"], M["pca"]["refit_every_days"]
    minkap = 252 / 30
    Rv = R.to_numpy(float)
    Ev = elig.to_numpy(bool)
    T, N = Rv.shape
    S = np.full((T, N), np.nan, dtype=np.float32)
    HL = np.full((T, N), np.nan, dtype=np.float32)
    Q = cols_pca = None
    last_fit = -10 ** 9
    t0 = start_i if start_i is not None else W - 1
    for t in range(max(W - 1, t0), T):
        win = Rv[t - W + 1:t + 1]
        complete = np.isfinite(win).all(0) & Ev[t]
        if complete.sum() < 3 * k:
            continue
        # PCA refits on a FIXED schedule (calendar positions divisible by `refit`), so re-running the model on a later
        # day reproduces exactly the same scores for every past day (no signal can appear after the fact)
        anchor = t - (t % refit)
        if anchor != last_fit or Q is None:
            ta = anchor if anchor >= W - 1 else t
            wa = Rv[ta - W + 1:ta + 1]
            ca = np.isfinite(wa).all(0) & Ev[ta]
            if ca.sum() >= 3 * k:
                cols_pca = np.where(ca)[0]
                Q, _ = eigenportfolios(wa[:, cols_pca], k)
                last_fit = anchor
            elif Q is None:
                continue
        lw = Rv[t - L + 1:t + 1]
        F = np.nan_to_num(lw[:, cols_pca]) @ Q                      # factor returns over the residual window
        cols = np.where(complete)[0]
        ou, _, _ = residual_scores(lw[:, cols], F)
        s, hl, _ = s_scores(ou, minkap)
        S[t, cols] = s
        HL[t, cols] = hl
        if t % 500 == 0:
            log(f"asae: scored {t}/{T} days ({R.index[t].date()}), {len(cols)} stocks")
    return pd.DataFrame(S, index=R.index, columns=R.columns), pd.DataFrame(HL, index=R.index, columns=R.columns)


def long_trades(sym: str, O: np.ndarray, C: np.ndarray, D: np.ndarray, s: np.ndarray, ok: np.ndarray, s_open: float, s_close: float,
                time_stop: int | None):
    """Sequential long trades for one stock. Signal at close t (s < -s_open and eligible) -> buy at open t+1.
    Exit: first close k >= entry day with s > -s_close -> sell at open k+1; or close of session `time_stop`;
    or the last available close. Rows: (sig_i, entry_i, exit_i, entry_px, exit_px, reason, div)."""
    n = len(C)
    cd = np.concatenate([[0.0], np.cumsum(np.nan_to_num(D))])
    out, t = [], 0
    while t < n - 1:
        if not (ok[t] and np.isfinite(s[t]) and s[t] < -s_open):
            t += 1
            continue
        e = t + 1
        if not (np.isfinite(O[e]) and O[e] > 0):
            t += 1
            continue
        k, xi, why, xpx = e, None, None, None
        while k < n:
            if time_stop and k - e + 1 >= time_stop:
                xi, xpx, why = k, C[k], "time"
                break
            if np.isfinite(s[k]) and s[k] > -s_close:
                if k + 1 < n and np.isfinite(O[k + 1]):
                    xi, xpx, why = k + 1, O[k + 1], "signal"
                break
            k += 1
        if xi is None:
            out.append((t, e, None, float(O[e]), float(C[n - 1]), "open", 0.0))
            break
        out.append((t, e, xi, float(O[e]), float(xpx), why, float(cd[xi + 1] - cd[e + 1])))
        t = xi                                   # a new signal can come from the exit session's close
    return out


def deflated_sharpe(sr: float, sr_trials: list[float], T: int, skew: float, kurt: float) -> dict:
    """Deflated Sharpe Ratio (Bailey & Lopez de Prado 2014), per-period (non-annualized) Sharpe ratios.
    SR0 = sqrt(V[SR_trials]) x ((1 - g) Z^-1(1 - 1/N) + g Z^-1(1 - 1/(N e))), g = Euler-Mascheroni.
    DSR = Phi( (SR - SR0) sqrt(T - 1) / sqrt(1 - skew SR + (kurt - 1)/4 SR^2) )."""
    from scipy.stats import norm
    N = max(2, len(sr_trials))
    g = 0.5772156649
    v = float(np.var(sr_trials, ddof=1)) if len(sr_trials) > 1 else 0.0
    sr0 = math.sqrt(v) * ((1 - g) * norm.ppf(1 - 1 / N) + g * norm.ppf(1 - 1 / (N * math.e)))
    den = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    z = (sr - sr0) * math.sqrt(max(T - 1, 1)) / math.sqrt(den) if den > 0 else float("nan")
    return {"sr": sr, "sr0": sr0, "dsr": float(norm.cdf(z)) if math.isfinite(z) else None, "n_trials": N, "T": T}
