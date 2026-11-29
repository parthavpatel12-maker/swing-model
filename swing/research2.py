"""
Swing Model v2 research (frozen config/swing_v2.json).
  python -m swing.research2 [--offline] [--synthetic DIR] [--reps N]
Writes $SWING_OUT2 (default out/research_v2): summary.json, trades_lenses.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

from . import engine as E
from .research import clean, curve_metrics, log, member_mask, spy_tr
from .stats import block_bootstrap, holm, outcome_stats, wilson

ROOT = Path(__file__).resolve().parents[1]
CFG_PATH = ROOT / "config" / "swing_v2.json"
OUT = Path(os.environ.get("SWING_OUT2", ROOT / "out" / "research_v2"))
PERIODS = ("holdout", "dev", "val", "test")


# ------------------------------------------------------------------ inputs
def load_inputs(cfg, offline=False, synthetic=None):
    etfs = cfg["universe"]["etfs"]
    if synthetic:
        px = {p.stem: pd.read_pickle(p) for p in Path(synthetic).glob("*.pkl")}
        return px, {s: None for s in px if s not in etfs}, etfs, {"synthetic": True}, {}
    from . import data as D
    mem = D.membership(refresh=not offline)
    start = cfg["periods"]["holdout"][0]
    stocks = sorted(s for s, iv in mem["intervals"].items() if any((e is None or e >= start) for _, e in iv))
    px = D.prices(sorted(set(stocks) | set(etfs)), refresh_days=1e9 if offline else 3.0, start=cfg["data"]["start"])
    sectors = {s: v.get("sector") for s, v in mem["current"].items()}
    return px, {s: mem["intervals"][s] for s in stocks}, etfs, {"changes": mem["changes"], "earliest_change": mem["earliest_change"],
                                                               "stocks_considered": len(stocks)}, sectors


def clean_px(df):
    df = df[~df.index.duplicated()].dropna(subset=["Open", "High", "Low", "Close"])
    return df if "Dividends" in df else df.assign(Dividends=0.0)


def strength_rank(cfg, px, stocks, etfs, cal) -> pd.DataFrame:
    """Percentile of 6-month strength among all tickers eligible that day (member, liquid, 200-day history)."""
    U = cfg["universe"]
    cols = {}
    for sym in sorted(set(stocks) | (set(etfs) & set(px))):
        df = px.get(sym)
        if df is None or len(df) < 260:
            continue
        df = clean_px(df)
        c = df["Close"]
        st = c.shift(5) / c.shift(126) - 1
        adv = (c * df["Volume"]).rolling(20, min_periods=20).mean()
        ok = (c >= U["min_price"]) & ((adv >= U["min_adv20_usd"]) | (sym in etfs)) & c.rolling(200, min_periods=200).mean().notna()
        if sym not in etfs:
            mm = member_mask(df.index, stocks.get(sym))
            if mm is not None:
                ok &= mm
        cols[sym] = st.where(ok).reindex(cal)
    panel = pd.DataFrame(cols, index=cal)
    return panel.rank(axis=1, pct=True)


_G = {}


def _work(sym):
    cfg, px, stocks, etfs, healthy, rs = _G["cfg"], _G["px"], _G["stocks"], _G["etfs"], _G["healthy"], _G["rs"]
    df = px.get(sym)
    if df is None or len(df) < 260:
        return [], []
    df = clean_px(df)
    x = E.indicators2(df)
    rsp = rs[sym].reindex(df.index) if sym in rs else pd.Series(np.nan, index=df.index)
    sig = E.entry_signals2(df, x, healthy, rsp)
    is_etf = sym in etfs
    mm = None if is_etf else member_mask(df.index, stocks.get(sym))
    idx = df.index
    rows = [(v, s, is_etf, t, e, xi if xi is not None else np.nan, idx[t], idx[e], idx[xi] if xi is not None else pd.NaT,
             epx, xpx, why, div, rk, (xi - e + 1) if xi is not None else np.nan, tp, sl0)
            for (v, s, t, e, xi, epx, xpx, why, div, rk, tp, sl0, _sl) in E.ticker_trades2(sym, df, x, sig, mm, is_etf, cfg, rsp.to_numpy(float))]
    base = [(ex, s, is_etf, idx[e], idx[t], xpx, epx, div, why, xi is not None, (xi - e + 1) if xi is not None else np.nan)
            for (ex, s, t, e, xi, epx, xpx, why, div) in E.baseline_trades(sym, df, x, mm, is_etf, cfg, exits=E.EXITS2)]
    return rows, base


def _period(cfg, dates: pd.Series) -> np.ndarray:
    P = cfg["periods"]
    sd = dates.dt.strftime("%Y-%m-%d")
    return np.select([(sd >= P["holdout"][0]) & (sd <= P["holdout"][1]), (sd >= P["development"][0]) & (sd <= P["development"][1]),
                      (sd >= P["validation"][0]) & (sd <= P["validation"][1]), sd >= P["test"][0]], ["holdout", "dev", "val", "test"], "pre")


def _costs(tr, cfg):
    k = cfg["execution"]["costs_bps_per_side"]
    c = np.where(tr["etf"], k["etf"], k["stock"]) / 1e4
    tr["cost"] = c
    tr["net"] = E.net_return(tr["entry_px"], tr["exit_px"], tr["div"], c)
    tr["net_stressed"] = E.net_return(tr["entry_px"], tr["exit_px"], tr["div"], c * k["stressed_multiplier"])
    tr["gross"] = (tr["exit_px"] + tr["div"]) / tr["entry_px"] - 1
    tr["period"] = _period(cfg, tr["sig_date"])
    return tr


def build(cfg, px, stocks, etfs):
    from multiprocessing import get_context
    spy = clean_px(px["SPY"])
    healthy = spy["Close"] > E.sma(spy["Close"], 200)
    cal = spy.index
    t0 = time.time()
    rs = strength_rank(cfg, px, stocks, etfs, cal)
    log(f"strength ranks: {rs.shape}, {time.time() - t0:.0f}s")
    _G.update(cfg=cfg, px=px, stocks=stocks, etfs=etfs, healthy=healthy, rs=rs)
    syms = sorted(set(stocks) | (set(etfs) & set(px)))
    rows, base = [], []
    with get_context("fork").Pool(max(1, os.cpu_count() or 1)) as pool:
        for i, (r, b) in enumerate(pool.imap_unordered(_work, syms, chunksize=4)):
            rows += r
            base += b
            if i % 100 == 0:
                log(f"trades: {i}/{len(syms)} tickers, {len(rows)} signal-trades, {len(base)} control trades, {time.time() - t0:.0f}s")
    tr = pd.DataFrame(rows, columns=["variant", "sym", "etf", "sig_i", "entry_i", "exit_i", "sig_date", "entry_date", "exit_date", "entry_px",
                                     "exit_px", "reason", "div", "rank", "hold", "tp", "stop0"])
    tr = _costs(tr, cfg)
    risk = tr["entry_px"] - tr["stop0"]
    tr["R"] = (tr["exit_px"] * (1 - tr["cost"]) + tr["div"] - tr["entry_px"] * (1 + tr["cost"])) / risk
    iso = tr["entry_date"].dt.isocalendar()
    tr["week"] = iso["year"].astype(int) * 100 + iso["week"].astype(int)
    tr["closed"] = tr["exit_i"].notna()
    bs = pd.DataFrame(base, columns=["exit", "sym", "etf", "entry_date", "sig_date", "exit_px", "entry_px", "div", "reason", "closed", "hold"])
    bs = _costs(bs[bs["closed"]].copy(), cfg)
    # matched control (same method as v1): same exit, same entry day; holding-time drift correction
    dbar = (bs.groupby("exit")["gross"].sum() / bs.groupby("exit")["hold"].sum()).to_dict()
    bs["week"] = bs["entry_date"].dt.isocalendar()["year"].astype(int) * 100 + bs["entry_date"].dt.isocalendar()["week"].astype(int)

    def agg(keys):
        return bs.groupby(keys).agg(c_mean=("net", "mean"), c_win=("net", lambda s: float((s > 0).mean())), c_gross=("gross", "mean"),
                                    c_hold=("hold", "mean")).reset_index()
    day, wk = agg(["exit", "entry_date"]), agg(["exit", "week"])
    tr["exit"] = tr["variant"].str.split("|").str[2]
    tr = tr.merge(day, on=["exit", "entry_date"], how="left")
    miss = tr["c_gross"].isna()
    if miss.any():
        fill = tr.loc[miss, ["exit", "week"]].merge(wk, on=["exit", "week"], how="left")
        for c in ("c_mean", "c_win", "c_gross", "c_hold"):
            tr.loc[miss, c] = fill[c].to_numpy()
    tr["excess"] = tr["gross"] - tr["c_gross"] - tr["exit"].map(dbar) * (tr["hold"] - tr["c_hold"])
    return tr, bs, healthy, rs


# ------------------------------------------------------------------ statistics
def stats(t: pd.DataFrame, years: float, reps: int) -> dict:
    t = t[t["closed"]]
    o = outcome_stats(t["net"].to_numpy())
    if not o.get("n"):
        return {"n": 0}
    R = t["R"].to_numpy()
    _, _, bs = block_bootstrap(t["net"].to_numpy(), t["week"].to_numpy(), np.mean, 4, reps)
    out = {**o, "per_year": o["n"] / years if years else None, "win_wilson": list(wilson(o["wins"], o["n"])),
           "mean_stressed": float(t["net_stressed"].mean()), "avg_hold": float(t["hold"].mean()),
           "mean_R": float(R.mean()), "median_R": float(np.median(R)), "avg_win_R": float(R[R > 0].mean()) if (R > 0).any() else 0.0,
           "avg_loss_R": float(-R[R <= 0].mean()) if (R <= 0).any() else 0.0, "worst_R": float(R.min()),
           "target_rate": float((t["reason"] == "target").mean()), "stop_rate": float((t["reason"] == "stop").mean()),
           "reasons": t["reason"].value_counts(normalize=True).round(4).to_dict(), "etf_share": float(t["etf"].mean())}
    gw, gl = t.loc[t["net"] > 0, "net"].sum(), -t.loc[t["net"] <= 0, "net"].sum()
    out["profit_factor"] = float(gw / gl) if gl > 0 else None
    sd = float(np.std(bs, ddof=1)) if len(bs) > 2 else float("nan")
    out["p_mean_gt0"] = float(norm.sf(o["mean"] / sd)) if sd and sd > 0 else 1.0
    ex = t["excess"].dropna()
    if len(ex) > 10:
        elo, ehi, ebs = block_bootstrap(ex.to_numpy(), t.loc[ex.index, "week"].to_numpy(), np.mean, 4, reps)
        em, se = float(ex.mean()), float(np.std(ebs, ddof=1))
        out.update({"excess_mean": em, "excess_ci": [elo, ehi], "excess_se": se, "p_excess_gt0": float(norm.sf(em / se)) if se > 0 else 1.0,
                    "control_win_rate": float(t["c_win"].mean()), "control_mean": float(t["c_mean"].mean())})
    return out


# ------------------------------------------------------------------ portfolio
def portfolio(sig: pd.DataFrame, closes: np.ndarray, col: dict, cal: pd.DatetimeIndex, spy_ret: np.ndarray, healthy_prev: np.ndarray,  # health at each close
              cfg: dict, park: bool) -> dict:
    """Risk-sized paper portfolio. Positions: shares = risk% x equity / (entry - stop), capped at 20% of equity and available cash.
    Idle money optionally parked in SPY while the market was healthy at the prior close."""
    Pf = cfg["portfolio"]
    risk, mx, cap_w, park_cost = Pf["risk_per_trade"], Pf["max_positions"], 0.20, 0.0005
    s = sig.sort_values(["entry_date", "rank"], ascending=[True, False])
    di = {d: i for i, d in enumerate(cal)}
    by_day = {}
    for r in s.itertuples(index=False):
        i = di.get(r.entry_date)
        if i is not None:
            by_day.setdefault(i, []).append(r)
    exits_by_day = {}
    pos = {}
    cash, prev_eq = float(Pf["capital"]), float(Pf["capital"])
    parked = 0.0                      # part of cash invested in SPY
    eq, inv, prk = np.empty(len(cal)), np.empty(len(cal)), np.empty(len(cal))
    taken = skip_full = skip_held = skip_cash = 0
    taken_R, taken_rf, realized, park_pnl = [], [], 0.0, 0.0
    for i, d in enumerate(cal):
        if park and parked > 0:      # yesterday's parked money earns today's SPY return
            gain = parked * spy_ret[i]
            parked += gain
            cash += gain
            park_pnl += gain
        for r in by_day.get(i, ()):
            if r.sym in pos:
                skip_held += 1
                continue
            if len(pos) >= mx:
                skip_full += 1
                continue
            per_share = r.entry_px - r.stop0
            sh = risk * prev_eq / per_share
            val = sh * r.entry_px * (1 + r.cost)
            val = min(val, cap_w * prev_eq, cash)
            if val <= 1:
                skip_cash += 1
                continue
            sh = val / (r.entry_px * (1 + r.cost))
            cash -= val
            parked = min(parked, cash) if park else 0.0
            xi = di.get(r.exit_date) if isinstance(r.exit_date, pd.Timestamp) and not pd.isna(r.exit_date) else None
            pos[r.sym] = {"sh": sh, "exit_px": r.exit_px, "div": r.div, "cost": r.cost, "c": col[r.sym], "basis": val,
                          "R": float(r.R) if hasattr(r, "R") and r.R == r.R else None, "risk_frac": sh * per_share / prev_eq}
            taken_R.append(pos[r.sym]["R"])
            taken_rf.append(pos[r.sym]["risk_frac"])
            if xi is not None:
                exits_by_day.setdefault(xi, []).append(r.sym)
            taken += 1
        for sym in exits_by_day.pop(i, ()):
            p = pos.pop(sym, None)
            if p is not None:
                proceeds = p["sh"] * (p["exit_px"] * (1 - p["cost"]) + p["div"])
                realized += proceeds - p["basis"]
                cash += proceeds
        if park:
            target = cash if healthy_prev[i] else 0.0      # market health at today's close decides tomorrow's parking
            cash -= abs(target - parked) * park_cost
            park_pnl -= abs(target - parked) * park_cost
            parked = max(0.0, min(target, cash))
        mv = sum(p["sh"] * closes[i, p["c"]] for p in pos.values())
        prev_eq = cash + mv
        eq[i], inv[i], prk[i] = prev_eq, mv / prev_eq if prev_eq > 0 else 0, parked / prev_eq if prev_eq > 0 else 0
    return {"equity": pd.Series(eq, index=cal), "invested": pd.Series(inv, index=cal), "parked": pd.Series(prk, index=cal),
            "taken": taken, "skipped_full": skip_full, "skipped_held": skip_held, "skipped_cash": skip_cash,
            "check": {"taken_mean_R": float(np.nanmean([x for x in taken_R if x is not None])) if taken_R else None,
                      "taken_win": float(np.mean([x > 0 for x in taken_R if x is not None])) if taken_R else None,
                      "avg_risk_frac": float(np.mean(taken_rf)) if taken_rf else None,
                      "realized_pnl": realized, "park_pnl": park_pnl,
                      "open_mtm": float(sum(p["sh"] * closes[len(cal) - 1, p["c"]] - p["basis"] for p in pos.values())),
                      "equity_change": float(eq[-1] - Pf["capital"])}}


def spy_trend_curve(spy: pd.DataFrame, cal, healthy: pd.Series, cost=0.0005) -> pd.Series:
    c = spy["Close"].reindex(cal).ffill()
    dv = spy["Dividends"].reindex(cal).fillna(0) if "Dividends" in spy else 0
    r = ((c + dv) / c.shift() - 1).fillna(0)
    pos = healthy.reindex(cal).fillna(False).astype(float).shift(1).fillna(0)
    sw = pos.diff().abs().fillna(0)
    return (1 + r * pos - sw * cost).cumprod() * 100000


def metrics_by_period(e: pd.Series, inv: pd.Series | None, sl: dict, park: pd.Series | None = None) -> dict:
    out = {}
    for k, (a, b) in sl.items():
        m = curve_metrics(e[a:b], inv[a:b] if inv is not None else None)
        if m and m.get("max_drawdown"):
            m["mar"] = m["cagr"] / abs(m["max_drawdown"]) if m.get("cagr") is not None and m["max_drawdown"] < 0 else None
        if park is not None and m:
            m["avg_parked"] = float(park[a:b].mean())
        out[k] = m
    return out


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--synthetic")
    ap.add_argument("--reps", type=int, default=1000)
    a = ap.parse_args()
    cfg = json.loads(CFG_PATH.read_text())
    px, stocks, etfs, meta, sectors = load_inputs(cfg, a.offline, a.synthetic)
    log(f"inputs: {len(px)} price series")
    tr, bs, healthy, rs = build(cfg, px, stocks, etfs)
    tr = tr[tr["period"] != "pre"]
    log(f"signal-trades: {len(tr)}")
    P = cfg["periods"]
    spy = clean_px(px["SPY"])
    last = spy.index[-1]
    sl = {"holdout": tuple(P["holdout"]), "dev": tuple(P["development"]), "val": tuple(P["validation"]), "test": (P["test"][0], str(last.date())),
          "devval": (P["development"][0], P["validation"][1])}
    yrs = {k: (pd.Timestamp(b) - pd.Timestamp(a_)).days / 365.25 for k, (a_, b) in sl.items()}
    one = E.one_per_ticker(tr)
    V = {}
    for v, t in one.groupby("variant"):
        st = {p: stats(t[t["period"] == p], yrs[p], a.reps) for p in PERIODS}
        st["devval"] = stats(t[t["period"].isin(["dev", "val"])], yrs["devval"], a.reps)
        en, ld, ex = v.split("|")
        V[v] = {"variant": v, "entry": en, "leader": ld, "exit": ex, **st, "open_trades": int((~t["closed"]).sum())}
    adj = holm({v: V[v]["dev"].get("p_excess_gt0", 1.0) if V[v]["dev"].get("n") else 1.0 for v in V})
    for v in V:
        V[v]["p_dev_holm"] = adj[v]
    log("statistics done")

    cal = spy.index[spy.index >= P["holdout"][0]]
    syms = sorted(tr["sym"].unique())
    closes_df = pd.DataFrame({s: clean_px(px[s])["Close"].reindex(cal).ffill() for s in syms}, index=cal)
    closes, col = closes_df.to_numpy(), {s: j for j, s in enumerate(closes_df.columns)}
    spyc = spy_tr(spy, cal)
    spy_ret = spyc.pct_change().fillna(0).to_numpy()
    hp = healthy.reindex(cal).fillna(False).to_numpy()
    trend = spy_trend_curve(spy, cal, healthy)
    bench = {"SPY": metrics_by_period(spyc, None, sl), "SPY_TREND": metrics_by_period(trend, None, sl)}
    curves = {}
    for v in V:
        pf = portfolio(tr[tr["variant"] == v], closes, col, cal, spy_ret, hp, cfg, park=False)
        V[v]["portfolio"] = {"CASH": {**metrics_by_period(pf["equity"], pf["invested"], sl), "taken": pf["taken"], "skipped_full": pf["skipped_full"],
                                      "skipped_held": pf["skipped_held"], "skipped_cash": pf["skipped_cash"], "check": pf["check"]}}
        curves[(v, "CASH")] = pf["equity"]
        pf2 = portfolio(tr[tr["variant"] == v], closes, col, cal, spy_ret, hp, cfg, park=True)
        V[v]["portfolio"]["SPY_HEALTHY"] = {**metrics_by_period(pf2["equity"], pf2["invested"], sl, pf2["parked"]), "taken": pf2["taken"], "check": pf2["check"]}
        curves[(v, "SPY_HEALTHY")] = pf2["equity"]
    log("portfolios done")
    for v in list(V)[:6]:
        ck = V[v]["portfolio"]["CASH"]["check"]
        log(f"check {v:22s} taken meanR {ck['taken_mean_R']} win {ck['taken_win']} risk/trade {ck['avg_risk_frac']} | realized {ck['realized_pnl']:.0f} "
            f"+ open {ck['open_mtm']:.0f} = {ck['realized_pnl'] + ck['open_mtm']:.0f} vs equity change {ck['equity_change']:.0f}")

    def eligible(x):
        d, va = x["dev"], x["val"]
        pdv = x["portfolio"]["CASH"]["devval"]
        return (d.get("n", 0) >= 200 and va.get("n", 0) >= 80 and x["p_dev_holm"] < 0.05 and va.get("excess_mean", -1) > 0
                and va.get("mean_R", -1) > 0 and pdv.get("max_drawdown", -1) >= -0.25)
    elig = [x for x in V.values() if eligible(x)]
    best_mode = lambda x: max(x["portfolio"], key=lambda m: x["portfolio"][m]["devval"].get("sharpe") or -9)  # noqa: E731
    lenses = {}
    if elig:
        rec = max(elig, key=lambda x: x["portfolio"]["CASH"]["devval"].get("sharpe") or -9)
        hi = max(elig, key=lambda x: max(x["portfolio"][m]["devval"].get("cagr") or -9 for m in x["portfolio"]))
        lo = max(elig, key=lambda x: x["portfolio"]["CASH"]["devval"].get("max_drawdown") or -9)
        lenses = {"RECOMMENDED": {"variant": rec["variant"], "mode": best_mode(rec)},
                  "HIGHEST_RETURN": {"variant": hi["variant"], "mode": max(hi["portfolio"], key=lambda m: hi["portfolio"][m]["devval"].get("cagr") or -9)},
                  "LOWEST_RISK": {"variant": lo["variant"], "mode": "CASH"}}
    wl = max(V.values(), key=lambda x: x["portfolio"]["CASH"]["devval"].get("sharpe") or -9)
    watchlist = None if lenses else {"variant": wl["variant"], "mode": "CASH",
                                     "why": "No variant passed; this one had the highest 2006-2020 portfolio Sharpe. It FAILED the tests. Paper trading only."}
    log(f"eligible: {[x['variant'] for x in elig]}")
    log(f"lenses: {lenses}")

    by_year, curve_out, lens_trades = {}, {}, []
    for lab, L in (lenses or ({"WATCHLIST": watchlist} if watchlist else {})).items():
        v, m = L["variant"], L["mode"]
        t = one[(one["variant"] == v) & one["closed"]]
        by_year[v] = {int(y): {"n": int(len(g)), "win_rate": float((g["net"] > 0).mean()), "mean": float(g["net"].mean()), "mean_R": float(g["R"].mean())}
                      for y, g in t.groupby(t["sig_date"].dt.year)}
        e = curves[(v, m)]
        step = max(1, len(e) // 900)
        curve_out[f"{v}|{m}"] = [[str(d.date()), round(float(x), 2)] for d, x in e.iloc[::step].items()]
        tt = t[t["period"] == "test"].sort_values("entry_date").tail(300)
        lens_trades += [[v, r.sym, str(r.sig_date.date()), str(r.entry_date.date()), str(r.exit_date.date()), round(r.entry_px, 4), round(r.stop0, 4),
                         round(r.exit_px, 4), r.reason, int(r.hold), round(float(r.net), 5), round(float(r.R), 3)] for r in tt.itertuples()]
    step = max(1, len(spyc) // 900)
    curve_out["SPY"] = [[str(d.date()), round(float(x), 2)] for d, x in spyc.iloc[::step].items()]
    curve_out["SPY_TREND"] = [[str(d.date()), round(float(x), 2)] for d, x in trend.iloc[::step].items()]
    try:
        commit = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        commit = os.environ.get("GITHUB_SHA", "")[:7]
    missing = sorted(s for s in stocks if s not in px)
    out = {"status": "ok", "model": "v2", "generated": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "config_version": cfg["version"],
           "config_sha256_16": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest()[:16], "code_commit": commit, "synthetic": bool(a.synthetic),
           "periods": {k: list(v) for k, v in sl.items()}, "n_variants": len(V), "lenses": lenses, "watchlist": watchlist, "eligible": [x["variant"] for x in elig],
           "variants": list(V.values()), "benchmarks": bench, "by_year": by_year, "curves": curve_out,
           "coverage": {**meta, "price_series": len(px), "stocks_missing_prices": len(missing), "missing_sample": missing[:200],
                        "signal_trades": int(len(tr)), "one_per_ticker_trades": int(len(one))}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(clean(out)))
    (OUT / "trades_lenses.json").write_text(json.dumps(clean({"cols": ["variant", "sym", "signal", "entry", "exit", "entry_px", "stop", "exit_px",
                                                                      "reason", "hold", "net", "R"], "rows": lens_trades})))
    for lab, L in lenses.items():
        x, m = V[L["variant"]], L["mode"]
        pt, b1, b2 = x["portfolio"][m]["test"], bench["SPY"]["test"], bench["SPY_TREND"]["test"]
        ph = x["portfolio"][m]["holdout"]
        log(f"{lab:14s} {L['variant']:24s} {m:11s} TEST n {x['test'].get('n')} win {x['test'].get('win_rate', 0):.3f} meanR {x['test'].get('mean_R', 0):+.3f} "
            f"exc {x['test'].get('excess_mean', 0) * 100:+.3f}% | port test cagr {pt.get('cagr')} dd {pt.get('max_drawdown')} sh {pt.get('sharpe')} "
            f"| SPY {b1.get('cagr')} dd {b1.get('max_drawdown')} | TREND {b2.get('cagr')} dd {b2.get('max_drawdown')} | HOLDOUT cagr {ph.get('cagr')} dd {ph.get('max_drawdown')}")


if __name__ == "__main__":
    main()
