"""Weekly-review checks, 4 Dec 2026: small targets and the 0.5% stop cap (Phil agreed "1 2 3 yes", 4 Dec 2026)

Replays the last 60 trading days (FTSE 100, £100 a trade, 10p costs, up to 5 open and 10 a day, one per share,
15-minute data delay) under TODAY's live rules: the fill check, stop at most 0.5% from the fill (from 19 Nov),
target left at least the stop, and take profit at half the target (from 13 Nov). Variants set in advance
(4 Dec 2026, before any results):

  L. Baseline: today's live rules as above.
  J. As L, plus skip a trade whose full target at the fill is under half the share's typical daily move
     (weekly-review suggestion 1; step 12 tested this with the old 0.9% stop cap and it was worse).
  W. As L, but with the old 0.9% stop cap instead of 0.5% (weekly-review suggestion 3: is the tighter cap
     helping?). If W beats L in both halves with luck under 5%, the 0.5% cap is hurting.

A variant "helps" only if its day totals beat L in BOTH halves (split at the middle day) AND a random sign-flip
test of the day-by-day differences says luck would do as well under 5% of the time. Paper research only: live
trading is unchanged; any switch needs Phil's agreement.

    python ftse_weekly_checks_backtest.py --out results/ftse_weekly_checks.xlsx
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook

import ftse_backtest as bt
import ftse_entry_check_backtest as ec
import ftse_exit_lock_backtest as el
import ftse_feasibility_backtest as fb
import ftse_trade_scanner as sc

TIGHT_STOP_PCT, OLD_STOP_PCT = 0.5, 0.9
SMALL_TARGET = 0.5
LUCK_LIMIT = el.LUCK_LIMIT
NAMES = {
    "L": "L. Today's live rules (0.5% stop cap, half target; baseline)",
    "J": "J. As L, skip targets under half a typical day's move",
    "W": "W. As L, but the old 0.9% stop cap",
}


def rules_check(max_stop_pct: float):
    """The live entry rules with a given stop cap."""
    def check(row, result) -> bool:
        if not ec.half_left(row, result):
            return False
        fill, stop, target = float(result["fill"]), float(row["stop"]), float(row["target"])
        risk = abs(fill - stop)
        if risk / fill * 100 > max_stop_pct:
            return False
        return abs(target - fill) >= el.MIN_TARGET_VS_STOP * risk
    return check


def small_target_check(intraday: dict, base):
    cache: dict[tuple[str, str], float | None] = {}

    def check(row, result) -> bool:
        if not base(row, result):
            return False
        key = (row["ticker"], str(row["day"]))
        if key not in cache:
            frame = intraday[row["ticker"]]
            day_end = pd.Timestamp(row["day"]).tz_localize(frame.index.tz) + pd.Timedelta(days=1)
            cache[key] = sc.typical_daily_move_pct(frame[frame.index < day_end])
        typical = cache[key]
        if not typical:
            return True
        fill = float(result["fill"])
        return abs(float(row["target"]) - fill) / fill * 100 >= SMALL_TARGET * typical
    return check


def half_target_trades(trades: pd.DataFrame, intraday: dict, key: str) -> pd.DataFrame:
    """Each completed trade's result under the half-target exit."""
    done = trades[trades["status"] == "done"] if not trades.empty else trades
    rows = []
    for _, t in done.iterrows():
        row = t.to_dict()
        start = fb.fill_candle(row)
        bars = fb.day_bars(intraday[row["ticker"]], start)
        fill = float(row["fill"])
        _, price, why = el.path_exit(bars, row["direction"], fill, float(row["stop"]), float(row["target"]), "B")
        rows.append({"variant": key, "day": row["day"], "ticker": row["ticker"], "side": row["direction"],
                     "setup": row.get("setup"), "fill_time": start.strftime("%H:%M"), "fill": fill,
                     "stop_pct": abs(fill - float(row["stop"])) / fill * 100,
                     "target_pct": abs(float(row["target"]) - fill) / fill * 100,
                     "how": why, "net_gbp": el.net(row["direction"], fill, price)})
    return pd.DataFrame(rows)


