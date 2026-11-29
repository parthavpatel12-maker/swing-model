"""
Swing model research run (frozen config/swing_v1.json).
  python -m swing.research [--offline] [--synthetic DIR]
Writes $SWING_OUT (default out/research): summary.json, trades_lenses.json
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
from .stats import block_bootstrap, holm, max_drawdown, outcome_stats, wilson

ROOT = Path(__file__).resolve().parents[1]
CFG_PATH = ROOT / "config" / "swing_v1.json"
OUT = Path(os.environ.get("SWING_OUT", ROOT / "out" / "research"))


def clean(o):
    """JSON-safe: NaN/inf -> None, numpy scalars -> Python, timestamps -> ISO strings."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return float(o) if math.isfinite(o) else None
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.isoformat()
    return o


def log(*a):
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}]", *a, flush=True)


# ------------------------------------------------------------------ inputs
def load_inputs(cfg, offline=False, synthetic: str | None = None):
    etfs = cfg["universe"]["etfs"]
    if synthetic:
        px = {p.stem: pd.read_pickle(p) for p in Path(synthetic).glob("*.pkl")}
        mem = None
        stocks = [t for t in px if t not in etfs]
        return px, {s: None for s in stocks}, etfs, {"synthetic": True}
    from . import data as D
    mem = D.membership(refresh=not offline)
    start = cfg["periods"]["development"][0]
    stocks = sorted(s for s, iv in mem["intervals"].items() if any((e is None or e >= start) for _, e in iv))
    px = D.prices(sorted(set(stocks) | set(etfs)), refresh_days=1e9 if offline else 3.0)
    return px, {s: mem["intervals"][s] for s in stocks}, etfs, {"changes": mem["changes"], "earliest_change": mem["earliest_change"],
                                                               "stocks_considered": len(stocks)}


def member_mask(index: pd.DatetimeIndex, intervals) -> np.ndarray | None:
    if intervals is None:
        return None
    d = index.strftime("%Y-%m-%d").to_numpy()
    m = np.zeros(len(d), bool)
    for s, e in intervals:
        m |= ((d >= s) if s else True) & ((d < e) if e else True)
    return m


_G = {}


def _work(sym):
    cfg, px, stocks, etfs, market_ok = _G["cfg"], _G["px"], _G["stocks"], _G["etfs"], _G["market_ok"]
    df = px.get(sym)
    if df is None or len(df) < 260:
        return [], []
    df = df[~df.index.duplicated()].dropna(subset=["Open", "High", "Low", "Close"])
    if "Dividends" not in df:
        df = df.assign(Dividends=0.0)
    x = E.indicators(df)
    sig = E.entry_signals(df, x, market_ok)
    is_etf = sym in etfs
    mm = None if is_etf else member_mask(df.index, stocks.get(sym))
    idx = df.index
    rows = [(v, s, is_etf, t, e, xi if xi is not None else np.nan, idx[t], idx[e], idx[xi] if xi is not None else pd.NaT,
             epx, xpx, why, div, rk, (xi - e + 1) if xi is not None else np.nan)
            for (v, s, t, e, xi, epx, xpx, why, div, rk, tp, sl) in E.ticker_trades(sym, df, x, sig, mm, is_etf, cfg)]
    base = [(ex, s, is_etf, idx[e], idx[t], xpx, epx, div, why, xi is not None, (xi - e + 1) if xi is not None else np.nan)
            for (ex, s, t, e, xi, epx, xpx, why, div) in E.baseline_trades(sym, df, x, mm, is_etf, cfg)]
    return rows, base


def _finish(tr, cfg, date_col="sig_date"):
    c = np.where(tr["etf"], cfg["execution"]["costs_bps_per_side"]["etf"], cfg["execution"]["costs_bps_per_side"]["stock"]) / 1e4
    tr["cost"] = c
    tr["net"] = E.net_return(tr["entry_px"], tr["exit_px"], tr["div"], c)
    tr["net_stressed"] = E.net_return(tr["entry_px"], tr["exit_px"], tr["div"], c * cfg["execution"]["costs_bps_per_side"]["stressed_multiplier"])
    P = cfg["periods"]
    sd = tr[date_col].dt.strftime("%Y-%m-%d")
    tr["period"] = np.select([(sd >= P["development"][0]) & (sd <= P["development"][1]), (sd >= P["validation"][0]) & (sd <= P["validation"][1]),
                              sd >= P["test"][0]], ["dev", "val", "test"], "pre")
    tr["month"] = tr["entry_date"].dt.year * 100 + tr["entry_date"].dt.month
    return tr


