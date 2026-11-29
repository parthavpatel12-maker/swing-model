"""v2 engine: risk-multiple targets, trailing stops, leader filter (hand calculations in comments)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from swing.engine import EXITS2, entry_signals2, indicators2, levels, simulate  # noqa: E402


def arr(*rows):
    return tuple(np.array(x, float) for x in zip(*rows))


NO = np.zeros(80, bool)


def test_r_target_levels():
    # entry 100, ATR 2.5 -> stop 100 - 2*2.5 = 95 (risk 5) ; R2 target 110, R3 target 115
    assert levels(100, 2.5, EXITS2["R2"]) == (110, 95)
    assert levels(100, 2.5, EXITS2["R3"]) == (115, 95)


def test_r2_target_hit():
    O, H, L, C = arr((99, 99, 98, 99), (100, 101, 99, 100), (104, 110.5, 103, 109))
    r = simulate(O, H, L, C, NO, 0, EXITS2["R2"], 2.5)
    assert r[2:5] == (2, 110, "target")


def test_trailing_stop_rises_after_close_and_exits():
    # entry 100, ATR 2: initial stop 96. closes 104 (day1), 110 (day2): trail = highest close - 3*2
    # after day1 close: max(96, 104-6=98) = 98 ; after day2 close: 110-6 = 104 ; day3 low 103 <= 104 -> stop at 104
    O, H, L, C = arr((99, 99, 98, 99), (100, 104.5, 99.5, 104), (104, 110.5, 103.5, 110), (109, 109.5, 103, 105))
    r = simulate(O, H, L, C, NO, 0, EXITS2["TRAIL"], 2.0)
    assert r[2:5] == (3, 104, "stop")


def test_trailing_stop_never_falls():
    # after the close of 110 the stop is 104; a lower close of 106 must not lower it (106-6=100 < 104)
    O, H, L, C = arr((99, 99, 98, 99), (100, 104.5, 99.5, 104), (104, 110.5, 103.5, 110), (109, 109.5, 105, 106), (106, 106.5, 104.5, 105))
    r = simulate(O, H, L, C, NO, 0, EXITS2["TRAIL"], 2.0)
    assert r[4] == "open" and r[6] == 104


def test_trailing_gap_below_stop_fills_at_open():
    O, H, L, C = arr((99, 99, 98, 99), (100, 104.5, 99.5, 104), (104, 110.5, 103.5, 110), (100, 101, 99, 100))
    r = simulate(O, H, L, C, NO, 0, EXITS2["TRAIL"], 2.0)
    assert r[2:5] == (3, 100, "stop")


def test_leader_filter_and_market_health():
    n = 300
    idx = pd.bdate_range("2020-01-01", periods=n)
    c = np.linspace(50, 100, n); c[-3:] = c[-4] * np.array([0.98, 0.96, 0.94])      # uptrend then 3 down days
    df = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e7}, index=idx)
    x = indicators2(df)
    healthy = pd.Series(True, index=idx)
    strong = entry_signals2(df, x, healthy, pd.Series(0.9, index=idx))
    weak = entry_signals2(df, x, healthy, pd.Series(0.3, index=idx))
    sick = entry_signals2(df, x, pd.Series(False, index=idx), pd.Series(0.9, index=idx))
    assert strong["DOWN3|TOP20"].iloc[-1] and strong["DOWN3|ANY"].iloc[-1]
    assert not weak["DOWN3|TOP20"].iloc[-1] and not weak["DOWN3|TOP50"].iloc[-1] and weak["DOWN3|ANY"].iloc[-1]
    assert not any(v.iloc[-1] for v in sick.values())          # no trades when the market is not healthy
