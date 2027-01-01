"""
IPO Desk and Events calendar data, from daily candles only.

Covers NSE mainboard stocks listed in the last year, leaving out bulk admissions of older companies:
- three lists (Ready, Watch, Avoid) measured against the listing-day close
- the IPO Base scanner: a quiet low-volume day inside a shallow base, then a break of its high
- results dates and estimated anchor lock-in expiries for the next 30 days
"""
from __future__ import annotations

import datetime as dt
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd

MAX_LISTING_DAYS = 365
# This many companies admitted on one day is a transfer from another exchange, not a set of IPOs
BULK_ADMISSION = 20

# Lists
READY_SESSIONS = 10
READY_RANGE_PCT = 8.0
WATCH_PULLBACK_PCT = 10.0

# IPO Base
SCAN_FROM_DAY = 3
FRESH_DAYS = 21             # younger listings use a shorter volume comparison
MAX_BASE_DROP_PCT = 25.0
READY_EXPIRES_BARS = 10
HOLD_BARS = 20
STOP_PCT = 5.0
TARGET_R = 2.0
BREAKOUT_VOLUME = 2.0
CHASE_PCT = 5.0
RALLY_PCT = 15.0
MIN_TURNOVER_CR = 10.0

# Events
WINDOW_DAYS = 30
LOCKIN_DAYS = (30, 90)
LOCKIN_ALERT = (-7, 10)     # days from today

DISCLAIMER = "Education only, not investment advice, not SEBI-registered."


def young_listings(equity_rows: List[List[str]], today: dt.date) -> Dict[str, dt.date]:
    """symbol -> listing date, from the rows of NSE's EQUITY_L.csv."""
    listed: Dict[str, dt.date] = {}
    for row in equity_rows[1:]:
        if len(row) < 4 or row[2].strip().upper() not in ("EQ", "BE"):
            continue
        try:
            day = dt.datetime.strptime(row[3].strip(), "%d-%b-%Y").date()
        except ValueError:
            continue
        if 0 <= (today - day).days < MAX_LISTING_DAYS:
            listed[row[0].strip().upper()] = day
    same_day = Counter(listed.values())
    return {symbol: day for symbol, day in listed.items() if same_day[day] < BULK_ADMISSION}


def daily_bars(frame: "pd.DataFrame", listed: dt.date) -> "pd.DataFrame":
    """Valid candles from the listing day on, indexed by YYYY-MM-DD."""
    bars = frame.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].astype(float)
    bars.index = [str(d)[:10] for d in bars.index]
    bars = bars[~bars.index.duplicated()].sort_index()
    bars = bars[bars.index >= listed.isoformat()].dropna()
    ok = (bars[["open", "high", "low", "close"]] > 0).all(axis=1) & (bars["high"] >= bars["low"])
    return bars[ok]


def _pct(value: float, base: float) -> float:
    return round((value / base - 1.0) * 100.0, 2)


def classify(bars: "pd.DataFrame") -> Optional[Dict[str, Any]]:
    """Which of the three lists a listing belongs to, if any. Rules apply in this order."""
    first, last = float(bars["close"].iloc[0]), float(bars["close"].iloc[-1])
    off_high = _pct(last, float(bars["close"].max()))
    window = bars.tail(READY_SESSIONS)
    spread = _pct(float(window["high"].max()), float(window["low"].min()))
    if last < first:
        name, note = "avoid", "Below its listing-day close."
    elif len(bars) >= READY_SESSIONS and spread <= READY_RANGE_PCT:
        name, note = "ready", f"Above listing with a {spread:.1f}% range over {READY_SESSIONS} sessions."
    elif off_high <= -WATCH_PULLBACK_PCT:
        name, note = "watch", "Above listing but well off its high. Wait for a tight range."
    else:
        return None
    return {
        "list": name, "note": note, "close": round(last, 2), "vs_listing_pct": _pct(last, first),
        "off_high_pct": off_high, "range_pct": spread, "sessions": len(bars),
    }


def _day_checks(bars: "pd.DataFrame") -> List[Dict[str, Any]]:
    """Per candle, using only that candle and earlier ones."""
    high, low, close, volume = (bars[c].tolist() for c in ("high", "low", "close", "volume"))
    spread = [(h - l) / c * 100.0 for h, l, c in zip(high, low, close)]
    mean = lambda values: sum(values) / len(values)
    checks, peak = [], 0.0
    for i in range(len(bars)):
        peak = max(peak, high[i])
        drop = (peak - close[i]) / peak * 100.0
        if i < FRESH_DAYS:
            recent = volume[max(0, i - 2): i + 1]
            earlier = volume[:max(0, i - 2)]
            if len(earlier) >= 2:
                earlier = earlier[1:]       # listing-day volume is not representative
            dry = bool(earlier) and mean(recent) < mean(earlier)
        else:
            dry = mean(volume[i - 4: i + 1]) < mean(volume[max(0, i - 19): i + 1])
        quiet_days = 0
        for span in range(min(10, i + 1), 2, -1):
            if volume[i] <= min(volume[i - span + 1: i + 1]):
                quiet_days = span
                break
        before = spread[max(0, i - 10): i]
        tight = bool(before) and spread[i] < mean(before)
        prior_volume = volume[max(0, i - 20): i]
        surge = volume[i] / mean(prior_volume) if prior_volume and mean(prior_volume) else 0.0
        rally = (max(high[i], close[i]) / min(low[max(0, i - 5): i]) - 1.0) * 100.0 if i else 0.0
        checks.append(
            {
                "drop": drop,
                "quiet_days": quiet_days,
                "quiet": drop <= MAX_BASE_DROP_PCT and dry and quiet_days >= 3 and tight,
                "surge": surge,
                "reversal": close[i] < bars["open"].iat[i] and surge >= 2.0 and rally >= RALLY_PCT,
            }
        )
    return checks


