"""repair_paper_books.py - one-off, idempotent repair of the paper books (2026-12-14).

Undoes the damage done by the two bugs fixed in paper_*.py:
  1. Split bug: a lot bought before an ETF split was sold at the post-split price
     with the pre-split share count (GOLDADD 1:10, Aug 2026; PSUBANK 1:10, Jul 2026),
     booking a fake ~90% loss and losing that cash in the simulation.
     -> ledger row re-stated in post-split shares; the missing sale proceeds are
        credited to cash today (the book does not get the return that cash would
        have earned since the sale date).
  2. Double-rebalance bug: a held ETF that was still a target was topped up twice
     (identical lots on 2026-12-11).
     -> the duplicate lot is reversed at its own price and its cost refunded.
Open lots are also put on the cleaned price file's share basis (reconcile_lots).

Safe to re-run: repaired rows and removed lots no longer match the rules.
Writes repair_log_<date>.csv. Back up state/ledger files before the first run.
"""
import json
import os
import sys
from collections import Counter

import pandas as pd

from data_guard import clean_all, close_on, nice_factor, reconcile_lots

STARTING_CAPITAL = 1_000_000.0
SELL_COST = 0.001
FREQS = ["w", "biw", "m"]
PROFILES = ["Conservative", "Balanced", "Aggressive"]
DRY_RUN = "--dry-run" in sys.argv


def ledger_implied_equity(ledger, pstate, etfs):
    closed = ledger[ledger["Date Sold"].notna()]
    realised = (closed["Sale Proceeds"] - closed["Invested Amount"] - closed["Transaction Cost"]).sum()
    unreal = 0.0
    for sym, lots in pstate["open_lots"].items():
        last = float(etfs[sym]["Close"].iloc[-1])
        unreal += sum(l["qty"] * (last - l["price"]) - l["brokerage"] for l in lots)
    return STARTING_CAPITAL + realised + unreal


def state_equity(pstate, etfs):
    return pstate["cash"] + sum(q * float(etfs[s]["Close"].iloc[-1]) for s, q in pstate["holdings"].items())


def main():
    etfs, _ = clean_all(pd.read_excel("ETF_OHLCV.xlsx", sheet_name=None))
    log, summary = [], []
    for fr in FREQS:
        state_file = f"state_paper_{fr}.json"
        with open(state_file) as f:
            master = json.load(f)
        for ptype in PROFILES:
            ps = master[ptype]
            book = f"{fr}/{ptype}"
            xlsx = f"paperTrade_paper_{fr}_{ptype}.xlsx"
            ledger = pd.read_excel(xlsx) if os.path.exists(xlsx) else pd.DataFrame()
            eq_before = state_equity(ps, etfs)
            gap_before = eq_before - ledger_implied_equity(ledger, ps, etfs) if not ledger.empty else float("nan")

            # 1) duplicate lots from the double-rebalance bug
            for sym, lots in ps["open_lots"].items():
                key = lambda l: (l["date"], round(l["price"], 4), l["qty"], l.get("score"), l.get("rank"), l.get("weight"))
                seen, keep = Counter(), []
                for lot in lots:
                    seen[key(lot)] += 1
                    if seen[key(lot)] == 1:
                        keep.append(lot)
                        continue
                    refund = lot["qty"] * lot["price"] + lot["brokerage"]
                    ps["cash"] += refund
                    ps["holdings"][sym] -= lot["qty"]
                    log.append(dict(book=book, kind="duplicate_lot_reversed", symbol=sym, date=lot["date"],
                                    qty=lot["qty"], price=lot["price"], cash_change=round(refund, 2)))
                ps["open_lots"][sym] = keep
                if sym in ps["holdings"] and ps["holdings"][sym] <= 0:
                    del ps["holdings"][sym]

            # 2) open lots onto the cleaned share basis
            for c in reconcile_lots(ps, etfs, book):
                log.append(dict(book=book, kind="open_lot_split_adjusted", symbol=c["symbol"], date=c["lot_date"],
                                qty=c["new_qty"], price=c["new_price"], cash_change=c["cash_in_lieu"],
                                note=f"factor {c['factor']:g}: {c['old_qty']}@{c['old_price']:.2f}"))

            # 3) closed rows bought in pre-split units but sold in post-split units
            if not ledger.empty:
                if "Note" not in ledger.columns:
                    ledger["Note"] = ""
                ledger["Note"] = ledger["Note"].fillna("").astype(str)
                for i, r in ledger[ledger["Date Sold"].notna()].iterrows():
                    df = etfs.get(r["Symbol"])
                    if df is None:
                        continue
                    ref_buy, ref_sell = close_on(df, r["Date Bought"]), close_on(df, r["Date Sold"])
                    if not ref_buy or not ref_sell:
                        continue
                    f_buy = nice_factor(r["Buy Price"] / ref_buy)
                    f_sell = nice_factor(r["Sell Price"] / ref_sell)
                    if f_buy is None or f_sell is not None:
                        continue            # consistent basis (or both pre-split): nothing to fix
                    old_qty, new_qty = int(r["Qty"]), int(round(r["Qty"] * f_buy))
                    sell = float(r["Sell Price"])
                    credit = (new_qty - old_qty) * sell * (1 - SELL_COST)
                    ps["cash"] += credit
                    ledger.at[i, "Qty"] = new_qty
                    ledger.at[i, "Buy Price"] = round(r["Buy Price"] / f_buy, 4)
                    ledger.at[i, "Sale Proceeds"] = round(new_qty * sell, 2)
                    ledger.at[i, "Gross P&L"] = round(new_qty * sell - r["Invested Amount"], 2)
                    ledger.at[i, "Transaction Cost"] = round(r["Brokerage (Buy)"] + new_qty * sell * SELL_COST, 2)
                    ledger.at[i, "Note"] = (f"split 1:{f_buy:g} repaired 2026-12-14: was {old_qty} sh @ "
                                            f"{r['Buy Price']:.2f}, sale under-credited by {credit:,.2f}")
                    log.append(dict(book=book, kind="split_sale_repaired", symbol=r["Symbol"], date=r["Date Sold"],
                                    qty=new_qty, price=sell, cash_change=round(credit, 2),
                                    note=f"factor {f_buy:g}, was {old_qty} sh"))

            eq_after = state_equity(ps, etfs)
            gap_after = eq_after - ledger_implied_equity(ledger, ps, etfs) if not ledger.empty else float("nan")
            summary.append(dict(book=book, equity_before=round(eq_before), equity_after=round(eq_after),
                                return_after=f"{eq_after / STARTING_CAPITAL - 1:+.2%}", cash_after=round(ps["cash"]),
                                state_minus_ledger_before=round(gap_before), state_minus_ledger_after=round(gap_after)))
            if not DRY_RUN and not ledger.empty:
                ledger.to_excel(xlsx, index=False)
        if not DRY_RUN:
            with open(state_file, "w") as f:
                json.dump(master, f, indent=4)

    log_df = pd.DataFrame(log)
    print(("DRY RUN - nothing written\n" if DRY_RUN else "") + (log_df.to_string(index=False) if len(log_df) else "no repairs needed"))
    print(pd.DataFrame(summary).to_string(index=False))
    if not DRY_RUN and len(log_df):
        log_df.to_csv("repair_log_20261214.csv", index=False)


if __name__ == "__main__":
    main()
