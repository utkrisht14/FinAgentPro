import pytest
from pydantic import ValidationError

from finsight.models.schemas import AnnualPeriod, Company, Finding, Price, PriceHistory, Source


def test_ticker_validation():
    assert Company.valid_ticker(" msft ") == "MSFT"
    with pytest.raises(ValueError):
        Company.valid_ticker("../secrets")


def test_quarter_is_not_annual():
    with pytest.raises(ValidationError):
        AnnualPeriod(start="2025-01-01", end="2025-03-31", values={})


def test_duplicate_prices_and_non_finite_values():
    with pytest.raises(ValidationError):
        Price(date="2025-01-01", close=float("nan"))
    with pytest.raises(ValidationError):
        PriceHistory(
            ticker="MSFT",
            prices=[Price(date="2025-01-01", close=1)] * 2,
            source=Source(id="s", url="demo://test", label="test"),
        )


def test_findings_require_citations():
    with pytest.raises(ValidationError):
        Finding(text="Uncited claim", kind="source_fact", source_ids=[])
