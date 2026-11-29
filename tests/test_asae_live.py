"""ASAE daily plan replay on a small mean-reverting market: buys announced for the next open, then tracked to the sell."""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from swing import asae_live as AL  # noqa: E402
from swing.asae_research import CFG_PATH  # noqa: E402

CFG = json.loads(CFG_PATH.read_text())


def market(T=420, n=60, seed=7):   # >= 3 stocks per PCA factor (15) are required
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-02", periods=T)
    f = rng.normal(0.0004, 0.01, T)
    px = {}
    def frame(logc):
        c = 50 * np.exp(logc - logc[0])
        o = np.concatenate([[c[0]], c[:-1]])
        return pd.DataFrame({"Open": o, "High": np.maximum(o, c), "Low": np.minimum(o, c), "Close": c, "Volume": 5e6, "Dividends": 0.0}, index=idx)
    px["SPY"] = frame(np.cumsum(f))
    for k in range(n):
        x = np.zeros(T); e = rng.normal(0, 0.012, T)
        for t in range(1, T):
            x[t] = 0.85 * x[t - 1] + e[t]
        px[f"S{k:02d}"] = frame(np.cumsum(rng.uniform(0.7, 1.3) * f) + np.cumsum(rng.normal(0, 0.006, T)) + x)
    return px


def test_replay_buys_then_tracks_and_sells():
    full = market()
    cal = full["SPY"].index
    summ = {"recommended": "OPEN1.25|CLOSE0.5|TSnone"}
    st = {"go_live": str(cal[395].date())}
    seen_buy = False
    for i in range(395, 420):
        px = {k: v.iloc[:i + 1] for k, v in full.items()}
        os.environ["SWING_NOW"] = f"{cal[i].date()} 21:45Z"
        try:
            out, st, new = AL.plan(CFG, summ, px, [k for k in full if k != "SPY"], {}, st)
        finally:
            del os.environ["SWING_NOW"]
        for e in out["today"]:
            seen_buy = True
            assert e["s_at_signal"] < -1.25 and e["state"] == "ENTRY_NEXT_OPEN" and len(e["why"]) == 3
    assert seen_buy
    assert out["closed"] or out["open"]
    for e in out["open"]:
        assert e["action"].startswith(("HOLD", "SELL"))
    held = [e for e in st["events"].values() if e.get("portfolio") and e["state"] == "OPEN"]
    assert len(held) <= CFG["portfolios"]["LONG_ONLY"]["max_positions"]
    assert all(e["state"] != "EXPIRED" for e in st["events"].values())       # every signal was seen the evening it happened
