"""data_guard.py - price-history hygiene and split reconciliation for the ETF book.

Why this exists (bug fix, 2026-12-14):
  Yahoo (auto_adjust=True) handles NSE ETF splits inconsistently. Sometimes it
  rescales the whole history after a split (GOLDADD, Aug 2026), sometimes it never
  does (PSUBANK, LICMFGOLD and ~25 others), and occasionally it returns a bad bar
  (NV20 on 2026-12-11: an index level of 12,778 instead of ~15, volume 0).
  The paper traders stored share counts in the old units, so a split was booked
  as a ~90% loss, and unadjusted splits looked like crashes to the momentum score.

What it does:
  clean_history()  drops bad ticks and back-adjusts unadjusted splits so every
                   series is continuous in today's share units.
  clean_all()      runs clean_history() over every sheet of ETF_OHLCV.xlsx.
  reconcile_lots() puts paper-trading lots (qty, buy price) on the same share basis
                   as the cleaned price file, by comparing each lot's recorded buy
                   price with the cleaned close on its buy date.

Run `python data_guard.py` to clean ETF_OHLCV.xlsx in place (a raw copy is kept as
ETF_OHLCV_raw.xlsx) and write data_quality_log.csv.
"""
import math
import os

import numpy as np
import pandas as pd

JUMP = 1.8            # a one-day close ratio beyond 1.8x (or below 1/1.8) is never a real ETF move
TOL = 0.15            # split ratio within 15% of a whole ratio (GROWWGOLD split on a -9.5% gold day = 11.2x)
NICE = (2, 3, 4, 5, 10, 20, 25, 50, 100, 200, 500, 1000)
MAX_GAP_DAYS = 60     # history before a gap longer than this is stale (BANKIETF: 2-year hole) and is dropped
REVERT_WINDOW = 10    # a jump that reverses within 10 bars is a bad tick, not a split
REVERT_BAND = 1.5     # "reverses" = back within 1.5x of the pre-jump close
PRICE_COLS = ["Open", "High", "Low", "Close"]


def nice_factor(x):
    """If x (old price / new price) is a whole split ratio, return it (f>1 split, f<1
    reverse split); otherwise None."""
    if x is None or not np.isfinite(x) or x <= 0:
        return None
    inverse = x < 1
    y = 1.0 / x if inverse else x
    f = min(NICE, key=lambda n: abs(math.log(y / n)))      # nearest whole ratio (log distance)
    if abs(y / f - 1) <= TOL:
        return 1.0 / f if inverse else float(f)
    return None


def _jump_positions(close):
    r = close[1:] / close[:-1]
    return np.where((r > JUMP) | (r < 1 / JUMP))[0] + 1


def clean_history(df, sym=""):
    """Return (clean_df, events). clean_df is sorted by Date with bad ticks removed and
    unadjusted splits back-adjusted (prices / f, volume * f before the split date)."""
    d = df.copy()
    d["Date"] = pd.to_datetime(d["Date"])
    for c in PRICE_COLS + ["Volume"]:
        if c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce").astype(float)
    d = (d.dropna(subset=["Close"]).loc[lambda x: x["Close"] > 0]
           .sort_values("Date").drop_duplicates("Date", keep="last").reset_index(drop=True))
    events = []
    gaps = d["Date"].diff().dt.days
    if (gaps > MAX_GAP_DAYS).any():
        cut = int(gaps[gaps > MAX_GAP_DAYS].index[-1])
        events.append(dict(symbol=sym, date=d.at[cut, "Date"].date(), prev_close=d.at[cut - 1, "Close"],
                           close=d.at[cut, "Close"], kind="stale_history_truncated", bars=cut, factor=np.nan))
        d = d.iloc[cut:].reset_index(drop=True)
    start = 1
    while True:
        close = d["Close"].to_numpy()
        pos = [p for p in _jump_positions(close) if p >= start]
        if not pos:
            break
        i = pos[0]
        base, new = close[i - 1], close[i]
        ev = dict(symbol=sym, date=d.at[i, "Date"].date(), prev_close=base, close=new)

        # 1) bad tick (or a short run of bad bars) that reverts to the old level
        k = next((j for j in range(i + 1, min(i + 1 + REVERT_WINDOW, len(d)))
                  if 1 / REVERT_BAND <= close[j] / base <= REVERT_BAND), None)
        if k is not None:
            events.append({**ev, "kind": "bad_tick_dropped", "bars": k - i, "factor": np.nan})
            d = d.drop(index=range(i, k)).reset_index(drop=True)
            start = i
            continue

        # 2) unadjusted split: rescale everything before it to today's share units
        f = nice_factor(base / new)
        if f is not None:
            d.loc[: i - 1, [c for c in PRICE_COLS if c in d.columns]] /= f
            if "Volume" in d.columns:
                d.loc[: i - 1, "Volume"] *= f
            events.append({**ev, "kind": "split_back_adjusted", "bars": 0, "factor": f})
            start = i + 1
            continue

        # 3) a wild last bar that is not a split ratio cannot be confirmed: drop it
        if i == len(d) - 1:
            events.append({**ev, "kind": "bad_last_bar_dropped", "bars": 1, "factor": np.nan})
            d = d.drop(index=i).reset_index(drop=True)
            break

        # 4) anything else is left alone but reported
        events.append({**ev, "kind": "unexplained_jump_kept", "bars": 0, "factor": np.nan})
        start = i + 1
    return d, events


