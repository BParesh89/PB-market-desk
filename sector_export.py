#!/usr/bin/env python3
"""
Sector Data Generator for Market-Desk (NSE Public Feeds)
======================================================

Regenerates/refreshes daily files in ``docs/data/sector/`` using NSE public endpoints
(daily bhavcopy, 52-week high/low CSV, NSE ``allIndices``, index constituents, and
corporate announcements) following the same HTTP session, caching, and rate-limiting
patterns as ``providers.py``.

Important design rule:
- Never invent or synthesize numbers when an upstream feed is unavailable or requires
  multi-year proprietary history (such as JdK RRG trails or custom setup screens).
- Keep the existing seeded file (or field) untouched and log a warning when a live
  feed cannot be fetched.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from providers import IST, RateLimiter, now_ist

log = logging.getLogger("sector_export")

NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/csv,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}

NSE_ALL_INDICES_URL = "https://www.nseindia.com/api/allIndices"
NSE_CORP_ANN_URL = "https://www.nseindia.com/api/corporate-announcements?index=equities"
NSE_INDEX_CONSTITUENTS_URL = "https://www.nseindia.com/api/equity-stockIndices"
NSE_BHAV_URL_TMPL = "https://archives.nseindia.com/products/content/sec_bhavdata_full_{ddmmyyyy}.csv"
NSE_52W_URL_TMPL = "https://archives.nseindia.com/content/CM_52_wk_High_low_{ddmmyyyy}.csv"


def _atomic_write_json(path: Path, payload: Dict[str, Any], compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    txt = json.dumps(payload, separators=(",", ":")) if compact else json.dumps(payload, indent=2)
    tmp.write_text(txt, encoding="utf-8")
    tmp.replace(path)


def _read_existing_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def parse_bhavcopy_csv(text: str) -> Dict[str, Dict[str, Any]]:
    """
    Parse NSE ``sec_bhavdata_full_*.csv`` into ``{SYMBOL: {close, prev_close, chg_pct, series}}``.
    Filters for EQ / BE / SM equity series.
    """
    out: Dict[str, Dict[str, Any]] = {}
    reader = csv.DictReader(io.StringIO(text))
    for raw in reader:
        row = {str(k).strip().upper(): str(v or "").strip() for k, v in raw.items() if k}
        sym = row.get("SYMBOL", "").upper()
        series = row.get("SERIES", "").upper()
        if not sym or series not in {"EQ", "BE", "BZ", "SM", "ST"}:
            continue
        try:
            close = float(row.get("CLOSE_PRICE") or row.get("LAST_PRICE") or 0.0)
            prev = float(row.get("PREV_CLOSE") or 0.0)
        except ValueError:
            continue
        if close <= 0:
            continue
        chg_pct = ((close - prev) / prev * 100.0) if prev > 0 else 0.0
        # Prefer EQ over BE if duplicate symbol
        if sym in out and out[sym].get("series") == "EQ" and series != "EQ":
            continue
        out[sym] = {
            "close": round(close, 2),
            "prev_close": round(prev, 2),
            "chg_pct": round(chg_pct, 2),
            "series": series,
        }
    return out


def parse_52w_high_low_csv(text: str) -> Dict[str, int]:
    """
    Parse NSE ``CM_52_wk_High_low_*.csv`` (which contains a header disclaimer before column headers)
    to count fresh 52-week highs and lows hit on that date.
    """
    lines = text.splitlines()
    hdr_idx = -1
    for i, ln in enumerate(lines[:15]):
        up = ln.upper()
        if "SYMBOL" in up and ("52_WK_HIGH" in up or "NEW_52_WEEK_HIGH" in up or "52_WEEK_HIGH_DT" in up):
            hdr_idx = i
            break
    if hdr_idx < 0:
        return {}

    reader = csv.DictReader(io.StringIO("\n".join(lines[hdr_idx:])))
    highs = 0
    lows = 0
    for raw in reader:
        row = {str(k).strip().upper().replace('"', ""): str(v or "").strip().replace('"', "") for k, v in raw.items() if k}
        # NSE format includes high date / value; rows in daily file matching today's date or non-empty flag count as fresh 52W extremes
        hi_dt = row.get("NEW_52_WEEK_HIGH_DT") or row.get("52_WEEK_HIGH_DT") or ""
        lo_dt = row.get("NEW_52_WEEK_LOW_DT") or row.get("52_WEEK_LOW_DT") or ""
        if hi_dt and hi_dt != "-":
            highs += 1
        if lo_dt and lo_dt != "-":
            lows += 1
    return {"h52": highs, "l52": lows}


def build_symbol_sector_lookup(
    top_sectors: List[Dict[str, Any]],
    existing_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Ensure every leader stock listed inside ``top_sectors`` is reflected in ``lookup_by_symbol``
    preserving any broader symbol mappings already on disk.
    """
    merged: Dict[str, Dict[str, Any]] = dict(existing_lookup or {})
    for sec in top_sectors:
        sec_name = str(sec.get("sector") or "")
        rank = sec.get("rank")
        score = sec.get("score")
        for st in sec.get("stocks") or []:
            sym = str(st.get("sym") or "").strip().upper()
            if not sym:
                continue
            merged[sym] = {
                "sector": sec_name,
                "rank": rank,
                "score": score,
                "in_top7": True,
            }
    return merged


def merge_corporate_announcements(
    existing_news: Dict[str, Any],
    api_rows: List[Dict[str, Any]],
    asof_ymd: str,
) -> Dict[str, Any]:
    """
    Merge fresh NSE corporate announcement JSON items into ``news.json`` schema
    without losing prior symbol history (caps 6 recent items per symbol).
    """
    items: Dict[str, List[List[str]]] = {
        k: list(v) for k, v in (existing_news.get("items") or {}).items()
    }
    for row in api_rows:
        sym = str(row.get("symbol") or "").strip().upper()
        if not sym:
            continue
        dt_str = str(row.get("an_dt") or row.get("sort_date") or asof_ymd).strip()
        desc = str(row.get("desc") or row.get("sm_name") or "").strip()
        att = str(row.get("attchmntText") or "").strip()
        headline = f"{desc}: {att}".strip(": ") if desc else att
        if not headline:
            continue
        url = str(row.get("attchmntFile") or "").strip()
        src = "NSE Exchange Filing"
        entry = [dt_str, headline[:220], src, url]
        cur = items.get(sym, [])
        if not any(x[1] == entry[1] and x[0] == entry[0] for x in cur):
            cur.insert(0, entry)
        items[sym] = cur[:6]

    return {
        "asof": asof_ymd,
        "updated": asof_ymd,
        "items": items,
    }


