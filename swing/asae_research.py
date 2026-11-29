"""
ASAE stage 1 research (frozen config/asae_v1.json).
  python -m swing.asae_research [--offline] [--synthetic DIR] [--reps N]
Writes $ASAE_OUT (default out/asae): summary.json
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import asae as A
from . import engine as E
from .research import clean, curve_metrics, holm, log, member_mask, portfolio as eq_portfolio, spy_tr, stats_block
from .research2 import spy_trend_curve

ROOT = Path(__file__).resolve().parents[1]
CFG_PATH = ROOT / "config" / "asae_v1.json"
OUT = Path(os.environ.get("ASAE_OUT", ROOT / "out" / "asae"))
PERIODS = ("holdout", "dev", "val", "test")


def clean_px(df):
    df = df[~df.index.duplicated()].dropna(subset=["Open", "High", "Low", "Close"])
    return df if "Dividends" in df else df.assign(Dividends=0.0)


def load(cfg, offline=False, synthetic=None):
    if synthetic:
        px = {p.stem: clean_px(pd.read_pickle(p)) for p in Path(synthetic).glob("*.pkl")}
        return px, {s: None for s in px if s != "SPY"}, {"synthetic": True}
    from . import data as D
    mem = D.membership(refresh=not offline)
    start = cfg["periods"]["holdout"][0]
    stocks = sorted(s for s, iv in mem["intervals"].items() if any((e is None or e >= start) for _, e in iv))
    px = D.prices(sorted(set(stocks) | {"SPY"}), refresh_days=1e9 if offline else 3.0, start=cfg["data"]["start"])
    return {k: clean_px(v) for k, v in px.items()}, {s: mem["intervals"][s] for s in stocks}, {"stocks_considered": len(stocks),
                                                                                              "changes": mem["changes"]}


def panels(px, stocks, cal, cfg):
    U = cfg_universe = {"min_price": 5.0, "min_adv20_usd": 20e6}
    R, O, C, D, EL = {}, {}, {}, {}, {}
    for s in sorted(stocks):
        df = px.get(s)
        if df is None or len(df) < 300:
            continue
        c, dv = df["Close"], df["Dividends"].fillna(0)
        r = (c + dv) / c.shift() - 1
        adv = (c * df["Volume"]).rolling(20, min_periods=20).mean()
        ok = (c >= U["min_price"]) & (adv >= U["min_adv20_usd"])
        mm = member_mask(df.index, stocks.get(s))
        if mm is not None:
            ok &= mm
        R[s], O[s], C[s], D[s], EL[s] = r.reindex(cal), df["Open"].reindex(cal), c.reindex(cal), dv.reindex(cal).fillna(0), ok.reindex(cal).fillna(False)
    mk = lambda d: pd.DataFrame(d, index=cal)  # noqa: E731
    return mk(R), mk(O), mk(C), mk(D), mk(EL).astype(bool)


def control_trades(O, C, D, s, ok, s_close, ts, every=10, off=0):
    """Random-entry control: every `every`-th eligible day, enter at the next open, exit by the same rule."""
    n = len(C)
    cd = np.concatenate([[0.0], np.cumsum(np.nan_to_num(D))])
    out = []
    for t in np.where(ok)[0]:
        if t % every != off or t + 1 >= n or not np.isfinite(O[t + 1]):
            continue
        e, k = t + 1, t + 1
        while k < n:
            if ts and k - e + 1 >= ts:
                out.append((t, e, k, O[e], C[k], cd[k + 1] - cd[e + 1]))
                break
            if np.isfinite(s[k]) and s[k] > -s_close:
                if k + 1 < n and np.isfinite(O[k + 1]):
                    out.append((t, e, k + 1, O[e], O[k + 1], cd[k + 2] - cd[e + 1]))
                break
            k += 1
    return out


def market_neutral(S: pd.DataFrame, R: pd.DataFrame, cfg, delay: int = 2) -> pd.Series:
    """Paper rule, dollar neutral: long state (open s < -1.25, close s > -0.5), short state (open s > 1.25, close s < 0.75).
    Weights decided at the close of t earn the return of t+2 (a full day of execution delay); 5 bps per unit of turnover."""
    Sv = S.to_numpy(float)
    st = np.zeros(Sv.shape[1], np.int8)
    W = np.zeros_like(Sv)
    for t in range(len(Sv)):
        s = Sv[t]
        fin = np.isfinite(s)
        new = np.zeros_like(st)
        new[(st == 1) & fin & ~(s > -0.5)] = 1
        new[(st == -1) & fin & ~(s < 0.75)] = -1
        new[(st == 0) & fin & (s < -1.25)] = 1
        new[(st == 0) & fin & (s > 1.25)] = -1
        st = new
        nl, ns = (st == 1).sum(), (st == -1).sum()
        if nl:
            W[t, st == 1] = 1.0 / nl
        if ns:
            W[t, st == -1] = -1.0 / ns
    Wd = pd.DataFrame(W, index=S.index, columns=S.columns)
    ret = (Wd.shift(delay) * R.fillna(0)).sum(axis=1)
    turn = Wd.diff().abs().sum(axis=1).shift(delay - 1).fillna(0)
    return ret - turn * cfg["portfolios"]["LONG_ONLY"]["costs_bps_per_side"] / 1e4


def series_metrics(r: pd.Series, sl: dict) -> dict:
    out = {}
    for k, (a, b) in sl.items():
        x = r[a:b]
        if len(x) < 30:
            out[k] = {}
            continue
        eq = (1 + x).cumprod()
        yrs = len(x) / 252
        out[k] = {"cagr": float(eq.iloc[-1] ** (1 / yrs) - 1), "vol": float(x.std() * math.sqrt(252)),
                  "sharpe": float(x.mean() / x.std() * math.sqrt(252)) if x.std() > 0 else None,
                  "max_drawdown": float((eq / eq.cummax() - 1).min()), "total_return": float(eq.iloc[-1] - 1),
                  "t_stat": float(x.mean() / x.std() * math.sqrt(len(x))) if x.std() > 0 else None}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--synthetic")
    ap.add_argument("--reps", type=int, default=1000)
    a = ap.parse_args()
    cfg = json.loads(CFG_PATH.read_text())
    t0 = time.time()
    px, stocks, meta = load(cfg, a.offline, a.synthetic)
    spy = px["SPY"]
    cal = spy.index
    R, O, C, D, EL = panels(px, stocks, cal, cfg)
    log(f"panels: {R.shape}, {time.time() - t0:.0f}s")
    S, HL = A.score_panel(R, EL, cfg, log=log)
    log(f"s-scores done, {time.time() - t0:.0f}s; share of eligible stock-days with a valid score {float(S.notna().sum().sum() / max(EL.sum().sum(), 1)):.2f}")
    P = cfg["periods"]
    last = cal[-1]
    sl = {"holdout": tuple(P["holdout"]), "dev": tuple(P["development"]), "val": tuple(P["validation"]), "test": (P["test"][0], str(last.date())),
          "devval": (P["development"][0], P["validation"][1])}
    yrs = {k: (pd.Timestamp(b) - pd.Timestamp(a_)).days / 365.25 for k, (a_, b) in sl.items()}

    def period(dates):
        sd = dates.dt.strftime("%Y-%m-%d")
        return np.select([(sd >= P["holdout"][0]) & (sd <= P["holdout"][1]), (sd >= P["development"][0]) & (sd <= P["development"][1]),
                          (sd >= P["validation"][0]) & (sd <= P["validation"][1]), sd >= P["test"][0]], ["holdout", "dev", "val", "test"], "pre")

    Vs = cfg["variants"]
    variants = [(so, sc, ts) for so, sc, ts in itertools.product(Vs["S_OPEN"], Vs["S_CLOSE"], Vs["TIME_STOP_SESSIONS"])]
    cost = cfg["portfolios"]["LONG_ONLY"]["costs_bps_per_side"] / 1e4
    rows, ctrl = [], []
    Sv, Ov, Cv, Dv, ELv = (x.to_numpy() for x in (S, O, C, D, EL))
    for j, sym in enumerate(S.columns):
        o, c, d, s, ok = Ov[:, j].astype(float), Cv[:, j].astype(float), Dv[:, j].astype(float), Sv[:, j].astype(float), ELv[:, j].astype(bool)
        for so, sc, ts in variants:
            v = f"OPEN{so}|CLOSE{sc}|TS{ts or 'none'}"
            for (t, e, xi, epx, xpx, why, div) in A.long_trades(sym, o, c, d, s, ok, so, sc, ts):
                rows.append((v, sym, t, e, xi if xi is not None else np.nan, epx, xpx, why, div, float(s[t])))
        for sc, ts in {(sc, ts) for _, sc, ts in variants}:
            for (t, e, xi, epx, xpx, div) in control_trades(o, c, d, s, ok, sc, ts, 10, sum(map(ord, sym)) % 10):
                ctrl.append((f"CLOSE{sc}|TS{ts or 'none'}", sym, t, e, xi, epx, xpx, div))
    log(f"trades: {len(rows)} signal trades, {len(ctrl)} control trades, {time.time() - t0:.0f}s")
    tr = pd.DataFrame(rows, columns=["variant", "sym", "sig_i", "entry_i", "exit_i", "entry_px", "exit_px", "reason", "div", "rank"])
    tr["sig_date"], tr["entry_date"] = cal[tr["sig_i"].to_numpy()], cal[tr["entry_i"].to_numpy()]
    tr["closed"] = tr["exit_i"].notna()
    tr["exit_date"] = pd.NaT
    tr.loc[tr["closed"], "exit_date"] = cal[tr.loc[tr["closed"], "exit_i"].astype(int).to_numpy()]
    tr["exit_date"] = pd.to_datetime(tr["exit_date"])
    tr["hold"] = np.where(tr["closed"], tr["exit_i"] - tr["entry_i"] + 1, np.nan)
    tr["etf"], tr["cost"] = False, cost
    tr["net"] = E.net_return(tr["entry_px"], tr["exit_px"], tr["div"], cost)
    tr["net_stressed"] = E.net_return(tr["entry_px"], tr["exit_px"], tr["div"], 2 * cost)
    tr["gross"] = (tr["exit_px"] + tr["div"]) / tr["entry_px"] - 1
    tr["period"] = period(tr["sig_date"])
    iso = tr["entry_date"].dt.isocalendar()
    tr["week"] = iso["year"].astype(int) * 100 + iso["week"].astype(int)
    cb = pd.DataFrame(ctrl, columns=["exitkey", "sym", "sig_i", "entry_i", "exit_i", "entry_px", "exit_px", "div"])
    cb["entry_date"] = cal[cb["entry_i"].to_numpy()]
    cb["hold"] = cb["exit_i"] - cb["entry_i"] + 1
    cb["net"] = E.net_return(cb["entry_px"], cb["exit_px"], cb["div"], cost)
    cb["gross"] = (cb["exit_px"] + cb["div"]) / cb["entry_px"] - 1
    cb["week"] = cb["entry_date"].dt.isocalendar()["year"].astype(int) * 100 + cb["entry_date"].dt.isocalendar()["week"].astype(int)
    dbar = (cb.groupby("exitkey")["gross"].sum() / cb.groupby("exitkey")["hold"].sum()).to_dict()

    def agg(keys):
        return cb.groupby(keys).agg(c_mean=("net", "mean"), c_win=("net", lambda x: float((x > 0).mean())), c_gross=("gross", "mean"),
                                    c_hold=("hold", "mean")).reset_index()
    tr["exitkey"] = tr["variant"].str.split("|", n=1).str[1]
    tr = tr.merge(agg(["exitkey", "entry_date"]), on=["exitkey", "entry_date"], how="left")
    miss = tr["c_gross"].isna()
    if miss.any():
        fill = tr.loc[miss, ["exitkey", "week"]].merge(agg(["exitkey", "week"]), on=["exitkey", "week"], how="left")
        for col in ("c_mean", "c_win", "c_gross", "c_hold"):
            tr.loc[miss, col] = fill[col].to_numpy()
    tr["excess"] = tr["gross"] - tr["c_gross"] - tr["exitkey"].map(dbar) * (tr["hold"] - tr["c_hold"])
    tr = tr[tr["period"] != "pre"]

    V = {}
    for v, t in tr.groupby("variant"):
        st = {p: stats_block(t[t["period"] == p], yrs[p], a.reps) for p in PERIODS}
        st["devval"] = stats_block(t[t["period"].isin(["dev", "val"])], yrs["devval"], a.reps)
        V[v] = {"variant": v, **st}
    adj = holm({v: V[v]["dev"].get("p_excess_gt0", 1.0) if V[v]["dev"].get("n") else 1.0 for v in V})
    for v in V:
        V[v]["p_dev_holm"] = adj[v]
    log(f"statistics done, {time.time() - t0:.0f}s")

    pcal = cal[cal >= P["holdout"][0]]
    closes = C.reindex(pcal).ffill()
    pcfg = {"portfolio": {"capital": 100000, "max_positions": cfg["portfolios"]["LONG_ONLY"]["max_positions"]}}
    spyc = spy_tr(spy, pcal)
    healthy = spy["Close"] > E.sma(spy["Close"], 200)
    trend = spy_trend_curve(spy, pcal, healthy)
    bench = {"SPY": series_metrics(spyc.pct_change().fillna(0), sl), "SPY_TREND": series_metrics(trend.pct_change().fillna(0), sl)}
    curves, daily, active = {}, {}, {}
    spy_r = spyc.pct_change().fillna(0)
    for v in V:
        pf = eq_portfolio(tr[tr["variant"] == v], closes, pcal, pcfg, "pullback")
        e = pf["equity"]
        daily[v] = e.pct_change().fillna(0)
        active[v] = daily[v] - spy_r * pf["invested"].shift(1).fillna(0)     # return beyond the market exposure actually held
        V[v]["portfolio"] = {**series_metrics(daily[v], sl), "active": series_metrics(active[v], sl), "taken": pf["taken"], "skipped_full": pf["skipped_full"], "skipped_held": pf["skipped_held"],
                             "avg_invested": float(pf["invested"].mean())}
        curves[v] = e
    mn = market_neutral(S.reindex(pcal), R.reindex(pcal), cfg)
    mn_m = series_metrics(mn, sl)
    # DIAGNOSTIC ONLY (added after the first real run; not used for any selection): the same rule executed at the
    # signal close (delay 1), as in the paper. Shows whether the signal exists but needs same-close execution.
    mn_close = series_metrics(market_neutral(S.reindex(pcal), R.reindex(pcal), cfg, delay=1), sl)
    log(f"portfolios done, {time.time() - t0:.0f}s; market-neutral devval Sharpe {mn_m['devval'].get('sharpe')} test {mn_m['test'].get('sharpe')}")

    def elig(x):
        d, va, p = x["dev"], x["val"], x["portfolio"]
        return (d.get("n", 0) >= 200 and va.get("n", 0) >= 80 and x["p_dev_holm"] < 0.05 and va.get("excess_mean", -1) > 0
                and (p["devval"].get("max_drawdown") or -1) >= -0.25)
    E_ = [x for x in V.values() if elig(x)]
    rec = max(E_, key=lambda x: x["portfolio"]["devval"].get("sharpe") or -9) if E_ else None
    best = rec or max(V.values(), key=lambda x: x["portfolio"]["devval"].get("sharpe") or -9)
    # Deflated Sharpe on ACTIVE returns (beyond the market exposure held): a long-only book earns market drift even with no skill
    srs = [active[v][sl["devval"][0]:sl["devval"][1]].mean() / active[v][sl["devval"][0]:sl["devval"][1]].std() for v in V]
    x = active[best["variant"]][sl["devval"][0]:sl["devval"][1]]
    dsr = A.deflated_sharpe(float(x.mean() / x.std()), [float(s_) for s_ in srs], len(x), float(x.skew()), float(x.kurt() + 3))
    xt = active[best["variant"]][sl["test"][0]:sl["test"][1]]
    dsr_test = A.deflated_sharpe(float(xt.mean() / xt.std()), [float(s_) for s_ in srs], len(xt), float(xt.skew()), float(xt.kurt() + 3))
    step = max(1, len(pcal) // 900)
    curve_out = {"SPY": [[str(d.date()), round(float(v), 2)] for d, v in spyc.iloc[::step].items()],
                 "SPY_TREND": [[str(d.date()), round(float(v), 2)] for d, v in trend.iloc[::step].items()],
                 "MARKET_NEUTRAL": [[str(d.date()), round(float(v), 2)] for d, v in ((1 + mn).cumprod() * 100000).iloc[::step].items()],
                 best["variant"]: [[str(d.date()), round(float(v), 2)] for d, v in curves[best["variant"]].iloc[::step].items()]}
    try:
        commit = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        commit = os.environ.get("GITHUB_SHA", "")[:7]
    out = {"status": "ok", "model": "ASAE stage 1", "generated": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
           "config_version": cfg["version"], "config_sha256_16": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest()[:16], "code_commit": commit,
           "synthetic": bool(a.synthetic), "periods": {k: list(v) for k, v in sl.items()}, "n_variants": len(V),
           "recommended": rec["variant"] if rec else None, "best_devval": best["variant"], "eligible": [x["variant"] for x in E_],
           "deflated_sharpe_devval": dsr, "deflated_sharpe_test": dsr_test, "market_neutral": mn_m,
           "diagnostic_market_neutral_close_execution": mn_close, "benchmarks": bench,
           "variants": list(V.values()), "curves": curve_out,
           "coverage": {**meta, "stocks_with_prices": int(R.shape[1]), "score_coverage": float(S.notna().sum().sum() / max(EL.sum().sum(), 1))},
           "runtime_s": round(time.time() - t0)}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(clean(out)))
    b = V[best["variant"]]
    log(f"RECOMMENDED {out['recommended']} | best dev+val {best['variant']}: test n {b['test'].get('n')} win {b['test'].get('win_rate')} "
        f"mean {b['test'].get('mean')} excess {b['test'].get('excess_mean')} | port test {b['portfolio']['test']} | holdout {b['portfolio']['holdout']}")
    log(f"DSR(active) devval {dsr} | test {dsr_test} | MN devval sharpe {mn_m['devval'].get('sharpe')} test {mn_m['test'].get('sharpe')} | SPY test {bench['SPY']['test']}")


if __name__ == "__main__":
    main()
