"""
Print ``skip=true`` when a scheduled run is not needed (for GitHub Actions outputs):
today is an NSE holiday, or a run has already succeeded since the last market close.

Usage: python tools/nse_holiday.py [--last-run status.json]
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

HOLIDAY_FILE = Path(__file__).resolve().parent.parent / "nse_holidays.json"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def is_nse_holiday(day: dt.date, path: Path = HOLIDAY_FILE) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    return any(day.isoformat() in days for days in data.values())


def last_close(now: dt.datetime, path: Path = HOLIDAY_FILE) -> dt.datetime:
    """The most recent 15:30 IST that ended a trading session."""
    day = now.astimezone(IST).date()
    while True:
        close = dt.datetime.combine(day, dt.time(15, 30), IST)
        if day.weekday() < 5 and not is_nse_holiday(day, path) and close <= now:
            return close
        day -= dt.timedelta(days=1)


def already_done(status_file: Path, now: dt.datetime) -> bool:
    try:
        status = json.loads(status_file.read_text(encoding="utf-8"))
        at = dt.datetime.strptime(status["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return bool(status.get("ok")) and at >= last_close(now)


def main(argv: list) -> int:
    now = dt.datetime.now(IST)
    skip = is_nse_holiday(now.date())
    if len(argv) > 2 and argv[1] == "--last-run":
        skip = skip or already_done(Path(argv[2]), now)
    print(f"skip={'true' if skip else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