def parse_nse_all_indices(payload: Dict[str, Any], existing_indices: Dict[str, Any], asof_ymd: str) -> Dict[str, Any]:
    """
    Convert NSE ``/api/allIndices`` sector/thematic entries into tight-coil ``indices.json``.
    Preserves existing Sector Desk composite score/near_52w/note when already ranked unless
    recomputed cleanly.
    """
    data_rows = payload.get("data") or []
    prev_by_name = {
        str(x.get("sector") or "").strip().lower(): x
        for x in (existing_indices.get("indices") or [])
    }
    sector_rows: List[Dict[str, Any]] = []
    for r in data_rows:
        cat = str(r.get("key") or "").upper()
        idx_name = str(r.get("index") or r.get("indexSymbol") or "").strip()
        if not idx_name or ("SECTOR" not in cat and "THEMATIC" not in cat and not idx_name.upper().startswith("NIFTY ")):
            continue
        if idx_name.upper() in {"NIFTY 50", "NIFTY NEXT 50", "NIFTY 100", "NIFTY 200", "NIFTY 500", "INDIA VIX"}:
            continue
        prev = prev_by_name.get(idx_name.lower(), {})
        pct_1d = r.get("percentChange")
        pct_1w = r.get("perChange30d")  # note: NSE allIndices exposes 30d & 365d directly
        pct_1y = r.get("perChange365d")
        adv = r.get("advances")
        dec = r.get("declines")
        up_down = f"{adv}/{dec}" if adv is not None and dec is not None else prev.get("up_down", "-")
        yh = r.get("yearHigh")
        last = r.get("last")
        under_high = None
        try:
            if yh and last and float(yh) > 0:
                under_high = round(((float(last) - float(yh)) / float(yh)) * 100.0, 2)
        except (TypeError, ValueError):
            under_high = prev.get("under_high_pct")

        sector_rows.append({
            "rank": prev.get("rank", 999),
            "delta": prev.get("delta", 0),
            "was_rank": prev.get("was_rank"),
            "note": prev.get("note", ""),
            "sector": idx_name,
            "parent_sector": prev.get("parent_sector", ""),
            "score": prev.get("score"),
            "near_52w": prev.get("near_52w", "-"),
            "ret_1d_pct": round(float(pct_1d), 2) if pct_1d is not None else prev.get("ret_1d_pct"),
            "ret_1w_pct": prev.get("ret_1w_pct"),  # TODO(sector_export): compute 5-session return from NSE index historical archive
            "ret_1m_pct": round(float(pct_1w), 2) if pct_1w is not None else prev.get("ret_1m_pct"),
            "ret_1y_pct": round(float(pct_1y), 2) if pct_1y is not None else prev.get("ret_1y_pct"),
            "under_high_pct": under_high if under_high is not None else prev.get("under_high_pct"),
            "up_down": up_down,
        })

    if not sector_rows:
        return existing_indices

    # Keep only indices matching tracked Sector Desk list if already seeded, else take top NSE sector rows
    if prev_by_name:
        filtered = [row for row in sector_rows if row["sector"].lower() in prev_by_name]
        if filtered:
            sector_rows = filtered

    def _rank_key(r: Dict[str, Any]) -> Tuple[float, float, float, str]:
        sc = float(r["score"]) if r.get("score") is not None else -1e9
        r1m = float(r["ret_1m_pct"]) if r.get("ret_1m_pct") is not None else -1e9
        r1w = float(r["ret_1w_pct"]) if r.get("ret_1w_pct") is not None else -1e9
        return (-sc, -r1m, -r1w, str(r.get("sector") or "").strip().lower())

    sector_rows.sort(key=_rank_key)
    for i, row in enumerate(sector_rows, start=1):
        row["rank"] = i

    return {
        "asof": asof_ymd,
        "count": len(sector_rows),
        "indices": sector_rows,
    }


def extract_nifty_pct_from_high(payload: Dict[str, Any]) -> Optional[float]:
    """Extract live Nifty 50 % distance below its 52-week high from NSE ``/api/allIndices``."""
    for r in payload.get("data") or []:
        name = str(r.get("index") or r.get("indexSymbol") or "").strip().upper()
        if name == "NIFTY 50":
            yh = r.get("yearHigh")
            last = r.get("last")
            try:
                if yh and last and float(yh) > 0:
                    return round(((float(last) - float(yh)) / float(yh)) * 100.0, 2)
            except (TypeError, ValueError):
                return None
    return None


def _create_nse_session(limiter: RateLimiter, timeout: int = 20) -> requests.Session:
    sess = requests.Session()
    sess.headers.update(NSE_HEADERS)
    try:
        limiter.acquire()
        sess.get("https://www.nseindia.com/", timeout=timeout)
    except Exception as exc:
        log.warning("NSE cookie warmup failed (%s); public archive fetches may still work", exc)
    return sess


