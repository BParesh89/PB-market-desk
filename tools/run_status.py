"""Record how the last data run ended, for the status badges on the site.

Usage: python tools/run_status.py scan|sector ok|failed
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import sys

DATA_DIR = pathlib.Path("docs/data")


def write_status(job: str, result: str, data_dir: pathlib.Path = DATA_DIR) -> pathlib.Path:
    if job not in ("scan", "sector") or result not in ("ok", "failed"):
        raise SystemExit("usage: run_status.py scan|sector ok|failed")
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / f"status_{job}.json"
    at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps({"ok": result == "ok", "at": at}) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    write_status(*sys.argv[1:3])