def compare(days: pd.DataFrame, counts: dict[str, int]) -> pd.DataFrame:
    split = days["day"].iloc[len(days) // 2]
    first = days["day"] < split
    rng = np.random.default_rng(204)
    rows = []
    for key in ["L", "J", "W"]:
        total = days[key]
        row = {"Variant": NAMES[key], "Days": len(days), "Trades": int(counts[key]), "Total (£)": float(total.sum()),
               "Per trade (£)": float(total.sum() / max(1, counts[key])),
               "First half (£)": float(total[first].sum()), "Second half (£)": float(total[~first].sum()),
               "Winning days": float((total > 0).mean()), "Worst day (£)": float(total.min()),
               "Best day (£)": float(total.max()), "Split at": split}
        if key != "L":
            diff = (total - days["L"]).to_numpy()
            row["Better than L: first half"] = bool(total[first].sum() > days["L"][first].sum())
            row["Better than L: second half"] = bool(total[~first].sum() > days["L"][~first].sum())
            row["Luck as good"] = el.sign_flip_luck(diff, rng)
            row["Helps"] = bool(row["Better than L: first half"] and row["Better than L: second half"]
                                and row["Luck as good"] is not None and row["Luck as good"] < LUCK_LIMIT)
        rows.append(row)
    return pd.DataFrame(rows)


def run(args) -> int:
    universe = [c for c in sc.load_universe(Path(args.universe)) if c.kind != "trust" and c.index == "FTSE 100"]
    if args.limit:
        universe = universe[:args.limit]
    tickers = [c.yahoo_ticker for c in universe]
    print(f"Downloading 15-minute candles for {len(tickers)} FTSE 100 shares...")
    intraday = {t: sc.drop_untraded_bars(sc.completed_candles(f, "15m"))
                for t, f in sc.fetch_many(tickers, "15m", "60d").items()}
    intraday = {t: f for t, f in intraday.items() if len(f) > 100}
    ideas = fb.replay(universe, intraday, 15, args.warmup_days, args.workers, args.data_delay)
    if ideas.empty:
        print("No ideas.")
        return 1
    now = pd.Timestamp.now(tz=sc.UK_TZ)

    tight, old = rules_check(TIGHT_STOP_PCT), rules_check(OLD_STOP_PCT)
    checks = {"L": tight, "J": small_target_check(intraday, tight), "W": old}
    per_trade = pd.concat([half_target_trades(ec.live_trader(ideas, intraday, now, check), intraday, key)
                           for key, check in checks.items()], ignore_index=True)
    days = per_trade.pivot_table(index="day", columns="variant", values="net_gbp", aggfunc="sum").fillna(0.0)
    for key in checks:
        if key not in days.columns:
            days[key] = 0.0
    days = days.sort_index().reset_index()
    counts = per_trade["variant"].value_counts().reindex(list(checks), fill_value=0).to_dict()
    table = compare(days, counts)

    # Trades W takes that L does not: stops between 0.5% and 0.9%.
    w = per_trade[per_trade["variant"] == "W"]
    wide = w[w["stop_pct"] > TIGHT_STOP_PCT]
    verdict = [f"FTSE 100, {days['day'].iloc[0]} to {days['day'].iloc[-1]} ({len(days)} trading days with trades), "
               "today's live rules (fill check, stop at most 0.5% from the fill, target left at least the stop, "
               "half-target exit), 15-minute data delay. A variant helps only if it beats L in both halves and a "
               f"sign-flip test says luck would do as well under {LUCK_LIMIT:.0%} of the time."]
    for _, r in table.iterrows():
        head = "" if r["Variant"].startswith("L.") else ("HELPS. " if r.get("Helps") else "does not help. ")
        luck = f"; luck as good {r['Luck as good']:.0%}" if pd.notna(r.get("Luck as good")) else ""
        verdict.append(f"{r['Variant']}: {head}{int(r['Trades'])} trades, £{r['Total (£)']:+.2f} "
                       f"({r['Per trade (£)'] * 100:+.1f}p a trade; first half £{r['First half (£)']:+.2f}, second "
                       f"£{r['Second half (£)']:+.2f}); {r['Winning days']:.0%} winning days{luck}.")
    verdict.append(f"Under the 0.9% cap, trades with stops between 0.5% and 0.9%: {len(wide)} trades, "
                   f"£{wide['net_gbp'].sum():+.2f} ({wide['net_gbp'].mean() * 100 if len(wide) else 0:+.1f}p a trade); "
                   f"stops of 0.5% or less: {len(w) - len(wide)} trades, £{(w['net_gbp'].sum() - wide['net_gbp'].sum()):+.2f}.")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Verdict"
    ws.cell(1, 1, "Weekly checks: small targets and the 0.5% stop cap").font = bt.Font(name="Arial", bold=True, size=13)
    for n, line in enumerate(verdict, 3):
        bt.note(ws, n, line)
    ws.column_dimensions["A"].width = 150
    fb.write_sheet(wb, "Variants", table, ["Each variant's day totals against L (today's live rules)."],
                   pct=["Winning days", "Luck as good"])
    fb.write_sheet(wb, "Days", days, ["Day totals (£) under each variant."])
    per_trade.round(3).to_csv(out.with_name(out.stem + "_trades.csv"), index=False)
    saved = sc.save_workbook(wb, out)
    out.with_suffix(".json").write_text(json.dumps(
        {"generated": datetime.now(sc.UK_TZ).strftime("%Y-%m-%d %H:%M"), "verdict": verdict,
         "variants": table.astype(object).where(table.notna(), None).to_dict("records")}, indent=1, default=str))
    for line in verdict:
        print(line)
    print(f"Workbook saved: {saved}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Weekly-review checks backtest (4 Dec 2026)")
    parser.add_argument("--universe", default=str(sc.UNIVERSE_PATH))
    parser.add_argument("--warmup-days", type=int, default=12)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 2)
    parser.add_argument("--data-delay", type=int, default=15)
    parser.add_argument("--out", default="results/ftse_weekly_checks.xlsx")
    sys.exit(run(parser.parse_args()))


if __name__ == "__main__":
    main()
