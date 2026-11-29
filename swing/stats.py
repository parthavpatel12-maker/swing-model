"""Statistics shared by the research and the live scan (copied from the stock-terminal research core, unit-tested)."""
from __future__ import annotations

import math

import numpy as np


def outcome_stats(r) -> dict:
    """Win rate, magnitude decomposition and tail for a vector of net returns."""
    r = np.asarray([x for x in r if x is not None and np.isfinite(x)], float)
    n = len(r)
    if n == 0:
        return {"n": 0}
    w, l = r[r > 0], r[r <= 0]
    pw = len(w) / n
    mw = float(w.mean()) if len(w) else 0.0
    ml = float(-l.mean()) if len(l) else 0.0
    k = max(1, int(math.ceil(0.05 * n)))
    cvar5 = float(np.sort(r)[:k].mean())
    return {"n": n, "wins": int(len(w)), "win_rate": pw, "mean": float(r.mean()), "median": float(np.median(r)),
            "avg_win": mw, "avg_loss": ml, "expected_from_parts": pw * mw - (1 - pw) * ml,
            "p10": float(np.quantile(r, 0.10)), "p90": float(np.quantile(r, 0.90)), "worst": float(r.min()),
            "best": float(r.max()), "cvar5": cvar5, "std": float(r.std(ddof=1)) if n > 1 else 0.0}


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (None, None)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (c - h, c + h)


def block_bootstrap(values, weeks, stat=np.mean, block_weeks: int = 4, reps: int = 2000, seed: int = 7):
    """Moving-block bootstrap over calendar weeks: all observations in a week stay together and
    consecutive weeks are resampled as blocks, preserving clustering of signals in the same market move.
    Returns (lower 2.5%, upper 97.5%, bootstrap distribution)."""
    v = np.asarray(values, float)
    wk = np.asarray(weeks)
    uw = np.array(sorted(set(wk.tolist())))
    if len(uw) == 0:
        return (None, None, np.array([]))
    groups = {w: v[wk == w] for w in uw}
    nb = max(1, int(math.ceil(len(uw) / block_weeks)))
    starts_max = max(1, len(uw) - block_weeks + 1)
    rng = np.random.default_rng(seed)
    out = np.empty(reps)
    for b in range(reps):
        st = rng.integers(0, starts_max, nb)
        parts = [groups[uw[s + j]] for s in st for j in range(block_weeks) if s + j < len(uw)]
        sample = np.concatenate(parts) if parts else v
        out[b] = stat(sample)
    return (float(np.quantile(out, 0.025)), float(np.quantile(out, 0.975)), out)


def beta_binomial_prior(wins, ns):
    """Method-of-moments Beta(a, b) prior from group win counts (training data only)."""
    wins, ns = np.asarray(wins, float), np.asarray(ns, float)
    ok = ns > 0
    wins, ns = wins[ok], ns[ok]
    if len(ns) < 2:
        p = wins.sum() / max(ns.sum(), 1)
        return p * 20, (1 - p) * 20
    p = wins / ns
    m = float(np.average(p, weights=ns))
    # between-group variance net of binomial noise
    v = float(np.average((p - m) ** 2, weights=ns)) - m * (1 - m) * float(np.mean(1 / ns))
    v = max(v, 1e-5)
    k = m * (1 - m) / v - 1  # a + b
    k = float(min(max(k, 2.0), 5000.0))
    return m * k, (1 - m) * k


def shrink(wins, n, a, b):
    return (wins + a) / (n + a + b)


def brier(p, y):
    p, y = np.asarray(p, float), np.asarray(y, float)
    return float(np.mean((p - y) ** 2))


def log_loss(p, y, eps=1e-6):
    p = np.clip(np.asarray(p, float), eps, 1 - eps)
    y = np.asarray(y, float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def reliability(p, y, edges=(0, .3, .4, .45, .5, .55, .6, .65, .7, .8, .9, .95, 1.0001)):
    p, y = np.asarray(p, float), np.asarray(y, float)
    rows = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & (p < hi)
        n = int(m.sum())
        k = int(y[m].sum()) if n else 0
        ci = wilson(k, n)
        rows.append({"lo": lo, "hi": min(hi, 1.0), "n": n, "wins": k, "forecast": float(p[m].mean()) if n else None,
                     "realized": k / n if n else None, "ci": ci})
    return rows


def holm(pvals: dict) -> dict:
    """Holm-Bonferroni adjusted p-values (step-down, family-wise error control)."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items)
    adj, running = {}, 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        adj[k] = running
    return adj


def max_drawdown(equity) -> float:
    e = np.asarray(equity, float)
    if len(e) == 0:
        return 0.0
    peak = np.maximum.accumulate(e)
    return float(((e / peak) - 1).min())
