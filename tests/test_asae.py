"""ASAE stage 1: OU fit, s-scores, PCA factors, residuals, trade rule, deflated Sharpe (hand calculations in comments)."""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from swing.asae import deflated_sharpe, eigenportfolios, long_trades, ou_fit, residual_scores, s_scores, score_panel  # noqa: E402


def test_ou_fit_recovers_ar1():
    # X[n+1] = 0.1 + 0.9 X[n] + noise -> b = 0.9, m = 0.1 / 0.1 = 1, kappa = -ln(0.9) x 252 = 26.55
    rng = np.random.default_rng(0)
    x = np.empty(20000); x[0] = 1.0
    for i in range(1, len(x)):
        x[i] = 0.1 + 0.9 * x[i - 1] + rng.normal(0, 0.05)
    o = ou_fit(x[:, None])
    assert o["b"][0] == pytest.approx(0.9, abs=0.01) and o["m"][0] == pytest.approx(1.0, abs=0.02)
    assert o["kappa"][0] == pytest.approx(-math.log(o["b"][0]) * 252)
    # sigma_eq = sqrt(var(zeta) / (1 - b^2)) = 0.05 / sqrt(1 - 0.81) = 0.1147
    assert o["sigma_eq"][0] == pytest.approx(0.05 / math.sqrt(1 - 0.81), rel=0.03)


def test_s_score_centering_and_validity():
    # m = [0.02, -0.02, 0.0], sigma_eq 0.01, mean m = 0 -> s = -(m - 0)/0.01 = [-2, +2, 0]; 4th stock b > 1 is invalid
    ou = {"b": np.array([0.5, 0.5, 0.5, 1.2]), "kappa": np.array([174.7, 174.7, 174.7, -45.9]), "m": np.array([0.02, -0.02, 0.0, 5.0]),
          "sigma_eq": np.array([0.01, 0.01, 0.01, 0.01])}
    s, hl, ok = s_scores(ou)
    assert s[:3] == pytest.approx([-2, 2, 0]) and np.isnan(s[3]) and not ok[3]
    assert hl[0] == pytest.approx(math.log(2) / (174.7 / 252))       # half-life in days


def test_slow_reversion_is_rejected():
    # kappa must exceed 252/30 = 8.4: b = 0.99 -> kappa = 2.53 -> invalid
    ou = {"b": np.array([0.99]), "kappa": np.array([-math.log(0.99) * 252]), "m": np.array([0.0]), "sigma_eq": np.array([0.01])}
    assert not s_scores(ou)[2][0]


def test_first_eigenportfolio_is_the_market():
    rng = np.random.default_rng(1)
    f = rng.normal(0, 0.01, 252)
    betas = rng.uniform(0.5, 1.5, 60)
    W = f[:, None] * betas + rng.normal(0, 0.01, (252, 60))
    Q, share = eigenportfolios(W, 3)
    F1 = W @ Q[:, 0]
    assert np.corrcoef(F1, f)[0, 1] > 0.95 and (Q[:, 0] > 0).all() and share[0] > share[1]


def test_residuals_remove_factor_exposure():
    rng = np.random.default_rng(2)
    F = rng.normal(0, 0.01, (60, 2))
    B = rng.normal(1, 0.3, (2, 5))
    e = rng.normal(0, 0.005, (60, 5))
    Y = 0.0002 + F @ B + e
    ou, E, beta = residual_scores(Y, F)
    assert beta[1:] == pytest.approx(B, abs=0.15)
    assert np.abs(np.corrcoef(E[:, 0], F[:, 0])[0, 1]) < 1e-6           # OLS residuals are orthogonal to the factors


def test_long_trade_rule_hand():
    # s: t0 0, t1 -2.0 (signal: buy open t2), t2 -1.6, t3 -0.3 (> -0.5: sell open t4)
    s = np.array([0, -2.0, -1.6, -0.3, 0.0, 0.0])
    O = np.array([10, 10, 9.8, 9.9, 10.3, 10.4]); C = O.copy(); D = np.zeros(6); ok = np.ones(6, bool)
    tr = long_trades("X", O, C, D, s, ok, 1.25, 0.5, None)
    assert tr == [(1, 2, 4, 9.8, 10.3, "signal", 0.0)]


