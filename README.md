# FTSE Trader

Phil's paper-trading research on FTSE 100 and FTSE 250 shares. **Nothing here places real orders. It is a test of screening models, not trading advice.**

Reliability update: [plain-English notes for Phil](docs/RELIABILITY_NOTES_FOR_PHIL.md),
including missing-price handling and how to read recovered results. [Technical details and historical impact](docs/RELIABILITY_REVIEW.md).

**Today's progress:** [FTSE Trader Today](https://philwright210458-blip.github.io/ftse-trader/), a web page rebuilt after every scan and the 17:05 results (`ftse_site.py`, workflow `pages.yml`).

## What runs automatically (Mon-Fri, on GitHub)

The timers are on cron-job.org; each one starts a GitHub workflow.

| Time (UK) | Workflow | What it does | Results |
| --- | --- | --- | --- |
| (by hand only) | FTSE Full Scan (`full_scan.yml`) | Scans every share for range and reclaim setups. Not on a timer since 21 Oct 2026: the watch scans scan every share themselves | `ftse_scan_latest.xlsx`, `scan_data/` |
| 06:50 | Results and dividend calendar; biggest movers (two Claude scheduled tasks, from 7 Dec 2026, plan steps 15 and 16) | The calendar task lists FTSE 100 shares with results, trading updates, ex-dividend dates or AGMs today; the movers task takes yesterday's biggest risers and fallers, finds out why they moved and says whether each may Carry on, Turn back or is Unclear today. Both feed the 07:06 picker. From 7 Dec the scanner also acts on them (Phil's choice, setting `research_skips_from`): it skips every idea on a share with results or a trading update that day, and ideas against a movers call with confidence 4 or 5. The trade notes record `event_day`, `event_type` and `mover_expect` for every trade, and the daily moves file scores each movers call (`mover_right`); trades are unchanged (`ftse_research.py`) | `scan_data/research/<date>/` |
| 07:06 | Morning picker (Claude scheduled task, not a GitHub workflow) | Reads overnight news and market mood; writes up to 10 FTSE 100 shares marked Buy or Sell, plus any to Avoid, to `scan_data/picker/<date>.csv`. From 26 Oct 2026 the scanner only labels ideas with the picker's view (agrees / opposes / avoid / no view); trades are unchanged until the research has been measured (`--picker filter` would let it skip and prioritise ideas, `--picker off` ignores it) | `scan_data/picker/` |
| 08:31, then every 15 min to 16:46 | FTSE Watch (`watch.yml`) | Scans every share again; live mock trades (FTSE 100 shares only) at trigger points: every idea that passes the rules is taken, up to 5 open at once (a closed trade frees its slot), 10 a day, one per share | `ftse_scan_latest.xlsx`, `scan_data/live_mock_trades.csv` |
| 17:05 | FTSE Outcomes (`outcomes.yml`) | Scores the live mock trades (sheet **Live Mock Trades**: one totals row with the comparison with every idea, then each completed trade from row 5; sheet **Daily**: running balance chart; sheet **Notes**: explanations); also runs the momentum and structure paper traders, and saves the trade notes (`scan_data/trade_notes.csv`: the trade-feasibility and autopsy checklist for every completed live mock trade; recorded features, not rules) | `ftse_outcomes.xlsx`, `ftse_momentum_live.xlsx`, `ftse_momentum_live_no_filter.xlsx`, `ftse_structure_live.xlsx` |