def clean_all(etfs, verbose=False):
    """Clean every sheet of {symbol: DataFrame}. Returns (clean_dict, events_df)."""
    out, events = {}, []
    for sym, df in etfs.items():
        if df is None or df.empty or "Close" not in df.columns:
            out[sym] = df
            continue
        out[sym], ev = clean_history(df, sym)
        events.extend(ev)
    ev_df = pd.DataFrame(events, columns=["symbol", "date", "kind", "factor", "bars", "prev_close", "close"])
    if verbose and not ev_df.empty:
        print(f"[DATA GUARD] {len(ev_df)} price-history repairs: "
              + ", ".join(f"{k}={v}" for k, v in ev_df["kind"].value_counts().items()))
    return out, ev_df


def close_on(df, date):
    """Last close on or before `date` (df must be cleaned: Date is datetime)."""
    s = df.loc[df["Date"] <= pd.Timestamp(date), "Close"]
    return float(s.iloc[-1]) if len(s) else None


def reconcile_lots(pstate, etfs, label=""):
    """Bring one profile's open lots onto the cleaned file's share basis.
    A lot's recorded buy price was that day's close, so price / clean_close(date)
    should be ~1; if it is a whole split ratio f, the ETF has split since:
    qty *= f, price /= f (reverse splits pay cash for the fractional share).
    Returns a list of change records; mutates pstate."""
    changes = []
    for sym, lots in pstate.get("open_lots", {}).items():
        df = etfs.get(sym)
        if df is None or not lots:
            continue
        for lot in lots:
            ref = close_on(df, lot["date"])
            if not ref:
                continue
            f = nice_factor(lot["price"] / ref)
            if f is None:
                continue
            old_qty, old_price = lot["qty"], lot["price"]
            new_qty_exact = old_qty * f
            new_qty = int(math.floor(new_qty_exact + 1e-9))
            cash_in_lieu = (new_qty_exact - new_qty) * ref if f < 1 else 0.0
            lot["qty"], lot["price"] = new_qty, old_price / f
            pstate["cash"] = pstate.get("cash", 0.0) + cash_in_lieu
            changes.append(dict(book=label, symbol=sym, lot_date=lot["date"], factor=f,
                                old_qty=old_qty, new_qty=new_qty, old_price=old_price,
                                new_price=lot["price"], cash_in_lieu=round(cash_in_lieu, 2)))
        if sym in pstate.get("holdings", {}):
            pstate["holdings"][sym] = int(sum(l["qty"] for l in lots))
    return changes


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "ETF_OHLCV.xlsx")
    raw = os.path.join(here, "ETF_OHLCV_raw.xlsx")
    sheets = pd.read_excel(src, sheet_name=None)
    clean, ev = clean_all(sheets, verbose=True)
    import shutil
    shutil.copy2(src, raw)
    with pd.ExcelWriter(src, engine="openpyxl") as w:
        for sym, df in clean.items():
            df.to_excel(w, sheet_name=str(sym)[:31], index=False)
    ev.to_csv(os.path.join(here, "data_quality_log.csv"), index=False)
    print(f"[DATA GUARD] cleaned {len(clean)} sheets -> {src} (raw copy: {raw}); log -> data_quality_log.csv")