def test_time_stop_and_ineligible_signal():
    s = np.array([-2.0, -2.0, -2.0, -2.0, -2.0, -2.0, -2.0])
    O = np.arange(10, 17, dtype=float); C = O + 0.5; D = np.zeros(7); ok = np.ones(7, bool); ok[0] = False
    tr = long_trades("X", O, C, D, s, ok, 1.25, 0.5, 3)
    # t0 not eligible; signal t1 -> entry t2; time stop 3 sessions: t2, t3, t4 -> exit close t4 = 14.5
    assert tr[0] == (1, 2, 4, 12.0, 14.5, "time", 0.0)


def test_deflated_sharpe_penalizes_many_trials():
    one = deflated_sharpe(0.1, [0.1, 0.1], 1000, 0.0, 3.0)
    many = deflated_sharpe(0.1, list(np.linspace(-0.05, 0.1, 50)), 1000, 0.0, 3.0)
    assert many["sr0"] > one["sr0"] and many["dsr"] < one["dsr"]
    # with no dispersion in trials SR0 = 0 and DSR = Phi(0.1 x sqrt(999) / sqrt(1 + 0.5 x 0.01)) = Phi(3.153)
    from scipy.stats import norm
    assert one["dsr"] == pytest.approx(norm.cdf(0.1 * math.sqrt(999) / math.sqrt(1 + 0.5 * 0.01)), rel=1e-6)


def test_score_panel_flags_stretched_stock():
    """One-factor market. Stock 0's own residual level follows a fast OU process (b = 0.8, sd 1%: sigma_eq = 1.67%) and is
    pushed 6% below equilibrium on the last day: the model must flag it (s < -1.25) more strongly than a random-walk
    stock given the same drop. (Pure-noise stocks also reach |s| > 1.25 at times: a known property of the method, which is
    why every rule is judged only out of sample against random entries.)"""
    rng = np.random.default_rng(3)
    T, N = 340, 60
    idx = pd.bdate_range("2020-01-01", periods=T)
    f = rng.normal(0.0003, 0.01, T)
    R = f[:, None] * rng.uniform(0.6, 1.4, N) + rng.normal(0, 0.01, (T, N))
    x = np.zeros(T)
    for i in range(1, T):
        x[i] = 0.8 * x[i - 1] + rng.normal(0, 0.01)
    R[:, 0] = f * 1.0 + np.diff(np.concatenate([[0.0], x]))            # residual return = change in the OU level
    R[-1, 0] -= 0.06
    R[-1, 1] -= 0.06                                                    # stock 1: random-walk residual, same drop
    Rdf = pd.DataFrame(R, index=idx, columns=[f"S{i}" for i in range(N)])
    elig = pd.DataFrame(True, index=idx, columns=Rdf.columns)
    cfg = {"model": {"pca": {"window_days": 252, "factors": 5, "refit_every_days": 5}, "residual": {"window_days": 60}}}
    S, HL = score_panel(Rdf, elig, cfg, log=lambda *a: None)
    last = S.iloc[-1]
    assert last["S0"] < -1.25 and last["S0"] < last["S1"]
    assert HL.iloc[-1]["S0"] < 10                                       # fast reversion: short half-life


def test_scores_identical_when_rerun_later():
    """Scoring only the last few days must reproduce exactly the scores of a full run (live consistency)."""
    rng = np.random.default_rng(11)
    T, N = 330, 50
    idx = pd.bdate_range("2020-01-01", periods=T)
    f = rng.normal(0.0003, 0.01, T)
    R = pd.DataFrame(f[:, None] * rng.uniform(0.6, 1.4, N) + rng.normal(0, 0.01, (T, N)), index=idx, columns=[f"S{i}" for i in range(N)])
    elig = pd.DataFrame(True, index=idx, columns=R.columns)
    cfg = {"model": {"pca": {"window_days": 252, "factors": 5, "refit_every_days": 5}, "residual": {"window_days": 60}}}
    full, _ = score_panel(R, elig, cfg, log=lambda *a: None)
    late, _ = score_panel(R, elig, cfg, start_i=T - 7, log=lambda *a: None)
    late2, _ = score_panel(R.iloc[:-3], elig.iloc[:-3], cfg, start_i=T - 10, log=lambda *a: None)
    np.testing.assert_allclose(late.iloc[-7:].to_numpy(), full.iloc[-7:].to_numpy(), rtol=1e-5, atol=1e-5)
    np.testing.assert_allclose(late2.iloc[-4:].to_numpy(), full.iloc[-7:-3].to_numpy(), rtol=1e-5, atol=1e-5)