def refresh_sector_data(
    sector_dir: Path,
    cache_dir: Optional[Path] = None,
    trade_date: Optional[dt.date] = None,
    timeout: int = 20,
) -> Dict[str, Any]:
    """
    Refresh ``docs/data/sector/*.json`` using NSE public data where available,
    preserving seeded JSONs cleanly for feeds/models that cannot be reproduced live.
    """
    now = now_ist()
    d = trade_date or now.date()
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    asof_ymd = d.strftime("%Y-%m-%d")
    ddmmyyyy = d.strftime("%d%m%Y")

    sector_dir = Path(sector_dir)
    sector_dir.mkdir(parents=True, exist_ok=True)
    if cache_dir is not None:
        Path(cache_dir).mkdir(parents=True, exist_ok=True)

    limiter = RateLimiter(min_interval_sec=0.45, max_per_second=2, max_per_minute=40)
    sess = _create_nse_session(limiter, timeout=timeout)
    summary: Dict[str, Any] = {"asof": asof_ymd, "updated": [], "kept_seeded": []}

    # 1. Daily Bhavcopy -> refresh rs.json prices/chg_pct when available
    rs_path = sector_dir / "rs.json"
    rs_existing = _read_existing_json(rs_path)
    try:
        limiter.acquire()
        bhav_resp = sess.get(NSE_BHAV_URL_TMPL.format(ddmmyyyy=ddmmyyyy), timeout=timeout)
        if bhav_resp.ok and "SYMBOL" in bhav_resp.text[:200].upper():
            bhav_map = parse_bhavcopy_csv(bhav_resp.text)
            if bhav_map and rs_existing.get("stocks"):
                stocks = dict(rs_existing["stocks"])
                for sym, row in stocks.items():
                    if sym in bhav_map:
                        row = dict(row)
                        row["close"] = bhav_map[sym]["close"]
                        row["chg_pct"] = bhav_map[sym]["chg_pct"]
                        stocks[sym] = row
                rs_existing["asof"] = asof_ymd
                rs_existing["stocks"] = stocks
                # TODO(sector_export): recompute proprietary RS 1-99 percentile from full 1Y daily history cache
                _atomic_write_json(rs_path, rs_existing)
                summary["updated"].append("rs.json")
            else:
                summary["kept_seeded"].append("rs.json")
        else:
            log.info("NSE bhavcopy %s not available (HTTP %s); keeping existing rs.json", ddmmyyyy, bhav_resp.status_code)
            summary["kept_seeded"].append("rs.json")
    except Exception as exc:
        log.warning("NSE bhavcopy fetch failed (%s); keeping seeded rs.json", exc)
        summary["kept_seeded"].append("rs.json")

    # 2. NSE allIndices -> refresh indices.json + Nifty vs 52W High in read.json
    idx_path = sector_dir / "indices.json"
    idx_existing = _read_existing_json(idx_path)
    read_path = sector_dir / "read.json"
    read_existing = _read_existing_json(read_path)
    try:
        limiter.acquire()
        idx_resp = sess.get(NSE_ALL_INDICES_URL, timeout=timeout)
        if idx_resp.ok:
            idx_json = idx_resp.json()
            updated_idx = parse_nse_all_indices(idx_json, idx_existing, asof_ymd)
            if updated_idx and updated_idx is not idx_existing:
                _atomic_write_json(idx_path, updated_idx)
                summary["updated"].append("indices.json")
            else:
                summary["kept_seeded"].append("indices.json")
            nifty_off = extract_nifty_pct_from_high(idx_json)
            if nifty_off is not None and read_existing:
                read_existing["nifty_pct_from_high"] = nifty_off
                _atomic_write_json(read_path, read_existing)
                summary["updated"].append("read.json")
        else:
            summary["kept_seeded"].append("indices.json")
    except Exception as exc:
        log.warning("NSE allIndices fetch failed (%s); keeping seeded indices.json", exc)
        summary["kept_seeded"].append("indices.json")

    # 3. NSE Corporate Announcements -> refresh news.json
    news_path = sector_dir / "news.json"
    news_existing = _read_existing_json(news_path)
    try:
        limiter.acquire()
        ann_resp = sess.get(NSE_CORP_ANN_URL, timeout=timeout)
        if ann_resp.ok:
            ann_rows = ann_resp.json()
            if isinstance(ann_rows, list) and ann_rows:
                merged_news = merge_corporate_announcements(news_existing, ann_rows, asof_ymd)
                _atomic_write_json(news_path, merged_news)
                summary["updated"].append("news.json")
            else:
                summary["kept_seeded"].append("news.json")
        else:
            summary["kept_seeded"].append("news.json")
    except Exception as exc:
        log.warning("NSE announcements fetch failed (%s); keeping seeded news.json", exc)
        summary["kept_seeded"].append("news.json")

    # 4. Compute leaders.json, clusters.json, and closes.json from 250-day daily close history
    try:
        sector_map = _read_existing_json(sector_dir / "sector_map.json")
        rs_data = _read_existing_json(sector_dir / "rs.json")
        idx_latest = _read_existing_json(idx_path)
        tracked_syms = _load_tracked_sector_symbols(sector_dir, sector_dir.parent.parent.parent, sector_map)
        extremes: Dict[str, Any] = {}
        close_df = fetch_sector_daily_closes(
            tracked_syms,
            cache_dir=(Path(cache_dir) if cache_dir is not None else Path("cache/sector")),
            extremes=extremes,
        )
        if not close_df.empty:
            data_asof = str(close_df.index[-1])[:10]
            leaders_payload = compute_leaders_payload(
                close_df=close_df,
                sector_map=sector_map,
                rs_map=rs_data.get("stocks") or {},
                indices_data=idx_latest,
                asof_ymd=data_asof,
            )
            clusters_payload = compute_clusters_payload(
                close_df=close_df,
                sector_map=sector_map,
                asof_ymd=data_asof,
                min_stocks=3,
            )
            closes_payload = build_closes_payload(
                close_df=close_df,
                asof_ymd=data_asof,
                max_days=250,
            )
            rrg_payload = compute_rrg_payload(
                close_df=close_df,
                sector_map=sector_map,
                asof_ymd=data_asof,
                min_stocks=3,
            )
            _atomic_write_json(sector_dir / "leaders.json", leaders_payload, compact=True)
            _atomic_write_json(sector_dir / "clusters.json", clusters_payload, compact=True)
            _atomic_write_json(sector_dir / "closes.json", closes_payload, compact=True)
            if rrg_payload.get("weekly", {}).get("sectors"):
                _atomic_write_json(sector_dir / "rrg.json", rrg_payload, compact=True)
                summary["updated"].append("rrg.json")
            summary["updated"].extend(["leaders.json", "clusters.json", "closes.json"])
            high_df, low_df = extremes.get("high"), extremes.get("low")
            breadth = None
            if high_df is not None and low_df is not None and not high_df.empty and not low_df.empty:
                breadth = compute_breadth_payloads(close_df, high_df, low_df, _read_existing_json(read_path))
            if breadth:
                for name, doc in zip(("read.json", "sessions.json", "highs-lows.json"), breadth):
                    _atomic_write_json(sector_dir / name, doc)
                    if name not in summary["updated"]:
                        summary["updated"].append(name)
            if high_df is not None and not high_df.empty:
                top_path = sector_dir / "sectors.json"
                top_doc = compute_top_sectors_payload(close_df, high_df, sector_map, _read_existing_json(top_path))
                if top_doc:
                    setups = compute_setups_payloads(
                        _read_existing_json(sector_dir.parent / "summary.json"),
                        top_doc,
                        sector_map,
                        rs_data.get("stocks") or {},
                    )
                    if setups:
                        for row in top_doc["top_sectors"]:
                            row["in_setup_count"] = sum(
                                m["sector"] == row["sector"] for m in setups[0]["by_symbol"].values()
                            )
                        for name, doc in zip(("setups-daily.json", "setups-weekly.json"), setups):
                            _atomic_write_json(sector_dir / name, doc)
                            summary["updated"].append(name)
                    _atomic_write_json(top_path, top_doc, compact=True)
                    summary["updated"].append("sectors.json")
        else:
            log.warning("Sector close matrix empty; keeping existing leaders/clusters/closes if present")
            for fn in ("leaders.json", "clusters.json", "closes.json", "rrg.json"):
                if (sector_dir / fn).exists():
                    summary["kept_seeded"].append(fn)
    except Exception as exc:
        log.warning("Failed building leaders/clusters/closes (%s); keeping existing files", exc)
        for fn in ("leaders.json", "clusters.json", "closes.json", "rrg.json"):
            if (sector_dir / fn).exists():
                summary["kept_seeded"].append(fn)

    # 5. Anything that could not be rebuilt on this run keeps its previous contents.
    for name in ("read.json", "sessions.json", "highs-lows.json", "sectors.json", "setups-daily.json", "setups-weekly.json"):
        if name not in summary["updated"] and (sector_dir / name).exists():
            summary["kept_seeded"].append(name)

    return summary


def _read_sym_txt(path: Path) -> List[str]:
    if not path.exists():
        return []
    return [
        ln.strip().upper()
        for ln in path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]


def _load_tracked_sector_symbols(
    sector_dir: Path,
    base_dir: Path,
    sector_map: Dict[str, Any],
) -> List[str]:
    """Build deduplicated list of tracked NSE symbols for Sector Leaders, High Clusters, and Breadth Explorer."""
    syms = set()
    for fname in ("liquid_mcap_300_symbols.txt", "fno_symbols.txt", "young_ipo_symbols.txt"):
        syms.update(_read_sym_txt(base_dir / fname))
    for sym, meta in (sector_map.get("symbols") or {}).items():
        ind = str((meta or {}).get("industry") or "").strip()
        if ind and ind.lower() != "other":
            syms.add(str(sym).strip().upper())
    if not syms:
        syms.update((sector_map.get("symbols") or {}).keys())
    return sorted(s for s in syms if s)


