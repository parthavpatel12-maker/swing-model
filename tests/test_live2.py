"""v2 daily plan replay: signal with reasons and levels -> entry -> daily action -> exit."""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from swing import live2 as L2  # noqa: E402
from swing.research2 import CFG_PATH  # noqa: E402

CFG = json.loads(CFG_PATH.read_text())


def market(n=420, dip_at=None, rally_after=True):
    idx = pd.bdate_range("2025-01-02", periods=n)
    c = np.linspace(40, 80, n)
    if dip_at is not None:
        c = c.copy()
        c[dip_at - 2:dip_at + 1] *= [0.985, 0.97, 0.955]          # 3 lower closes, still above the 50/200-day averages
        if rally_after:
            c[dip_at + 1:] *= 0.955                                 # trend resumes gradually from the lower level
    df = pd.DataFrame({"Open": c, "High": c * 1.004, "Low": c * 0.996, "Close": c, "Volume": 5e6, "Dividends": 0.0}, index=idx)
    df["Open"] = df["Close"].shift(1).fillna(df["Close"])          # open = previous close
    return df


def summary(variant):
    return {"lenses": {"RECOMMENDED": {"variant": variant, "mode": "CASH"}}, "variants": [{"variant": variant}]}


def run(px, state, now, variant="DOWN3|ANY|R2"):
    os.environ["SWING_NOW"] = now
    try:
        return L2.plan(CFG, summary(variant), px, ["AAA"], ["SPY"], {"AAA": "Industrials"}, state, earnings=lambda s, u: "2099-01-01" if False else None)
    finally:
        del os.environ["SWING_NOW"]


def test_signal_plan_has_reasons_levels_and_reward_risk():
    full, spy = market(420, dip_at=400), market(420)
    d = full.index
    px = {"AAA": full.iloc[:401], "SPY": spy.iloc[:401]}
    out, st, rec = run(px, {"go_live": str(d[400].date())}, f"{d[400].date()} 21:40Z")
    assert out["market"]["healthy"] and len(out["today"]) == 1
    e = out["today"][0]
    assert e["state"] == "ENTRY_NEXT_OPEN" and e["portfolio"]
    # R2: stop = close - 2 ATR ; target = close + 2 x (close - stop)
    risk = e["est_entry"] - e["est_stop"]
    assert risk == pytest.approx(2 * e["atr_at_signal"]) and e["est_target"] == pytest.approx(e["est_entry"] + 2 * risk) and e["reward_risk"] == 2
    assert len(e["why"]) == 5 and "3 days in a row" in e["why"][3] and len(e["chart"]) == 130


def test_open_position_action_then_exit():
    full, spy = market(420, dip_at=400), market(420)
    d = full.index
    st = {"go_live": str(d[400].date())}
    for i in range(400, 404):
        px = {"AAA": full.iloc[:i + 1], "SPY": spy.iloc[:i + 1]}
        out, st, rec = run(px, st, f"{d[i].date()} 21:40Z")
    o = [e for e in out["open"] if e["sym"] == "AAA"]
    assert o and o[0]["action"].startswith("HOLD") and o[0]["entry_px"] == full["Open"].iloc[401]
    # run to the end: the trend resumes, the target (1:2) or the time limit closes it
    px = {"AAA": full, "SPY": spy}
    out, st, rec = run(px, st, f"{d[-1].date()} 21:40Z")
    c = [e for e in out["closed"] if e["signal_date"] == str(d[400].date())][0]
    assert c["reason"] in ("target", "time", "stop") and c["R"] is not None


def test_no_new_trades_when_market_unhealthy():
    full = market(420, dip_at=400)
    spy = market(420)
    spy.iloc[-30:, :4] *= 0.6                                       # SPY crashes below its 200-day average
    d = full.index
    out, st, rec = run({"AAA": full.iloc[:401], "SPY": spy.iloc[:401]}, {"go_live": str(d[400].date())}, f"{d[400].date()} 21:40Z")
    assert not out["market"]["healthy"] and out["today"] == []
