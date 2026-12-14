import pytest

from finsight.data.demo import financials
from finsight.models.schemas import Price, PriceHistory, Source
from finsight.tools.calculations import (
    cagr,
    free_cash_flow,
    fundamental_metrics,
    growth,
    market_metrics,
    ratio,
)


def test_financial_math_and_missing_inputs():
    assert growth(120, 100) == pytest.approx(0.2)
    assert cagr(100, 121, 2) == pytest.approx(0.1)
    assert ratio(25, 100) == 0.25
    assert free_cash_flow(100, 30) == 70
    assert growth(12, 0) is None
    assert growth(12, -4) is None
    assert cagr(0, 10, 3) is None
    assert free_cash_flow(10, None) is None
    assert free_cash_flow(10, -4) is None


def test_drawdown_from_running_peak():
    history = PriceHistory(
        ticker="MSFT",
        prices=[
            Price(date=f"2025-01-0{i + 1}", close=value)
            for i, value in enumerate([100, 120, 90, 108])
        ],
        source=Source(id="test", url="demo://test", label="fixture"),
    )
    output = market_metrics(history)
    assert output.risk_metrics["max_drawdown"] == -0.25
    assert output.return_metrics["one_year_return"] is None


def test_average_balance_and_fcf():
    result = fundamental_metrics(financials("MSFT", 5))
    assert result.metrics["2021-12-31"]["roe"] is None
    assert result.metrics["2022-12-31"]["roe"] == pytest.approx(139e9 * 0.27 / 121e9)
    assert result.metrics["2025-12-31"]["free_cash_flow"] == pytest.approx(196e9 * 0.26)


def test_annual_gap_does_not_become_one_year_growth():
    dataset = financials("MSFT", 5)
    dataset.periods = [dataset.periods[0], dataset.periods[2]]
    result = fundamental_metrics(dataset)
    assert result.metrics["2023-12-31"]["revenue_growth"] is None
    assert result.metrics["2023-12-31"]["roe"] is None
    assert result.revenue_cagr is not None
