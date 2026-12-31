"""Print ``skip=true`` when a scheduled run falls on an NSE holiday (for GitHub Actions outputs)."""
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


def main(argv: list) -> int:
    day = dt.date.fromisoformat(argv[1]) if len(argv) > 1 else dt.datetime.now(IST).date()
    print(f"skip={'true' if is_nse_holiday(day) else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
