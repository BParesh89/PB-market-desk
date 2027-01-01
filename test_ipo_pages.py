import datetime as dt
from pathlib import Path

import pandas as pd

import ipo_pages as ip
import providers

LISTED = dt.date(2026, 10, 1)


def bars(rows):
    days = pd.bdate_range(LISTED, periods=len(rows))
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=days)


BASE = [
    (100, 110, 98, 105, 9000),
    (105, 108, 101, 104, 5000),
    (104, 107, 100, 105, 4000),
    (105, 106, 100, 103, 3000),
    (103, 104, 102.5, 103.5, 500),      # quiet: lowest volume, narrow range
]


def test_quiet_day_then_breakout_then_target():
    ready, trades = ip.scan_base(ip.daily_bars(bars(BASE), LISTED))
    assert (ready["status"], ready["entry"], ready["stop"], ready["target"]) == ("Ready", 104.0, 98.8, 114.4)
    assert trades == []

    broke = BASE + [(103.8, 106, 103, 105.5, 9000)]
    row, trades = ip.scan_base(ip.daily_bars(bars(broke), LISTED))
    assert row["status"] == "Triggered" and row["volume_confirmed"] and not row["chasing"]
    assert trades[0]["outcome"] == "Open"

    won = broke + [(106, 116, 105, 115, 7000)]
    row, trades = ip.scan_base(ip.daily_bars(bars(won), LISTED))
    assert row["status"] == "Forming"
    assert (trades[0]["outcome"], trades[0]["r"]) == ("Target", 2.0)
    assert ip.trade_stats(trades)["all"]["win_rate_pct"] == 100.0


def test_gap_through_stop_loses_more_than_one_r():
    rows = BASE + [(103.8, 106, 103, 105.5, 9000), (90, 92, 89, 91, 8000)]
    row, trades = ip.scan_base(ip.daily_bars(bars(rows), LISTED))
    assert row["status"] == "Failed"
    assert trades[0]["outcome"] == "Stopped" and trades[0]["r"] < -2


def test_lists_and_listing_dates():
    assert ip.classify(ip.daily_bars(bars([(100, 101, 99, 100, 10), (80, 82, 79, 80, 10)]), LISTED))["list"] == "avoid"
    assert ip.classify(ip.daily_bars(bars([(100, 103, 99, 101, 10)] * 10), LISTED))["list"] == "ready"
    rows = [["SYMBOL", "NAME", "SERIES", "DATE"], ["NEW", "n", "EQ", "01-OCT-2026"],
            ["OLD", "o", "EQ", "01-Jan-2020"], ["SME", "s", "SM", "01-Oct-2026"]]
    assert ip.young_listings(rows, dt.date(2027, 1, 2)) == {"NEW": LISTED}
    moved = [[f"OLDCO{i}", "o", "EQ", "17-AUG-2026"] for i in range(providers.BULK_ADMISSION)]
    assert ip.young_listings(rows + moved, dt.date(2027, 1, 2)) == {"NEW": LISTED}


def test_events_within_window():
    today = dt.date(2026, 12, 20)
    feed = [
        {"symbol": "AAA", "purpose": "Financial Results", "date": "05-Jan-2027"},
        {"bm_symbol": "AAA", "bm_purpose": "Financial Results", "bm_date": "05-Jan-2027"},
        {"symbol": "BBB", "purpose": "Dividend", "date": "05-Jan-2027"},
    ]
    results = ip.results_dates(feed, today)
    assert results == [("AAA", dt.date(2027, 1, 5))]
    doc = ip.build_events_payload(results, {"NEW": LISTED}, {}, today, "now")
    assert [(e["symbol"], e["type"]) for e in doc["events"]] == [
        ("NEW", "90-day lock-in (estimated)"), ("AAA", "Results")]
    assert ip.lockin_alert(LISTED, today) == "90-day lock-in in 10d"


def test_screener_workflow_publishes_the_new_pages():
    workflow = Path(".github/workflows/update-site.yml").read_text(encoding="utf-8")
    assert "docs/data/sector/ipo.json" in workflow and "docs/data/sector/events.json" in workflow
