"""
v2 daily plan (after the U.S. close):  python -m swing.live2 [--offline] [--synthetic DIR]
For each model from the latest v2 research: tomorrow's trades with reasons, entry/stop/target, risk-to-reward, chart data and
earnings warnings; open paper trades with today's action; an append-only forward ledger (first-seen timestamps, never rewritten).
Writes $SWING_LIVE2_OUT (default out/live_v2): plan.json, state.json, signals.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from . import engine as E
from .live import fwd, next_sessions, now_utc
from .research import clean, member_mask
from .research2 import CFG_PATH, clean_px

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("SWING_LIVE2_OUT", ROOT / "out" / "live_v2"))
SUMMARY = Path(os.environ.get("SWING_SUMMARY2", ROOT / "out" / "research_v2" / "summary.json"))
STATE_IN = Path(os.environ.get("SWING_STATE2", OUT / "state.json"))
ORDER = ("RECOMMENDED", "LOWEST_RISK", "HIGHEST_RETURN")
ENTRY_WHY = {
    "RSI2": lambda r: f"Short, sharp dip: the 2-day RSI is {r['rsi2']:.0f} (below 10 means sold off hard for a moment).",
    "DOWN3": lambda r: f"Fell {int(r['down'])} days in a row ({r['ret3'] * 100:+.1f}% over 3 days) while its longer trend is still up.",
    "LOW10": lambda r: f"Closed at its lowest price in 10 days ({r['off_hi10'] * 100:+.1f}% from the 10-day high) while its longer trend is still up.",
    "HIGH20": lambda r: "Broke out to its highest close in 20 days: buyers are in control.",
}


def earnings_in_window(sym: str, until: str) -> str | None:
    try:
        import yfinance as yf
        ed = yf.Ticker(sym).get_earnings_dates(limit=8)
        if ed is None or ed.empty:
            return None
        today = pd.Timestamp.now(tz="America/New_York").normalize()
        fut = sorted(d for d in pd.DatetimeIndex(ed.index).tz_convert("America/New_York") if d >= today)
        if fut and str(fut[0].date()) <= until:
            return str(fut[0].date())
    except Exception:
        return None
    return None


def rank_today(cfg, px, members, etfs) -> pd.DataFrame:
    U = cfg["universe"]
    cols = {}
    for sym, df in px.items():
        if sym not in members and sym not in etfs:
            continue
        df = clean_px(df)
        if len(df) < 210:
            continue
        c = df["Close"]
        adv = (c * df["Volume"]).rolling(20, min_periods=20).mean()
        ok = (c >= U["min_price"]) & ((adv >= U["min_adv20_usd"]) | (sym in etfs)) & c.rolling(200, min_periods=200).mean().notna()
        cols[sym] = (c.shift(5) / c.shift(126) - 1).where(ok)
    return pd.DataFrame(cols).rank(axis=1, pct=True)


def plan(cfg, summary, px, members, etfs, sectors, state, earnings=earnings_in_window):
    L = summary.get("lenses") or {}
    V = {v["variant"]: v for v in summary.get("variants", [])}
    models = {}
    for lab in ORDER:
        if lab in L and L[lab]["variant"] not in models:
            models[L[lab]["variant"]] = {"lens": lab, "mode": L[lab]["mode"]}
    if not models and summary.get("watchlist"):          # no model passed: experimental watchlist, clearly labelled
        models[summary["watchlist"]["variant"]] = {"lens": "EXPERIMENTAL", "mode": "CASH"}
    spy = clean_px(px["SPY"])
    sma200 = E.sma(spy["Close"], 200)
    healthy = spy["Close"] > sma200
    last_day = spy.index[-1]
    market = {"date": str(last_day.date()), "healthy": bool(healthy.iloc[-1]), "healthy_prev": bool(healthy.iloc[-2]), "spy": float(spy["Close"].iloc[-1]),
              "spy_sma200": float(sma200.iloc[-1]), "spy_vs_sma200": float(spy["Close"].iloc[-1] / sma200.iloc[-1] - 1)}
    rs = rank_today(cfg, px, members, etfs)
    go_live = state.get("go_live") or str(last_day.date())
    events = state.get("events", {})
    new_records, today = [], []
    U = cfg["universe"]
    for sym in sorted(set(members) | (set(etfs) & set(px))):
        df = px.get(sym)
        if df is None or len(df) < 260:
            continue
        df = clean_px(df)
        x = E.indicators2(df)
        rsp = rs[sym].reindex(df.index) if sym in rs else pd.Series(np.nan, index=df.index)
        sig = E.entry_signals2(df, x, healthy, rsp)
        is_etf = sym in etfs
        liquid = ((df["Close"] >= U["min_price"]) & ((x["adv20"] >= U["min_adv20_usd"]) | is_etf)).to_numpy(copy=True)
        O, H, Lw, C = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
        cdiv = np.concatenate([[0.0], np.cumsum(np.nan_to_num(df["Dividends"].to_numpy(float)))])
        idx = df.index
        for v, meta in models.items():
            en, ld, exid = v.split("|")
            ex = E.EXITS2[exid]
            s = sig[f"{en}|{ld}"].to_numpy() & liquid
            cond = E.exit_condition(df, x, ex.cond)
            cost = cfg["execution"]["costs_bps_per_side"]["etf" if is_etf else "stock"] / 1e4
            for t in np.where(s)[0]:
                if str(idx[t].date()) < go_live:
                    continue
                eid = f"v2|{v}|{sym}|{idx[t].date()}"
                ev = events.get(eid)
                atr_t = float(x["atr14"].iloc[t])
                if ev is None:
                    r = {"rsi2": float(x["rsi2"].iloc[t]), "down": float(x["down"].iloc[t]), "ret3": float(x["ret3"].iloc[t]),
                         "off_hi10": float(C[t] / df["Close"].iloc[max(0, t - 9):t + 1].max() - 1)}
                    pct = float(rsp.iloc[t]) if np.isfinite(rsp.iloc[t]) else None
                    stren = float(x["strength"].iloc[t]) if np.isfinite(x["strength"].iloc[t]) else None
                    why = [f"The market is healthy: SPY is {market['spy_vs_sma200'] * 100:+.1f}% versus its 200-day average.",
                           (f"A market leader: stronger than {pct * 100:.0f}% of S&P 500 stocks and ETFs over the last 6 months ({stren * 100:+.0f}%)."
                            if pct is not None and stren is not None else "6-month strength not available."),
                           "Its own trend is up: price above the 200-day average and the 50-day average above the 200-day.",
                           ENTRY_WHY[en](r),
                           f"Normal daily move (ATR) is ${atr_t:.2f} ({atr_t / C[t] * 100:.1f}% of price); the stop sits 2 ATR below the entry."]
                    ev = {"id": eid, "model": "v2", "variant": v, "lens": meta["lens"], "sym": sym, "etf": is_etf, "sector": sectors.get(sym, "ETF" if is_etf else None),
                          "signal_date": str(idx[t].date()), "first_seen": now_utc(), "rank": pct, "strength": stren,
                          "close_at_signal": float(C[t]), "atr_at_signal": atr_t, "why": why, "state": None}
                    events[eid] = ev
                prev_state = ev["state"]
                r = E.simulate(O, H, Lw, C, cond, int(t), ex, atr_t)
                if r is None:
                    tp, sl = E.levels(float(C[t]), atr_t, ex)
                    sess = next_sessions(idx[t], ex.hold + 1)
                    ev.update({"state": "ENTRY_NEXT_OPEN", "est_entry": float(C[t]), "est_stop": sl, "est_target": tp,
                               "risk_per_share": float(C[t] - sl) if sl else None, "reward_risk": ex.tp_r,
                               "planned_entry": str(sess[0].date()), "planned_time_exit": str(sess[ex.hold - 1].date()),
                               "chart": [[str(d.date()), round(float(c), 2), round(float(a), 2) if np.isfinite(a) else None, round(float(b), 2) if np.isfinite(b) else None]
                                         for d, c, a, b in zip(idx[-130:], C[-130:], x["sma50"].to_numpy()[-130:], x["sma200"].to_numpy()[-130:])]})
                    if "earnings" not in ev:
                        ev["earnings"] = earnings(sym, ev["planned_time_exit"]) if not is_etf else None
                    today.append(ev)
                else:
                    e, epx, xi, xpx, why, tp, sl = r
                    _, sl0 = E.levels(epx, atr_t, ex)
                    entry_open = pd.Timestamp(f"{idx[e].date()} 09:30", tz="America/New_York")
                    if prev_state is None and pd.Timestamp(ev["first_seen"]) > entry_open:
                        ev.update({"state": "EXPIRED", "note": "First seen by our system after the entry open; not a valid live signal"})
                    elif prev_state != "EXPIRED":
                        ev.update({"entry_date": str(idx[e].date()), "entry_px": float(epx), "stop0": sl0, "target": tp, "stop": sl,
                                   "risk_per_share": float(epx - sl0) if sl0 else None})
                        if xi is None:
                            k = len(idx) - e
                            if cond[-1]:
                                action = "SELL at tomorrow's open: the exit signal triggered at today's close."
                            elif k >= ex.hold - 1:
                                action = "SELL at tomorrow's close: the time limit is reached."
                            elif ex.trail_atr and sl0 is not None and sl > sl0 + 1e-9:
                                action = f"HOLD. Raise your stop-loss order to ${sl:.2f} (trailing stop)."
                            else:
                                action = f"HOLD. Keep the stop at ${sl:.2f}" + (f" and the target at ${tp:.2f}." if tp else ".")
                            ev.update({"state": "OPEN", "session": int(k), "hold_max": ex.hold, "mark": float(C[-1]),
                                       "unrealized": E.net_return(epx, C[-1], 0.0, cost), "unrealized_R": float((C[-1] - epx) / (epx - sl0)) if sl0 else None,
                                       "planned_time_exit": str(next_sessions(idx[-1], max(1, ex.hold - k))[-1].date()) if ex.hold > k else str(idx[-1].date()),
                                       "action": action, "note": f"Open: day {k} of {ex.hold}"})
                        else:
                            div = float(cdiv[xi + 1] - cdiv[e + 1])
                            net = E.net_return(epx, xpx, div, cost)
                            Rm = (xpx * (1 - cost) + div - epx * (1 + cost)) / (epx - sl0) if sl0 else None
                            ev.update({"state": "CLOSED", "exit_date": str(idx[xi].date()), "exit_px": float(xpx), "reason": why, "dividends": div,
                                       "net": net, "R": Rm, "win": bool(net > 0), "hold": int(xi - e + 1), "action": None,
                                       "note": f"Closed ({why}): {net * 100:+.2f}% ({Rm:+.2f} R)" if Rm is not None else f"Closed ({why})"})
                if ev["state"] != prev_state or (ev["state"] == "OPEN" and ev.get("_k") != ev.get("session")):
                    ev["_k"] = ev.get("session")
                    new_records.append({k: v_ for k, v_ in ev.items() if k != "chart"} | {"observed_at": now_utc()})
    # paper portfolio: at most max_positions per model, strongest first
    mx = cfg["portfolio"]["max_positions"]
    for v in models:
        pend = sorted([e for e in events.values() if e.get("variant") == v and "portfolio" not in e and e["state"] == "ENTRY_NEXT_OPEN"],
                      key=lambda e: (e["signal_date"], -(e.get("rank") or 0)))
        for e in pend:
            held = [o for o in events.values() if o.get("variant") == v and o.get("portfolio") and o["state"] in ("OPEN", "ENTRY_NEXT_OPEN")]
            if any(o["sym"] == e["sym"] for o in held):
                e["portfolio"], e["portfolio_note"] = False, "Skipped: already holding this ticker"
            elif len(held) >= mx:
                e["portfolio"], e["portfolio_note"] = False, f"Skipped: the model already holds {mx} positions"
            else:
                e["portfolio"], e["portfolio_note"] = True, "In the model's paper portfolio"
        for e in events.values():
            if e.get("variant") == v and "portfolio" not in e and e["state"] in ("OPEN", "CLOSED"):
                e["portfolio"], e["portfolio_note"] = False, "Not allocated"
    evs = sorted(events.values(), key=lambda e: (e["signal_date"], e.get("rank") or 0), reverse=True)
    out = {"model": "v2", "generated": now_utc(), "data_through": str(last_day.date()), "go_live": go_live, "market": market,
           "models": models, "today": [e for e in today if e["signal_date"] == str(last_day.date())],
           "open": [e for e in evs if e["state"] == "OPEN"], "closed": [e for e in evs if e["state"] == "CLOSED"][:300],
           "expired": [e for e in evs if e["state"] == "EXPIRED"][:50],
           "forward": {v: fwd([e for e in evs if e.get("variant") == v and e["state"] == "CLOSED" and e.get("portfolio")]) for v in models},
           "research": {"generated": summary.get("generated"), "code_commit": summary.get("code_commit"), "config_version": summary.get("config_version")}}
    for e in out["open"] + out["closed"]:
        e.pop("chart", None)
    return out, {"go_live": go_live, "events": {k: {kk: vv for kk, vv in e.items() if kk != "chart"} for k, e in events.items()},
                 "last_day": str(last_day.date())}, new_records


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--synthetic")
    a = ap.parse_args()
    cfg = json.loads(CFG_PATH.read_text())
    summary = json.loads(SUMMARY.read_text())
    etfs = cfg["universe"]["etfs"]
    if a.synthetic:
        px = {p.stem: pd.read_pickle(p) for p in Path(a.synthetic).glob("*.pkl")}
        members, sectors = [t for t in px if t not in etfs], {}
        earn = lambda s, u: None  # noqa: E731
    else:
        from . import data as D
        mem = D.membership(refresh=not a.offline)
        members = sorted(mem["current"])
        sectors = {s: v.get("sector") for s, v in mem["current"].items()}
        px = D.prices(sorted(set(members) | set(etfs)), refresh_days=1e9 if a.offline else 0.2, start="2024-06-01")
        earn = earnings_in_window
    state = json.loads(STATE_IN.read_text()) if STATE_IN.exists() else {}
    out, st, new = plan(cfg, summary, px, members, etfs, sectors, state, earn)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "plan.json").write_text(json.dumps(clean(out)))
    (OUT / "state.json").write_text(json.dumps(clean(st)))
    with open(OUT / "signals.jsonl", "a") as f:
        for r in new:
            f.write(json.dumps(clean(r)) + "\n")
    print(f"live v2: data through {out['data_through']}, market healthy={out['market']['healthy']}, {len(out['today'])} signals, "
          f"{len(out['open'])} open, {len(out['closed'])} closed, {len(new)} ledger records")


if __name__ == "__main__":
    main()
