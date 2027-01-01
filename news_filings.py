"""NSE corporate filings for the News page, tagged by keyword.

Tags come from wording only, so they are a reading aid, not a judgement on the filing.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Set

LOOKBACK_DAYS = 10
MAX_PER_TAB = 150

POSITIVE = (
    "bagging/receiving of orders", "receiving of orders", "bagging of orders", "orders/contracts",
    "order win", "award of order", "award of contract", "bagged order", "received an order",
    "received order", "work order", "purchase order", "letter of award", "letter of intent",
    "contract win", "acquisition", "acquired ", "acquires ", "rating upgrade",
    "upgraded its rating", "ratings upgraded", "upgraded from",
)
NEGATIVE = (
    "downgrade", "auditor resignation", "resignation of auditor", "resignation of statutory auditor",
    "statutory auditor resigned", "resignation of director", "resignation of ceo",
    "resignation of chief", "resignation of cfo", "resignation of managing director",
    "resignation of company secretary", "penalty imposed",
    "fine imposed", "monetary penalty", "show cause notice", "default in payment", "defaulted",
    "delay in payment", "pledge created", "creation of pledge", "invocation of pledge",
    "invoked pledge", "insolvency", "cirp", "nclt", "forensic audit", "fraud",
)


def _matches(text: str, phrases: tuple) -> str:
    # Word-start match, so "cirp" does not fire inside another word.
    return next((p.strip() for p in phrases if re.search(r"\b" + re.escape(p), text)), "")


def classify(subject: str, details: str) -> tuple:
    text = re.sub(r"\s+", " ", f"{subject} {details}").lower()
    good, bad = _matches(text, POSITIVE), _matches(text, NEGATIVE)
    if good and not bad:
        return "Positive", good
    if bad and not good:
        return "Negative", bad
    return "Neutral", ""


def _filed_at(raw: Any) -> dt.datetime | None:
    text = str(raw or "").strip()[:20]
    for fmt in ("%d-%b-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%b-%Y %H:%M"):
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def build_payload(
    rows: List[Dict[str, Any]],
    groups: Dict[str, Set[str]],
    now: dt.datetime,
    rs: Dict[str, Any],
    sector_map: Dict[str, Any],
) -> Dict[str, Any]:
    """Keep filings of symbols in each group, newest first with tagged ones on top."""
    cutoff = now.date() - dt.timedelta(days=LOOKBACK_DAYS)
    tabs: Dict[str, List[Dict[str, Any]]] = {name: [] for name in groups}
    seen: Set[tuple] = set()
    for row in rows:
        symbol = str(row.get("symbol") or "").strip().upper()
        wanted = [name for name, members in groups.items() if symbol in members]
        filed = _filed_at(row.get("an_dt") or row.get("sort_date"))
        if not wanted or filed is None or filed.date() < cutoff:
            continue
        subject = str(row.get("desc") or "").strip() or "NSE filing"
        details = re.sub(r"\s+", " ", str(row.get("attchmntText") or "")).strip()
        url = str(row.get("attchmntFile") or "").strip()
        key = (symbol, filed, subject.lower(), url)
        if key in seen:
            continue
        seen.add(key)
        tag, matched = classify(subject, details)
        industry = str((sector_map.get(symbol) or {}).get("industry") or "")
        card = {
            "symbol": symbol,
            "filed_at": filed.strftime("%Y-%m-%d %H:%M"),
            "subject": subject,
            "details": details if len(details) <= 220 else details[:219].rstrip() + "…",
            "url": url if url.startswith("https://") else "",
            "tag": tag,
            "matched": matched,
            "industry": "" if industry == "Other" else industry,
            "rs": (rs.get(symbol) or {}).get("rs"),
        }
        for name in wanted:
            tabs[name].append(card)

    for name, cards in tabs.items():
        cards.sort(key=lambda c: c["filed_at"], reverse=True)
        cards.sort(key=lambda c: c["tag"] == "Neutral")
        tabs[name] = cards[:MAX_PER_TAB]
    return {
        "asof": now.date().isoformat(),
        "updated_at_ist": now.strftime("%Y-%m-%d %H:%M IST"),
        "lookback_days": LOOKBACK_DAYS,
        "tabs": tabs,
    }
