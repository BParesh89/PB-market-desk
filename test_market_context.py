import pandas as pd

import market_context as mc

DAYS = [str(d.date()) for d in pd.bdate_range("2026-01-01", periods=260)]


def frames(prices, value=5e7):
    close = pd.DataFrame(prices, index=DAYS, dtype=float)
    return close, close.notna() * value


def test_momentum_counts_big_movers_and_ignores_splits_and_illiquid():
    flat = [100.0] * 260
    jump = flat[:-1] + [106.0]
    split = flat[:-1] + [500.0]
    close, turnover = frames({"UP": jump, "FLAT": flat, "SPLIT": split, "THIN": jump})
    turnover["THIN"] = 1000.0
    latest = mc.momentum(close, turnover)
    assert (latest["up"], latest["down"]) == (1, 0)
    assert latest["up_pct"] == 5.0          # one of two valid stocks, on one of ten days
    assert latest["zone"] == "Moderate"
    assert mc.zone_for(0)["zone"] == "Very weak" and mc.zone_for(9)["zone"] == "Strong"


def test_money_flow_shares_add_up_and_name_a_leader():
    prices, groups = {}, {"Rising": [], "Falling": []}
    for i in range(5):
        prices[f"R{i}"] = [100 + d * 0.5 for d in range(260)]
        prices[f"F{i}"] = [300 - d * 0.5 for d in range(260)]
        groups["Rising"].append(f"R{i}")
        groups["Falling"].append(f"F{i}")
    close, turnover = frames(prices)
    turnover.iloc[-5:, turnover.columns.get_indexer(groups["Rising"])] = 1.5e8
    flow = mc.money_flow(close, turnover, groups)
    assert flow["leader"] == "Rising"
    top = flow["segments"][0]
    assert (top["name"], top["share_pct"], top["share_change_pts"]) == ("Rising", 75.0, 25.0)
    assert sum(flow["weekly_shares"][-1]["shares"].values()) == 100.0
    assert len(flow["weekly_shares"]) == 12


def test_ipo_comparison_and_kept_previous_section():
    old = [100.0] * 260
    new = [None] * 200 + [100 + d for d in range(60)]
    close, turnover = frames({"OLD": old, "NEW": new})
    result = mc.ipo_vs_main(close, turnover, {"NEW"})
    assert result["verdict"] == "IPOs leading"
    assert (result["ipo_count"], result["main_count"]) == (1, 1)
    assert [t["winner"] for t in result["tests"]] == ["IPOs"] * 4
    doc = mc.build(close, turnover, {}, {}, set(), {"cap_flow": {"leader": "Mid Cap"}})
    assert doc["cap_flow"] == {"leader": "Mid Cap"}
    assert doc["ipo_vs_main"] is None
