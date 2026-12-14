# Indian ETF Momentum Rotation — Cross-Sectional Ranking on NSE ETFs

Rank-momentum rotation over the NSE ETF universe, rebalanced weekly, bi-weekly or
monthly, in three risk profiles, benchmarked against NIFTY 50 with real FIFO lot
accounting and costs charged at 0.10% per side.

**All nine configurations beat NIFTY 50 on CAGR, Sharpe *and* maximum drawdown**
over 2022-10 → 2026-04.

[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Best Sharpe](https://img.shields.io/badge/best%20Sharpe-1.30%20vs%20NIFTY%200.32-success.svg)](#results)
[![Data integrity](https://img.shields.io/badge/split%20adjustment-audited-informational.svg)](#the-bug-that-mattered-more-than-the-signal)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

---

## Results

<p align="center"><img src="results/nav_drawdown_biweekly.png" width="940" alt="Bi-weekly ETF momentum portfolio NAV growth against NIFTY 50, with underwater drawdown plot showing all three risk profiles drawing down less than the benchmark"></p>

₹10,00,000 initial capital, net of 0.10%-per-side costs, Oct 2022 → Apr 2026.

| Schedule | Profile | CAGR | Sharpe | Max DD | Calmar | Rebalances |
|---|---|---:|---:|---:|---:|---:|
| Weekly | Conservative | **20.47%** | 1.15 | −11.17% | 1.83 | 122 |
| Weekly | Balanced | 17.05% | 1.10 | −9.18% | 1.86 | 142 |
| Weekly | Aggressive | 17.53% | 1.20 | −9.19% | 1.91 | 143 |
| **Bi-weekly** | **Conservative** | **21.05%** | **1.30** | **−8.62%** | **2.44** | **80** |
| **Bi-weekly** | **Balanced** | 18.45% | 1.28 | **−7.37%** | **2.50** | 77 |
| Bi-weekly | Aggressive | 17.38% | 1.22 | −7.67% | 2.27 | 84 |
| Monthly | Conservative | **21.35%** | 1.17 | −9.58% | 2.23 | 41 |
| Monthly | Balanced | 17.37% | 1.05 | −8.70% | 2.00 | 41 |
| Monthly | Aggressive | 15.91% | 0.92 | −10.09% | 1.58 | 42 |
| — | **NIFTY 50** | **6.33 – 8.60%** | **0.10 – 0.32** | **−12.56 to −15.49%** | 0.43 – 0.69 | — |

Full tables in [`results/`](results/), one CSV per schedule, written directly from
the backtest workbooks.

**Why the consistency matters more than the best cell.** A fragile result shows one
winning configuration surrounded by failures. Here 9 of 9 frequency × profile
combinations beat the benchmark on all three measures at once, and the *lowest*
Sharpe in the grid (0.92) is still roughly three times NIFTY's best (0.32). The
grid is the evidence; the 21.35% is not.

**Bi-weekly is the sweet spot.** It posts the best Calmar in every profile while
trading half as often as weekly — 80 rebalances against 122. That is consistent
with the general pattern in this research: the slower book wins, because cost and
turnover are usually the binding constraint rather than signal quality.

---

## The bug that mattered more than the signal

On **14 December 2026** this project found, and fixed, a data-integrity defect
large enough to invalidate the previous results. The fix is in
[`data_guard.py`](data_guard.py), and it is the part of this repository worth
reading first.

**Yahoo Finance handles NSE ETF splits inconsistently.** For some tickers it
rescales the entire history after a split (GOLDADD, Aug 2026). For others it never
does — PSUBANK, LICMFGOLD and roughly 25 more. And occasionally it returns a bar
that is simply wrong: **NV20 on 2026-12-11 came back as an index level of 12,778
instead of ≈15, with volume 0.**

Two consequences, both silent:

1. **The paper books recorded share counts in pre-split units**, so a 10-for-1
   split was booked as a ≈90% loss on an otherwise healthy position.
2. **An unadjusted split looks like a crash to a momentum score** — so the ranking
   was actively penalising ETFs that had done nothing wrong.

`data_guard.py` detects a one-day close ratio beyond 1.8× (no real ETF moves that
far), matches it against a list of plausible split ratios within 15% tolerance,
back-adjusts the series into current share units, drops bad ticks, and writes
[`results/data_quality_log.csv`](results/data_quality_log.csv). A raw copy of the
price file is preserved before any adjustment.

`repair_paper_books.py` then reconciles the open paper-trading lots onto the same
share basis by comparing each lot's recorded buy price against the cleaned close on
its buy date. Eleven repairs were applied — every one of them logged with symbol,
date, quantity, price and cash impact in
[`results/repair_log_20261214.csv`](results/repair_log_20261214.csv):

```
w/Conservative, split_sale_repaired, GOLDADD, 2026-08-28, 13100 @ 15.36 — "factor 10, was 1310 sh"
w/Balanced,     duplicate_lot_reversed, PHARMABEES, 2026-12-11, 1465 @ 31.12
biw/Aggressive, split_sale_repaired, PSUBANK, 2026-07-17, 10 @ 84.14 — "factor 10, was 1 sh"
```

**The results above are the post-fix re-run.** An earlier review of this book, from
7 November 2026, reported a materially different and worse grid — including one
configuration at CAGR 13.1% / Sharpe 0.58 / −17.5% drawdown that no longer exists.
Those numbers were contaminated by this defect. They are superseded, and this note
exists so nobody cites them.

> Corporate actions are where retail backtests quietly die. A split that your data
> vendor adjusts for in one ticker and not another produces a ranking signal that
> is partly measuring its own data errors — and nothing in the Sharpe ratio tells
> you that is happening.

---

## The strategy

### Eligibility, then ranking

An ETF must first clear two absolute filters — **close above its 200-day moving
average**, and **positive 6-month return**. Only survivors are ranked. This is what
keeps the book out of falling instruments that still rank well relative to a
falling peer group, which pure cross-sectional ranking cannot do on its own.

Surviving ETFs are scored on percentile ranks:

```
Momentum    = 0.40·rank(6m return) + 0.30·rank(3m return) + 0.30·rank(12m return)

Final_Score = 0.60·Momentum
            + 0.25·rank(6m return − NIFTY 6m return)      relative strength
            + 0.15·rank(−3m realised volatility)          low-vol tilt
```

No machine learning. Three lookbacks and three blend weights — few enough that
there is very little to overfit, which is precisely why a Sharpe of 1.3 here is
more believable than the same number from a 500-configuration search.

### Portfolio construction

| Profile | Holdings | Max equity ETFs in a BEAR regime |
|---|---:|---:|
| Conservative | 5 | 2 |
| Balanced | 8 | 3 |
| Aggressive | 10 | 5 |

Equal weight, with a **rank buffer** — an existing holding is kept while it stays
within `Rank ≤ N+2`, so a one-place slip does not trigger a round trip. A
NIFTY-based regime switch rotates into gold and other non-equity ETFs when the
benchmark is in a bear state, and the per-underlying cap prevents the book from
holding five different ETFs that all track the same index.

### Accounting

Real FIFO lot accounting with pro-rata brokerage, 0.10% charged per side. Weekly,
bi-weekly and monthly are **separate implementations** rather than one
parameterised runner, so comparing them is comparing three codebases — reviewed
before use, and worth knowing about.

---

## Reproduce

```bash
git clone https://github.com/masa12012004/indian-etf-momentum.git
cd indian-etf-momentum
python -m venv .venv && .venv/bin/pip install -r requirements.txt

python update_data.py        # fetch adjusted daily ETF + NIFTY data (yfinance)
python data_guard.py         # clean splits and bad ticks — run before any backtest
python backtest_biw.py       # bi-weekly: the best risk-adjusted configuration
python portfolio_biw.py      # current snapshot + Word/Excel report
python paper_biw.py          # maintain simulated portfolio state
```

| Script family | Purpose |
|---|---|
| `strategy_{w,biw,m}.py` | Rank ETFs, describe rebalance actions |
| `backtest_{w,biw,m}.py` | Historical simulation vs NIFTY, export workbook + figures |
| `portfolio_{w,biw,m}.py` | Portfolio snapshots, Word/Excel reports |
| `paper_{w,biw,m}.py` | Local simulated-portfolio state (`state_paper_*.json`) |
| `data_guard.py` | **Split and bad-tick reconciliation — run this first** |
| `repair_paper_books.py` | Put existing paper lots on the cleaned share basis |
| `update_data.py` / `nifty_ohlc.py` | Data acquisition |

Universe, classification and price files are **not redistributed** — see
[`docs/data.md`](docs/data.md) for the required inputs. Configuration constants and
date windows are embedded in each script's `main()`; read them before running.

Paper state files are simulated accounting, not evidence of execution quality.
Keep them private and use separate working copies for independent experiments.

---

## Honest limitations

1. **Three and a half years, one regime.** Oct 2022 → Apr 2026 was largely a rising
   Indian market. A −7% to −11% maximum drawdown has never met a 2008 or a March
   2020, and this book is long-only equity ETFs with a regime switch, not a hedge.
2. **The score weights were hand-chosen.** `0.6/0.25/0.15` and `0.4/0.3/0.3` were
   not selected on a held-out block. **This is the single piece of validation the
   project is missing** — the right fix is to re-fit them on 2022–2024 only and
   report 2025–2026 untouched.
3. **Universe survivorship.** The ETF list is a current snapshot, so ETFs that were
   delisted or never gathered assets are absent. Smaller than the equity
   survivorship problem — ETFs rarely die — but not zero.
4. **0.10% per side is optimistic for thin ETFs.** It is reasonable for NIFTYBEES
   and GOLDBEES, and generous for narrow sector ETFs that trade at wide spreads and
   at premiums or discounts to iNAV. A minimum average-daily-value filter on the
   universe would make the cost assumption honest.
5. **Three separate implementations** for the three frequencies, with some
   duplicated calculation. Review assumptions before comparing across them.
6. **No live execution record.** Paper tracking is simulated. Realised slippage
   against the 10 bps assumption is the one number no backtest can produce.

### What I would check first, as a reviewer

**(a)** Whether the result survives re-fitting the score weights on a train block —
limitation 2 is the gap between "this is a good backtest" and "this is a validated
strategy". **(b)** Whether the post-fix improvement over the November grid is
entirely the data repair, or partly the eight extra months of data the re-run
picked up; those two changes landed together. **(c)** Whether the bi-weekly
advantage survives an ADV floor on the universe, since the slower book holds its
positions longer and is therefore more exposed to the thin-ETF spread assumption.

---

## Repository layout

```
.
├── strategy_{w,biw,m}.py     ranking and rebalance logic
├── backtest_{w,biw,m}.py     historical simulation vs NIFTY 50
├── backtest_steps.py         shared simulation steps
├── portfolio_{w,biw,m}.py    snapshots and reports
├── paper_{w,biw,m}.py        simulated portfolio state
├── data_guard.py             split / bad-tick reconciliation  ← run first
├── repair_paper_books.py     lot reconciliation after a split fix
├── update_data.py            yfinance ETF + NIFTY download
├── docs/data.md              required input files
└── results/
    ├── summary_{weekly,biweekly,monthly}.csv   the tables above
    ├── nav_drawdown_*.png                      NAV + underwater plots
    ├── data_quality_log.csv                    every adjustment made
    └── repair_log_20261214.csv                 every paper-book repair
```

## License

MIT — see [LICENSE](LICENSE).

**Not investment advice.** Historical simulation on a single market regime, with
the limitations listed above. Paper-trading state is simulated accounting and is
not a live track record.