def fetch_sector_daily_closes(
    symbols: List[str],
    cache_dir: Path,
    chunk_size: int = 100,
    extremes: Optional[Dict[str, Any]] = None,
) -> "pd.DataFrame":
    """
    Fetch/update a 270-session daily close matrix (DatetimeIndex/YYYY-MM-DD index x NSE symbols)
    using a single compact parquet cache (``sector_1d_closes.parquet``) and chunked yfinance downloads.
    """
    import pandas as pd
    import yfinance as yf

    cache_dir.mkdir(parents=True, exist_ok=True)
    parquet_path = cache_dir / "sector_1d_closes.parquet"
    existing = pd.DataFrame()
    if parquet_path.exists():
        try:
            existing = pd.read_parquet(parquet_path)
            existing.index = pd.to_datetime(existing.index).strftime("%Y-%m-%d")
        except Exception as exc:
            log.warning("Could not read sector close cache (%s); rebuilding", exc)
            existing = pd.DataFrame()

    # Intraday highs/lows are cached beside the closes (needed for fresh high/low counts).
    hl_paths = {"High": cache_dir / "sector_1d_highs.parquet", "Low": cache_dir / "sector_1d_lows.parquet"}
    hl: Dict[str, pd.DataFrame] = {}
    for field, path in hl_paths.items():
        hl[field] = pd.DataFrame()
        if path.exists():
            try:
                hl[field] = pd.read_parquet(path)
            except Exception as exc:
                log.warning("Could not read sector %s cache (%s); rebuilding", field, exc)

    today_ymd = now_ist().date().strftime("%Y-%m-%d")
    missing_syms = [s for s in symbols if s not in existing.columns]
    need_full = existing.empty or len(existing) < 245
    if extremes is not None and any(frame.empty for frame in hl.values()):
        need_full = True

    if not need_full and not missing_syms and len(existing.index) > 0 and str(existing.index[-1]) >= today_ymd:
        if extremes is not None:
            extremes.update(high=hl["High"], low=hl["Low"])
        return existing[[s for s in symbols if s in existing.columns]].tail(270)

    def _download_chunks(sym_list: List[str], period: str) -> pd.DataFrame:
        parts: List[pd.DataFrame] = []
        for i in range(0, len(sym_list), chunk_size):
            batch = sym_list[i : i + chunk_size]
            tickers = [s if (s.startswith("^") or "." in s) else f"{s}.NS" for s in batch]
            try:
                raw = yf.download(
                    tickers=tickers,
                    period=period,
                    interval="1d",
                    group_by="ticker",
                    auto_adjust=False,
                    threads=True,
                    progress=False,
                )
            except Exception as exc:
                log.warning("yfinance sector chunk failed (%s)", exc)
                continue
            if raw is None or raw.empty:
                continue
            closes_dict: Dict[str, pd.Series] = {}
            hl_dict: Dict[str, Dict[str, pd.Series]] = {"High": {}, "Low": {}}
            if isinstance(raw.columns, pd.MultiIndex):
                lvl0 = set(raw.columns.get_level_values(0))
                lvl1 = set(raw.columns.get_level_values(1))
                for s, tk in zip(batch, tickers):
                    ser = None
                    if tk in lvl0 and "Close" in raw[tk]:
                        ser = raw[tk]["Close"]
                    elif "Close" in lvl0 and tk in lvl1:
                        ser = raw["Close"][tk]
                    if ser is not None and not ser.dropna().empty:
                        closes_dict[s] = ser.dropna()
                    for field in hl_dict:
                        if tk in lvl0 and field in raw[tk]:
                            hl_dict[field][s] = raw[tk][field].dropna()
                        elif field in lvl0 and tk in lvl1:
                            hl_dict[field][s] = raw[field][tk].dropna()
            elif "Close" in raw.columns and len(batch) == 1:
                ser = raw["Close"].dropna()
                if not ser.empty:
                    closes_dict[batch[0]] = ser
                    for field in hl_dict:
                        if field in raw.columns:
                            hl_dict[field][batch[0]] = raw[field].dropna()
            for field, series_map in hl_dict.items():
                if series_map:
                    frame = pd.DataFrame(series_map)
                    frame.index = pd.to_datetime(frame.index).strftime("%Y-%m-%d")
                    frame = frame[~frame.index.duplicated(keep="last")]
                    hl[field] = frame if hl[field].empty else frame.combine_first(hl[field])
            if closes_dict:
                chunk_df = pd.DataFrame(closes_dict)
                chunk_df.index = pd.to_datetime(chunk_df.index).strftime("%Y-%m-%d")
                chunk_df = chunk_df[~chunk_df.index.duplicated(keep="last")]
                parts.append(chunk_df)
        if not parts:
            return pd.DataFrame()
        merged = pd.concat(parts, axis=1)
        merged = merged.loc[:, ~merged.columns.duplicated(keep="last")].sort_index()
        return merged

    if need_full:
        fresh = _download_chunks(symbols, period="1y")
        combined = fresh if existing.empty else existing.combine_first(fresh)
    else:
        recent = _download_chunks(symbols, period="10d")
        combined = existing.copy() if recent.empty else recent.combine_first(existing)
        if missing_syms:
            extra = _download_chunks(missing_syms, period="1y")
            if not extra.empty:
                combined = extra.combine_first(combined)

    if combined.empty:
        return combined

    combined = combined.sort_index().tail(270)
    try:
        combined.to_parquet(parquet_path)
    except Exception as exc:
        log.warning("Could not write sector close cache (%s)", exc)

    for field, path in hl_paths.items():
        if hl[field].empty:
            continue
        hl[field] = hl[field].sort_index().tail(270)
        try:
            hl[field].to_parquet(path)
        except Exception as exc:
            log.warning("Could not write sector %s cache (%s)", field, exc)
    if extremes is not None:
        extremes.update(high=hl["High"], low=hl["Low"])

    keep_cols = [s for s in symbols if s in combined.columns]
    return combined[keep_cols]


BREADTH_HORIZONS = (("1M", "1", 21), ("6M", "6", 126), ("52W", "52", 252))


def _breadth_read(p50: float, net_1m: int) -> str:
    """Market Read label from >50DMA breadth and net one-month highs."""
    if p50 < 30:
        return "weak"
    if p50 < 40:
        return "soft"
    if net_1m > 0 and p50 >= 60:
        return "strength"
    if net_1m > 0 and p50 >= 50:
        return "healthy"
    return "mixed"


