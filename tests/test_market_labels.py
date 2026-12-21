from finsight.tools.market_labels import MARKET_LABELS, describe


def test_market_figures_read_as_plain_english():
    assert describe("pb_fy", 7.5901) == (
        "Price / book value (P/B)",
        "7.6x",
        "Market value ÷ shareholders' equity",
    )
    assert describe("market_cap", 3357753737216)[1] == "$3.36 trillion"
    assert describe("one_year_return", -0.058)[1] == "-5.8%"
    assert describe("52_week_high", 554.7284)[1] == "$554.73"
    assert describe("five_year_cagr", None)[1] == "Not available"
    assert describe("new_metric", 1.5)[0] == "New metric"


def test_every_name_avoids_code_style():
    for name, _, meaning in MARKET_LABELS.values():
        assert "_" not in name and meaning
