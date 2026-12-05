"""Morning research agents' files: calendar and movers (plan steps 15 and 16, 7 Dec 2026)."""

import tempfile
import unittest
from pathlib import Path

import pandas as pd

import ftse_daily_moves as dm
import ftse_research as research


class ResearchFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def write(self, name, rows, day="2026-12-07"):
        path = research.research_path(self.dir, day, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_csv(path, index=False)
        return path

    def test_missing_file_means_no_research(self):
        self.assertIsNone(research.load_events(self.dir, "2026-12-07"))
        self.assertIsNone(research.load_movers(self.dir, "2026-12-07"))
        self.assertEqual(research.event_labels(None, "BP.L"), ("No calendar file", ""))
        self.assertEqual(research.mover_label(None, "BP.L"), "No movers file")

    def test_broken_file_does_not_stop_anything(self):
        path = research.research_path(self.dir, "2026-12-07", "events.csv")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\x00\x01not,a\ncsv\"")
        self.assertIn(research.load_events(self.dir, "2026-12-07"), (None, {}))

    def test_header_only_means_ran_and_found_nothing(self):
        path = research.research_path(self.dir, "2026-12-07", "events.csv")
        path.parent.mkdir(parents=True)
        path.write_text("schema_version,day,observed_at,ticker,company,event,timing,detail,source\n")
        events = research.load_events(self.dir, "2026-12-07")
        self.assertEqual(events, {})
        self.assertEqual(research.event_labels(events, "BP.L"), ("No", ""))

    def test_events_grouped_bad_rows_and_wrong_day_ignored(self):
        self.write("events.csv", [
            {"day": "2026-12-07", "ticker": "bp.l", "event": "results", "detail": "Q3"},
            {"day": "2026-12-07", "ticker": "BP.L", "event": "Ex-dividend", "detail": "5p"},
            {"day": "2026-12-07", "ticker": "AAA.L", "event": "Rumour", "detail": ""},
            {"day": "2026-12-04", "ticker": "SHEL.L", "event": "Results", "detail": ""}])
        events = research.load_events(self.dir, "2026-12-07")
        self.assertEqual(set(events), {"BP.L"})
        self.assertEqual(research.event_labels(events, "BP.L"), ("Yes", "Ex-dividend; Results"))

    def test_movers_loaded_and_labelled(self):
        self.write("movers.csv", [
            {"day": "2026-12-07", "ticker": "FRES.L", "move_pct": "4.4", "expect": "turn back", "why": "Gold"},
            {"day": "2026-12-07", "ticker": "X.L", "move_pct": "-3", "expect": "Maybe"}])
        movers = research.load_movers(self.dir, "2026-12-07")
        self.assertEqual(movers["FRES.L"]["expect"], "Turn back")
        self.assertAlmostEqual(movers["FRES.L"]["move_pct"], 4.4)
        self.assertNotIn("X.L", movers)
        self.assertEqual(research.mover_label(movers, "fres.l"), "Turn back")
        self.assertEqual(research.mover_label(movers, "BP.L"), "Not a mover")

    def test_mover_right(self):
        self.assertEqual(research.mover_right("Carry on", 4.0, 1.0), "Yes")
        self.assertEqual(research.mover_right("Carry on", -4.0, 1.0), "No")
        self.assertEqual(research.mover_right("Turn back", -4.0, 1.0), "Yes")
        self.assertEqual(research.mover_right("Turn back", 4.0, 1.0), "No")
        self.assertEqual(research.mover_right("Unclear", 4.0, 1.0), "")
        self.assertEqual(research.mover_right("Carry on", 4.0, 0.0), "")

    def test_daily_moves_scores_the_movers_agent(self):
        idx = pd.DatetimeIndex(["2026-12-04", "2026-12-07"])
        frames = {"FRES.L": pd.DataFrame({"open": [100.0, 104.0], "high": [105.0, 105.0], "low": [99.0, 100.0],
                                          "close": [104.0, 101.0]}, index=idx),
                  "BP.L": pd.DataFrame({"open": [500.0, 500.0], "high": [505.0, 505.0], "low": [495.0, 495.0],
                                        "close": [500.0, 502.0]}, index=idx)}
        movers = {"FRES.L": {"move_pct": 4.0, "expect": "Turn back", "why": "", "news_type": ""}}
        table = dm.day_moves(frames, {}, "2026-12-07", None, movers).set_index("ticker")
        self.assertEqual((table.loc["FRES.L", "mover_expect"], table.loc["FRES.L", "mover_right"]), ("Turn back", "Yes"))
        self.assertEqual(table.loc["BP.L", "mover_expect"], "")
        self.assertEqual(sorted(table.reset_index().columns), sorted(dm.COLUMNS))


if __name__ == "__main__":
    unittest.main()
