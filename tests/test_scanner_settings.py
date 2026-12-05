import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pandas as pd

import ftse_live_mock as lm
import ftse_settings as fs
from ftse_execution import simulate

UK = "Europe/London"


class SettingsFileTests(unittest.TestCase):
    def test_shipped_file_is_valid(self):
        raw = json.loads(fs.SETTINGS_PATH.read_text())
        self.assertTrue(set(fs.DEFAULTS) <= set(raw), "every setting is listed in config/scanner.json")
        settings = fs.load()
        self.assertIn(fs.candle_delay_minutes(settings), (0, 15))
        self.assertTrue(fs.describe(settings).startswith("Scanner settings"))

    def test_defaults_are_off(self):
        self.assertEqual(fs.candle_delay_minutes(fs.DEFAULTS), 0)
        self.assertEqual(fs.chase_kwargs(fs.DEFAULTS), {})
        self.assertIsNone(fs.DEFAULTS["no_breakouts_before"])

    def test_missing_or_broken_file_means_off(self):
        folder = Path(tempfile.mkdtemp())
        self.assertEqual(fs.load(folder / "none.json"), fs.DEFAULTS)
        (folder / "bad.json").write_text("{not json")
        self.assertEqual(fs.load(folder / "bad.json"), fs.DEFAULTS)

    def test_switched_on(self):
        path = Path(tempfile.mkdtemp()) / "s.json"
        path.write_text(json.dumps({"ignore_partial_candles": True, "data_delay_minutes": 15, "chase_limit_pct": 0.5,
                                    "chase_from": "2026-11-02", "no_breakouts_before": "09:00"}))
        settings = fs.load(path)
        self.assertEqual(fs.candle_delay_minutes(settings), 15)
        self.assertEqual(fs.chase_kwargs(settings), {"chase_limit_pct": 0.5, "chase_from": "2026-11-02"})
        self.assertIn("no breakout trades before 09:00", fs.describe(settings))

    def test_chase_needs_both_limit_and_date(self):
        self.assertEqual(fs.chase_kwargs({"chase_limit_pct": 0.5, "chase_from": None}), {})
        self.assertEqual(fs.chase_kwargs({"chase_limit_pct": None, "chase_from": "2026-11-02"}), {})


def candles(prices, start="2026-11-02 08:00"):
    index = pd.date_range(start, periods=len(prices), freq="15min", tz=UK)
    return pd.DataFrame({"open": prices, "high": [p + 0.2 for p in prices], "low": [p - 0.2 for p in prices],
                         "close": prices, "volume": 1000.0}, index=index)


class ChaseCheckTests(unittest.TestCase):
    def setUp(self):
        # 12 flat candles at 100, then the entry candle opens at 101 (1% above the 9 EMA of about 100)
        self.data = candles([100.0] * 12 + [101.0] * 22)
        self.signal = pd.Timestamp("2026-11-02 11:00", tz=UK)
        self.now = pd.Timestamp("2026-11-02 17:00", tz=UK)

    def sim(self, side="Long", **chase):
        stop, target = (99.0, 104.0) if side == "Long" else (103.0, 98.0)
        return simulate(side, stop, target, self.signal, self.data, 1, self.now, "15m", **chase)

    def test_off_by_default(self):
        self.assertEqual(self.sim().status, "done")

    def test_buy_too_far_above_the_ema_is_skipped(self):
        result = self.sim(chase_limit_pct=0.5, chase_from="2026-11-01")
        self.assertEqual((result.status, result.outcome), ("skipped", "chased"))
        self.assertEqual(result.fill, 101.0)

    def test_within_the_limit_is_kept(self):
        self.assertEqual(self.sim(chase_limit_pct=1.5, chase_from="2026-11-01").status, "done")

    def test_only_from_the_start_date(self):
        self.assertEqual(self.sim(chase_limit_pct=0.5, chase_from="2026-11-03").status, "done")

    def test_a_sell_above_the_ema_is_not_chasing(self):
        self.assertEqual(self.sim("Short", chase_limit_pct=0.5, chase_from="2026-11-01").status, "done")

    def test_progress_label(self):
        row = {"signal_time": "2026-11-02 11:00:00", "data_time": "", "direction": "Long", "stop": 99.0,
               "target": 104.0, "entry": 101.0}
        settings = {**fs.DEFAULTS, "chase_limit_pct": 0.5, "chase_from": "2026-11-01"}
        with mock.patch.object(fs, "load", return_value=settings):
            result = lm.mock_progress(row, self.data, now=self.now)
        self.assertEqual(result["status"], "Skipped: entry too far past the 9 EMA")


