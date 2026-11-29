# Swing Model

**Live site: https://parthavpatel12-maker.github.io/swing-model/**

## Version 2 (current): leaders on dips, healthy markets only, fixed risk

Each evening the site gives a plain trade plan for the next open:

- **Which stocks to buy, and why** (market healthy, a 6-month leader, an uptrend, a short dip).
- **Entry, stop-loss, target, risk-to-reward and sell-by date**, drawn on a chart.
- **Position size from your account and risk setting.** A stop-out costs about the amount you chose to risk.
- **What to do with each open trade:** hold, raise the stop, or sell.
- **Broker order steps** and an earnings warning.

### The rules ([`config/swing_v2.json`](config/swing_v2.json), frozen before the real run)

1. **Market healthy:** SPY above its 200-day average. Otherwise there are no new trades.
2. **Uptrend:** price above its 200-day average, and the 50-day above the 200-day.
3. **Strength filter:** 6-month strength percentile among all eligible tickers. The variants use the top 20%, the top 50%, or no filter.
4. **Entry:** 2-day RSI below 10, 3 down days, a 10-day low, or a 20-day breakout. Buy at the next open.
5. **Exit:**
   - The stop is 2 × ATR below the entry.
   - The exit is one of: a 1:2 target, a 1:3 target, a 3×ATR trailing stop, or a close above the 5-day average.
   - Each has a time limit.
6. **Size:** risk 1% of equity per trade, with at most 20% of equity in one position and at most 10 positions. Idle money is either kept in cash or parked in SPY while the market is healthy.

### How it is tested

48 variants are scored against random entries on the same day with the same exit, with a Holm correction. They are chosen on 2006–2020 data only. Every variant is reported on:

- **1998–2005**, which no version has touched and which includes the dot-com crash.
- **2021–2026**, which v1 had already seen when v2 was designed.

The benchmarks are SPY buy-and-hold, and SPY held only while it is above its 200-day average.

```bash
python -m swing.research2     # v2 research -> out/research_v2/summary.json
python -m swing.live2         # tomorrow's plan -> out/live_v2/plan.json
```

### Result of the first real-data run

No v2 variant passed the predeclared tests.

- **The best variants did well before 2021.** They returned about 15–22% a year in 1998–2005 (SPY 4.6%) and about 10–12% in 2006–2020, with drawdowns near −21%.
- **They broke down in 2021–2026:** about −3% to +6% a year, with −30% to −52% drops, while SPY returned 13.7%.
- **None** beat SPY on risk-adjusted return in 2021–2026.

What the site shows instead (v2.0.1 display rules, added after the run, which change no test):

- The **market-light rule**: hold SPY while it is above its 200-day average, otherwise cash.
- An **experimental watchlist**, labelled on every card as failed and for paper trading only, with its own forward record.

## Version 1 (archived)

Version 1's results are kept at [`/v1/`](https://parthavpatel12-maker.github.io/swing-model/v1/). The rest of this file describes v1.


Daily, long-only swing-trade signals (holds of 1 to 60 trading days) for S&P 500 stocks and 24 liquid ETFs. Each signal says when to enter, where the target and stop are, and the latest exit date, together with how often that exact rule actually won on data it never saw while being built.

