"""Daily-bar momentum signals shown on the "Other Signals" tab.

These are separate from the tight-coil rules and use completed daily candles only.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd

MIN_BARS = 55
MAX_RISK_PCT = 15.0

SIGNALS: Dict[str, Dict[str, str]] = {
    "pocket_pivot": {
        "label": "Pocket Pivot",
        "desc": "Up day above the 21 and 50 EMA, volume higher than any down day in the prior 10 sessions, within 20% of the 52-week high.",
    },
    "ema_pullback": {
        "label": "EMA Pullback",
        "desc": "10 EMA above 21 above 50, low reaches the 10/21 EMA and the close is in the top 35% of the day. RS 75 or more.",
    },
    "tight_flag": {
        "label": "Tight Flag",
        "desc": "A 30% or larger run, then a 10-day range of 10% or less within 10% of the 52-week high.",
    },
    "gap_hold": {
        "label": "Gap Hold",
        "desc": "Gap of 4% or more on twice the usual volume in the last 5 sessions, with the gap still holding.",
    },
    "leader_reentry": {
        "label": "Leader Re-entry",
        "desc": "RS 85 or more pulls back to a rising 21 EMA, then closes above the prior 3-day high on 1.2x volume.",
    },
}


def evaluate(
    symbol: str,
    bars: pd.DataFrame,
    rs: Optional[float] = None,
    sector: str = "",
    universe: str = "",
) -> List[Dict[str, Any]]:
    """Return every signal the latest daily bar triggers."""
    if bars is None:
        return []
    df = bars[["open", "high", "low", "close", "volume"]].dropna()
    df = df[(df[["open", "high", "low", "close"]] > 0).all(axis=1)]
    if len(df) < MIN_BARS:
        return []

    o, h, l, c, v = (df[name].astype(float) for name in df.columns)
    ema10, ema21, ema50 = (c.ewm(span=n, adjust=False).mean() for n in (10, 21, 50))
    close, e10, e21, e50 = c.iloc[-1], ema10.iloc[-1], ema21.iloc[-1], ema50.iloc[-1]
    day_range = h.iloc[-1] - l.iloc[-1]
    close_pos = (close - l.iloc[-1]) / day_range if day_range > 0 else 0.0
    usual_vol = v.iloc[-21:-1].mean()
    rvol = v.iloc[-1] / usual_vol if usual_vol > 0 else 0.0
    from_high = (close / h.iloc[-252:].max() - 1.0) * 100.0
    rs_value = float(rs) if rs is not None and pd.notna(rs) else None

    hits: List[Dict[str, Any]] = []

    def add(kind: str, stop: float, reason: str) -> None:
        risk = close - stop
        if stop <= 0 or risk <= 0 or risk / close * 100.0 > MAX_RISK_PCT:
            return
        hits.append({
            "symbol": symbol,
            "signal": kind,
            "date": df.index[-1].strftime("%Y-%m-%d"),
            "close": round(float(close), 2),
            "pct_change": round(float((close / c.iloc[-2] - 1.0) * 100.0), 2),
            "stop": round(float(stop), 2),
            "target_2r": round(float(close + 2 * risk), 2),
            "risk_pct": round(float(risk / close * 100.0), 2),
            "rvol": round(float(rvol), 2),
            "rs": rs_value,
            "from_high_pct": round(float(from_high), 2),
            "sector": sector,
            "universe": universe,
            "reason": reason,
        })

    down_day = c.iloc[-11:-1] < o.iloc[-11:-1]
    biggest_down_vol = v.iloc[-11:-1][down_day].max() if down_day.any() else 0.0
    if (close > max(e21, e50) and close > o.iloc[-1] and from_high >= -20.0
            and biggest_down_vol > 0 and v.iloc[-1] > biggest_down_vol):
        add("pocket_pivot", l.iloc[-5:].min(), f"Volume {rvol:.1f}x, above every down day in 10 sessions")

    if (rs_value is not None and rs_value >= 75 and e10 > e21 > e50 and close > e50
            and l.iloc[-1] <= max(e10, e21) * 1.01 and close >= e21 * 0.99 and close_pos >= 0.65):
        add("ema_pullback", l.iloc[-3:].min() * 0.995, "Touched the 10/21 EMA and closed strong")

    run_low, run_high = l.iloc[-35:-15].min(), h.iloc[-20:-5].max()
    flag_high, flag_low = h.iloc[-10:].max(), l.iloc[-10:].min()
    run = run_high / run_low - 1.0
    width = (flag_high - flag_low) / flag_high
    if from_high >= -10.0 and run >= 0.30 and width <= 0.10:
        add("tight_flag", flag_low, f"{run * 100:.0f}% run, {width * 100:.1f}% 10-day range")

    for pos in range(len(df) - 5, len(df)):
        gap = (o.iloc[pos] / c.iloc[pos - 1] - 1.0) * 100.0
        before = v.iloc[pos - 20:pos].mean()
        if gap < 4.0 or not before > 0 or v.iloc[pos] < 2 * before:
            continue
        middle = (o.iloc[pos] + c.iloc[pos]) / 2
        if close >= middle and c.iloc[pos:].min() >= l.iloc[pos]:
            add("gap_hold", l.iloc[pos], f"{gap:.1f}% gap on {v.iloc[pos] / before:.1f}x volume")
            break

    if (rs_value is not None and rs_value >= 85 and close > e50 and e21 > e50 and e21 > ema21.iloc[-6]
            and close_pos >= 0.70 and rvol >= 1.2
            and l.iloc[-6:-1].min() <= e21 * 1.035 and c.iloc[-6:-1].min() >= e21 * 0.97
            and close > h.iloc[-4:-1].max()):
        add("leader_reentry", l.iloc[-4:].min() * 0.995, f"Reclaimed the 3-day high on {rvol:.1f}x volume")

    return hits


def build_payload(hits: List[Dict[str, Any]], generated_at_ist: str, scanned: int) -> Dict[str, Any]:
    ordered = sorted(hits, key=lambda r: (-(r["rs"] or 0), -r["rvol"], r["symbol"]))
    return {
        "generated_at_ist": generated_at_ist,
        "scanned": scanned,
        "types": SIGNALS,
        "counts": {kind: sum(1 for r in ordered if r["signal"] == kind) for kind in SIGNALS},
        "signals": ordered,
    }
