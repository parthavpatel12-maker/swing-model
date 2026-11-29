"""Hand-calculated checks of indicators, fills and trade math. Each expected value is worked out in the comment."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from swing.engine import EXITS, Exit, atr, down_streak, net_return, one_per_ticker, rsi, simulate, wilder  # noqa: E402


def test_rsi2_hand():
    # closes 10, 11, 10, 12 -> changes +1, -1, +2
    # bar 2: avg gain (1+0)/2 = .5, avg loss (0+1)/2 = .5 -> RSI 50
    # bar 3: gain .5 + (2-.5)/2 = 1.25 ; loss .5 + (0-.5)/2 = .25 -> RS 5 -> RSI 100 - 100/6 = 83.333
    r = rsi(pd.Series([10.0, 11, 10, 12]), 2)
    assert np.isnan(r.iloc[1]) and r.iloc[2] == pytest.approx(50) and r.iloc[3] == pytest.approx(100 - 100 / 6)


def test_rsi_all_gains_is_100():
    assert rsi(pd.Series([1.0, 2, 3, 4, 5]), 2).iloc[-1] == 100


def test_wilder_seed_and_step():
    # n=3: seed = mean(1,2,3) = 2 ; next = 2 + (5-2)/3 = 3
    w = wilder(pd.Series([1.0, 2, 3, 5]), 3)
    assert w.iloc[2] == 2 and w.iloc[3] == 3


def test_atr_true_range_uses_previous_close():
    df = pd.DataFrame({"High": [10, 12, 11.0], "Low": [9, 11, 8.0], "Close": [9.5, 11.5, 9.0]})
    # TR: bar0 1 ; bar1 max(1, |12-9.5|=2.5, |11-9.5|=1.5) = 2.5 ; bar2 max(3, |11-11.5|=.5, |8-11.5|=3.5) = 3.5
    a = atr(df, 2)          # seed mean(1, 2.5) = 1.75 ; next 1.75 + (3.5-1.75)/2 = 2.625
    assert a.iloc[1] == pytest.approx(1.75) and a.iloc[2] == pytest.approx(2.625)


def test_down_streak():
    assert down_streak(pd.Series([5.0, 4, 3, 3, 2, 1, 2])).tolist() == [0, 1, 2, 0, 1, 2, 0]


def arr(*rows):
    O, H, L, C = (np.array(x, float) for x in zip(*rows))
    return O, H, L, C


NOCOND = np.zeros(20, bool)


def test_target_hit_intraday():
    # signal at bar 0 close; buy bar 1 open 100; target +3% = 103 touched on bar 2 high 103.5 -> exit 103
    O, H, L, C = arr((99, 99, 98, 99), (100, 101, 99, 100.5), (101, 103.5, 100, 102), (102, 104, 101, 103))
    r = simulate(O, H, L, C, NOCOND, 0, EXITS["TP3_SL5"], np.nan)
    assert r[:5] == (1, 100, 2, pytest.approx(103), "target")


def test_gap_down_through_stop_fills_at_open():
    # stop -5% = 95 ; bar 2 opens 90 -> fill 90, not 95
    O, H, L, C = arr((99, 99, 98, 99), (100, 101, 99, 100), (90, 92, 89, 91))
    r = simulate(O, H, L, C, NOCOND, 0, EXITS["TP3_SL5"], np.nan)
    assert r[2:5] == (2, 90, "stop")


def test_gap_up_through_target_fills_at_open():
    O, H, L, C = arr((99, 99, 98, 99), (100, 101, 99, 100), (106, 107, 105, 106))
    r = simulate(O, H, L, C, NOCOND, 0, EXITS["TP3_SL5"], np.nan)
    assert r[2:5] == (2, 106, "target")


def test_both_inside_range_assumes_stop_first():
    # bar 2 range 94..104 covers stop 95 and target 103 -> conservative: stop at 95
    O, H, L, C = arr((99, 99, 98, 99), (100, 101, 99, 100), (100, 104, 94, 100))
    r = simulate(O, H, L, C, NOCOND, 0, EXITS["TP3_SL5"], np.nan)
    assert r[2:5] == (2, 95, "stop")


def test_stop_on_entry_day():
    O, H, L, C = arr((99, 99, 98, 99), (100, 100.5, 94, 96))
    r = simulate(O, H, L, C, NOCOND, 0, EXITS["TP3_SL5"], np.nan)
    assert r[2:5] == (1, 95, "stop")


def test_time_stop_at_close_of_session_h():
    # T5: entry bar 1 = session 1 ... session 5 = bar 5 -> exit at bar 5 close
    rows = [(100, 100, 100, 100)] * 9
    O, H, L, C = arr(*rows)
    C[5] = 101.5
    r = simulate(O, H, L, C, NOCOND, 0, EXITS["T5"], np.nan)
    assert r[2:5] == (5, 101.5, "time")


def test_signal_exit_next_open():
    rows = [(100, 101, 99, 100)] * 6
    O, H, L, C = arr(*rows)
    O[4] = 102.0
    cond = np.zeros(6, bool); cond[3] = True        # condition true at bar 3's close -> sell at bar 4 open
    r = simulate(O, H, L, C, cond, 0, EXITS["SMA5"], np.nan)
    assert r[2:5] == (4, 102, "signal")


def test_atr_levels_use_signal_bar_atr():
    # entry 100, ATR at signal 2: target 102, stop 96
    O, H, L, C = arr((99, 99, 98, 99), (100, 101, 99, 100), (100, 102.2, 99, 102))
    r = simulate(O, H, L, C, NOCOND, 0, EXITS["ATR1_2"], 2.0)
    assert r[5:7] == (102, 96) and r[2:5] == (2, 102, "target")


def test_no_stop_variant_holds_through_drawdown():
    rows = [(100, 100, 100, 100)] + [(100, 100.5, 70, 80)] * 3 + [(80, 101.5, 80, 101)]
    O, H, L, C = arr(*rows)
    r = simulate(O, H, L, C, np.zeros(5, bool), 0, EXITS["TP1_NOSTOP"], np.nan)
    assert r[2:5] == (4, 101, "target")          # target 101 reached on bar 4 after a -30% drawdown


def test_no_next_bar_and_open_trade():
    O, H, L, C = arr((99, 99, 98, 99))
    assert simulate(O, H, L, C, NOCOND, 0, EXITS["T5"], np.nan) is None
    O, H, L, C = arr((99, 99, 98, 99), (100, 101, 99, 100), (100, 101, 99, 100))
    r = simulate(O, H, L, C, NOCOND, 0, EXITS["T5"], np.nan)
    assert r[2] is None and r[4] == "open"


def test_net_return_hand():
    # entry 100 + 10 bps = 100.1 ; exit 103 - 10 bps = 102.897 ; dividend .5 -> (102.897 + .5 - 100.1) / 100.1
    assert net_return(100, 103, 0.5, 0.001) == pytest.approx((102.897 + 0.5 - 100.1) / 100.1)


def test_one_position_per_ticker():
    tr = pd.DataFrame({"variant": ["A"] * 4 + ["B"], "sym": ["X"] * 5, "sig_i": [0, 2, 5, 9, 2], "entry_i": [1, 3, 6, 10, 3],
                       "exit_i": [4, 5, 8, np.nan, 4]})
    kept = one_per_ticker(tr)
    # A: signal 0 held bars 1..4; signal 2 (entry 3) overlaps -> dropped; signal 5 (entry 6) ok; signal 9 ok. B independent.
    assert kept.loc[kept.variant == "A", "sig_i"].tolist() == [0, 5, 9] and len(kept[kept.variant == "B"]) == 1


def test_ticker_trades_with_membership_mask():
    """Real runs pass a point-in-time membership mask (synthetic controls do not); signals outside membership are dropped."""
    import json
    from swing.engine import entry_signals, indicators, ticker_trades
    cfg = json.loads((Path(__file__).resolve().parent.parent / "config" / "swing_v1.json").read_text())
    idx = pd.bdate_range("2020-01-01", periods=400)
    rng = np.random.default_rng(0)
    c = 50 * np.cumprod(1 + 0.001 + rng.normal(0, 0.02, 400))
    df = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e7, "Dividends": 0.0}, index=idx)
    x = indicators(df)
    sig = entry_signals(df, x, pd.Series(True, index=idx))
    member = np.zeros(400, bool); member[300:] = True
    rows = ticker_trades("TST", df, x, sig, member, False, cfg)
    assert rows and all(r[2] >= 300 for r in rows)