It is separate from [PT Terminal](https://github.com/parthavpatel12-maker/stock-terminal). Paper trading and research only. Nothing connects to a broker.

## Three views of the same research

| View | What it optimises | How it is chosen (development + validation data only) |
|---|---|---|
| **Recommended** | Win often **and** make money | Highest win rate among variants that beat random entries in development (95% block-bootstrap lower bound > 0, Holm-adjusted p < 0.05 across all variants), stay ahead in validation, make money after costs, and keep the average of the worst 5% of trades no worse than −10% |
| **High win rate** | Win as often as possible | The three highest win rates, shown with their average loss, worst trade and edge over random entries, so the cost of a high win rate is visible |
| **Max profit** | Return per unit of risk | Highest paper-portfolio Sharpe ratio among variants that beat random entries in both development and validation |

The untouched test period (2021 to today) is reported once and is never used to choose anything.

## Why "90–99% accurate" is not the goal it sounds like

Exits such as "+1% target, no stop" win about 90% of the time even when entries are **random**, because small targets are hit often and losses are left to run. On synthetic random-walk markets this project's 90%+ variants won 91–93% of trades and still lost money. The site therefore shows every win rate next to the win rate of **random entries on the same day with the same exit**, and a setup counts only if it beats them.

## How it is tested

- **Frozen rules.** Every entry, exit, cost, period and selection rule is in [`config/swing_v1.json`](config/swing_v1.json) and was fixed before any real data was run. The changelog records the changes made during synthetic validation, all before the first real run.
- **10 entry rules × their exits = 66 variants.**
  - Pullback entries: RSI(2), consecutive down closes, lower Bollinger band, IBS and ATR pullbacks, all within an uptrend.
  - A breakout entry, plus a no-trend control.
  - Exits: signal, time, target/stop, ATR-based, and high-win-rate no-stop exits.
- **Execution.**
  - Signals are computed at the close, and trades enter at the next open.
  - Targets and stops fill at their price, or at the open if the price gaps through them.
  - If a day's range contains both the target and the stop, the stop is assumed to fill first.
  - Costs are 10 bps per side for stocks and 5 for ETFs; a stressed run doubles them. Dividends are included.
- **Benchmark.** Random entries (every 10th eligible day per ticker) with the same exit rule, matched on the **same entry day**. Holding-time differences are corrected with the long-run drift.
- **Statistics.** Intervals use a 4-week moving-block bootstrap, so signals from the same market move are not treated as independent. p-values use the bootstrap standard error, and the Holm correction covers all 66 variants.
- **Portfolio.** $100,000; 10% of equity per position; at most 10 positions, one per ticker; cash earns nothing. It is compared with SPY with dividends reinvested.
- **Universe.** Point-in-time S&P 500 membership, reconstructed from Wikipedia's dated change log, plus the ETFs.

### Validation before any real data

| Synthetic market | Result |
|---|---|
| Pure noise (random walk with drift, volatility clustering, real intraday paths) | Average excess +0.03% across all variants; 0 of 66 significant after Holm; **no Recommended model** |
| Planted short-term reversal (strong) | Found: 24 eligible variants; the chosen model beat random entries again in the untouched test |

These controls exposed and fixed four flaws, each now covered by the rules above:

- A "mean > 0" criterion, which a rising market passes on its own.
- A month-matched benchmark, which leaks look-ahead into the comparison.
- Holding-time drift.
- Bootstrap p-values floored at 1/resamples, which made the Holm correction impossible to pass.

## Live signals

After each U.S. close, GitHub Actions scans the current S&P 500 and the ETFs with the same code used in the research. Each signal is appended to the `ledger` branch with the time the system first saw it. A signal first seen after its entry open is marked expired and never counted. Past records are never rewritten.

## Reproduce

```bash
pip install yfinance pandas numpy scipy lxml pytest
python -m pytest tests -q                 # fills, gaps, stops, indicators, ledger replay, holidays, portfolio slots
python -m swing.research                  # about 20 years of data; writes out/research/summary.json
python -m swing.live                      # today's scan; writes out/live/live.json
python tests/synthetic.py /tmp/noise noise 1 && python -m swing.research --synthetic /tmp/noise   # negative control
```

## Known limits

- **Survivorship bias.** Former S&P 500 members that are no longer on Yahoo cannot be tested, which flatters pullback strategies on stocks. ETFs are unaffected.
- **Order of intraday moves.** Daily bars can't show it; the same-bar rule assumes the worse case.
- **Fills.** Real fills in fast markets can be worse than the open.
- **Approximate dates.** Displayed planned dates use an NYSE holiday approximation.

Not investment advice. You make every decision.