Workflows run by hand from the Actions tab: **FTSE Momentum Chance Test** (plan step 6: the monthly momentum model against random portfolios under the same rules; `results/ftse_momentum_chance.xlsx`), **FTSE Momentum Backtest**, **FTSE Feasibility Backtest** (the 15-minute scanner replayed through the live trader with the chance test; `results/ftse_feasibility.xlsx`), **FTSE Entry Check Backtest**, **FTSE Model Check Backtest**, **FTSE Stop/Target Backtest**, **FTSE Backtest** and **FTSE MA-zone Daily Backtest**. They save their workbooks in `results/`. Finished experiments (zone overhaul, scan limits, dip method, structure chance test, day trader, range v2, MA trailing, data check) were removed on 3 Nov 2026; their results that the plan cites are still in `results/`, and the code is in the Git history (pull requests #81–#84 and earlier).

## The models

| Model | Code | Status |
| --- | --- | --- |
| 15-minute range and breakout scanner (the live one) | `ftse_trade_scanner.py`, `ftse_live_mock.py`, `ftse_outcomes.py` | Running; backtest negative after costs. From 21 Oct 2026 it also skips shares seen both ways, needs a rejection candle for range trades and a fresh close 0.5 ATR beyond the edge for reclaims; from 23 Oct it also skips ideas whose target would not pay at least 1.5x the possible loss after costs (`--no-entry-rules` turns these off); from 26 Oct each target is capped at the smaller of 2% and the share's typical daily move over the previous 10 days, before the costs check (`--target-cap-pct 0` turns it off); from 28 Oct a trade is skipped if the entry price (next candle's open) leaves less than half the planned room to the stop (`FILL_CHECK_ROOM` in `ftse_execution.py`) |
| Trend pullback (idea 17) | `ftse_pullback.py` (tested by `ftse_backtest.py`) | Rejected |
| Range model version 2 (Patrick Nill's method, rebuilt) | removed 3 Nov 2026 (in Git history) | Rejected on shares and the index |
| Claude's model: monthly momentum | `ftse_momentum.py` (backtest), `ftse_momentum_chance.py` (chance test: beats random portfolios), `ftse_momentum_live.py` (paper trading from 30 Oct 2026; plus a comparison portfolio without the market filter from 3 Nov 2026, `ftse_momentum_live_no_filter.xlsx`) | Paper trading |
| Daily structure pullback (idea 24, Market Structure report) | `ftse_structure.py`, `ftse_structure_live.py` (paper trading from 22 Oct 2026, £250 a trade, results in `ftse_structure_live.xlsx`) | Paper trading; failed the chance test on 2 Nov 2026 (random days did better) |

## Scanner settings (from 30 Oct 2026)

`config/scanner.json` holds live scanner settings, all **off** by default (explained in `ftse_settings.py`):
`ignore_partial_candles` (only use candles that ended `data_delay_minutes` ago, because Yahoo's London prices are
about 15 minutes late), `chase_limit_pct` + `chase_from` (skip fills too far beyond the 9 EMA in the trade's
direction), `no_breakouts_before` (no breakout trades from scans before this time) and, ON from 4 Nov 2026, the fill rules `max_stop_pct` (skip a stop more than 0.9% from the fill) and `min_target_vs_stop` (skip a target left smaller than the stop), and, ON from 13 Nov 2026, `target_fraction` 0.5 (take profit halfway to the scanner's target), and, ON from 19 Nov 2026, `tight_stop_pct` 0.5 with `tight_stop_from` (skip a stop more than 0.5% from the fill, so a stop-out costs about 60p at most; earlier trades keep the 0.9% cap). Switch one on only with
Phil's agreement and note the date in `changed`. Each scan prints which settings are on.

## Folders and files

- `ftse_universe.csv`: the 350 shares (the `type` column marks investment trusts).
- `scan_data/`: the live history (setups, runs, outcomes, live mock trades, momentum orders). Don't edit by hand.
  `outcomes.csv` is the old version 1 results, kept for reference; `outcomes.v2.csv` retains the previous results; `outcomes.v3.csv` uses the shared execution rules.
- `results/`: backtest workbooks.
- `tests/`: automatic checks (`python -m unittest discover -s tests`). They run on every pull request.
- `docs/`: `IDEAS.md` (copy of the ideas register; the Claude Doc is the master), `LEGACY_SCANNER.md` (the scanner guide and its rules) and the reliability notes.
- The research app Ashley built (never switched on) and the private scans dashboard (switched off) were removed on 3 Nov 2026; they are in the Git history if ever wanted.
- `ftse_sessions.py`: London trading days and hours, used by everything.
- `requirements.txt` / `requirements.lock`: the Python packages (exact versions in the lock file).

## Running on a computer

```
pip install -r requirements.txt
python ftse_trade_scanner.py --exclude-trusts        # full scan
python ftse_trade_scanner.py --watch                 # re-check the shortlist
python ftse_outcomes.py                              # score ideas, update ftse_outcomes.xlsx
```

Yahoo's prices can be up to 15 minutes behind; check a share against your broker before relying on any price.
