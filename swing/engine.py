"""
Indicators, entry signals and the trade simulator (daily bars, long only).
All rules are documented in config/swing_v1.json; tests/test_engine.py checks them against hand calculations.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd


# ------------------------------------------------------------------ indicators
def sma(c: pd.Series, n: int) -> pd.Series:
    return c.rolling(n, min_periods=n).mean()


def wilder(x: pd.Series, n: int) -> pd.Series:
    """Wilder smoothing: first value = simple mean of the first n values, then prev + (x - prev) / n."""
    v = x.to_numpy(float)
    out = np.full(len(v), np.nan)
    ok = np.where(np.isfinite(v))[0]
    if len(ok) < n:
        return pd.Series(out, index=x.index)
    s = ok[0]
    if not np.all(np.isfinite(v[s:s + n])):
        return pd.Series(out, index=x.index)
    out[s + n - 1] = v[s:s + n].mean()
    for i in range(s + n, len(v)):
        out[i] = out[i - 1] + ((v[i] if np.isfinite(v[i]) else out[i - 1]) - out[i - 1]) / n
    return pd.Series(out, index=x.index)


def rsi(c: pd.Series, n: int = 2) -> pd.Series:
    d = c.diff()
    g, l = wilder(d.clip(lower=0), n), wilder((-d).clip(lower=0), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = 100 - 100 / (1 + g / l)
    r = r.where(l > 0, 100.0).where(g.notna())
    return r.where(~((g == 0) & (l == 0)), 50.0)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1, skipna=False)
    tr.iloc[0] = df["High"].iloc[0] - df["Low"].iloc[0]
    return wilder(tr, n)


def down_streak(c: pd.Series) -> pd.Series:
    dn = (c < c.shift()).astype(int).to_numpy()
    out = np.zeros(len(dn), int)
    for i in range(1, len(dn)):
        out[i] = out[i - 1] + 1 if dn[i] else 0
    return pd.Series(out, index=c.index)


def indicators(df: pd.DataFrame) -> pd.DataFrame:
    c = df["Close"]
    x = pd.DataFrame(index=df.index)
    x["sma5"], x["sma10"], x["sma20"], x["sma200"] = sma(c, 5), sma(c, 10), sma(c, 20), sma(c, 200)
    x["rsi2"] = rsi(c, 2)
    x["atr14"] = atr(df, 14)
    rng = df["High"] - df["Low"]
    x["ibs"] = ((c - df["Low"]) / rng).where(rng > 0, 0.5)
    x["bb_low"] = x["sma20"] - 2 * c.rolling(20, min_periods=20).std(ddof=0)
    x["down"] = down_streak(c)
    x["hi55"] = c >= c.rolling(55, min_periods=55).max()
    x["ret3"] = c / c.shift(3) - 1
    x["ret126"] = c / c.shift(126) - 1
    x["adv20"] = (c * df["Volume"]).rolling(20, min_periods=20).mean()
    x["trend"] = c > x["sma200"]
    return x


def entry_signals(df: pd.DataFrame, x: pd.DataFrame, market_ok: pd.Series) -> dict[str, pd.Series]:
    c = df["Close"]
    t = x["trend"].fillna(False)
    m = market_ok.reindex(df.index).fillna(False).astype(bool)
    r2 = x["rsi2"]
    sig = {
        "RSI2_5": t & (r2 < 5),
        "RSI2_10": t & (r2 < 10),
        "RSI2_10_MKT": t & m & (r2 < 10),
        "DOWN3": t & (x["down"] >= 3),
        "DOWN4": t & (x["down"] >= 4),
        "BBLOW": t & (c < x["bb_low"]),
        "IBS15": t & (x["ibs"] < 0.15) & (c < x["sma5"]),
        "ATRPB": t & (c < x["sma10"] - 1.5 * x["atr14"]),
        "RSI2_10_ANY": (r2 < 10) & x["sma200"].notna(),
        "BRK55": t & m & x["hi55"].fillna(False),
    }
    return {k: v.fillna(False).astype(bool) for k, v in sig.items()}


RANK = {"pullback": "ret3", "breakout": "ret126"}          # pullback: most negative first; breakout: highest first

# ------------------------------------------------------------------ exits
@dataclass(frozen=True)
class Exit:
    id: str
    hold: int                       # time stop: close of session `hold` (entry day = session 1)
    tp_pct: float | None = None
    sl_pct: float | None = None
    tp_atr: float | None = None
    sl_atr: float | None = None
    cond: str | None = None         # signal exit at the next open when true at a close: "above_sma5", "rsi70", "below_sma20"


EXITS = {
    "SMA5": Exit("SMA5", 10, cond="above_sma5"),
    "RSI70": Exit("RSI70", 10, cond="rsi70"),
    "T5": Exit("T5", 5),
    "TP3_SL5": Exit("TP3_SL5", 10, tp_pct=0.03, sl_pct=0.05),
    "ATR1_2": Exit("ATR1_2", 10, tp_atr=1.0, sl_atr=2.0),
    "TP1_NOSTOP": Exit("TP1_NOSTOP", 20, tp_pct=0.01),
    "TP2_NOSTOP": Exit("TP2_NOSTOP", 30, tp_pct=0.02),
    "TRAIL20": Exit("TRAIL20", 60, sl_atr=2.0, cond="below_sma20"),
    "TP10_SL5": Exit("TP10_SL5", 40, tp_pct=0.10, sl_pct=0.05),
    "T20": Exit("T20", 20),
}
PULLBACK_EXITS = ["SMA5", "RSI70", "T5", "TP3_SL5", "ATR1_2", "TP1_NOSTOP", "TP2_NOSTOP"]
BREAKOUT_EXITS = ["TRAIL20", "TP10_SL5", "T20"]


def exit_condition(df: pd.DataFrame, x: pd.DataFrame, cond: str | None) -> np.ndarray:
    c = df["Close"]
    if cond == "above_sma5":
        return (c > x["sma5"]).fillna(False).to_numpy()
    if cond == "rsi70":
        return (x["rsi2"] > 70).fillna(False).to_numpy()
    if cond == "below_sma20":
        return (c < x["sma20"]).fillna(False).to_numpy()
    return np.zeros(len(c), bool)


def levels(entry_px: float, atr_sig: float, ex: Exit):
    tp = entry_px * (1 + ex.tp_pct) if ex.tp_pct else (entry_px + ex.tp_atr * atr_sig if ex.tp_atr and np.isfinite(atr_sig) else None)
    sl = entry_px * (1 - ex.sl_pct) if ex.sl_pct else (entry_px - ex.sl_atr * atr_sig if ex.sl_atr and np.isfinite(atr_sig) else None)
    return tp, sl


def simulate(O, H, L, C, cond, t: int, ex: Exit, atr_sig: float):
    """One trade for a signal at the close of bar t. Returns (entry_i, entry_px, exit_i, exit_px, reason, tp, sl)
    or None if there is no next bar / no opening price. reason 'open' = data ended before the exit."""
    n = len(O)
    e = t + 1
    if e >= n or not math.isfinite(O[e]) or O[e] <= 0:
        return None
    px = O[e]
    tp, sl = levels(px, atr_sig, ex)
    last = e + ex.hold - 1
    k = e
    while k < n:
        o, h, l, c = O[k], H[k], L[k], C[k]
        if k > e:  # gap at the open (the entry fill is the open itself, so no gap on the entry day)
            if sl is not None and o <= sl:
                return e, px, k, o, "stop", tp, sl
            if tp is not None and o >= tp:
                return e, px, k, o, "target", tp, sl
        hit_sl = sl is not None and l <= sl
        hit_tp = tp is not None and h >= tp
        if hit_sl:                                   # stop first when both are inside the range
            return e, px, k, sl, "stop", tp, sl
        if hit_tp:
            return e, px, k, tp, "target", tp, sl
        if k == last:
            return e, px, k, c, "time", tp, sl
        if cond[k]:
            if k + 1 < n and math.isfinite(O[k + 1]):
                return e, px, k + 1, O[k + 1], "signal", tp, sl
            return e, px, None, c, "open", tp, sl
        k += 1
    return e, px, None, C[n - 1], "open", tp, sl


def net_return(entry_px, exit_px, div, cost):
    return (exit_px * (1 - cost) + div - entry_px * (1 + cost)) / (entry_px * (1 + cost))


def ticker_trades(sym: str, df: pd.DataFrame, x: pd.DataFrame, sig: dict, member: np.ndarray | None, is_etf: bool, cfg: dict) -> list[tuple]:
    """Every signal of every variant for one ticker (one trade per signal, overlap allowed here; the
    one-position-per-ticker rule is applied later). Rows: (variant, sym, sig_i, entry_i, exit_i, entry_px, exit_px,
    reason, div, rank, tp, sl)."""
    O, H, L, C = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    dv = df["Dividends"].to_numpy(float) if "Dividends" in df else np.zeros(len(df))
    cdiv = np.concatenate([[0.0], np.cumsum(np.nan_to_num(dv))])          # cdiv[i+1] = sum dv[0..i]
    U = cfg["universe"]
    liquid = ((df["Close"] >= U["min_price"]) & ((x["adv20"] >= U["min_adv20_usd"]) | is_etf)).to_numpy(copy=True)
    if member is not None:
        liquid &= member
    atrv = x["atr14"].to_numpy(float)
    conds = {}
    out = []
    for ent in cfg["entries"]:
        fam = ent["family"]
        s = sig[ent["id"]].to_numpy() & liquid
        idx = np.where(s)[0]
        if not len(idx):
            continue
        rk = x[RANK[fam]].to_numpy(float)
        for exid in (PULLBACK_EXITS if fam == "pullback" else BREAKOUT_EXITS):
            ex = EXITS[exid]
            if ex.cond not in conds:
                conds[ex.cond] = exit_condition(df, x, ex.cond)
            cond = conds[ex.cond]
            v = f"{ent['id']}|{exid}"
            for t in idx:
                r = simulate(O, H, L, C, cond, int(t), ex, atrv[t])
                if r is None:
                    continue
                e, epx, xi, xpx, why, tp, sl = r
                div = float(cdiv[xi + 1] - cdiv[e + 1]) if xi is not None else 0.0
                out.append((v, sym, int(t), e, xi, float(epx), float(xpx), why, div, float(rk[t]) if np.isfinite(rk[t]) else 0.0, tp, sl))
    return out


def one_per_ticker(tr: pd.DataFrame) -> pd.DataFrame:
    """Keep a signal only if the ticker is not already held in the same variant (entry after the previous exit)."""
    tr = tr.sort_values(["variant", "sym", "sig_i"])
    keep = np.zeros(len(tr), bool)
    last_v, last_s, busy_until = None, None, -1
    for j, (v, s, e, xi) in enumerate(zip(tr["variant"].to_numpy(), tr["sym"].to_numpy(), tr["entry_i"].to_numpy(), tr["exit_i"].to_numpy())):
        if v != last_v or s != last_s:
            last_v, last_s, busy_until = v, s, -1
        if e > busy_until:
            keep[j] = True
            busy_until = (xi if xi == xi and xi is not None else 10 ** 9)
    return tr[keep]


def baseline_trades(sym: str, df: pd.DataFrame, x: pd.DataFrame, member: np.ndarray | None, is_etf: bool, cfg: dict, every: int = 10) -> list[tuple]:
    """Matched random-entry control: every `every`-th eligible day (same price/liquidity/membership filters, no setup
    condition), traded with each exit rule exactly like a signal. Rows: (exit_id, sym, sig_i, entry_i, exit_i, entry_px,
    exit_px, reason, div)."""
    O, H, L, C = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    dv = df["Dividends"].to_numpy(float) if "Dividends" in df else np.zeros(len(df))
    cdiv = np.concatenate([[0.0], np.cumsum(np.nan_to_num(dv))])
    U = cfg["universe"]
    ok = ((df["Close"] >= U["min_price"]) & ((x["adv20"] >= U["min_adv20_usd"]) | is_etf) & x["sma200"].notna()).to_numpy(copy=True)
    if member is not None:
        ok &= member
    off = sum(map(ord, sym)) % every                      # deterministic stagger across tickers
    idx = np.where(ok)[0]
    idx = idx[(idx % every) == off]
    atrv = x["atr14"].to_numpy(float)
    out, conds = [], {}
    for exid, ex in EXITS.items():
        if ex.cond not in conds:
            conds[ex.cond] = exit_condition(df, x, ex.cond)
        for t in idx:
            r = simulate(O, H, L, C, conds[ex.cond], int(t), ex, atrv[t])
            if r is None:
                continue
            e, epx, xi, xpx, why, _, _ = r
            div = float(cdiv[xi + 1] - cdiv[e + 1]) if xi is not None else 0.0
            out.append((exid, sym, int(t), e, xi, float(epx), float(xpx), why, div))
    return out
