"""
Daily live scan (after the U.S. close).
  python -m swing.live [--offline] [--synthetic DIR]
Reads the latest research summary (lenses), scans today's bars with exactly the research rules, and maintains a
forward paper-trading ledger: every signal is stamped with the time our system first saw it and appended to
signals.jsonl; nothing is rewritten. Writes $SWING_LIVE_OUT (default out/live): live.json, state.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import engine as E
from .research import CFG_PATH, clean

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("SWING_LIVE_OUT", ROOT / "out" / "live"))
SUMMARY = Path(os.environ.get("SWING_SUMMARY", ROOT / "out" / "research" / "summary.json"))
STATE_IN = Path(os.environ.get("SWING_STATE", OUT / "state.json"))


def now_utc():
    if os.environ.get("SWING_NOW"):          # tests replay history with a simulated clock
        return pd.Timestamp(os.environ["SWING_NOW"]).tz_convert("UTC").isoformat()
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def lens_variants(summary: dict) -> dict[str, str]:
    """variant -> lens label (first lens wins)."""
    out = {}
    L = summary.get("lenses", {})
    for lab in ("RECOMMENDED", "MAX_PROFIT", "HIGH_WIN_RATE"):
        for v in (L.get(lab) or [])[: (1 if lab == "HIGH_WIN_RATE" else None)]:
            out.setdefault(v, lab)
    return out


def next_sessions(last: pd.Timestamp, k: int) -> list[pd.Timestamp]:
    """Approximate upcoming NYSE sessions (weekdays minus U.S. market holidays known to pandas' federal calendar,
    adjusted: Good Friday added, Columbus/Veterans Day removed). Used only for display of planned dates."""
    from pandas.tseries.holiday import USFederalHolidayCalendar, GoodFriday
    hol = set(USFederalHolidayCalendar().holidays(last, last + pd.Timedelta(days=120)))
    hol = {d for d in hol if not (d.month == 10 or (d.month == 11 and d.day == 11))}
    hol |= set(GoodFriday.dates(last, last + pd.Timedelta(days=120)))
    out, d = [], last
    while len(out) < k:
        d += pd.Timedelta(days=1)
        if d.weekday() < 5 and d not in hol:
            out.append(d)
    return out


def fwd(closed):
    return {"closed": len(closed), "wins": sum(1 for e in closed if e["win"]),
            "mean": float(np.mean([e["net"] for e in closed])) if closed else None}


def scan(cfg, summary, px, members_now, etfs, state):
    lv = lens_variants(summary)
    V = {v["variant"]: v for v in summary.get("variants", [])}
    spy = px["SPY"]
    market_ok = spy["Close"] > E.sma(spy["Close"], 200)
    last_day = spy.index[-1]
    go_live = state.get("go_live") or str(last_day.date())
    events = state.get("events", {})
    new_records = []
    today_signals = []
    for sym in sorted(set(members_now) | (set(etfs) & set(px))):
        df = px.get(sym)
        if df is None or len(df) < 260:
            continue
        df = df[~df.index.duplicated()].dropna(subset=["Open", "High", "Low", "Close"])
        if "Dividends" not in df:
            df = df.assign(Dividends=0.0)
        x = E.indicators(df)
        sig = E.entry_signals(df, x, market_ok)
        is_etf = sym in etfs
        U = cfg["universe"]
        liquid = ((df["Close"] >= U["min_price"]) & ((x["adv20"] >= U["min_adv20_usd"]) | is_etf)).to_numpy()
        O, H, L, C = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
        cdiv = np.concatenate([[0.0], np.cumsum(np.nan_to_num(df["Dividends"].to_numpy(float)))])
        idx = df.index
        for v, lens in lv.items():
            ent, exid = v.split("|")
            ex = E.EXITS[exid]
            s = sig[ent].to_numpy() & liquid
            fam = next(e["family"] for e in cfg["entries"] if e["id"] == ent)
            rk = x[E.RANK[fam]].to_numpy(float)
            cond = E.exit_condition(df, x, ex.cond)
            # signals on or after go-live
            for t in np.where(s)[0]:
                if str(idx[t].date()) < go_live:
                    continue
                eid = f"{v}|{sym}|{idx[t].date()}"
                ev = events.get(eid)
                if ev is None:
                    ev = {"id": eid, "variant": v, "lens": lens, "sym": sym, "etf": is_etf, "signal_date": str(idx[t].date()),
                          "first_seen": now_utc(), "rank": float(rk[t]) if np.isfinite(rk[t]) else None,
                          "close_at_signal": float(C[t]), "atr_at_signal": float(x["atr14"].iloc[t]), "state": None}
                    events[eid] = ev
                prev_state = ev["state"]
                r = E.simulate(O, H, L, C, cond, int(t), ex, float(x["atr14"].iloc[t]))
                cost = cfg["execution"]["costs_bps_per_side"]["etf" if is_etf else "stock"] / 1e4
                if r is None:
                    seen = pd.Timestamp(ev["first_seen"])
                    ev.update({"state": "ENTRY_NEXT_OPEN", "note": "Buy at the next regular-session open"})
                    tp, sl = E.levels(float(C[t]), float(x["atr14"].iloc[t]), ex)
                    ev["est_target"], ev["est_stop"] = tp, sl          # estimated from today's close; exact from the actual open
                    sess = next_sessions(idx[t], ex.hold + 1)
                    ev["planned_entry"], ev["planned_time_exit"] = str(sess[0].date()), str(sess[ex.hold - 1].date())
                    today_signals.append(ev)
                else:
                    e, epx, xi, xpx, why, tp, sl = r
                    entry_open = pd.Timestamp(f"{idx[e].date()} 09:30", tz="America/New_York")
                    if pd.Timestamp(ev["first_seen"]) > entry_open and prev_state is None:
                        ev.update({"state": "EXPIRED", "note": "First seen by our system after the entry open; not a valid live signal"})
                    elif prev_state == "EXPIRED":
                        pass
                    else:
                        ev.update({"entry_date": str(idx[e].date()), "entry_px": float(epx), "target": tp, "stop": sl})
                        if xi is None:
                            k = len(idx) - e
                            ev.update({"state": "OPEN", "session": int(k), "hold_max": ex.hold, "mark": float(C[-1]),
                                       "unrealized": E.net_return(epx, C[-1], 0.0, cost),
                                       "planned_time_exit": str(next_sessions(idx[-1], max(1, ex.hold - k))[-1].date()) if ex.hold > k else str(idx[-1].date()),
                                       "note": f"Paper position open, session {k} of {ex.hold}"})
                        else:
                            div = float(cdiv[xi + 1] - cdiv[e + 1])
                            net = E.net_return(epx, xpx, div, cost)
                            ev.update({"state": "CLOSED", "exit_date": str(idx[xi].date()), "exit_px": float(xpx), "reason": why, "dividends": div,
                                       "net": net, "win": bool(net > 0), "hold": int(xi - e + 1), "note": f"Closed ({why}): {net * 100:+.2f}%"})
                if ev["state"] != prev_state or (ev["state"] == "OPEN" and ev.get("_last_session") != ev.get("session")):
                    ev["_last_session"] = ev.get("session")
                    new_records.append({**ev, "observed_at": now_utc()})
    # rank today's signals the way the paper portfolio would (pullback: most negative 3-day return first)
    # paper portfolio per model: at most `max_positions`, one per ticker, new signals take free slots in rank order
    mx = cfg["portfolio"]["max_positions"]
    for v in lv:
        fam = next(e["family"] for e in cfg["entries"] if e["id"] == v.split("|")[0])
        pend = sorted([e for e in events.values() if e["variant"] == v and "portfolio" not in e and e["state"] == "ENTRY_NEXT_OPEN"],
                      key=lambda e: (e["signal_date"], (e.get("rank") or 0) * (1 if fam == "pullback" else -1)))
        for e in pend:
            held = [o for o in events.values() if o["variant"] == v and o.get("portfolio") and o["state"] in ("OPEN", "ENTRY_NEXT_OPEN")]
            if any(o["sym"] == e["sym"] for o in held):
                e["portfolio"], e["portfolio_note"] = False, "Skipped: already holding this ticker"
            elif len(held) >= mx:
                e["portfolio"], e["portfolio_note"] = False, f"Skipped: paper portfolio full ({mx} positions)"
            else:
                e["portfolio"], e["portfolio_note"] = True, "Taken by the paper portfolio (10% of equity)"
        for e in events.values():            # signals that skipped the ENTRY_NEXT_OPEN stage (should not happen) are not in the portfolio
            if e["variant"] == v and "portfolio" not in e and e["state"] in ("OPEN", "CLOSED"):
                e["portfolio"], e["portfolio_note"] = False, "Not allocated"
    state = {"go_live": go_live, "events": events, "last_day": str(last_day.date())}
    stats = {v: {"lens": lens, "entry": V[v]["entry"], "exit": V[v]["exit"], "test": V[v].get("test"), "devval": V[v].get("devval"),
                 "portfolio_test": V[v]["portfolio"].get("test")} for v, lens in lv.items() if v in V}
    evs = sorted(events.values(), key=lambda e: (e["signal_date"], e.get("rank") or 0), reverse=True)
    out = {"generated": now_utc(), "data_through": str(last_day.date()), "go_live": go_live, "lens_variants": lv, "stats": stats,
           "today": sorted([e for e in today_signals if e["signal_date"] == str(last_day.date())], key=lambda e: (e["variant"], e.get("rank") or 0)),
           "open": [e for e in evs if e["state"] == "OPEN"], "closed": [e for e in evs if e["state"] == "CLOSED"][:300],
           "expired": [e for e in evs if e["state"] == "EXPIRED"][:50],
           "forward": {v: fwd([e for e in evs if e["variant"] == v and e["state"] == "CLOSED"]) for v in lv},
           "forward_portfolio": {v: fwd([e for e in evs if e["variant"] == v and e["state"] == "CLOSED" and e.get("portfolio")]) for v in lv},
           "research": {"generated": summary.get("generated"), "code_commit": summary.get("code_commit"), "config_version": summary.get("config_version")}}
    return out, state, new_records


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
        members_now = [t for t in px if t not in etfs]
    else:
        from . import data as D
        mem = D.membership(refresh=not a.offline)
        members_now = sorted(mem["current"])
        px = D.prices(sorted(set(members_now) | set(etfs)), refresh_days=1e9 if a.offline else 0.2, start="2024-06-01")
    state = json.loads(STATE_IN.read_text()) if STATE_IN.exists() else {}
    out, state, new = scan(cfg, summary, px, members_now, etfs, state)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "live.json").write_text(json.dumps(clean(out)))
    (OUT / "state.json").write_text(json.dumps(clean(state)))
    with open(OUT / "signals.jsonl", "a") as f:
        for r in new:
            f.write(json.dumps(clean(r)) + "\n")
    print(f"live: data through {out['data_through']}, {len(out['today'])} new signals today, {len(out['open'])} open, "
          f"{len(out['closed'])} closed, {len(new)} ledger records")


if __name__ == "__main__":
    main()