def compute_breadth_payloads(
    close_df: "pd.DataFrame",
    high_df: "pd.DataFrame",
    low_df: "pd.DataFrame",
    existing_read: Dict[str, Any],
) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]]:
    """
    Build read.json, sessions.json and highs-lows.json from daily price history.

    ``p50``: % of stocks closing above their 50-day average. ``h/l``: stocks whose intraday
    high/low exceeds every prior bar in the window. ``thrust``: stocks up >= 25% over 20
    sessions minus stocks down >= 25%. History older than ``computed_from`` is preserved.
    """
    close = close_df.sort_index()
    # Ignore holiday / partial rows where most of the universe has no bar.
    close = close[close.notna().sum(axis=1) >= close.shape[1] * 0.5]
    high = high_df.reindex(index=close.index, columns=close.columns)
    low = low_df.reindex(index=close.index, columns=close.columns)
    if len(close) < 60:
        return None

    avg50 = close.rolling(50, min_periods=50).mean()
    valid50 = (avg50.notna() & close.notna()).sum(axis=1)
    p50 = (close > avg50).sum(axis=1) / valid50.where(valid50 > 0) * 100.0
    move20 = (close / close.shift(20) - 1.0) * 100.0
    thrust = (move20 >= 25).sum(axis=1) - (move20 <= -25).sum(axis=1)

    counts: Dict[str, "pd.Series"] = {}
    for _, key, window in BREADTH_HORIZONS:
        need = int(window * 0.9)
        prior_high = high.shift(1).rolling(window - 1, min_periods=need).max()
        prior_low = low.shift(1).rolling(window - 1, min_periods=need).min()
        ready = prior_high.notna().sum(axis=1) >= close.shape[1] * 0.5
        counts["h" + key] = (high > prior_high).sum(axis=1).where(ready)
        counts["l" + key] = (low < prior_low).sum(axis=1).where(ready)

    def _int(series: "pd.Series", day: str) -> Optional[int]:
        val = series.get(day)
        return None if val is None or val != val else int(val)

    def _net(key: str, day: str) -> Optional[int]:
        hi, lo = _int(counts["h" + key], day), _int(counts["l" + key], day)
        return None if hi is None or lo is None else hi - lo

    history = {row["date"]: row for row in existing_read.get("history") or [] if row.get("date")}
    last_seeded = max(history) if history else ""
    computed_from = existing_read.get("computed_from") or next(
        (d for d in close.index if d > last_seeded), close.index[-1]
    )
    for day in close.index:
        if day < computed_from or p50.get(day) != p50.get(day) or _net("1", day) is None:
            continue
        pct = round(float(p50[day]), 1)
        history[day] = {
            "date": day,
            "label": f"{day[8:10]}/{day[5:7]}/{day[2:4]}",
            "p50": pct,
            "n1": _net("1", day),
            "n6": _net("6", day),
            "n52": _net("52", day),
            "thrust": int(thrust[day]),
            "read": _breadth_read(pct, _net("1", day)),
        }

    asof, prev = close.index[-1], close.index[-2]
    if asof not in history:
        return None
    rows = [history[d] for d in sorted(history)][-272:]
    today: Dict[str, Any] = {"p50": history[asof]["p50"]}
    for _, key, _window in BREADTH_HORIZONS:
        today["h" + key] = _int(counts["h" + key], asof)
        today["l" + key] = _int(counts["l" + key], asof)

    read_doc = dict(existing_read)
    labels = read_doc.get("read_labels") or {}
    summary = (
        f"{today['p50']:.0f}% of stocks sit above their 50-day average. "
        f"{today['h1']} stocks hit a one-month high against {today['l1']} one-month lows, "
        f"and {today['h6']} reached six-month highs against {today['l6']} lows."
    )
    nifty_off = read_doc.get("nifty_pct_from_high")
    if nifty_off is not None:
        summary += f" The Nifty 50 is {abs(float(nifty_off)):.1f}% under its one-year high."
    read_doc.update(
        asof=asof,
        computed_from=computed_from,
        total_stocks=int(close.iloc[-1].notna().sum()),
        verdict=labels.get(history[asof]["read"], history[asof]["read"].title()),
        summary_text=summary,
        today=today,
        yday={"n1": _net("1", prev), "n6": _net("6", prev), "n52": _net("52", prev)},
        history=rows,
    )

    sessions_doc = {
        "asof": asof,
        "sessions": [
            {k: row.get(k) for k in ("date", "label", "read", "thrust", "p50")}
            for row in rows
            if row.get("read") is not None or row.get("thrust") is not None
        ][-252:],
    }
    highs_doc = {
        "asof": asof,
        "horizons": [
            {
                "period": period,
                "highs": today["h" + key],
                "lows": today["l" + key],
                "net": _net(key, asof),
                "yday_net": _net(key, prev),
            }
            for period, key, _window in BREADTH_HORIZONS
            if _net(key, asof) is not None
        ],
    }
    return read_doc, sessions_doc, highs_doc


# Top 7 industry ranking rules (our own definitions; change them here).
TOP_MIN_STOCKS = 5          # smaller industries are not ranked
NEAR_HIGH_PCT = 15.0        # "near 52W high" = within this % of the 52-week high
LEADER_PERCENTILE = 0.80    # leader = 3M return in the market's top 20% and above 50-DMA
SCORE_WEIGHTS = {"ret_1m": 0.35, "ret_3m": 0.25, "near": 0.20, "above50": 0.20}


def _rank_industries(close: "pd.DataFrame", high: "pd.DataFrame", industry_of: Dict[str, str]):
    """Rank industries as of the last row of ``close``. Returns (industry table, stock table)."""
    import pandas as pd

    last = close.iloc[-1]
    stocks = pd.DataFrame({"industry": pd.Series(industry_of), "close": last}).dropna(subset=["close", "industry"])
    for name, bars in (("ret_1d", 1), ("ret_1w", 5), ("ret_1m", 21), ("ret_3m", 63)):
        stocks[name] = (last / close.shift(bars).iloc[-1] - 1.0) * 100.0
    stocks["from_high"] = (last / high.tail(252).max() - 1.0) * 100.0
    stocks["above50"] = last > close.tail(50).mean()
    stocks["near"] = stocks["from_high"] >= -NEAR_HIGH_PCT
    stocks["leader"] = stocks["above50"] & (stocks["ret_3m"].rank(pct=True) >= LEADER_PERCENTILE)

    grouped = stocks.groupby("industry")
    table = grouped[["ret_1d", "ret_1w", "ret_1m", "ret_3m"]].median()
    table["total"] = grouped.size()
    table["near_count"] = grouped["near"].sum()
    table["leaders"] = grouped["leader"].sum()
    table["near"] = grouped["near"].mean()
    table["above50"] = grouped["above50"].mean()
    table = table[table["total"] >= TOP_MIN_STOCKS].dropna(subset=["ret_1m", "ret_3m"])
    score = sum(table[col].rank(pct=True) * weight for col, weight in SCORE_WEIGHTS.items())
    table["score"] = (score * 100).round().astype(int)
    table = table.sort_values(["score", "ret_1m"], ascending=False)
    table["rank"] = range(1, len(table) + 1)
    return table, stocks


