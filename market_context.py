"""
Market context from daily closes and traded value: momentum regime, where trading money
is going, and recent IPOs against established stocks.

Inputs are date x symbol frames of closes (NaN where a stock did not trade) and traded
value in rupees.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

import pandas as pd

MIN_SESSIONS = 45
MIN_TURNOVER = 1e7          # Rs 1 crore

# Momentum: 10-session average share of stocks that rose at least 4.5% in a day
MOVE_PCT = 4.5
WINDOW = 10
SPLIT_JUMP = 40.0           # a bigger one-day move is treated as an unadjusted split or bonus
HISTORY = 30
ZONES = (                   # (name, minimum %, suggested stance)
    ("Strong", 6.59, "Size up"),
    ("Healthy", 5.28, "Normal size"),
    ("Moderate", 4.88, "Half size"),
    ("Cautious", 3.71, "Small size"),
    ("Very weak", 0.0, "Stay in cash"),
)

CAP_SEGMENTS = (
    ("Large Cap", "ind_nifty100list.csv"),
    ("Mid Cap", "ind_niftymidcap150list.csv"),
    ("Small Cap", "ind_niftysmallcap250list.csv"),
    ("Micro Cap", "ind_niftymicrocap250_list.csv"),
)
CAP_LIST_URL = "https://www.niftyindices.com/IndexConstituent/"
MIN_GROUP = 5

# IPO vs main board
IPO_MIN_BARS = 10
MAIN_MIN_BARS = 200
LEAD_SCORE = 0.5


def _round(value: Any, places: int = 1) -> Optional[float]:
    return None if pd.isna(value) else round(float(value), places)


def zone_for(up_pct: float) -> Dict[str, str]:
    name, _, action = next(z for z in ZONES if up_pct >= z[1])
    return {"zone": name, "action": action}


def momentum(close: "pd.DataFrame", turnover: "pd.DataFrame") -> Optional[Dict[str, Any]]:
    if len(close) < MIN_SESSIONS:
        return None
    change = close.pct_change(fill_method=None) * 100.0
    traded = turnover.reindex_like(close)
    valid = change.notna() & (change.abs() < SPLIT_JUMP) & (traded.isna() | (traded >= MIN_TURNOVER))
    count = valid.sum(axis=1)
    up = ((change >= MOVE_PCT) & valid).sum(axis=1)
    down = ((change <= -MOVE_PCT) & valid).sum(axis=1)
    up_pct = (up / count.where(count > 0) * 100.0).rolling(WINDOW, min_periods=5).mean()
    down_pct = (down / count.where(count > 0) * 100.0).rolling(WINDOW, min_periods=5).mean()

    filled = close.ffill(limit=2)
    ema20 = filled.ewm(span=20, adjust=False, min_periods=20).mean()
    sma50 = filled.rolling(50, min_periods=20).mean()

    def above(average: "pd.DataFrame", day: str) -> Optional[float]:
        known = filled.loc[day].notna() & average.loc[day].notna()
        return _round((filled.loc[day][known] > average.loc[day][known]).mean() * 100.0) if known.any() else None

    history: List[Dict[str, Any]] = []
    for day in close.index[-HISTORY:]:
        if pd.isna(up_pct[day]):
            continue
        history.append(
            {
                "date": str(day)[:10],
                "up_pct": _round(up_pct[day], 2),
                "down_pct": _round(down_pct[day], 2),
                "up": int(up[day]),
                "down": int(down[day]),
                "above_20ema": above(ema20, day),
                "above_50dma": above(sma50, day),
                **zone_for(float(up_pct[day])),
            }
        )
    if not history:
        return None
    return {
        **history[-1],
        "zones": [{"name": n, "min": m, "action": a} for n, m, a in ZONES],
        "history": history,
    }


def money_flow(
    close: "pd.DataFrame", turnover: "pd.DataFrame", groups: Dict[str, List[str]]
) -> Optional[Dict[str, Any]]:
    """Returns, breadth and share of traded value for each named group of symbols."""
    if len(close) < 25:
        return None
    filled = close.ffill(limit=3)
    rows: List[Dict[str, Any]] = []
    daily: Dict[str, "pd.Series"] = {}
    for name, symbols in groups.items():
        members = [s for s in symbols if s in filled.columns and filled[s].tail(22).notna().all()]
        if len(members) < MIN_GROUP:
            continue
        prices = filled[members]
        last = prices.iloc[-1]
        rows.append(
            {
                "name": name,
                "count": len(members),
                "ret_1w_pct": _round(((last / prices.iloc[-6] - 1.0) * 100.0).median(), 2),
                "ret_1m_pct": _round(((last / prices.iloc[-22] - 1.0) * 100.0).median(), 2),
                "above_20dma_pct": _round((last > prices.tail(20).mean()).mean() * 100.0),
            }
        )
        daily[name] = turnover.reindex(index=close.index, columns=members).sum(axis=1)
    if not rows:
        return None

    value = pd.DataFrame(daily)
    recent, earlier = value.iloc[-5:].sum(), value.iloc[-25:-20].sum()
    usual = value.iloc[-25:-5].mean() * 5
    for row in rows:
        name = row["name"]
        share = recent[name] / recent.sum() * 100.0 if recent.sum() else float("nan")
        before = earlier[name] / earlier.sum() * 100.0 if earlier.sum() else float("nan")
        row["share_pct"] = _round(share)
        row["share_change_pts"] = _round(share - before)
        row["vs_usual"] = _round(recent[name] / usual[name], 2) if usual[name] else None

    # Leader: places on 1-month return (counted twice), 1-week return and breadth
    table = pd.DataFrame(rows).set_index("name")
    points = sum(
        (4 - table[column].rank(ascending=False)).clip(lower=0) * weight
        for column, weight in (("ret_1m_pct", 2), ("ret_1w_pct", 1), ("above_20dma_pct", 1))
    )

    weeks = []
    for end in range(len(value), 4, -5)[:12]:
        block = value.iloc[end - 5:end].sum()
        if block.sum():
            weeks.append(
                {
                    "end": str(value.index[end - 1])[:10],
                    "shares": {n: _round(v / block.sum() * 100.0) for n, v in block.items()},
                }
            )
    return {
        "leader": str(points.idxmax()),
        "segments": sorted(rows, key=lambda r: -(r["share_pct"] or 0)),
        "weekly_shares": weeks[::-1],
    }


def _ipo_day(close: "pd.DataFrame", young: Set[str]) -> Optional[Dict[str, Any]]:
    """The four comparisons as of the last row, using only data up to that row."""
    bars = close.count()
    ipos = [s for s in close.columns if s in young and bars[s] >= IPO_MIN_BARS]
    main = [s for s in close.columns if s not in young and bars[s] >= MAIN_MIN_BARS]
    if not ipos or not main:
        return None
    filled = close.ffill(limit=2)
    last = filled.iloc[-1]

    def median_move(symbols: List[str], sessions: int) -> float:
        moves = (last[symbols] / filled[symbols].iloc[-1 - sessions] - 1.0) * 100.0
        return round(float(moves.median()), 2) if moves.notna().any() else 0.0

    def above_average(symbols: List[str], sessions: int) -> float:
        window = filled[symbols].tail(sessions)
        known = (window.count() >= max(5, sessions // 2)) & last[symbols].notna()
        if not known.any():
            return 0.0
        return round(float((last[symbols][known] > window.mean()[known]).mean() * 100.0), 1)

    # label, measure, window, gap too small to call, gap worth one point of score
    checks = (
        ("1-week move (median stock)", median_move, 5, 0.4, 1.5),
        ("2-week move (median stock)", median_move, 10, 0.4, 2.0),
        ("Stocks above 20-day average", above_average, 20, 3.0, 10.0),
        ("Stocks above 50-day average", above_average, 50, 3.0, 10.0),
    )
    tests, score = [], 0.0
    for label, measure, sessions, tolerance, scale in checks:
        a, b = measure(ipos, sessions), measure(main, sessions)
        winner = "Too close" if abs(a - b) < tolerance else ("IPOs" if a > b else "Main board")
        tests.append({"label": label, "ipo": a, "main": b, "winner": winner})
        score += (a - b) / scale
    return {"tests": tests, "score": round(score / 2.0, 2), "ipo_count": len(ipos), "main_count": len(main)}


def _verdict(score: float) -> str:
    if score >= LEAD_SCORE:
        return "IPOs leading"
    return "Main board leading" if score <= -LEAD_SCORE else "Even"


def ipo_vs_main(close: "pd.DataFrame", turnover: "pd.DataFrame", young: Set[str]) -> Optional[Dict[str, Any]]:
    if len(close) < MIN_SESSIONS:
        return None
    typical = turnover.reindex_like(close).tail(20).median()
    close = close[[s for s in close.columns if typical[s] >= MIN_TURNOVER]]
    history = []
    today = None
    for back in range(9, -1, -1):
        window = close.iloc[: len(close) - back]
        day = _ipo_day(window, young)
        if day:
            today = day
            history.append({"date": str(window.index[-1])[:10], "score": day["score"],
                            "verdict": _verdict(day["score"])})
    if not today:
        return None
    smoothed = sum(h["score"] for h in history[-3:]) / len(history[-3:])
    return {**today, "verdict": _verdict(smoothed), "score_3d": round(smoothed, 2), "history": history}


def build(
    close: "pd.DataFrame",
    turnover: "pd.DataFrame",
    cap_groups: Dict[str, List[str]],
    industry_groups: Dict[str, List[str]],
    young: Set[str],
    previous: Dict[str, Any],
) -> Dict[str, Any]:
    """market_context.json. A section that cannot be built keeps its previous contents."""
    asof = str(close.index[-1])[:10]
    sections = {
        "momentum": momentum(close, turnover),
        "cap_flow": money_flow(close, turnover, cap_groups),
        "industry_flow": money_flow(close, turnover, industry_groups),
        "ipo_vs_main": ipo_vs_main(close, turnover, young),
    }
    doc: Dict[str, Any] = {"asof": asof}
    for name, section in sections.items():
        doc[name] = {**section, "asof": asof} if section else previous.get(name)
    return doc
