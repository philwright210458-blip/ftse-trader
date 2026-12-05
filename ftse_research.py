"""Morning research agents' files: results and dividend calendar, and yesterday's biggest movers (from 7 Dec 2026).

Plan steps 15 and 16 (agreed by Phil 5 Dec 2026). Two Claude scheduled tasks run at about 06:50 UK on
weekdays, before the 07:06 morning picker, and save one file each under scan_data/research/<UK date>/:

  events.csv  (calendar agent): FTSE 100 shares with price-sensitive events today
      schema_version,day,observed_at,ticker,company,event,timing,detail,source
      event  = Results, Trading update, Ex-dividend, AGM, Capital markets day, Other
      timing = Before open, During hours, After close, Unknown

  movers.csv  (movers agent): yesterday's biggest risers and fallers, why they moved, what may happen today
      schema_version,day,observed_at,ticker,company,move_pct,why,news_type,expect,confidence,reason,source
      move_pct  = yesterday's close-to-close move, % (from scan_data/daily_moves/<previous day>.csv)
      news_type = Company news, Sector news, Market, Broker note, No news found
      expect    = Carry on, Turn back, Unclear (for today, open to close)
      confidence = 1-5 (recorded, not relied on)

The morning picker reads both files. The trade
notes record, for every trade, whether the share had a calendar event that day and what the movers agent
expected; the daily moves file scores each Carry on / Turn back call against the share's open-to-close
move. A missing or broken file just means "no research that day".

Research skips (Phil chose "Act on it from Monday", 5 Dec 2026; settings research_skips_from and
movers_min_confidence in config/scanner.json): from that date the scanner itself skips
  * every idea on a share with Results or a Trading update today (calendar file), and
  * an idea that goes against a strong movers call (confidence at least movers_min_confidence): a buy on a share
    the movers agent expects to keep falling, or a sell on one it expects to keep rising (Carry on), or an idea in
    the same direction as yesterday's move when it expects the move to Turn back.
Skipped ideas are kept in setups.csv as excluded (conflict) rows with the reason, like the picker's filter,
so what they would have done can still be replayed. Ex-dividend days, AGMs and Unclear calls are not skipped.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

RESEARCH_DIR = "research"
SCHEMA_VERSION = "1"
EVENT_TYPES = ("Results", "Trading update", "Ex-dividend", "AGM", "Capital markets day", "Other")
EXPECTS = ("Carry on", "Turn back", "Unclear")
NO_CALENDAR, NO_MOVERS = "No calendar file", "No movers file"


def research_path(data_dir: Path, day: str, name: str) -> Path:
    return Path(data_dir) / RESEARCH_DIR / day / name


def _read(path: Path) -> pd.DataFrame | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        return pd.read_csv(path, dtype=str, keep_default_na=False)
    except Exception as error:                     # a broken file must never stop a run
        print(f"Research file {path} could not be read ({error}); carrying on without it.")
        return None


def _match(choice: str, allowed: tuple[str, ...]) -> str | None:
    lookup = {a.lower(): a for a in allowed}
    return lookup.get(str(choice).strip().lower())


def load_events(data_dir: Path, day: str) -> dict[str, list[tuple[str, str]]] | None:
    """ticker -> [(event, detail), ...] for the day, or None when there is no calendar file.
    An empty dict means the agent ran and found no events."""
    table = _read(research_path(data_dir, day, "events.csv"))
    if table is None:
        return None
    events: dict[str, list[tuple[str, str]]] = {}
    for _, row in table.iterrows():
        ticker = str(row.get("ticker", "")).strip().upper()
        event = _match(row.get("event", ""), EVENT_TYPES)
        if ticker and event and str(row.get("day", day)).strip() in ("", day):
            events.setdefault(ticker, []).append((event, str(row.get("detail", "")).strip()))
    return events


def load_movers(data_dir: Path, day: str) -> dict[str, dict] | None:
    """ticker -> {"move_pct", "expect", "why", "news_type", "confidence"} for the day, or None when there is no movers file."""
    table = _read(research_path(data_dir, day, "movers.csv"))
    if table is None:
        return None
    movers: dict[str, dict] = {}
    for _, row in table.iterrows():
        ticker = str(row.get("ticker", "")).strip().upper()
        expect = _match(row.get("expect", ""), EXPECTS)
        try:
            move = float(row.get("move_pct", ""))
        except ValueError:
            move = None
        if ticker and expect and str(row.get("day", day)).strip() in ("", day):
            try:
                confidence = int(float(row.get("confidence", "")))
            except ValueError:
                confidence = None
            movers[ticker] = {"move_pct": move, "expect": expect, "why": str(row.get("why", "")).strip(),
                              "news_type": str(row.get("news_type", "")).strip(), "confidence": confidence}
    return movers


def event_labels(events: dict | None, ticker: str) -> tuple[str, str]:
    """(event_day, event_type) for the trade notes."""
    if events is None:
        return NO_CALENDAR, ""
    found = events.get(str(ticker).upper(), [])
    if not found:
        return "No", ""
    return "Yes", "; ".join(sorted({e for e, _ in found}))


def mover_label(movers: dict | None, ticker: str) -> str:
    """The movers agent's expectation for the share today, for the trade notes."""
    if movers is None:
        return NO_MOVERS
    found = movers.get(str(ticker).upper())
    return found["expect"] if found else "Not a mover"


def mover_right(expect: str, yesterday_move: float | None, open_to_close: float | None) -> str:
    """Yes / No for a Carry on or Turn back call, judged on today's open-to-close move; '' if not scored."""
    if expect not in ("Carry on", "Turn back") or not yesterday_move or not open_to_close:
        return ""
    same_way = (yesterday_move > 0) == (open_to_close > 0)
    return "Yes" if same_way == (expect == "Carry on") else "No"


SKIP_EVENTS = ("Results", "Trading update")


def skip_reason(events: dict | None, movers: dict | None, ticker: str, direction: str,
                min_confidence: int = 4) -> str:
    """Why the scanner should skip this idea today ('' = no reason). direction is Long or Short."""
    ticker = str(ticker).upper()
    found = [e for e, _ in (events or {}).get(ticker, []) if e in SKIP_EVENTS]
    if found:
        return f"Calendar: {' and '.join(sorted(set(found))).lower()} today"
    mover = (movers or {}).get(ticker)
    if not mover or mover["expect"] not in ("Carry on", "Turn back") or not mover["move_pct"]:
        return ""
    if mover.get("confidence") is None or mover["confidence"] < min_confidence:
        return ""
    yesterday_up = mover["move_pct"] > 0
    expect_up = yesterday_up if mover["expect"] == "Carry on" else not yesterday_up
    if (direction == "Long") != expect_up:
        word = "rise" if expect_up else "fall"
        return f"Movers agent expects it to {word} today ({mover['expect'].lower()}, confidence {mover['confidence']})"
    return ""


def apply_research(setups: list, events: dict | None, movers: dict | None, min_confidence: int = 4) -> int:
    """Exclude (as conflicts, with a note) ideas the research says to skip. Returns how many were newly excluded."""
    skipped = 0
    for setup in setups:
        reason = skip_reason(events, movers, setup.ticker, setup.direction, min_confidence)
        if not reason:
            continue
        if not setup.conflict:
            skipped += 1
            setup.conflict = True
            setup.conflict_note = f"Research skip: {reason}."
        else:
            setup.conflict_note = f"{setup.conflict_note} Research skip: {reason}.".strip()
    return skipped
