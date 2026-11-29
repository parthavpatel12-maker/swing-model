"""
ASAE stage 1 daily plan (after the U.S. close):  python -m swing.asae_live [--offline] [--synthetic DIR]
Scores today's S&P 500 with exactly the research model, lists the stocks to buy at the next open, and tracks every
paper trade in an append-only ledger (first-seen timestamps; nothing rewritten).
Writes $ASAE_LIVE_OUT (default out/asae_live): plan.json, state.json, signals.jsonl
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd

from . import asae as A
from . import engine as E
from .asae_research import CFG_PATH, clean_px, panels
from .live import fwd, next_sessions, now_utc
from .research import clean

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("ASAE_LIVE_OUT", ROOT / "out" / "asae_live"))
SUMMARY = Path(os.environ.get("ASAE_SUMMARY", ROOT / "out" / "asae" / "summary.json"))
STATE_IN = Path(os.environ.get("ASAE_STATE", OUT / "state.json"))


def parse_variant(v: str):
    o, c, t = v.split("|")
    return float(o[4:]), float(c[5:]), (None if t == "TSnone" else int(t[2:]))


def plan(cfg, summary, px, members: dict, sectors: dict, state: dict, days_scored: int | None = None):
    variant = summary.get("recommended") or summary.get("best_devval")
    status = "RECOMMENDED" if summary.get("recommended") else "EXPERIMENTAL"
    s_open, s_close, ts = parse_variant(variant)
    spy = px["SPY"]
    cal = spy.index
    R, O, C, D, EL = panels(px, {s: None for s in members}, cal, cfg)
    last = cal[-1]
    go_live = state.get("go_live") or str(last.date())
    # score every day since go-live (plus a margin) so open positions and their exits are always visible
    gi = int(cal.searchsorted(pd.Timestamp(go_live)))
    start = min(gi, len(cal) - (days_scored or 1)) - 5
    S, HL = A.score_panel(R, EL, cfg, start_i=max(cfg["model"]["pca"]["window_days"] - 1, start), log=lambda *a: None)
    events = state.get("events", {})
    new, today = [], []
    cost = cfg["portfolios"]["LONG_ONLY"]["costs_bps_per_side"] / 1e4
    healthy = bool(spy["Close"].iloc[-1] > E.sma(spy["Close"], 200).iloc[-1])
    for sym in S.columns:
        s, o, c, d, ok = (x[sym].to_numpy(float) for x in (S, O, C, D, EL))
        hl = HL[sym].to_numpy(float)
        okb = ok.astype(bool)
        trs = A.long_trades(sym, o, c, d, s, okb, s_open, s_close, ts)
        if not (trs and trs[-1][2] is None):                      # not already holding it: a signal at the last close is pending
            trs = trs + _pending(sym, s, okb, s_open, len(c))
        for (t, e, xi, epx, xpx, why, div) in trs:
            if str(cal[t].date()) < go_live:
                continue
            eid = f"asae|{variant}|{sym}|{cal[t].date()}"
            ev = events.get(eid)
            if ev is None:
                kap = math.log(2) / hl[t] * 252 if np.isfinite(hl[t]) and hl[t] > 0 else None
                ev = {"id": eid, "model": "ASAE-1", "variant": variant, "status": status, "sym": sym, "sector": sectors.get(sym),
                      "signal_date": str(cal[t].date()), "first_seen": now_utc(), "s_at_signal": float(s[t]), "half_life_days": float(hl[t]) if np.isfinite(hl[t]) else None,
                      "close_at_signal": float(c[t]), "rank": float(s[t]), "state": None,
                      "why": [f"After removing the whole market and 15 hidden factors (PCA), {sym}'s own price is {abs(s[t]):.1f} standard deviations below its usual level (s-score {s[t]:.2f}).",
                              (f"Its own moves have been pulling back toward normal with a half-life of about {hl[t]:.1f} trading days" +
                               (f" (about {(1 - math.exp(-kap * 10 / 252)) * 100:.0f}% of a gap like this has typically closed within 10 days)." if kap else "."))
                              if np.isfinite(hl[t]) else "Reversion speed not available.",
                              f"The model sells when the s-score rises above {-s_close:+.2f}" + (f", or after {ts} trading days." if ts else ".")]}
                events[eid] = ev
            prev = ev["state"]
            if e is None:                                              # signal at the last close: buy at the next open
                sess = next_sessions(cal[t], 1)
                ev.update({"state": "ENTRY_NEXT_OPEN", "planned_entry": str(sess[0].date())})
                today.append(ev)
            else:
                entry_open = pd.Timestamp(f"{cal[e].date()} 09:30", tz="America/New_York")
                if prev is None and pd.Timestamp(ev["first_seen"]) > entry_open:
                    ev.update({"state": "EXPIRED", "note": "First seen after the entry open; not a valid live signal"})
                elif prev != "EXPIRED":
                    ev.update({"entry_date": str(cal[e].date()), "entry_px": float(epx)})
                    if xi is None:
                        k = len(cal) - e
                        s_now = float(s[-1]) if np.isfinite(s[-1]) else None
                        if s_now is not None and s_now > -s_close:
                            act = f"SELL at tomorrow's open: the s-score is back to {s_now:.2f} (above {-s_close:+.2f})."
                        elif ts and k >= ts - 1:
                            act = "SELL at tomorrow's close: time limit reached."
                        else:
                            act = f"HOLD: s-score {s_now:.2f} has not recovered to {-s_close:+.2f} yet." if s_now is not None else "HOLD."
                        ev.update({"state": "OPEN", "session": int(k), "s_now": s_now, "mark": float(c[-1]),
                                   "unrealized": E.net_return(epx, c[-1], 0.0, cost), "action": act})
                    else:
                        net = E.net_return(epx, xpx, div, cost)
                        ev.update({"state": "CLOSED", "exit_date": str(cal[xi].date()), "exit_px": float(xpx), "reason": why, "net": net,
                                   "win": bool(net > 0), "hold": int(xi - e + 1), "action": None})
            if ev["state"] != prev or (ev["state"] == "OPEN" and ev.get("_k") != ev.get("session")):
                ev["_k"] = ev.get("session")
                new.append({**ev, "observed_at": now_utc()})
    mx = cfg["portfolios"]["LONG_ONLY"]["max_positions"]
    pend = sorted([e for e in events.values() if "portfolio" not in e and e["state"] == "ENTRY_NEXT_OPEN"], key=lambda e: (e["signal_date"], e["rank"]))
    for e in pend:
        held = [x for x in events.values() if x.get("portfolio") and x["state"] in ("OPEN", "ENTRY_NEXT_OPEN")]
        if any(x["sym"] == e["sym"] for x in held):
            e["portfolio"], e["portfolio_note"] = False, "Skipped: already held"
        elif len(held) >= mx:
            e["portfolio"], e["portfolio_note"] = False, f"Skipped: the model already holds {mx}"
        else:
            e["portfolio"], e["portfolio_note"] = True, "In the model's paper portfolio"
    for e in events.values():
        if "portfolio" not in e and e["state"] in ("OPEN", "CLOSED"):
            e["portfolio"], e["portfolio_note"] = False, "Not allocated"
    evs = sorted(events.values(), key=lambda e: (e["signal_date"], -(e.get("rank") or 0)), reverse=True)
    snap = S.iloc[-1].dropna().sort_values()
    out = {"model": "ASAE stage 1", "generated": now_utc(), "data_through": str(last.date()), "go_live": go_live, "variant": variant, "status": status,
           "rule": {"s_open": s_open, "s_close": s_close, "time_stop": ts}, "market_healthy": healthy,
           "today": sorted([e for e in today if e["signal_date"] == str(last.date())], key=lambda e: e["rank"]),
           "open": [e for e in evs if e["state"] == "OPEN"], "closed": [e for e in evs if e["state"] == "CLOSED"][:300],
           "forward": fwd([e for e in evs if e["state"] == "CLOSED" and e.get("portfolio")]),
           "scores_today": {"n": int(len(snap)), "most_negative": [[k, round(float(v), 2)] for k, v in snap.head(15).items()],
                            "most_positive": [[k, round(float(v), 2)] for k, v in snap.tail(5).items()]}}
    return out, {"go_live": go_live, "events": events}, new


def _pending(sym, s, ok, s_open, n):
    """A signal at the very last close (no next bar yet) as a pending row."""
    t = n - 1
    if ok[t] and np.isfinite(s[t]) and s[t] < -s_open:
        return [(t, None, None, None, None, None, 0.0)]
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--synthetic")
    a = ap.parse_args()
    cfg = json.loads(CFG_PATH.read_text())
    summary = json.loads(SUMMARY.read_text())
    if a.synthetic:
        px = {p.stem: clean_px(pd.read_pickle(p)) for p in Path(a.synthetic).glob("*.pkl")}
        members, sectors = [k for k in px if k != "SPY"], {}
    else:
        from . import data as D
        mem = D.membership(refresh=not a.offline)
        members = sorted(mem["current"])
        sectors = {k: v.get("sector") for k, v in mem["current"].items()}
        px = {k: clean_px(v) for k, v in D.prices(sorted(set(members) | {"SPY"}), refresh_days=1e9 if a.offline else 0.2, start="2024-06-01").items()}
    state = json.loads(STATE_IN.read_text()) if STATE_IN.exists() else {}
    out, st, new = plan(cfg, summary, px, members, sectors, state)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "plan.json").write_text(json.dumps(clean(out)))
    (OUT / "state.json").write_text(json.dumps(clean(st)))
    with open(OUT / "signals.jsonl", "a") as f:
        for r in new:
            f.write(json.dumps(clean(r)) + "\n")
    print(f"asae live: data through {out['data_through']}, variant {out['variant']} ({out['status']}), {len(out['today'])} buys, "
          f"{len(out['open'])} open, {len(out['closed'])} closed, {len(new)} ledger records")


if __name__ == "__main__":
    main()
