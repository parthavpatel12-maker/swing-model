"""Live ledger replay: a signal is announced for the next open, then tracked to its exit; late sightings expire."""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from swing import live as LV  # noqa: E402
from swing.research import CFG_PATH  # noqa: E402

CFG = json.loads(CFG_PATH.read_text())


def market(n=400, dip_at=None, lo=50):
    idx = pd.bdate_range("2025-01-02", periods=n)
    c = np.linspace(lo, 80, n)                       # steady uptrend: above the 200-day average
    if dip_at is not None:
        c = c.copy()
        c[dip_at - 2:dip_at + 1] *= [0.97, 0.94, 0.91]   # 3-day sell-off -> RSI2 very low
        c[dip_at + 1:dip_at + 3] *= [0.95, 0.99]         # recovering, but still below the 5-day average
    df = pd.DataFrame({"Open": c, "High": c * 1.005, "Low": c * 0.995, "Close": c, "Volume": 5e6, "Dividends": 0.0}, index=idx)
    return df


def summary_for(variant):
    ent, ex = variant.split("|")
    v = {"variant": variant, "entry": ent, "exit": ex, "family": "pullback", "test": {}, "devval": {}, "portfolio": {"test": {}}}
    return {"lenses": {"RECOMMENDED": [variant], "HIGH_WIN_RATE": [], "MAX_PROFIT": []}, "variants": [v]}


def run(px, state, now):
    os.environ["SWING_NOW"] = now
    try:
        return LV.scan(CFG, summary_for("RSI2_5|SMA5"), px, ["AAA"], [], state)
    finally:
        del os.environ["SWING_NOW"]


def test_signal_then_open_then_closed():
    full = market(400, dip_at=380)
    spy = market(400)
    d = full.index
    # day 1: data through the dip close -> new signal for the next open
    px = {"AAA": full.iloc[:381], "SPY": spy.iloc[:381]}
    out, st, rec = run(px, {"go_live": str(d[380].date())}, f"{d[380].date()} 21:30Z")
    assert [e["state"] for e in out["today"]] == ["ENTRY_NEXT_OPEN"] and out["today"][0]["planned_entry"] == str(LV.next_sessions(d[380], 1)[0].date())
    # day 2: entry happened at the open of d[381]; position open
    px = {"AAA": full.iloc[:382], "SPY": spy.iloc[:382]}
    out, st, rec = run(px, st, f"{d[381].date()} 21:30Z")
    assert len(out["open"]) == 1 and out["open"][0]["entry_px"] == full["Open"].iloc[381] and out["open"][0]["session"] == 1
    # later: close back above the 5-day average -> sold at the next open
    px = {"AAA": full, "SPY": spy}
    out, st, rec = run(px, st, f"{d[-1].date()} 21:30Z")
    assert len(out["closed"]) >= 1 and out["closed"][-1]["reason"] in ("signal", "time")
    first = [e for e in out["closed"] if e["signal_date"] == str(d[380].date())][0]
    assert first["entry_date"] == str(d[381].date())


def test_seen_after_entry_open_is_expired():
    full, spy = market(400, dip_at=380), market(400)
    d = full.index
    px = {"AAA": full.iloc[:385], "SPY": spy.iloc[:385]}
    out, st, rec = run(px, {"go_live": str(d[370].date())}, f"{d[384].date()} 21:30Z")     # first look 4 days late
    ev = [e for e in st["events"].values() if e["signal_date"] == str(d[380].date())][0]
    assert ev["state"] == "EXPIRED"
    # signals from earlier in the same dip were also first seen too late
    assert all(e["state"] in ("EXPIRED", "ENTRY_NEXT_OPEN") for e in st["events"].values())


def test_no_rewrite_only_state_changes_are_recorded():
    full, spy = market(400, dip_at=380), market(400)
    d = full.index
    px = {"AAA": full.iloc[:381], "SPY": spy.iloc[:381]}
    out, st, rec1 = run(px, {"go_live": str(d[380].date())}, f"{d[380].date()} 21:30Z")
    out, st, rec2 = run(px, st, f"{d[380].date()} 22:30Z")            # same data again -> nothing new
    assert len(rec1) == 1 and len(rec2) == 0
    assert list(st["events"].values())[0]["first_seen"].startswith(str(d[380].date()))


def test_session_calendar_holidays():
    nxt = lambda day: str(LV.next_sessions(pd.Timestamp(day), 1)[0].date())  # noqa: E731
    assert nxt("2026-06-18") == "2026-06-22"      # Juneteenth (Fri) closed
    assert nxt("2026-04-02") == "2026-04-06"      # Good Friday closed
    assert nxt("2026-11-25") == "2026-11-27"      # Thanksgiving closed
    assert nxt("2026-10-09") == "2026-10-12"      # Columbus Day: NYSE open
    assert nxt("2026-11-10") == "2026-11-11"      # Veterans Day: NYSE open


def test_portfolio_takes_at_most_10_most_oversold_first():
    spy = market(400)
    d = spy.index
    px = {"SPY": spy.iloc[:381]}
    members = []
    for k in range(12):
        m = market(400, dip_at=380, lo=20)               # steep uptrend keeps every ticker above its 200-day average
        m.iloc[380, :4] *= (1 - 0.004 * k)               # deeper last-day drop for higher k (more negative 3-day return)
        px[f"T{k:02d}"] = m.iloc[:381]
        members.append(f"T{k:02d}")
    os.environ["SWING_NOW"] = f"{d[380].date()} 21:30Z"
    try:
        out, st, rec = LV.scan(CFG, summary_for("RSI2_5|SMA5"), px, members, [], {"go_live": str(d[380].date())})
    finally:
        del os.environ["SWING_NOW"]
    taken = sorted(e["sym"] for e in out["today"] if e["portfolio"])
    assert len(out["today"]) == 12 and len(taken) == 10
    assert "T00" not in taken and "T01" not in taken            # the two shallowest pullbacks are skipped
    assert all("full" in e["portfolio_note"] for e in out["today"] if not e["portfolio"])
