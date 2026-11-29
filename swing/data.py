"""
Data layer (network). Everything fetched is cached under data/raw so research is reproducible from the cache.
  - S&P 500 membership: current list (Wikipedia "List of S&P 500 companies") + dated change log
    ("Historical components of the S&P 500"), reconstructed backward into point-in-time intervals
  - Daily prices: Yahoo Finance via yfinance, auto_adjust=False (split-adjusted OHLC, cash dividends)
"""
from __future__ import annotations

import io
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = Path(os.environ.get("SWING_RAW", ROOT / "data" / "raw"))
UA = "SwingModelResearchBot/1.0 (https://github.com/parthavpatel12-maker/swing-model; daily, cached) python-urllib"
START = "2004-06-01"


def log(*a):
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}]", *a, flush=True)


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ------------------------------------------------------------- membership
def membership(refresh=False) -> dict:
    """Returns {"current": {ticker: {name, sector, industry}}, "intervals": {ticker: [[start, end|None], ...]},
    "changes": n, "earliest_change": date}. Reconstructed backward from today's list using dated changes."""
    path = RAW / "sp500_membership.json"
    if path.exists() and (not refresh or (time.time() - path.stat().st_mtime) < 20 * 3600):   # at most one fetch a day
        return json.loads(path.read_text())
    try:
        return _membership_fetch(path)
    except Exception as e:                       # e.g. HTTP 429 from Wikipedia: fall back to the saved copy
        if path.exists():
            log(f"membership: fetch failed ({e}); using the cached copy from {datetime.fromtimestamp(path.stat().st_mtime, timezone.utc):%Y-%m-%d}")
            return json.loads(path.read_text())
        raise


def _membership_fetch(path) -> dict:
    html = _get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies").decode("utf-8", "ignore")
    tables = pd.read_html(io.StringIO(html))
    cur_t = next(t for t in tables if "Symbol" in [str(c) for c in t.columns])
    current = {}
    for _, r in cur_t.iterrows():
        s = str(r["Symbol"]).strip().replace(".", "-")
        current[s] = {"name": r.get("Security"), "sector": r.get("GICS Sector"), "industry": r.get("GICS Sub-Industry")}
    # the dated change log lives in its own article since 2026
    hist_html = _get("https://en.wikipedia.org/wiki/Historical_components_of_the_S%26P_500").decode("utf-8", "ignore")
    cand = pd.read_html(io.StringIO(hist_html)) + tables

    def flat(t):
        t = t.copy()
        if isinstance(t.columns, pd.MultiIndex):
            t.columns = [" ".join(str(x) for x in c if "Unnamed" not in str(x)).strip() for c in t.columns]
        else:
            t.columns = [str(c) for c in t.columns]
        return t
    ch_t = None
    for t in cand:
        t = flat(t)
        cols = t.columns
        if any(c.startswith("Added") for c in cols) and any(c.startswith("Removed") for c in cols) and any("date" in c.lower() for c in cols):
            ch_t = t
            break
    if ch_t is None:
        raise RuntimeError("S&P 500 change log table not found")
    dcol = next(c for c in ch_t.columns if "date" in c.lower())
    acol = next(c for c in ch_t.columns if c.startswith("Added") and ("Ticker" in c or "Symbol" in c))
    rcol = next(c for c in ch_t.columns if c.startswith("Removed") and ("Ticker" in c or "Symbol" in c))
    rname = next((c for c in ch_t.columns if c.startswith("Removed") and "Security" in c), None)
    changes = []
    for _, r in ch_t.iterrows():
        d = pd.to_datetime(str(r[dcol]), errors="coerce")
        if pd.isna(d):
            continue
        add = re.sub(r"\[.*?\]", "", r[acol]).strip().replace(".", "-") or None if isinstance(r[acol], str) else None
        rem = re.sub(r"\[.*?\]", "", r[rcol]).strip().replace(".", "-") or None if isinstance(r[rcol], str) else None
        changes.append((d.strftime("%Y-%m-%d"), add, rem, r.get(rname) if rname else None))
    changes.sort(key=lambda x: x[0], reverse=True)
    # walk backward: members today; a change on date d (added A, removed R) means before d: A not member, R member
    intervals: dict[str, list] = {s: [[None, None]] for s in current}   # [start, end) ; None = open
    names = {s: v["name"] for s, v in current.items()}
    for d, add, rem, rnm in changes:
        if add and add in intervals and intervals[add] and intervals[add][-1][0] is None:
            intervals[add][-1][0] = d
        if rem:
            intervals.setdefault(rem, []).append([None, d])
            if rnm and rem not in names:
                names[rem] = rnm
    out = {"generated": datetime.now(timezone.utc).isoformat(), "current": current, "intervals": intervals,
           "names": names, "changes": len(changes), "earliest_change": changes[-1][0] if changes else None}
    RAW.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out))
    return out


def is_member(intervals: list, day: str) -> bool:
    for s, e in intervals:
        if (s is None or day >= s) and (e is None or day < e):
            return True
    return False


# ------------------------------------------------------------- prices

# ------------------------------------------------------------- prices
def prices(tickers: list[str], refresh_days: float = 1.0, start: str | None = None) -> dict[str, pd.DataFrame]:
    """Daily split-adjusted OHLCV + Dividends per ticker, cached as one pickle per ticker."""
    import yfinance as yf

    pdir = RAW / ("px" if not start or start == START else f"px_{start[:4]}")   # separate cache per history depth
    pdir.mkdir(parents=True, exist_ok=True)
    need = []
    for t in tickers:
        f = pdir / f"{t}.pkl"
        if not f.exists() or (time.time() - f.stat().st_mtime) / 86400 > refresh_days:
            need.append(t)
    log(f"prices: {len(tickers)} tickers, {len(need)} to download")
    for i in range(0, len(need), 80):
        chunk = need[i:i + 80]
        try:
            df = yf.download(chunk, start=start or START, interval="1d", auto_adjust=False, actions=True, group_by="ticker",
                             threads=True, progress=False, timeout=60)
        except Exception as e:
            log(f"prices: chunk {i} failed: {e}")
            continue
        for t in chunk:
            try:
                sub = df[t] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.dropna(subset=["Close"])
                if len(sub) < 30:
                    continue
                sub.index = pd.DatetimeIndex(sub.index).tz_localize(None).normalize()
                keep = [c for c in ["Open", "High", "Low", "Close", "Volume", "Dividends", "Stock Splits"] if c in sub]
                sub[keep].to_pickle(pdir / f"{t}.pkl")
            except Exception:
                pass
        time.sleep(1.0)
    out = {}
    for t in tickers:
        f = pdir / f"{t}.pkl"
        if f.exists():
            out[t] = pd.read_pickle(f)
    return out