def compute_top_sectors_payload(
    close_df: "pd.DataFrame",
    high_df: "pd.DataFrame",
    sector_map: Dict[str, Any],
    existing: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Build sectors.json: Top 7 industries, their strongest stocks and a symbol -> rank lookup."""
    close = close_df.sort_index()
    close = close[close.notna().sum(axis=1) >= close.shape[1] * 0.5].ffill(limit=5)
    high = high_df.reindex(index=close.index, columns=close.columns)
    if len(close) < 75:
        return None
    parents = sector_map.get("industries") or {}
    broad = set(parents.values())
    industry_of = {}
    for sym, meta in (sector_map.get("symbols") or {}).items():
        industry = str((meta or {}).get("industry") or "").strip()
        # Skip catch-all entries that are really a broad parent sector ("Consumer", "Materials", ...).
        if industry and industry != "Other" and industry not in broad and sym in close.columns:
            industry_of[sym] = industry
    if not industry_of:
        return None

    table, stocks = _rank_industries(close, high, industry_of)
    if len(table) < 7:
        return None
    # Same ranking one and two weeks ago, for rank change and Top 7 streak.
    earlier = [_rank_industries(close.iloc[:-n], high.iloc[:-n], industry_of)[0] for n in (5, 10)]

    def _round(val: Any) -> Optional[float]:
        return None if val != val else round(float(val), 1)

    top: List[Dict[str, Any]] = []
    for name, row in table.head(7).iterrows():
        was = int(earlier[0]["rank"][name]) if name in earlier[0].index else None
        weeks = 1
        for past in earlier:
            if name not in past.head(7).index:
                break
            weeks += 1
        share = float(row["above50"])
        level = "strong" if share >= 0.7 else "some" if share >= 0.4 else "weak"
        support = {
            "strong": "strong, most of the group is in an uptrend",
            "some": "some, part of the group is in an uptrend",
            "weak": "weak, little of the group is in an uptrend",
        }[level]
        members = stocks[stocks["industry"] == name]
        best = members[members["leader"]] if members["leader"].any() else members
        top.append(
            {
                "rank": int(row["rank"]),
                "rank_delta": 0 if was is None else was - int(row["rank"]),
                "was_rank": was,
                "sector": name,
                "parent_sector": parents.get(name, "Other"),
                "streak": {1: "New in the Top 7 this week", 2: "2nd week in the Top 7"}.get(weeks, "3+ weeks in the Top 7"),
                "leaders_passed": int(row["leaders"]),
                "leaders_total": int(row["total"]),
                "near_52w_count": int(row["near_count"]),
                "near_52w_total": int(row["total"]),
                "in_setup_count": 0,
                "ret_1d_pct": _round(row["ret_1d"]),
                "ret_1w_pct": _round(row["ret_1w"]),
                "ret_1m_pct": _round(row["ret_1m"]),
                "support_level": level,
                "support_text": support,
                "score": int(row["score"]),
                "stocks": [
                    {
                        "sym": sym,
                        "ret_1d_pct": _round(s["ret_1d"]),
                        "ret_1w_pct": _round(s["ret_1w"]),
                        "from_high_pct": _round(s["from_high"]),
                    }
                    for sym, s in best.sort_values("ret_1m", ascending=False).head(3).iterrows()
                ],
            }
        )

    lookup = {}
    for sym, industry in industry_of.items():
        if industry in table.index:
            rank = int(table["rank"][industry])
            lookup[sym] = {
                "sector": industry,
                "parent_sector": parents.get(industry, "Other"),
                "rank": rank,
                "score": int(table["score"][industry]),
                "in_top7": rank <= 7,
            }
    asof = close.index[-1]
    return {
        "asof": asof,
        # Track Record only shows ranks for signals on or after the first computed ranking.
        "rank_since": existing.get("rank_since") or asof,
        "top_sectors": top,
        "lookup_by_symbol": lookup,
    }


def compute_setups_payloads(
    summary: Dict[str, Any],
    sectors_doc: Dict[str, Any],
    sector_map: Dict[str, Any],
    rs_map: Dict[str, Any],
) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Swing Setups = the scanner's 1D / 1W breakouts and watchlist, grouped by industry."""
    results = summary.get("results") or {}
    asof = str(summary.get("generated_at_ist") or "")[:10]
    if not asof or "1d" not in results:
        return None
    symbols = sector_map.get("symbols") or {}
    top_names = [row["sector"] for row in sectors_doc.get("top_sectors") or []]

    def _collect(tf: str) -> Dict[str, Dict[str, Any]]:
        found: Dict[str, Dict[str, Any]] = {}
        for list_key, status in (("breakouts", "Breakout"), ("watchlist", "Watchlist")):
            for row in (results.get(tf) or {}).get(list_key) or []:
                sym = str(row.get("symbol") or "").upper()
                if not sym or sym in found:
                    continue
                industry = str((symbols.get(sym) or {}).get("industry") or "").strip()
                if not industry or industry.lower() == "other":
                    industry = row.get("sector") or "Other"
                found[sym] = {
                    "sector": industry,
                    "in_top7": industry in top_names,
                    "name": (rs_map.get(sym) or {}).get("name", ""),
                    "status": status,
                    "setup": row.get("setup") or "",
                }
        return found

    daily, weekly = _collect("1d"), _collect("1w")
    daily_sectors = {m["sector"] for m in daily.values()}
    weekly_only = sorted({m["sector"] for m in weekly.values()} - daily_sectors)

    groups: Dict[str, List[str]] = {}
    for sym, meta in daily.items():
        groups.setdefault(meta["sector"], []).append(sym)
    ordered = sorted(groups.items(), key=lambda kv: (kv[0] not in top_names, -len(kv[1]), kv[0]))
    daily_doc = {
        "asof": asof,
        "count": len(daily),
        "groups": [
            {"sector": name, "count": len(syms), "in_top7": name in top_names, "weekly_only": False, "symbols": syms}
            for name, syms in ordered
        ],
        "by_symbol": {s: {**m, "weekly_only": False} for s, m in daily.items()},
    }
    weekly_doc = {
        "asof": asof,
        "count": len(weekly),
        "items": [{"sym": s, "sector": m["sector"], "in_top7": m["in_top7"]} for s, m in weekly.items()],
        "weekly_only_sectors": weekly_only,
        "top7_weekly_only": [{"sector": n, "note": "weekly setups only"} for n in weekly_only if n in top_names],
        "by_symbol": weekly,
    }
    return daily_doc, weekly_doc


def _ret_pct(vals: List[float], offset: int) -> Optional[float]:
    if len(vals) <= offset:
        return None
    prev = vals[-(offset + 1)]
    cur = vals[-1]
    if prev is None or prev <= 0 or cur is None or cur <= 0:
        return None
    return (cur / prev - 1.0) * 100.0


def _sign_flag(val: Optional[float]) -> str:
    if val is None or abs(val) < 1e-9:
        return "flat"
    return "green" if val > 0 else "red"


def compute_leaders_payload(
    close_df: "pd.DataFrame",
    sector_map: Dict[str, Any],
    rs_map: Dict[str, Any],
    indices_data: Dict[str, Any],
    asof_ymd: str,
) -> Dict[str, Any]:
    """
    Build ``leaders.json`` with equal-weighted 1D/1W/1M/3M returns, up N of M, average RS,
    and period flags for industries, sub-industries (when present), and NSE sector indices.
    """
    sym_meta = sector_map.get("symbols") or {}
    ind_buckets: Dict[str, List[Dict[str, Any]]] = {}
    sub_buckets: Dict[str, List[Dict[str, Any]]] = {}
    ind_parents: Dict[str, str] = dict(sector_map.get("industries") or {})

    tracked = 0
    for sym in close_df.columns:
        ser = close_df[sym].dropna()
        vals = [float(x) for x in ser.tolist() if x is not None and float(x) > 0]
        if len(vals) < 2:
            continue
        tracked += 1
        meta = sym_meta.get(sym) or {}
        raw_ind = str(meta.get("industry") or "").strip()
        ind = "Unclassified" if (not raw_ind or raw_ind.lower() == "other") else raw_ind
        raw_sec = str(meta.get("sector") or "").strip()
        parent_sec = "Unclassified" if (not raw_sec or raw_sec.lower() == "other") else raw_sec
        if ind not in ind_parents:
            ind_parents[ind] = parent_sec

        rs_entry = rs_map.get(sym) or {}
        rs_val = rs_entry.get("rs")
        try:
            rs_num = float(rs_val) if rs_val is not None else None
        except (TypeError, ValueError):
            rs_num = None

        r1d = _ret_pct(vals, 1)
        r1w = _ret_pct(vals, 5)
        r1m = _ret_pct(vals, 21)
        r3m = _ret_pct(vals, 63)
        rec = {
            "sym": sym,
            "rs": rs_num,
            "up": bool(r1d is not None and r1d > 0),
            "r1d": r1d,
            "r1w": r1w,
            "r1m": r1m,
            "r3m": r3m,
        }
        ind_buckets.setdefault(ind, []).append(rec)

        sub_ind = str(meta.get("sub_industry") or "").strip()
        if sub_ind and sub_ind.lower() != "other":
            sub_buckets.setdefault(sub_ind, []).append(rec)

    def _agg_rows(buckets: Dict[str, List[Dict[str, Any]]], include_parent: bool) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for name, items in buckets.items():
            total = len(items)
            up_cnt = sum(1 for x in items if x["up"])
            rs_vals = [x["rs"] for x in items if x["rs"] is not None]
            r1d_vals = [x["r1d"] for x in items if x["r1d"] is not None]
            r1w_vals = [x["r1w"] for x in items if x["r1w"] is not None]
            r1m_vals = [x["r1m"] for x in items if x["r1m"] is not None]
            r3m_vals = [x["r3m"] for x in items if x["r3m"] is not None]

            ret_1d = round(sum(r1d_vals) / len(r1d_vals), 2) if r1d_vals else None
            ret_1w = round(sum(r1w_vals) / len(r1w_vals), 2) if r1w_vals else None
            ret_1m = round(sum(r1m_vals) / len(r1m_vals), 2) if r1m_vals else None
            ret_3m = round(sum(r3m_vals) / len(r3m_vals), 2) if r3m_vals else None
            flags = {
                "1d": _sign_flag(ret_1d),
                "1w": _sign_flag(ret_1w),
                "1m": _sign_flag(ret_1m),
                "3m": _sign_flag(ret_3m),
            }
            row: Dict[str, Any] = {
                "name": name,
                "count": total,
                "up_count": up_cnt,
                "rs_avg": round(sum(rs_vals) / len(rs_vals), 1) if rs_vals else None,
                "ret_1d_pct": ret_1d,
                "ret_1w_pct": ret_1w,
                "ret_1m_pct": ret_1m,
                "ret_3m_pct": ret_3m,
                "flags": flags,
                "all_green": all(flags[p] == "green" for p in ("1d", "1w", "1m", "3m")),
                "all_red": all(flags[p] == "red" for p in ("1d", "1w", "1m", "3m")),
                "stocks": sorted(x["sym"] for x in items),
            }
            if include_parent:
                row["parent_sector"] = ind_parents.get(name, "Unclassified")
            out.append(row)
        out.sort(key=lambda r: (-(r["ret_1d_pct"] if r["ret_1d_pct"] is not None else -1e9), r["name"].lower()))
        return out

    industries_list = _agg_rows(ind_buckets, include_parent=True)
    sub_industries_list = _agg_rows(sub_buckets, include_parent=False)

    # Sector indices from indices.json (honest flags; 3M left None if not available)
    by_ind_lookup = {r["name"].lower(): r for r in industries_list}
    indices_list: List[Dict[str, Any]] = []
    for idx_row in indices_data.get("indices") or []:
        name = str(idx_row.get("sector") or "").strip()
        if not name:
            continue
        matched = by_ind_lookup.get(name.lower())
        r1d = idx_row.get("ret_1d_pct")
        r1w = idx_row.get("ret_1w_pct")
        r1m = idx_row.get("ret_1m_pct")
        r3m = matched["ret_3m_pct"] if matched else None
        up_down = str(idx_row.get("up_down") or "")
        up_cnt = 0
        total = matched["count"] if matched else 0
        if "/" in up_down:
            parts = up_down.split("/", 1)
            try:
                adv = int(parts[0])
                dec = int(parts[1])
                up_cnt = adv
                if total == 0:
                    total = adv + dec
            except ValueError:
                pass
        elif matched:
            up_cnt = matched["up_count"]
        flags = {
            "1d": _sign_flag(r1d),
            "1w": _sign_flag(r1w),
            "1m": _sign_flag(r1m),
            "3m": _sign_flag(r3m),
        }
        indices_list.append({
            "name": name,
            "parent_sector": str(idx_row.get("parent_sector") or (matched["parent_sector"] if matched else "")),
            "count": total,
            "up_count": up_cnt,
            "rs_avg": idx_row.get("score") if idx_row.get("score") is not None else (matched["rs_avg"] if matched else None),
            "ret_1d_pct": r1d,
            "ret_1w_pct": r1w,
            "ret_1m_pct": r1m,
            "ret_3m_pct": r3m,
            "flags": flags,
            "all_green": all(flags[p] == "green" for p in ("1d", "1w", "1m", "3m")),
            "all_red": all(flags[p] == "red" for p in ("1d", "1w", "1m", "3m")),
            "stocks": matched["stocks"] if matched else [],
        })
    indices_list.sort(key=lambda r: (-(r["ret_1d_pct"] if r["ret_1d_pct"] is not None else -1e9), r["name"].lower()))

    return {
        "asof": asof_ymd,
        "tracked_count": tracked,
        "groups": {
            "industries": industries_list,
            "sub_industries": sub_industries_list,
            "indices": indices_list,
        },
    }


def compute_clusters_payload(
    close_df: "pd.DataFrame",
    sector_map: Dict[str, Any],
    asof_ymd: str,
    min_stocks: int = 3,
) -> Dict[str, Any]:
    """
    Build ``clusters.json``: for each industry with >= ``min_stocks``, count & share of stocks
    closing at a 3-month (63-bar) high today and 1-month (21-bar) high today.
    """
    sym_meta = sector_map.get("symbols") or {}
    ind_parents: Dict[str, str] = dict(sector_map.get("industries") or {})
    buckets: Dict[str, Dict[str, Any]] = {}

    for sym in close_df.columns:
        ser = close_df[sym].dropna()
        vals = [float(x) for x in ser.tolist() if x is not None and float(x) > 0]
        if len(vals) < 2:
            continue
        meta = sym_meta.get(sym) or {}
        raw_ind = str(meta.get("industry") or "").strip()
        ind = "Unclassified" if (not raw_ind or raw_ind.lower() == "other") else raw_ind
        raw_sec = str(meta.get("sector") or "").strip()
        parent_sec = "Unclassified" if (not raw_sec or raw_sec.lower() == "other") else raw_sec
        if ind not in ind_parents:
            ind_parents[ind] = parent_sec

        b = buckets.setdefault(ind, {"total": 0, "h3m": [], "h1m": []})
        b["total"] += 1
        cur = vals[-1]
        if len(vals) >= 63 and cur >= max(vals[-63:]) - 1e-9:
            b["h3m"].append(sym)
        if len(vals) >= 21 and cur >= max(vals[-21:]) - 1e-9:
            b["h1m"].append(sym)

    rows: List[Dict[str, Any]] = []
    for ind, b in buckets.items():
        tot = b["total"]
        if tot < min_stocks:
            continue
        h3m_syms = sorted(b["h3m"])
        h1m_syms = sorted(b["h1m"])
        rows.append({
            "name": ind,
            "parent_sector": ind_parents.get(ind, "Unclassified"),
            "total": tot,
            "h3m_count": len(h3m_syms),
            "h3m_pct": round(len(h3m_syms) / tot * 100.0, 1),
            "h3m_symbols": h3m_syms,
            "h1m_count": len(h1m_syms),
            "h1m_pct": round(len(h1m_syms) / tot * 100.0, 1),
            "h1m_symbols": h1m_syms,
        })

    rows.sort(key=lambda r: (-r["h3m_pct"], -r["h3m_count"], -r["h1m_pct"], r["name"].lower()))
    top5 = [r["name"] for r in rows if r["name"] != "Unclassified" and r["h3m_count"] > 0][:5]
    return {
        "asof": asof_ymd,
        "min_stocks": min_stocks,
        "industries": rows,
        "top5_industries": top5,
    }


def build_closes_payload(
    close_df: "pd.DataFrame",
    asof_ymd: str,
    max_days: int = 250,
) -> Dict[str, Any]:
    """
    Encode up to ``max_days`` daily closes as a column-oriented integer array (price * 100)
    with ``dates`` and ``symbols`` indices for compact browser-side Breadth Explorer queries.
    """
    view = close_df.sort_index().tail(max_days)
    dates = [str(d)[:10] for d in view.index.tolist()]
    symbols = sorted(str(c) for c in view.columns)
    closes_matrix: List[List[Optional[int]]] = []
    for sym in symbols:
        col_vals = view[sym].tolist()
        encoded: List[Optional[int]] = []
        for v in col_vals:
            try:
                fv = float(v)
                encoded.append(int(round(fv * 100)) if fv > 0 and fv == fv else None)
            except (TypeError, ValueError):
                encoded.append(None)
        closes_matrix.append(encoded)
    return {
        "asof": asof_ymd,
        "scale": 100,
        "dates": dates,
        "symbols": symbols,
        "closes": closes_matrix,
    }


def _jdk_rrg_trail(
    sec_index: "pd.Series",
    bench_index: "pd.Series",
    window: int,
    tail_len: int,
) -> Optional[List[List[float]]]:
    """Compute trailing JdK [RS-Ratio, RS-Momentum] pairs around 100 from sector & benchmark indices."""
    import numpy as np

    aligned = sec_index.align(bench_index, join="inner")
    s_ser, b_ser = aligned[0].dropna(), aligned[1].dropna()
    common = s_ser.index.intersection(b_ser.index)
    if len(common) < max(window + tail_len + 2, 12):
        return None
    s_vals = s_ser.loc[common].astype(float)
    b_vals = b_ser.loc[common].astype(float).replace(0.0, np.nan)
    rs = (100.0 * (s_vals / b_vals)).dropna()
    if len(rs) < window + tail_len + 1:
        return None

    rm = rs.rolling(window).mean()
    rstd = rs.rolling(window).std(ddof=0).clip(lower=1e-6)
    rs_ratio = 100.0 + ((rs - rm) / rstd) * 1.5

    roc = rs_ratio.diff(1)
    mm = roc.rolling(max(4, window // 2)).mean()
    mstd = roc.rolling(max(4, window // 2)).std(ddof=0).clip(lower=1e-6)
    rs_mom = 100.0 + ((roc - mm) / mstd) * 1.5

    valid = rs_ratio.notna() & rs_mom.notna()
    rr_tail = rs_ratio[valid].tail(tail_len)
    rm_tail = rs_mom[valid].tail(tail_len)
    if len(rr_tail) < 2:
        return None
    return [[round(float(x), 2), round(float(y), 2)] for x, y in zip(rr_tail.tolist(), rm_tail.tolist())]


def compute_rrg_payload(
    close_df: "pd.DataFrame",
    sector_map: Dict[str, Any],
    asof_ymd: str,
    min_stocks: int = 3,
    tail_len: int = 5,
) -> Dict[str, Any]:
    """
    Compute JdK RS-Ratio & RS-Momentum trails across ALL broad sectors and ALL fine industries
    (min ``min_stocks``) for both Weekly and Daily timeframes vs the equal-weighted tracked market.
    """
    import pandas as pd

    if close_df.empty or len(close_df) < 30:
        return {"asof": asof_ymd, "benchmark": "Tracked Market (Eq-Wt)", "weekly": {"dates": [], "sectors": {}}, "daily": {"dates": [], "sectors": {}}}

    df = close_df.sort_index().copy()
    df.index = pd.to_datetime(df.index)
    rets = df.pct_change().replace([float("inf"), float("-inf")], float("nan"))
    mkt_ret = rets.mean(axis=1, skipna=True).fillna(0.0)
    bench_daily = (1.0 + mkt_ret).cumprod() * 100.0

    sym_meta = sector_map.get("symbols") or {}
    sec_groups: Dict[str, List[str]] = {}
    ind_groups: Dict[str, List[str]] = {}
    for sym in df.columns:
        meta = sym_meta.get(sym) or {}
        sec = str(meta.get("sector") or "").strip()
        ind = str(meta.get("industry") or "").strip()
        if sec and sec.lower() != "other":
            sec_groups.setdefault(sec, []).append(sym)
        if ind and ind.lower() != "other":
            ind_groups.setdefault(ind, []).append(sym)

    def _build_group_block(groups: Dict[str, List[str]], is_weekly: bool) -> Dict[str, Any]:
        if is_weekly:
            bench_ser = bench_daily.resample("W-FRI").last().dropna()
            win = 10
        else:
            bench_ser = bench_daily
            win = 14
        dates_list = [d.strftime("%Y-%m-%d") for d in bench_ser.tail(tail_len).index]
        out_secs: Dict[str, List[List[float]]] = {}
        for name in sorted(groups.keys()):
            cols = [c for c in groups[name] if c in rets.columns]
            if len(cols) < min_stocks:
                continue
            grp_ret = rets[cols].mean(axis=1, skipna=True).fillna(0.0)
            grp_daily = (1.0 + grp_ret).cumprod() * 100.0
            grp_ser = grp_daily.resample("W-FRI").last().dropna() if is_weekly else grp_daily
            trail = _jdk_rrg_trail(grp_ser, bench_ser, window=win, tail_len=tail_len)
            if trail:
                out_secs[name] = trail
        return {"dates": dates_list, "sectors": out_secs}

    return {
        "asof": asof_ymd,
        "benchmark": "Tracked Market (Eq-Wt)",
        "weekly": _build_group_block(sec_groups, is_weekly=True),
        "daily": _build_group_block(sec_groups, is_weekly=False),
        "industries_weekly": _build_group_block(ind_groups, is_weekly=True),
        "industries_daily": _build_group_block(ind_groups, is_weekly=False),
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    res = refresh_sector_data(Path("docs/data/sector"), cache_dir=Path("cache/sector"))
    print(json.dumps(res, indent=2))