def build_trades(cfg, px, stocks, etfs):
    from multiprocessing import get_context
    spy = px["SPY"]
    market_ok = spy["Close"] > E.sma(spy["Close"], 200)
    _G.update(cfg=cfg, px=px, stocks=stocks, etfs=etfs, market_ok=market_ok)
    syms = sorted(set(stocks) | (set(etfs) & set(px)))
    rows, base = [], []
    t0 = time.time()
    with get_context("fork").Pool(max(1, os.cpu_count() or 1)) as pool:
        for i, (r, b) in enumerate(pool.imap_unordered(_work, syms, chunksize=4)):
            rows += r
            base += b
            if i % 100 == 0:
                log(f"trades: {i}/{len(syms)} tickers, {len(rows)} signal-trades, {len(base)} control trades, {time.time() - t0:.0f}s")
    tr = pd.DataFrame(rows, columns=["variant", "sym", "etf", "sig_i", "entry_i", "exit_i", "sig_date", "entry_date", "exit_date",
                                     "entry_px", "exit_px", "reason", "div", "rank", "hold"])
    tr = _finish(tr, cfg)
    tr["gross"] = (tr["exit_px"] + tr["div"]) / tr["entry_px"] - 1
    iso = tr["entry_date"].dt.isocalendar()
    tr["week"] = iso["year"].astype(int) * 100 + iso["week"].astype(int)
    tr["closed"] = tr["exit_i"].notna()
    bs = pd.DataFrame(base, columns=["exit", "sym", "etf", "entry_date", "sig_date", "exit_px", "entry_px", "div", "reason", "closed", "hold"])
    bs = _finish(bs[bs["closed"]].copy(), cfg)
    bs["gross"] = (bs["exit_px"] + bs["div"]) / bs["entry_px"] - 1
    # Control matched on the SAME ENTRY DAY and exit rule (matching on a coarser window such as the month leaks
    # look-ahead: random entries earlier in the month absorb the very sell-off that triggers pullback signals).
    # The drift a random entry earns per day held is the benchmark: excess = gross - control drift/day x days held.
    # excess = gross - (mean gross of same-day controls) - long-run drift/day x (hold - mean hold of those controls)
    dbar = (bs.groupby("exit")["gross"].sum() / bs.groupby("exit")["hold"].sum()).to_dict()

    def agg(keys):
        return bs.groupby(keys).agg(c_mean=("net", "mean"), c_win=("net", lambda s: float((s > 0).mean())), c_n=("net", "size"),
                                    c_gross=("gross", "mean"), c_hold=("hold", "mean")).reset_index()
    bs["week"] = bs["entry_date"].dt.isocalendar()["year"].astype(int) * 100 + bs["entry_date"].dt.isocalendar()["week"].astype(int)
    day, wk = agg(["exit", "entry_date"]), agg(["exit", "week"])
    ctrl = bs
    tr["exit"] = tr["variant"].str.split("|").str[1]
    tr = tr.merge(day, on=["exit", "entry_date"], how="left")
    miss = tr["c_gross"].isna()
    if miss.any():                                             # no control entry that day: same week
        fill = tr.loc[miss, ["exit", "week"]].merge(wk, on=["exit", "week"], how="left")
        for c in ("c_mean", "c_win", "c_n", "c_gross", "c_hold"):
            tr.loc[miss, c] = fill[c].to_numpy()
    tr["excess"] = tr["gross"] - tr["c_gross"] - tr["exit"].map(dbar) * (tr["hold"] - tr["c_hold"])
    tr["control_match"] = np.where(miss, "week", "day")
    return tr, market_ok, bs