def scan_base(bars: "pd.DataFrame") -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Walk the candles in order. Returns (today's state, every breakout found on the way)."""
    checks = _day_checks(bars)
    state, reason = "Watching", f"Scanning starts on day {SCAN_FROM_DAY}."
    setup: Optional[int] = None         # the quiet candle whose high is the trigger
    live: Optional[Dict[str, Any]] = None
    levels: Dict[str, float] = {}
    trades: List[Dict[str, Any]] = []

    def close_trade(trade: Dict[str, Any], outcome: str, price: float) -> None:
        trade["outcome"] = outcome
        trade["r"] = round((price - trade["entry"]) / (trade["entry"] - trade["stop"]), 2)

    for i in range(SCAN_FROM_DAY - 1, len(bars)):
        day = bars.index[i]
        open_, high, low, close = (float(bars[c].iat[i]) for c in ("open", "high", "low", "close"))
        check = checks[i]
        # Earlier breakouts are followed to their stop, target or time limit
        for trade in trades:
            if trade["outcome"] != "Open" or trade["bar"] == i:
                continue
            if low <= trade["stop"]:
                close_trade(trade, "Stopped", min(open_, trade["stop"]))    # a gap fills at the open
            elif high >= trade["target"]:
                close_trade(trade, "Target", trade["target"])
            elif i - trade["bar"] >= HOLD_BARS:
                close_trade(trade, "Time exit", close)

        if live is not None:
            if low <= live["stop"]:
                state, reason, live = "Failed", f"Hit the stop on {day}.", None
                continue
            if check["reversal"] and close < live["entry"]:
                state, reason, live = "Failed", f"Heavy-volume reversal on {day}.", None
                continue
            if high >= live["target"] or i - live["bar"] >= HOLD_BARS:
                state, reason, live, levels = "Forming", "Last breakout is over; waiting for a new base.", None, {}
                continue

        if state == "Ready" and setup is not None:
            trigger = float(bars["high"].iat[setup])
            if i - setup > READY_EXPIRES_BARS:
                state, reason, setup, levels = "Forming", "Quiet day expired.", None, {}
            elif check["drop"] > MAX_BASE_DROP_PCT:
                state, reason, setup, levels = "Failed", f"Base broke on {day}.", None, {}
                continue
            elif high > trigger:
                entry = round(max(trigger, open_), 2)
                stop = round(entry * (1 - STOP_PCT / 100.0), 2)
                live = {
                    "date": day, "bar": i, "entry": entry, "stop": stop,
                    "target": round(entry + TARGET_R * (entry - stop), 2),
                    "volume_confirmed": check["surge"] >= BREAKOUT_VOLUME, "outcome": "Open", "r": None,
                }
                trades.append(live)
                levels = {k: live[k] for k in ("entry", "stop", "target")}
                state, reason, setup = "Triggered", f"Broke the quiet-day high on {day}.", None
                if low <= stop:
                    close_trade(live, "Stopped", stop)
                    state, reason, live = "Failed", f"Broke out and hit the stop on {day}.", None
                continue

        if check["quiet"]:
            setup, live = i, None
            entry = round(high, 2)
            stop = round(entry * (1 - STOP_PCT / 100.0), 2)
            levels = {"entry": entry, "stop": stop, "target": round(entry + TARGET_R * (entry - stop), 2)}
            state = "Ready"
            reason = f"Lowest volume in {check['quiet_days']} days with a narrow range."
        elif state not in ("Ready", "Triggered") and not (state == "Failed" and check["drop"] > MAX_BASE_DROP_PCT):
            state, levels = "Forming", {}
            reason = "Waiting for a quiet day." if check["drop"] <= MAX_BASE_DROP_PCT else "Base is too deep."

    last = float(bars["close"].iat[-1])
    traded = (bars["close"] * bars["volume"]).iloc[1:].tail(10)
    turnover = float(traded.mean()) / 1e7 if len(traded) else 0.0
    row: Dict[str, Any] = {
        "status": state, "reason": reason, "day": len(bars), "close": round(last, 2),
        "base_drop_pct": round(checks[-1]["drop"], 1), "turnover_cr": round(turnover, 2),
        "low_liquidity": turnover < MIN_TURNOVER_CR, **levels,
    }
    if state == "Triggered" and live is not None:
        row["volume_confirmed"] = live["volume_confirmed"]
        row["from_entry_pct"] = _pct(last, live["entry"])
        row["chasing"] = row["from_entry_pct"] > CHASE_PCT
    for trade in trades:
        trade.pop("bar")
    return row, trades


def trade_stats(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Finished breakouts only; open ones are counted separately."""
    def summary(items: List[Dict[str, Any]]) -> Dict[str, Any]:
        done = [t for t in items if t["outcome"] != "Open"]
        wins = sum(t["outcome"] == "Target" for t in done)
        stops = sum(t["outcome"] == "Stopped" for t in done)
        return {
            "finished": len(done),
            "open": len(items) - len(done),
            "target": wins,
            "stopped": stops,
            "win_rate_pct": round(wins / (wins + stops) * 100.0, 1) if wins + stops else None,
            "avg_r": round(sum(t["r"] for t in done) / len(done), 2) if done else None,
        }

    return {
        "all": summary(trades),
        "volume_confirmed": summary([t for t in trades if t["volume_confirmed"]]),
        "volume_not_confirmed": summary([t for t in trades if not t["volume_confirmed"]]),
    }


def lockin_dates(listed: dt.date) -> List[Tuple[int, dt.date]]:
    """Estimated expiries, counted from the listing date."""
    return [(days, listed + dt.timedelta(days=days)) for days in LOCKIN_DAYS]


def lockin_alert(listed: dt.date, today: dt.date) -> Optional[str]:
    for days, day in lockin_dates(listed):
        left = (day - today).days
        if LOCKIN_ALERT[0] <= left <= LOCKIN_ALERT[1]:
            when = f"in {left}d" if left > 0 else ("today" if left == 0 else f"{-left}d ago")
            return f"{days}-day lock-in {when}"
    return None


def build_ipo_payload(
    frames: Dict[str, "pd.DataFrame"],
    listed: Dict[str, dt.date],
    info: Dict[str, Dict[str, Any]],
    today: dt.date,
    generated_at: str,
) -> Dict[str, Any]:
    lists: Dict[str, List[Dict[str, Any]]] = {"ready": [], "watch": [], "avoid": []}
    setups: List[Dict[str, Any]] = []
    trades: List[Dict[str, Any]] = []
    for symbol in sorted(frames):
        bars = daily_bars(frames[symbol], listed[symbol])
        if bars.empty:
            continue
        common = {"symbol": symbol, "listed": listed[symbol].isoformat(), **info.get(symbol, {})}
        placed = classify(bars)
        if placed:
            lists[placed.pop("list")].append({**common, **placed})
        row, found = scan_base(bars)
        alert = lockin_alert(listed[symbol], today)
        setups.append({**common, **row, **({"lockin_alert": alert} if alert else {})})
        trades.extend({"symbol": symbol, **t} for t in found)

    lists["ready"].sort(key=lambda r: (not r.get("in_top7"), r["range_pct"]))
    lists["watch"].sort(key=lambda r: (not r.get("in_top7"), r["off_high_pct"]))
    lists["avoid"].sort(key=lambda r: r["vs_listing_pct"])
    order = {"Triggered": 0, "Ready": 1, "Forming": 2, "Watching": 3, "Failed": 4}
    setups.sort(key=lambda r: (order[r["status"]], r["low_liquidity"], r["day"], r["symbol"]))
    return {
        "generated_at_ist": generated_at,
        "listings": len(setups),
        "lists": lists,
        "setups": setups,
        "stats": trade_stats(trades),
        "disclaimer": DISCLAIMER,
    }


def results_dates(rows: Iterable[Dict[str, Any]], today: dt.date) -> List[Tuple[str, dt.date]]:
    """(symbol, date) for upcoming results, from either NSE calendar feed."""
    found: Dict[Tuple[str, dt.date], None] = {}
    for row in rows:
        symbol = str(row.get("symbol") or row.get("bm_symbol") or "").strip().upper()
        text = " ".join(str(row.get(k) or "") for k in ("purpose", "bm_purpose", "bm_desc")).lower()
        if not symbol or "result" not in text:
            continue
        try:
            day = dt.datetime.strptime(str(row.get("date") or row.get("bm_date") or "")[:11], "%d-%b-%Y").date()
        except ValueError:
            continue
        if 0 <= (day - today).days <= WINDOW_DAYS:
            found[(symbol, day)] = None
    return list(found)


def build_events_payload(
    results: List[Tuple[str, dt.date]],
    listed: Dict[str, dt.date],
    info: Dict[str, Dict[str, Any]],
    today: dt.date,
    generated_at: str,
) -> Dict[str, Any]:
    events = [(day, symbol, "Results") for symbol, day in results]
    events += [
        (day, symbol, f"{days}-day lock-in (estimated)")
        for symbol, first in listed.items()
        for days, day in lockin_dates(first)
        if 0 <= (day - today).days <= WINDOW_DAYS
    ]
    return {
        "generated_at_ist": generated_at,
        "window_days": WINDOW_DAYS,
        "events": [
            {"date": day.isoformat(), "symbol": symbol, "type": kind, **info.get(symbol, {})}
            for day, symbol, kind in sorted(events)
        ],
        "disclaimer": DISCLAIMER,
    }
