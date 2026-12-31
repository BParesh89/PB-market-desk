"""RS ratings, industry ranking, setups and the price-data guards."""
import pandas as pd

import sector_export
import sector_ranking

DAYS = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-01-01", periods=280)]


def _rising(daily_pct, sessions=280):
    values = [100.0 * (1 + daily_pct / 100.0) ** i for i in range(sessions)]
    return pd.Series([None] * (280 - sessions) + values, index=DAYS, dtype=float)


def _market():
    """Seven industries of five stocks; industry 0 rises fastest."""
    close, symbols = {}, {}
    for group in range(7):
        for member in range(5):
            name = f"G{group}S{member}"
            close[name] = _rising(0.30 - group * 0.05 + member * 0.001)
            symbols[name] = {"industry": f"Industry {group}", "sector": "Parent"}
    return pd.DataFrame(close), {"symbols": symbols}


def test_rs_runs_from_1_to_99_and_rates_young_stocks_separately():
    close = pd.DataFrame({"SLOW": _rising(0.05), "FAST": _rising(0.3), "YOUNG": _rising(0.1, 100),
                          "NEW": _rising(0.1, 30), "ILLIQUID": _rising(1.0)})
    rated = sector_ranking.rs_ratings(close, {"SLOW", "FAST", "YOUNG", "NEW"})
    assert (rated.at["SLOW", "rs"], rated.at["FAST", "rs"]) == (1, 99)
    assert bool(rated.at["YOUNG", "provisional"]) and not bool(rated.at["FAST", "provisional"])
    assert "NEW" not in rated.index and "ILLIQUID" not in rated.index


def test_stale_and_unadjusted_symbols_are_left_out():
    split = _rising(0.1)
    split.iloc[200:] = split.iloc[200:] / 5
    stale = _rising(0.1)
    stale.iloc[-1] = None
    clean, dropped = sector_ranking.usable_closes(
        pd.DataFrame({"OK": _rising(0.1), "OK2": _rising(0.2), "SPLIT": split, "STALE": stale})
    )
    assert list(clean.columns) == ["OK", "OK2"] and dropped == ["SPLIT", "STALE"]


def test_strongest_industry_ranks_first_and_lookup_matches():
    close, sector_map = _market()
    doc = sector_ranking.build_top_sectors(close, set(), sector_map, {"rank_since": "2025-01-01"})
    top = doc["top_sectors"]
    assert [row["rank"] for row in top] == list(range(1, 8))
    assert top[0]["sector"] == "Industry 0" and top[0]["leaders_passed"] >= 3
    assert doc["lookup_by_symbol"][top[0]["stocks"][0]["sym"]]["rank"] == 1
    # ranks produced by new rules must not be applied to older signals
    assert doc["rank_since"] == DAYS[-1]
    again = sector_ranking.build_top_sectors(close, set(), sector_map, {**doc, "rank_since": "2026-01-02"})
    assert again["rank_since"] == "2026-01-02"


def test_setups_need_strength_and_a_tight_base():
    close, sector_map = _market()
    top = sector_ranking.build_top_sectors(close, set(), sector_map, {})
    daily, weekly = sector_ranking.build_setups(close, set(), sector_map, top, {})
    assert "G0S4" in daily["by_symbol"] and "G0S4" in weekly["by_symbol"]
    assert "G6S0" not in daily["by_symbol"]  # weakest stock: RS too low
    assert daily["groups"][0]["sector"] == "Industry 0"


def test_repriced_history_is_detected():
    cached = pd.DataFrame({"A": [100.0, 101, 102], "B": [50.0, 51, 52]}, index=DAYS[:3])
    fresh = pd.DataFrame({"A": [20.0, 20.2, 20.4], "B": [50.0, 51, 60]}, index=DAYS[:3])
    assert sector_export._restated_symbols(cached, fresh) == ["A"]
