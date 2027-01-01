"""
RS ratings, Top 7 industry ranking and swing setups, all computed from daily closes.

Inputs are a close matrix (session dates x NSE symbols), the industry map and the list
of liquid symbols. Every rule that can be tuned is a constant at the top of this file.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd

METHOD = "leaders-v2"  # changing the ranking rules should change this

# Data guards
SPLIT_DROP = -0.45       # a one-day fall this large is treated as an unadjusted split or bonus
MAX_EXCLUDED = 0.25      # publish nothing if more than this share of symbols is unusable

# RS rating: weighted return over about 3, 6, 9 and 12 months
RS_WINDOWS = ((63, 0.4), (126, 0.2), (189, 0.2), (250, 0.2))
RS_FULL_BARS = 250       # younger stocks are rated against each other only
RS_MIN_BARS = 60

# Industry ranking
MIN_GROUP = 5
CATCH_ALL = {"Consumer", "Industrials"}   # too broad to be an industry, so never ranked
LEADER_RS = 80
NEAR_HIGH = -15.0        # % from the 52-week high
SCORE_PARTS = (("leaders", 0.4), ("leader_share", 0.3), ("movers", 0.3))

# Setups
SETUP_RS = 80

# Labels that mean the same industry are ranked together
INDUSTRY_GROUPS = {
    "Pharma & Healthcare": (
        "Pharma", "Pharma & Health", "Healthcare", "Healthcare Plans", "Medical Care Facilities",
        "Medical Devices", "Medical Instruments & Supplies", "Biotechnology",
        "Drug Manufacturers - Specialty & Generic",
    ),
    "Auto & Auto Parts": ("Auto Parts", "Automobile And Auto Components"),
    "Chemicals": ("Chemicals", "Specialty chemicals", "Specialty Chemicals"),
    "Industrial Machinery": (
        "Capital Goods", "Industrial machinery", "Specialty Industrial Machinery", "Metal Fabrication",
    ),
    "Defence & Aerospace": ("Defence & aerospace", "Aerospace & Defense"),
    "Textiles & Apparel": ("Textiles", "Textile Manufacturing", "Apparel"),
    "IT & Software": (
        "IT", "Information Technology", "Information Technology Services",
        "Software - Application", "Software - Infrastructure",
    ),
    "FMCG": ("FMCG", "Fast Moving Consumer Goods", "Packaged Foods", "Household & Personal Products"),
    "Realty": ("Realty", "Real Estate", "Real Estate - Development"),
    "Telecom": ("Telecom", "Telecommunication", "Telecom Services"),
}
_GROUP_OF = {label.lower(): group for group, labels in INDUSTRY_GROUPS.items() for label in labels}


def industry_map(sector_map: Dict[str, Any]) -> Dict[str, Tuple[str, str]]:
    """symbol -> (industry group, parent sector), leaving out unclassified symbols."""
    out: Dict[str, Tuple[str, str]] = {}
    for symbol, meta in (sector_map.get("symbols") or {}).items():
        label = str((meta or {}).get("industry") or "").strip()
        if not any(ch.isalpha() for ch in label) or label.lower() == "other":
            continue
        parent = str((meta or {}).get("sector") or "").strip() or "Other"
        out[symbol] = (_GROUP_OF.get(label.lower(), label), parent)
    return out


def usable_closes(close: "pd.DataFrame") -> Tuple["pd.DataFrame", List[str]]:
    """Drop holiday rows, then symbols that are stale or look unadjusted. Returns (clean, dropped)."""
    close = close.sort_index()
    close = close[close.notna().sum(axis=1) >= close.shape[1] * 0.5]
    close = close.where(close > 0)
    if close.empty:
        return close, []
    stale = close.iloc[-1].isna()
    filled = close.ffill()
    split = (filled / filled.shift(1) - 1.0).min() <= SPLIT_DROP
    dropped = sorted(close.columns[stale | split])
    return filled.drop(columns=dropped), dropped


def _percentile(values: "pd.Series", low: float, high: float) -> "pd.Series":
    """Spread values evenly between ``low`` and ``high``; ties share a place."""
    if len(values) < 2:
        return pd.Series((low + high) / 2.0, index=values.index)
    return low + (values.rank(method="average") - 1) / (len(values) - 1) * (high - low)


def _return(close: "pd.DataFrame", sessions: int) -> "pd.Series":
    if len(close) <= sessions:
        return pd.Series(float("nan"), index=close.columns)
    return (close.iloc[-1] / close.iloc[-1 - sessions] - 1.0) * 100.0


def rs_ratings(close: "pd.DataFrame", liquid: Set[str]) -> "pd.DataFrame":
    """RS 1-99 per liquid symbol. Columns: rs, provisional (less than a year of history)."""
    bars = close.count()
    returns = pd.DataFrame({n: _return(close, n) for n, _ in RS_WINDOWS})
    weights = pd.Series(dict(RS_WINDOWS))
    # Young stocks have no long windows, so the weights of the ones they do have are scaled up.
    score = (returns * weights).sum(axis=1) / (returns.notna() * weights).sum(axis=1)

    pool = [s for s in close.columns if not liquid or s in liquid]
    score, bars = score.reindex(pool).dropna(), bars.reindex(pool)
    out = pd.DataFrame(index=score.index, columns=["rs", "provisional"])
    for provisional, members in (
        (False, score[bars[score.index] >= RS_FULL_BARS]),
        (True, score[(bars[score.index] >= RS_MIN_BARS) & (bars[score.index] < RS_FULL_BARS)]),
    ):
        if len(members):
            out.loc[members.index, "rs"] = _percentile(members, 1, 99).round().astype(int)
            out.loc[members.index, "provisional"] = provisional
    return out.dropna(subset=["rs"])


def stock_table(close: "pd.DataFrame", liquid: Set[str]) -> "pd.DataFrame":
    """One row per symbol with the measures used by the ranking and the setups."""
    last = close.iloc[-1]
    table = pd.DataFrame({"close": last, "bars": close.count()})
    for name, sessions in (("ret_1d", 1), ("ret_1w", 5), ("ret_2w", 10), ("ret_1m", 21)):
        table[name] = _return(close, sessions).fillna(0.0)
    sma20 = close.tail(20).mean()
    table["above50"] = last > close.tail(50).mean()
    table["above_ema21"] = last > close.ewm(span=21, adjust=False).mean().iloc[-1]
    table["from_sma20"] = (last / sma20 - 1.0) * 100.0
    table["from_high"] = (last / close.tail(252).max() - 1.0) * 100.0
    table["range10"] = (close.tail(10).max() - close.tail(10).min()) / last * 100.0

    weekly = close.set_axis(pd.to_datetime(close.index)).resample("W-FRI").last()
    table["weeks"] = weekly.count()
    table["above_10w"] = weekly.iloc[-1] > weekly.tail(10).mean()
    table["range4w"] = (weekly.tail(4).max() - weekly.tail(4).min()) / last * 100.0

    table["rs"] = pd.to_numeric(rs_ratings(close, liquid)["rs"]).reindex(table.index)
    return table[table["bars"] >= 22]


def _tag(row: Any) -> str:
    """Short chart description shown beside a leader."""
    if row.bars >= 40 and row.above50:
        if row.range10 <= 7.5 and row.from_high >= -12:
            return "tight"
        if -15 <= row.from_high <= -3 and -5 <= row.from_sma20 <= 3:
            return "pullback"
    return "extended" if row.from_sma20 >= 10 else ""


def rank_industries(
    table: "pd.DataFrame", industries: Dict[str, Tuple[str, str]], liquid: Set[str]
) -> Tuple["pd.DataFrame", "pd.DataFrame"]:
    """Return (ranked industries, liquid member stocks)."""
    members = table[[s in industries and (not liquid or s in liquid) for s in table.index]].copy()
    members["industry"] = [industries[s][0] for s in members.index]
    members["near"] = members["from_high"] >= NEAR_HIGH
    members["leader"] = members["near"] & members["above50"] & (members["rs"] >= LEADER_RS)
    members["mover"] = members["ret_2w"] >= 5

    grouped = members.groupby("industry")
    ranked = grouped[["ret_1d", "ret_1w", "ret_1m"]].mean()
    ranked["total"] = grouped.size()
    ranked["leaders"] = grouped["leader"].sum()
    ranked["near_count"] = grouped["near"].sum()
    ranked["leader_share"] = grouped["leader"].mean()
    ranked["movers"] = grouped["mover"].mean()
    ranked["above50"] = grouped["above50"].mean()
    ranked = ranked[(ranked["total"] >= MIN_GROUP) & ~ranked.index.isin(CATCH_ALL)].copy()
    if ranked.empty:
        return ranked, members

    score = sum(_percentile(ranked[col], 0, 100) * weight for col, weight in SCORE_PARTS)
    ranked["score"] = score.round().clip(1, 99).astype(int)
    # Groups with real breadth of leadership come first, whatever their score.
    ranked["tier"] = ranked["leaders"].clip(1, 3)
    ranked["name"] = ranked.index
    ranked = ranked.sort_values(
        ["tier", "score", "ret_1m", "ret_1w", "name"], ascending=[False, False, False, False, True]
    )
    ranked["rank"] = range(1, len(ranked) + 1)
    return ranked, members


def _num(value: Any) -> Optional[float]:
    return None if pd.isna(value) else round(float(value), 2)


def build_rs_doc(
    close: "pd.DataFrame", liquid: Set[str], sector_map: Dict[str, Any], existing: Dict[str, Any]
) -> Dict[str, Any]:
    """rs.json: every known symbol, with fresh ratings and prices where we have closes."""
    stocks = {s: {**row, "rs": None, "rs_provisional": False} for s, row in (existing.get("stocks") or {}).items()}
    rated = rs_ratings(close, liquid)
    day_change = _return(close, 1)
    from_high = (close.iloc[-1] / close.tail(252).max() - 1.0) * 100.0
    symbols = sector_map.get("symbols") or {}
    for symbol in close.columns:
        row = stocks.setdefault(symbol, {"name": symbol, "rs": None, "rs_provisional": False})
        row["close"] = _num(close[symbol].iloc[-1])
        row["chg_pct"] = _num(day_change[symbol])
        row["from_52w_pct"] = _num(from_high[symbol])
        meta = symbols.get(symbol) or {}
        for field, key in (("sector", "industry"), ("parent_sector", "sector")):
            if meta.get(key) and meta[key] != "Other":
                row[field] = meta[key]
        if symbol in rated.index:
            row["rs"] = int(rated.at[symbol, "rs"])
            row["rs_provisional"] = bool(rated.at[symbol, "provisional"])
    return {
        "asof": close.index[-1],
        "count": len(stocks),
        "rated_count": len(rated),
        "stocks": stocks,
    }


def build_top_sectors(
    close: "pd.DataFrame", liquid: Set[str], sector_map: Dict[str, Any], existing: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """sectors.json: the Top 7 industries and a symbol -> industry rank lookup."""
    industries = industry_map(sector_map)
    ranked, members = rank_industries(stock_table(close, liquid), industries, liquid)
    if len(ranked) < 7:
        return None
    # The same ranking one and two weeks ago gives the rank change and the streak.
    earlier = [rank_industries(stock_table(close.iloc[:-n], liquid), industries, liquid)[0] for n in (5, 10)]
    table = stock_table(close, liquid)

    top: List[Dict[str, Any]] = []
    for name, row in ranked.head(7).iterrows():
        was = int(earlier[0].at[name, "rank"]) if name in earlier[0].index else None
        weeks = 1
        for past in earlier:
            if name not in past.head(7).index:
                break
            weeks += 1
        if row["above50"] >= 0.65:
            level, text = "strong", "strong, most of the group is in an uptrend"
        elif row["above50"] >= 0.40:
            level, text = "some", "some, part of the group is in an uptrend"
        else:
            level, text = "weak", "weak, only the leaders are moving"

        group = members[members["industry"] == name]
        close_to_high = group[group["near"]]
        pool = close_to_high if len(close_to_high) >= 3 else group
        best = pool.sort_values(["ret_1w", "rs"], ascending=False).head(8)
        stocks = []
        for stock in best.itertuples():
            entry = {
                "sym": stock.Index,
                "ret_1d_pct": _num(stock.ret_1d),
                "ret_1w_pct": _num(stock.ret_1w),
                "from_high_pct": _num(stock.from_high),
            }
            if _tag(stock):
                entry["tag"] = _tag(stock)
            stocks.append(entry)

        top.append(
            {
                "rank": int(row["rank"]),
                "rank_delta": 0 if was is None else was - int(row["rank"]),
                "was_rank": was,
                "sector": name,
                "parent_sector": next(p for g, p in industries.values() if g == name),
                "score": int(row["score"]),
                "streak": {1: "New in the Top 7 this week", 2: "2nd week in the Top 7"}.get(
                    weeks, "3+ weeks in the Top 7"
                ),
                "leaders_passed": int(row["leaders"]),
                "leaders_total": int(row["total"]),
                "near_52w_count": int(row["near_count"]),
                "near_52w_total": int(row["total"]),
                "in_setup_count": sum(_tag(s) in ("tight", "pullback") for s in group.itertuples()),
                "ret_1d_pct": _num(row["ret_1d"]),
                "ret_1w_pct": _num(row["ret_1w"]),
                "ret_1m_pct": _num(row["ret_1m"]),
                "support_level": level,
                "support_text": text,
                "stocks": stocks,
            }
        )

    lookup = {}
    for symbol in table.index:
        if symbol not in industries:
            continue
        group, parent = industries[symbol]
        place = ranked.loc[group] if group in ranked.index else None
        lookup[symbol] = {
            "sector": group,
            "parent_sector": parent,
            "rank": None if place is None else int(place["rank"]),
            "score": None if place is None else int(place["score"]),
            "in_top7": place is not None and int(place["rank"]) <= 7,
        }
    asof = close.index[-1]
    return {
        "asof": asof,
        "method": METHOD,
        # Track Record must not apply ranks from these rules to older signals.
        "rank_since": existing.get("rank_since") if existing.get("method") == METHOD else asof,
        "top_sectors": top,
        "lookup_by_symbol": lookup,
    }


def build_setups(
    close: "pd.DataFrame",
    liquid: Set[str],
    sector_map: Dict[str, Any],
    sectors_doc: Dict[str, Any],
    rs_stocks: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """setups-daily.json and setups-weekly.json: tight bases near the highs in strong stocks."""
    industries = industry_map(sector_map)
    table = stock_table(close, liquid)
    table = table[[s in industries for s in table.index]]
    strong = table[(table["rs"] >= SETUP_RS) & table["above_ema21"]]
    daily = strong[
        (strong["bars"] >= 60) & strong["above50"] & (strong["from_high"] >= -12) & (strong["range10"] <= 7.5)
    ].sort_values("rs", ascending=False)
    weekly = strong[
        (strong["weeks"] >= 20) & strong["above_10w"] & (strong["from_high"] >= -15) & (strong["range4w"] <= 9)
    ].sort_values("rs", ascending=False)

    ranks = {row["sector"]: row["rank"] for row in sectors_doc.get("top_sectors") or []}
    groups: Dict[str, List[str]] = {}
    for symbol in daily.index:
        groups.setdefault(industries[symbol][0], []).append(symbol)
    ordered = sorted(groups.items(), key=lambda kv: (ranks.get(kv[0], 999), -len(kv[1]), kv[0]))

    daily_doc = {
        "asof": close.index[-1],
        "count": len(daily),
        "groups": [
            {
                "sector": name,
                "count": len(symbols),
                "in_top7": name in ranks,
                "rank": ranks.get(name),
                "weekly_only": False,
                "symbols": symbols,
            }
            for name, symbols in ordered
        ],
        "by_symbol": {
            symbol: {
                "sector": industries[symbol][0],
                "in_top7": industries[symbol][0] in ranks,
                "weekly_only": False,
                "name": (rs_stocks.get(symbol) or {}).get("name", ""),
                "status": "Active",
                "setup": f"Tight {row.range10:.1f}% 10-day base",
                "r1m": _num(row.ret_1m),
            }
            for symbol, row in zip(daily.index, daily.itertuples())
        },
    }

    items = [
        {"sym": s, "sector": industries[s][0], "in_top7": industries[s][0] in ranks} for s in weekly.index
    ]
    items.sort(key=lambda x: not x["in_top7"])
    weekly_only = sorted({x["sector"] for x in items} - set(groups))
    weekly_doc = {
        "asof": close.index[-1],
        "count": len(items),
        "items": items,
        "weekly_only_sectors": weekly_only,
        "top7_weekly_only": [{"sector": n, "note": "weekly setups only"} for n in weekly_only if n in ranks],
        "by_symbol": {x["sym"]: {"sector": x["sector"], "in_top7": x["in_top7"]} for x in items},
    }
    return daily_doc, weekly_doc