class NoBreakoutsBeforeTests(unittest.TestCase):
    def setups(self):
        def setup(ticker, kind, score):
            return SimpleNamespace(company=ticker, ticker=ticker, index_label="FTSE 100", setup_type=kind,
                                   direction="Long", quality_score=score, entry=100.0, stop=99.0, target=103.0,
                                   conflict=False, stale=False)
        return [setup("A.L", "Breakout", 90), setup("B.L", "Range", 80)]

    def info(self, clock):
        return SimpleNamespace(day="2026-11-02", run_time=f"2026-11-02 {clock}:03", mode="watch",
                               data_time=pd.Timestamp(f"2026-11-02 08:15", tz=UK))

    def test_breakouts_skipped_before_the_time(self):
        rows = lm.record_live_mock(Path(tempfile.mkdtemp()), self.info("08:32"), self.setups(), no_breakouts_before="09:00")
        self.assertEqual([r["ticker"] for r in rows], ["B.L"])

    def test_breakouts_taken_after_the_time_and_when_off(self):
        rows = lm.record_live_mock(Path(tempfile.mkdtemp()), self.info("09:02"), self.setups(), no_breakouts_before="09:00")
        self.assertEqual(sorted(r["ticker"] for r in rows), ["A.L", "B.L"])
        rows = lm.record_live_mock(Path(tempfile.mkdtemp()), self.info("08:32"), self.setups())
        self.assertEqual(sorted(r["ticker"] for r in rows), ["A.L", "B.L"])


if __name__ == "__main__":
    unittest.main()


class FillRuleTests(unittest.TestCase):
    """Fill rules (agreed 3 Nov 2026): skip a stop more than 0.9% away, and a target left smaller than the stop."""

    def setUp(self):
        self.data = candles([100.0] * 12 + [101.0] * 22)          # entry candle opens at 101
        self.signal = pd.Timestamp("2026-11-02 11:00", tz=UK)
        self.now = pd.Timestamp("2026-11-02 17:00", tz=UK)
        self.rules = {"max_stop_pct": 0.9, "min_target_vs_stop": 1.0, "fill_rules_from": "2026-11-01"}

    def sim(self, stop, target, side="Long", **rules):
        return simulate(side, stop, target, self.signal, self.data, 1, self.now, "15m", **rules)

    def test_wide_stop_is_skipped(self):
        result = self.sim(99.0, 104.0, **self.rules)                   # 1.98% away
        self.assertEqual((result.status, result.outcome), ("skipped", "wide_stop"))
        self.assertEqual(self.sim(99.0, 104.0).status, "done")       # off by default

    def test_small_target_is_skipped(self):
        result = self.sim(100.5, 101.3, **self.rules)                  # target 0.3 left, stop 0.5 away
        self.assertEqual((result.status, result.outcome), ("skipped", "small_target"))
        result = self.sim(101.5, 100.7, "Short", **self.rules)         # same for a sell
        self.assertEqual((result.status, result.outcome), ("skipped", "small_target"))

    def test_good_trade_is_kept(self):
        self.assertEqual(self.sim(100.5, 102.0, **self.rules).status, "done")

    def test_only_from_the_start_date(self):
        rules = {**self.rules, "fill_rules_from": "2026-11-03"}
        self.assertEqual(self.sim(99.0, 104.0, **rules).status, "done")

    def test_settings_and_labels(self):
        settings = {**fs.DEFAULTS, **self.rules}
        self.assertEqual(fs.fill_kwargs(settings), self.rules)
        self.assertEqual(fs.fill_kwargs(fs.DEFAULTS), {})
        self.assertEqual(fs.fill_kwargs({**settings, "fill_rules_from": None}), {})
        self.assertIn("0.9% away", fs.describe(settings))
        row = {"signal_time": "2026-11-02 11:00:00", "data_time": "", "direction": "Long", "stop": 99.0,
               "target": 104.0, "entry": 101.0}
        with mock.patch.object(fs, "load", return_value=settings):
            result = lm.mock_progress(row, self.data, now=self.now)
        self.assertEqual(result["status"], "Skipped: stop too far away (over the stop limit)")


