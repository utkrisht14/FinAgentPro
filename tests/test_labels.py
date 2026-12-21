from finsight.tools.labels import LABELS, describe


def test_market_figures_read_as_plain_english():
    assert describe("pb_fy", 7.5901) == (
        "Price / book value (P/B)",
        "7.59x",
        "Market value ÷ shareholders' equity",
    )
    assert describe("market_cap", 3357753737216)[1] == "$3.36 trillion"
    assert describe("one_year_return", -0.058)[1] == "-5.8%"
    assert describe("52_week_high", 554.7284)[1] == "$554.73"
    assert describe("five_year_cagr", None)[1] == "Not available"
    assert describe("new_metric", 1.5)[0] == "New metric"


def test_every_name_avoids_code_style():
    for name, _, meaning in LABELS.values():
        assert "_" not in name and meaning


def test_financial_figures_read_as_plain_english():
    assert describe("revenue", 281724000000)[:2] == ("Revenue", "$281.72 billion")
    assert describe("operating_margin", 0.4562)[1] == "45.6%"
    assert describe("debt_to_equity", 0.1256)[:2] == ("Debt / equity", "0.13x")
    assert describe("pe_fy", 25.1049)[1] == "25.1x"
