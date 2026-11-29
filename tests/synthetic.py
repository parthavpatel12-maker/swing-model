"""
Synthetic markets for controls:  python tests/synthetic.py OUTDIR MODE SEED     MODE: noise | meanrev

Each day is built from a real path: one overnight step + 32 intraday steps of zero-mean simple returns (a martingale
plus a constant drift), so the open, high, low and close are all prices the path actually traded, and the expected
simple return does not depend on volatility. Volatility clusters slowly. 'meanrev' plants a genuine short-term
reversal: the next day's drift is -0.12 x yesterday's return.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ETFS = ["SPY", "QQQ", "IWM", "XLK", "XLF", "GLD"]
STEPS = 32


def make(out: str, mode: str, seed: int, n_stocks: int = 45):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("1996-01-02", "2026-11-27")
    n = len(idx)
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.pkl"):
        f.unlink()
    mkt = rng.standard_t(5, n) * 0.008 / np.sqrt(5 / 3)                  # common daily market shock
    phi = {"meanrev": -0.12, "strong": -0.30}.get(mode, 0.0)
    mu = 0.0003
    for sym in ETFS + [f"S{k:03d}" for k in range(n_stocks)]:
        vol = 0.012 if sym in ETFS else 0.02
        beta = 1.0 if sym in ETFS else rng.uniform(0.6, 1.4)
        lv = np.exp(np.cumsum(rng.normal(0, 0.04, n)) * 0.15)
        lv /= lv.mean()
        O, H, L, C = (np.empty(n) for _ in range(4))
        prev, r_prev = 50.0, 0.0
        for t in range(n):
            sd = vol * lv[t] if sym != "SPY" else 0.0
            day_mean = mu + phi * (r_prev - mu)
            common = (mkt[t] if sym == "SPY" else beta * mkt[t])
            # overnight step carries 30% of the day's variance and drift; 32 intraday steps the rest
            on_sd = np.sqrt(0.3) * np.sqrt(sd ** 2 + common ** 2 / 4)
            o = prev * (1 + 0.3 * day_mean + 0.3 * common + rng.normal(0, on_sd))
            steps = 1 + (0.7 * day_mean + 0.7 * common) / STEPS + rng.normal(0, np.sqrt(0.7) * sd / np.sqrt(STEPS), STEPS)
            path = o * np.cumprod(steps)
            O[t], C[t] = o, path[-1]
            H[t], L[t] = max(o, path.max()), min(o, path.min())
            r_prev = C[t] / prev - 1
            prev = C[t]
        pd.DataFrame({"Open": O, "High": H, "Low": L, "Close": C, "Volume": 2e6, "Dividends": 0.0}, index=idx).to_pickle(out / f"{sym}.pkl")


if __name__ == "__main__":
    make(sys.argv[1], sys.argv[2], int(sys.argv[3]))