class TakeProfitEarlyTests(unittest.TestCase):
    """Take profit at half the target (agreed 12 Nov 2026)."""

    def setUp(self):
        self.data = candles([100.0] * 12 + [101.0] * 2 + [101.6] * 20)    # entry at 101, then up to about 101.6
        self.signal = pd.Timestamp("2026-11-02 11:00", tz=UK)
        self.now = pd.Timestamp("2026-11-02 17:00", tz=UK)

    def sim(self, **rules):
        return simulate("Long", 100.5, 102.0, self.signal, self.data, 1, self.now, "15m", **rules)

    def test_half_target_hit(self):
        full = self.sim()
        self.assertNotEqual(full.outcome, "target")                         # 102 is never reached
        half = self.sim(target_fraction=0.5, target_fraction_from="2026-11-01")
        self.assertEqual((half.status, half.outcome), ("done", "target"))
        self.assertAlmostEqual(half.exit_price, 101.6)                      # halfway is 101.5; the jump to 101.6 fills at the open

    def test_only_from_the_start_date(self):
        later = self.sim(target_fraction=0.5, target_fraction_from="2026-11-03")
        self.assertNotEqual(later.outcome, "target")

    def test_settings(self):
        settings = {**fs.DEFAULTS, "target_fraction": 0.5, "target_fraction_from": "2026-11-13"}
        self.assertEqual(fs.fill_kwargs(settings), {"target_fraction": 0.5, "target_fraction_from": "2026-11-13"})
        self.assertIn("take profit at 50% of the target", fs.describe(settings))
        self.assertEqual(fs.fill_kwargs({**settings, "target_fraction": 1.0}), {})


class TightStopTests(unittest.TestCase):
    """Tighter stop cap (Phil, 18 Nov 2026): skip a stop more than 0.5% from the fill, from 19 Nov only."""

    def setUp(self):
        self.data = candles([100.0] * 12 + [101.0] * 22)          # entry candle opens at 101
        self.signal = pd.Timestamp("2026-11-02 11:00", tz=UK)
        self.now = pd.Timestamp("2026-11-02 17:00", tz=UK)
        self.rules = {"max_stop_pct": 0.9, "min_target_vs_stop": 1.0, "fill_rules_from": "2026-11-01"}

    def sim(self, stop, target, **rules):
        return simulate("Long", stop, target, self.signal, self.data, 1, self.now, "15m", **rules)

    def test_stop_between_half_and_point_nine_is_skipped_from_the_date(self):
        tight = {**self.rules, "tight_stop_pct": 0.5, "tight_stop_from": "2026-11-01"}
        result = self.sim(100.3, 103.0, **tight)                       # 0.69% away
        self.assertEqual((result.status, result.outcome), ("skipped", "wide_stop"))
        self.assertEqual(self.sim(100.3, 103.0, **self.rules).status, "done")     # 0.9% cap alone keeps it

    def test_earlier_days_keep_the_old_cap(self):
        later = {**self.rules, "tight_stop_pct": 0.5, "tight_stop_from": "2026-11-03"}
        self.assertEqual(self.sim(100.3, 103.0, **later).status, "done")

    def test_small_stop_is_kept(self):
        tight = {**self.rules, "tight_stop_pct": 0.5, "tight_stop_from": "2026-11-01"}
        self.assertEqual(self.sim(100.6, 102.0, **tight).status, "done")          # 0.40% away

    def test_settings(self):
        settings = {**fs.DEFAULTS, **self.rules, "tight_stop_pct": 0.5, "tight_stop_from": "2026-11-19"}
        self.assertEqual(fs.fill_kwargs(settings), {**self.rules, "tight_stop_pct": 0.5, "tight_stop_from": "2026-11-19"})
        self.assertIn("0.5% away at the fill (from 2026-11-19)", fs.describe(settings))
        live = fs.fill_kwargs(fs.load())
        self.assertEqual((live["tight_stop_pct"], live["tight_stop_from"]), (0.5, "2026-11-19"))


