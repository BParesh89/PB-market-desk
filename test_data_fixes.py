"""Regression tests: finished-trade statistics, NSE-only prices and candle freshness."""
import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

import export_site
import providers
from providers import IST

ROOT = Path(__file__).parent


def _bars(dates, close=100.0):
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz=IST) for d in dates])
    return pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1000.0},
        index=idx,
    )


def test_seven_day_stats_ignore_trades_still_running(tmp_path):
    days = pd.bdate_range("2026-11-02", periods=20)
    signal_day = days[10]

    def frame(sessions_after, last_close):
        df = _bars(days[: 11 + sessions_after])
        # Keep later sessions clear of both the stop (99) and the target (102)
        df.iloc[11:, df.columns.get_loc("low")] = 99.5
        df.iloc[-1, df.columns.get_loc("close")] = last_close
        return df

    frames = {"DONE": frame(7, 100.5), "RUNNING": frame(2, 99.5), "TODAY": frame(0, 100.0)}

    class Stub:
        def fetch_ohlcv(self, symbol, timeframe, lookback_days=0, refresh_cache=False):
            return frames[symbol]

    log = tmp_path / "signals_log.csv"
    rows = "".join(f"{signal_day.date()},1d,{s},100.0,True\n" for s in frames)
    log.write_text("timestamp,timeframe,symbol,close,confirmed\n" + rows, encoding="utf-8")

    out = export_site.compute_signal_outcomes(log, [], Stub(), {"1d": 100})

    assert {t["symbol"] for t in out["forward_trades"]} == set(frames)
    assert out["overall"]["win_rate_7d_pct"] == 100.0
    assert out["overall"]["avg_gain_7d_pct"] == 0.5


def test_browser_stats_ignore_trades_still_running():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    trades = [
        {"symbol": "A", "timeframe": "1d", "outcome": "CLOSED 7D", "gain_7d_pct": 5, "risk_pct": 5},
        {"symbol": "B", "timeframe": "1d", "outcome": "TRACKING 2/7", "gain_7d_pct": -4, "risk_pct": 5},
        {"symbol": "C", "timeframe": "1d", "outcome": "PENDING", "gain_7d_pct": -4, "risk_pct": 5},
    ]
    script = (
        "global.window = global; global.document = { addEventListener() {}, getElementById() { return null; } };"
        f"require({json.dumps(str(ROOT / 'docs' / 'sector.js'))});"
        f"const o = window.TightCoilSector.computeTrackRecordOverview({{ forward_trades: {json.dumps(trades)} }});"
        "console.log(JSON.stringify(o));"
    )
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    total = json.loads(run.stdout)["rows"][0]
    assert total["n"] == 1
    assert total["winRatePct"] == 100


def test_missing_nse_listing_does_not_borrow_bse_prices(tmp_path, monkeypatch):
    provider = providers.YFinanceProvider(cache_dir=tmp_path)
    asked = []

    def download(tickers, period, interval):
        asked.extend(tickers)
        return pd.DataFrame()

    monkeypatch.setattr(provider, "_download", download)
    out = provider.fetch_ohlcv("ONLYBSE", "1d", lookback_days=30)
    assert asked == ["ONLYBSE.NS"]
    assert out.empty


def test_replay_excludes_week_that_had_not_closed(tmp_path, monkeypatch):
    provider = providers.YFinanceProvider(cache_dir=tmp_path)
    weekly = _bars(["2026-11-23", "2026-11-30", "2026-12-07"])
    monkeypatch.setattr(provider, "_plan_fetch", lambda *a: (weekly, False, False, 300))

    def last_week_at(day):
        asof = dt.datetime.fromisoformat(day).replace(tzinfo=IST)
        return provider.fetch_ohlcv("ABC", "1w", lookback_days=300, asof=asof).index[-1].date()

    assert last_week_at("2026-12-09T15:30") == dt.date(2026, 11, 30)
    assert last_week_at("2026-12-11T15:30") == dt.date(2026, 12, 7)


@pytest.mark.parametrize("cls", [providers.KiteProvider, providers.AngelOneProvider])
def test_old_daily_bars_are_refetched_despite_new_file_time(cls, tmp_path, monkeypatch):
    now = dt.datetime(2026, 12, 16, 18, 0, tzinfo=IST)
    monkeypatch.setattr(providers, "now_ist", lambda: now)
    provider = cls.__new__(cls)
    provider.cache = providers.CandleDiskCache(tmp_path)
    provider.symbol_tokens = {"ABC": "1"}
    provider.use_websocket = False
    provider.cache.save("ABC", "1d", _bars(pd.bdate_range("2026-10-01", "2026-11-27")), mtime=now)
    starts = []

    def fetch_range(symbol, token, timeframe, start, end):
        starts.append(start.date())
        return _bars(pd.bdate_range(start.date(), end.date()))

    monkeypatch.setattr(provider, "_fetch_range", fetch_range)
    monkeypatch.setattr(provider, "_rebuild_forming_daily_bar", lambda s, df, end: df, raising=False)
    out = provider.fetch_ohlcv("ABC", "1d", lookback_days=60)

    assert out.index[-1].date() == now.date()
    assert starts and starts[0] <= dt.date(2026, 11, 27), "fetch must cover the whole gap"