# ------------------------------------------------------------------ statistics
def stats_block(t: pd.DataFrame, years: float, reps=1000) -> dict:
    t = t[t["closed"]]
    o = outcome_stats(t["net"].to_numpy())
    if not o.get("n"):
        return {"n": 0}
    lo, hi, bs = block_bootstrap(t["net"].to_numpy(), t["week"].to_numpy(), np.mean, 4, reps)
    wlo, whi, _ = block_bootstrap((t["net"] > 0).astype(float).to_numpy(), t["week"].to_numpy(), np.mean, 4, reps)
    sd_ = float(np.std(bs, ddof=1)) if len(bs) > 2 else float("nan")
    p = float(norm.sf(o["mean"] / sd_)) if sd_ and sd_ > 0 else 1.0       # H0: mean <= 0, block-bootstrap SE
    gw, gl = t.loc[t["net"] > 0, "net"].sum(), -t.loc[t["net"] <= 0, "net"].sum()
    ex = t["excess"].dropna()
    xe = {}
    if len(ex) > 10:
        elo, ehi, ebs = block_bootstrap(ex.to_numpy(), t.loc[ex.index, "week"].to_numpy(), np.mean, 4, reps)
        em = float(ex.mean())
        se = float(np.std(ebs, ddof=1)) if len(ebs) > 2 else float("nan")
        # one-sided p from the block-bootstrap standard error (normal approximation): resolution is not limited by the
        # number of resamples, which matters after a Holm correction over many variants
        pz = float(norm.sf(em / se)) if se and se > 0 else 1.0
        xe = {"excess_mean": em, "excess_ci": [elo, ehi], "excess_se": se, "p_excess_gt0": pz,
              "control_mean": float(t["c_mean"].mean()), "control_win_rate": float(t["c_win"].mean()),
              "win_edge": float((t["net"] > 0).mean() - t["c_win"].mean())}
    return {**o, "per_year": o["n"] / years if years else None, "mean_ci": [lo, hi], "win_ci": [wlo, whi], "win_wilson": list(wilson(o["wins"], o["n"])),
            "p_mean_gt0": p, "mean_stressed": float(t["net_stressed"].mean()), "profit_factor": float(gw / gl) if gl > 0 else None,
            "avg_hold": float(t["hold"].mean()), "reasons": t["reason"].value_counts(normalize=True).round(4).to_dict(),
            "etf_share": float(t["etf"].mean()), **xe}


def period_years(cfg, last_date):
    P = cfg["periods"]
    y = lambda a, b: (pd.Timestamp(b) - pd.Timestamp(a)).days / 365.25  # noqa: E731
    return {"dev": y(*P["development"]), "val": y(*P["validation"]), "test": y(P["test"][0], last_date),
            "devval": y(P["development"][0], P["validation"][1])}


# ------------------------------------------------------------------ portfolio
def portfolio(sig: pd.DataFrame, closes: pd.DataFrame, cal: pd.DatetimeIndex, cfg, family: str) -> dict:
    """Equal-weight paper portfolio: 10% of equity per position, max 10, one position per ticker, no leverage."""
    Pf = cfg["portfolio"]
    cap, w, mx = Pf["capital"], 0.10, Pf["max_positions"]
    asc = family == "pullback"
    s = sig.sort_values(["entry_date", "rank"], ascending=[True, asc])
    by_day = {d: g for d, g in s.groupby("entry_date")}
    pos = {}                      # sym -> dict(shares, exit_date, exit_px, div, cost)
    cash, eq = float(cap), []
    taken = skipped_full = skipped_held = 0
    ci = {d: i for i, d in enumerate(closes.index)}
    C = closes.to_numpy()
    col = {c: j for j, c in enumerate(closes.columns)}
    invested = []
    prev_eq = cash
    for d in cal:
        g = by_day.get(d)
        if g is not None:
            for r in g.itertuples(index=False):
                if r.sym in pos:
                    skipped_held += 1
                    continue
                if len(pos) >= mx:
                    skipped_full += 1
                    continue
                alloc = min(w * prev_eq, cash)
                if alloc <= 0:
                    skipped_full += 1
                    continue
                sh = alloc / (r.entry_px * (1 + r.cost))
                cash -= alloc
                pos[r.sym] = {"sh": sh, "exit_date": r.exit_date, "exit_px": r.exit_px, "div": r.div, "cost": r.cost}
                taken += 1
        for sym in [k for k, p in pos.items() if p["exit_date"] == d]:
            p = pos.pop(sym)
            cash += p["sh"] * (p["exit_px"] * (1 - p["cost"]) + p["div"])
        i = ci.get(d)
        mv = sum(p["sh"] * C[i, col[sym]] for sym, p in pos.items()) if i is not None else 0.0
        prev_eq = cash + mv
        eq.append(prev_eq)
        invested.append(mv / prev_eq if prev_eq > 0 else 0.0)
    e = pd.Series(eq, index=cal)
    return {"equity": e, "invested": pd.Series(invested, index=cal), "taken": taken, "skipped_full": skipped_full, "skipped_held": skipped_held}


