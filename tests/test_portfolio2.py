"""v2 portfolio: risk-based sizing, position cap, idle money parked in SPY (hand calculations in comments)."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from swing.research2 import CFG_PATH, portfolio  # noqa: E402

CFG = json.loads(CFG_PATH.read_text())
CAL = pd.bdate_range("2020-01-01", periods=10)


def sig(entry_px, stop0, exit_px, ei=1, xi=3, sym="AAA", rank=0.9):
    return pd.DataFrame([{"sym": sym, "entry_date": CAL[ei], "exit_date": CAL[xi], "entry_px": entry_px, "stop0": stop0,
                          "exit_px": exit_px, "div": 0.0, "cost": 0.0, "rank": rank}])


def closes(v):
    return np.full((len(CAL), 1), float(v))


def test_one_percent_risk_sizing_gives_plus_one_r():
    # equity 100,000; risk 1% = 1,000; entry 100, stop 90 -> 10/share -> 100 shares ($10,000, under the 20% cap)
    # exit 110 -> +1,000 = +1R = +1% of equity
    pf = portfolio(sig(100, 90, 110), closes(100), {"AAA": 0}, CAL, np.zeros(len(CAL)), np.zeros(len(CAL), bool), CFG, park=False)
    assert pf["equity"].iloc[-1] == pytest.approx(101000)
    assert pf["taken"] == 1


def test_stop_out_loses_one_percent():
    pf = portfolio(sig(100, 90, 90), closes(100), {"AAA": 0}, CAL, np.zeros(len(CAL)), np.zeros(len(CAL), bool), CFG, park=False)
    assert pf["equity"].iloc[-1] == pytest.approx(99000)


def test_tight_stop_is_capped_at_20_percent_of_equity():
    # entry 100, stop 99 -> 1/share -> 1,000 shares = $100,000 > cap -> capped at $20,000 = 200 shares
    # exit 90 -> -2,000 (the cap limits the loss to 2% only because the gap went far beyond the stop)
    pf = portfolio(sig(100, 99, 90), closes(100), {"AAA": 0}, CAL, np.zeros(len(CAL)), np.zeros(len(CAL), bool), CFG, park=False)
    assert pf["equity"].iloc[-1] == pytest.approx(98000)


def test_idle_money_parked_in_spy_while_healthy():
    # no trades; SPY +1% every day from day 1; healthy at every close -> parked from day 0's close
    r = np.full(len(CAL), 0.01); r[0] = 0.0
    pf = portfolio(sig(100, 90, 110, ei=1, xi=1).iloc[0:0], closes(100), {"AAA": 0}, CAL, r, np.ones(len(CAL), bool), CFG, park=True)
    # day 0: park 100,000 at 5 bps -> 99,950 in SPY. Gains stay invested (no trade, no cost): 99,950 x 1.01^9
    eq = 99950 * 1.01 ** 9
    assert pf["equity"].iloc[-1] == pytest.approx(eq, rel=1e-9)


def test_not_parked_when_market_unhealthy():
    r = np.full(len(CAL), 0.01)
    pf = portfolio(sig(100, 90, 110).iloc[0:0], closes(100), {"AAA": 0}, CAL, r, np.zeros(len(CAL), bool), CFG, park=True)
    assert pf["equity"].iloc[-1] == pytest.approx(100000)
