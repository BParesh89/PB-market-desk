import datetime as dt

import numpy as np
import pandas as pd

import news_filings
import other_signals


def _bars(closes, volumes) -> pd.DataFrame:
    close = pd.Series(closes, dtype=float, index=pd.bdate_range("2026-01-01", periods=len(closes)))
    return pd.DataFrame({
        "open": close * 0.995, "high": close * 1.005, "low": close * 0.99,
        "close": close, "volume": volumes,
    })


def test_pocket_pivot_needs_volume_above_every_recent_down_day() -> None:
    closes = list(np.linspace(100, 150, 80))
    bars = _bars(closes, [1000.0] * 80)
    bars.iloc[-4, bars.columns.get_loc("open")] = closes[-4] * 1.004  # one down day
    assert "pocket_pivot" not in [h["signal"] for h in other_signals.evaluate("ABC", bars)]
    bars.iloc[-1, bars.columns.get_loc("volume")] = 2500.0
    hit = next(h for h in other_signals.evaluate("ABC", bars) if h["signal"] == "pocket_pivot")
    assert hit["stop"] < hit["close"] < hit["target_2r"]


def test_rs_signals_are_skipped_without_a_rating() -> None:
    closes = list(np.linspace(100, 150, 80))
    kinds = lambda rs: {h["signal"] for h in other_signals.evaluate("ABC", _bars(closes, [1000.0] * 80), rs=rs)}
    assert "ema_pullback" not in kinds(None)
    assert other_signals.evaluate("ABC", _bars(closes[:30], [1.0] * 30)) == []


def test_filing_tags_and_grouping() -> None:
    assert news_filings.classify("Bagging of orders", "")[0] == "Positive"
    assert news_filings.classify("Credit rating", "rating downgrade")[0] == "Negative"
    assert news_filings.classify("Acquisition", "show cause notice")[0] == "Neutral"
    assert news_filings.classify("General Updates", "Updated list of Key Managerial Personnel")[0] == "Neutral"
    rows = [
        {"symbol": "aaa", "an_dt": "31-Dec-2026 10:00:00", "desc": "Updates", "attchmntFile": "javascript:x"},
        {"symbol": "AAA", "an_dt": "30-Dec-2026 10:00:00", "desc": "Order win"},
        {"symbol": "AAA", "an_dt": "01-Dec-2026 10:00:00", "desc": "Too old"},
        {"symbol": "ZZZ", "an_dt": "31-Dec-2026 10:00:00", "desc": "Not followed"},
    ]
    out = news_filings.build_payload(
        rows, {"daily": {"AAA"}, "ipos": set()}, dt.datetime(2027, 1, 1, 18, 0), rs={}, sector_map={},
    )
    assert [c["subject"] for c in out["tabs"]["daily"]] == ["Order win", "Updates"]
    assert out["tabs"]["daily"][1]["url"] == ""
    assert out["tabs"]["ipos"] == []


def test_scan_workflow_publishes_the_signals_file() -> None:
    from pathlib import Path

    workflow = (Path(__file__).parent / ".github" / "workflows" / "update-site.yml").read_text(encoding="utf-8")
    publish = next(line for line in workflow.splitlines() if "data_branch.sh publish \"chore: update screener" in line)
    assert "docs/data/sector/other_signals.json" in publish
