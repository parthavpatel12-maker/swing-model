"""Synthetic market for ASAE controls: python tests/synthetic_ou.py OUTDIR MODE SEED   (MODE: ou | rw)
log price = market factor exposure + drift + idiosyncratic component. 'ou': the idiosyncratic LEVEL is an
Ornstein-Uhlenbeck process (AR(1) b = 0.85/day, half-life ~4.3 days) plus a small random walk; 'rw': random walk only."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def make(out, mode, seed, n=60):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("1996-01-02", "2026-11-27")
    T = len(idx)
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.pkl"):
        f.unlink()
    f = rng.normal(0.0003, 0.01, T)
    def write(sym, logc):
        c = 50 * np.exp(logc - logc[0])
        dl = np.diff(np.concatenate([[logc[0]], logc]))
        o = np.concatenate([[c[0]], c[:-1]]) * np.exp(0.3 * dl + rng.normal(0, 0.002, T))   # part of each move happens overnight
        pd.DataFrame({"Open": o, "High": np.maximum(o, c) * 1.005, "Low": np.minimum(o, c) * 0.995, "Close": c, "Volume": 5e6,
                      "Dividends": 0.0}, index=idx).to_pickle(out / f"{sym}.pkl")
    write("SPY", np.cumsum(f))
    for k in range(n):
        beta = rng.uniform(0.6, 1.4)
        rw = np.cumsum(rng.normal(0, 0.008, T))
        x = np.zeros(T)
        if mode == "ou":
            e = rng.normal(0, 0.012, T)
            for t in range(1, T):
                x[t] = 0.85 * x[t - 1] + e[t]
        write(f"S{k:03d}", np.cumsum(beta * f) + rw + x)


if __name__ == "__main__":
    make(sys.argv[1], sys.argv[2], int(sys.argv[3]))