def curve_metrics(e: pd.Series, inv: pd.Series | None = None) -> dict:
    if len(e) < 30:
        return {}
    r = e.pct_change().dropna()
    yrs = len(r) / 252
    tot = e.iloc[-1] / e.iloc[0] - 1
    vol = float(r.std() * math.sqrt(252))
    return {"total_return": float(tot), "cagr": float((1 + tot) ** (1 / yrs) - 1) if yrs > 0 and tot > -1 else None, "vol": vol,
            "sharpe": float(r.mean() / r.std() * math.sqrt(252)) if r.std() > 0 else None, "max_drawdown": max_drawdown(e.to_numpy()),
            "avg_invested": float(inv.mean()) if inv is not None else None}


def spy_tr(spy: pd.DataFrame, cal) -> pd.Series:
    c = spy["Close"].reindex(cal).ffill()
    dv = spy["Dividends"].reindex(cal).fillna(0) if "Dividends" in spy else 0
    r = (c + dv) / c.shift() - 1
    return (1 + r.fillna(0)).cumprod() * 100000


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--synthetic")
    ap.add_argument("--reps", type=int, default=1000)
    a = ap.parse_args()
    cfg = json.loads(CFG_PATH.read_text())
    px, stocks, etfs, uni_meta = load_inputs(cfg, a.offline, a.synthetic)
    log(f"inputs: {len(px)} price series, {len(stocks)} stocks considered")
    tr, market_ok, ctrl = build_trades(cfg, px, stocks, etfs)
    tr = tr[tr["period"] != "pre"]
    last = tr["sig_date"].max()
    yrs = period_years(cfg, last)
    log(f"signal-trades: {len(tr)}")
    one = E.one_per_ticker(tr)
    fam = {e["id"]: e["family"] for e in cfg["entries"]}
    variants = sorted(one["variant"].unique())
    V = {}
    for v in variants:
        t = one[one["variant"] == v]
        st = {p: stats_block(t[t["period"] == p], yrs[p], a.reps) for p in ("dev", "val", "test")}
        st["devval"] = stats_block(t[t["period"].isin(["dev", "val"])], yrs["devval"], a.reps)
        ent, ex = v.split("|")
        V[v] = {"variant": v, "entry": ent, "exit": ex, "family": fam[ent], **st,
                "open_trades": int((~t["closed"]).sum())}
    adj = holm({v: V[v]["dev"].get("p_excess_gt0", 1.0) if V[v]["dev"].get("n") else 1.0 for v in V})
    for v in V:
        V[v]["p_dev_holm"] = adj[v]
    log("statistics done")

    # portfolios
    spy = px["SPY"]
    cal = spy.index[(spy.index >= cfg["periods"]["development"][0])]
    syms = sorted(tr["sym"].unique())
    closes = pd.DataFrame({s: px[s]["Close"].reindex(cal).ffill() for s in syms if s in px}, index=cal)
    spyc = spy_tr(spy, cal)
    P = cfg["periods"]
    sl = {"dev": (P["development"][0], P["development"][1]), "val": (P["validation"][0], P["validation"][1]), "test": (P["test"][0], str(cal[-1].date())),
          "devval": (P["development"][0], P["validation"][1])}
    curves = {}
    for v in variants:
        pf = portfolio(tr[tr["variant"] == v], closes, cal, cfg, V[v]["family"])
        e, inv = pf["equity"], pf["invested"]
        V[v]["portfolio"] = {k: {**curve_metrics(e[a_:b_], inv[a_:b_]), "spy": curve_metrics(spyc[a_:b_])} for k, (a_, b_) in sl.items()}
        V[v]["portfolio"]["taken"], V[v]["portfolio"]["skipped_full"], V[v]["portfolio"]["skipped_held"] = pf["taken"], pf["skipped_full"], pf["skipped_held"]
        curves[v] = e
    log("portfolios done")

    # lenses (chosen on dev + validation only)
    def ok_rec(x):
        d, va = x["dev"], x["val"]
        return (d.get("n", 0) >= 300 and va.get("n", 0) >= 100 and d["mean"] > 0 and va["mean"] > 0 and d.get("excess_ci", [None])[0] is not None
                and d["excess_ci"][0] > 0 and va.get("excess_mean", -1) > 0 and x["p_dev_holm"] < 0.05
                and x["devval"]["cvar5"] >= -0.10)                     # tail guard: worst-5% average no worse than -10%
    rec = sorted([x for x in V.values() if ok_rec(x)], key=lambda x: (-x["devval"]["win_rate"], -x["devval"]["mean"]))
    hw = sorted([x for x in V.values() if x["devval"].get("n", 0) >= 100], key=lambda x: (-x["devval"]["win_rate"], -x["devval"]["mean"]))[:3]
    mp = sorted([x for x in V.values() if x["dev"].get("n", 0) >= 100 and x["val"].get("n", 0) >= 30 and x["dev"]["mean"] > 0 and x["val"]["mean"] > 0
                 and x["dev"].get("excess_mean", -1) > 0 and x["val"].get("excess_mean", -1) > 0 and x["portfolio"]["devval"].get("sharpe") is not None], key=lambda x: -x["portfolio"]["devval"]["sharpe"])
    lenses = {"RECOMMENDED": [rec[0]["variant"]] if rec else [], "HIGH_WIN_RATE": [x["variant"] for x in hw], "MAX_PROFIT": [mp[0]["variant"]] if mp else [],
              "eligible_recommended": [x["variant"] for x in rec]}
    chosen = sorted(set(lenses["RECOMMENDED"] + lenses["HIGH_WIN_RATE"] + lenses["MAX_PROFIT"]))

    # by-year and curves for chosen variants
    by_year, curve_out, lens_trades = {}, {}, []
    for v in chosen:
        t = one[(one["variant"] == v) & one["closed"]]
        g = t.groupby(t["sig_date"].dt.year)["net"]
        by_year[v] = {int(y): {"n": int(len(s)), "win_rate": float((s > 0).mean()), "mean": float(s.mean())} for y, s in g}
        e = curves[v]
        step = max(1, len(e) // 700)
        curve_out[v] = [[str(d.date()), round(float(x), 2)] for d, x in e.iloc[::step].items()]
        tt = t[t["period"] == "test"].sort_values("entry_date").tail(400)
        lens_trades += [[v, r.sym, str(r.sig_date.date()), str(r.entry_date.date()), str(r.exit_date.date()), round(r.entry_px, 4), round(r.exit_px, 4),
                         r.reason, int(r.hold), round(float(r.net), 5)] for r in tt.itertuples()]
    curve_out["SPY"] = [[str(d.date()), round(float(x), 2)] for d, x in spyc.iloc[::max(1, len(spyc) // 700)].items()]
    try:
        commit = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        commit = os.environ.get("GITHUB_SHA", "")[:7]
    missing = sorted(s for s in stocks if s not in px)
    out = {"status": "ok", "generated": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "config_version": cfg["version"],
           "config_sha256_16": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest()[:16], "code_commit": commit, "synthetic": bool(a.synthetic),
           "periods": {**{k: list(v) for k, v in sl.items()}}, "last_signal_date": str(last.date()), "n_variants": len(V),
           "lenses": lenses, "variants": list(V.values()),
           "control": {ex: {p: {"n": int(len(g)), "win_rate": float((g["net"] > 0).mean()), "mean": float(g["net"].mean())}
                            for p, g in ctrl[ctrl["exit"] == ex].groupby("period") if p != "pre"} for ex in sorted(ctrl["exit"].unique())}, "by_year": by_year, "curves": curve_out,
           "coverage": {**uni_meta, "price_series": len(px), "stocks_missing_prices": len(missing), "missing_sample": missing[:200],
                        "signal_trades": int(len(tr)), "one_per_ticker_trades": int(len(one))}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(clean(out)))
    (OUT / "trades_lenses.json").write_text(json.dumps(clean({"cols": ["variant", "sym", "signal", "entry", "exit", "entry_px", "exit_px", "reason", "hold", "net"],
                                                        "rows": lens_trades})))
    for k in ("RECOMMENDED", "HIGH_WIN_RATE", "MAX_PROFIT"):
        for v in lenses[k]:
            x = V[v]
            log(f"{k:13s} {v:22s} devval win {x['devval']['win_rate']:.3f} mean {x['devval']['mean'] * 100:+.3f}% | TEST n {x['test'].get('n')} "
                f"win {x['test'].get('win_rate', float('nan')):.3f} mean {x['test'].get('mean', float('nan')) * 100:+.3f}% "
                f"excess {x['test'].get('excess_mean', float('nan')) * 100:+.3f}% ctrl-win {x['test'].get('control_win_rate', float('nan')):.3f} "
                f"| port test cagr {x['portfolio']['test'].get('cagr')} vs spy {x['portfolio']['test']['spy'].get('cagr')}")
    log(f"eligible RECOMMENDED: {lenses['eligible_recommended']}")


if __name__ == "__main__":
    main()