class SmallTargetDailyMoveTests(unittest.TestCase):
    """Small-target skip (Phil, 5 Dec 2026): skip a target under half the typical daily move."""

    def setUp(self):
        days = [d for d in pd.bdate_range("2026-10-19", "2026-10-30")]          # 10 earlier sessions
        frames = []
        for d in days:
            day = candles([100.0] * 34, start=f"{d.date()} 08:00")
            day.iloc[5, day.columns.get_loc("high")] = 101.0                   # 2% high-low range each day
            day.iloc[6, day.columns.get_loc("low")] = 99.0
            frames.append(day)
        frames.append(candles([100.0] * 12 + [101.0] * 22))                     # trade day: entry opens at 101
        self.data = pd.concat(frames)
        self.signal = pd.Timestamp("2026-11-02 11:00", tz=UK)
        self.now = pd.Timestamp("2026-11-02 17:00", tz=UK)
        self.rules = {"min_target_vs_daily_move": 0.5, "daily_move_from": "2026-11-01"}

    def sim(self, target, data=None, **rules):
        return simulate("Long", 100.6, target, self.signal, self.data if data is None else data, 1, self.now,
                        "15m", **rules)

    def test_small_target_is_skipped(self):
        result = self.sim(101.8, **self.rules)                                   # 0.79% < half of 2%
        self.assertEqual((result.status, result.outcome), ("skipped", "tiny_target"))
        self.assertEqual(self.sim(101.8).status, "done")                         # off by default

    def test_big_target_is_kept(self):
        self.assertNotEqual(self.sim(102.5, **self.rules).outcome, "tiny_target")  # 1.49%

    def test_not_before_start_date_or_without_history(self):
        self.assertNotEqual(self.sim(101.8, min_target_vs_daily_move=0.5, daily_move_from="2026-11-03").outcome,
                            "tiny_target")
        short = self.data[self.data.index >= pd.Timestamp("2026-10-26", tz=UK)]   # only 5 earlier sessions
        self.assertNotEqual(self.sim(101.8, data=short, **self.rules).outcome, "tiny_target")

    def test_settings_and_labels(self):
        settings = {**fs.DEFAULTS, "min_target_vs_daily_move": 0.5, "small_target_daily_from": "2026-11-01"}
        self.assertEqual(fs.fill_kwargs(settings), self.rules)
        self.assertIn("typical daily move", fs.describe(settings))
        row = {"signal_time": "2026-11-02 11:00:00", "data_time": "", "direction": "Long", "stop": 100.6,
               "target": 101.8, "entry": 101.0}
        with mock.patch.object(fs, "load", return_value=settings):
            result = lm.mock_progress(row, self.data, now=self.now)
        self.assertEqual(result["status"], "Skipped: target under half a typical day's move")
