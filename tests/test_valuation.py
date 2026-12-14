from datetime import UTC, datetime

import pytest

from finsight.config import Settings
from finsight.data.service import FinanceService
from finsight.tools.calculations import add_valuation, market_metrics


def test_valuation_uses_annual_inputs_and_excludes_nonpositive(tmp_path):
    service = FinanceService(Settings(FINSIGHT_DATA_DIR=tmp_path, _env_file=None))
    data = service.financials("MSFT", 5)
    snapshot = service.snapshot("MSFT")
    output = add_valuation(market_metrics(service.prices("MSFT", 5)), snapshot, data)
    assert output.valuation_metrics["ps_fy"] == pytest.approx(1.5e12 / 196e9)
    assert output.valuation_metrics["pe_fy"] == pytest.approx(1.5e12 / (196e9 * 0.27))
    assert output.valuation_period == "2025-12-31"
    data.periods[-1].values["net_income"] = -1
    output = add_valuation(market_metrics(service.prices("MSFT", 5)), snapshot, data)
    assert output.valuation_metrics["pe_fy"] is None


def test_valuation_currency_and_lookahead_guards(tmp_path):
    service = FinanceService(Settings(FINSIGHT_DATA_DIR=tmp_path, _env_file=None))
    data = service.financials("MSFT", 5)
    snapshot = service.snapshot("MSFT")
    snapshot.currency = "EUR"
    output = add_valuation(market_metrics(service.prices("MSFT", 5)), snapshot, data)
    assert output.valuation_metrics["ps_fy"] is None
    snapshot.currency = "USD"
    data.periods[-1].sources["revenue"].filing_date = datetime(2026, 3, 1, tzinfo=UTC).date()
    output = add_valuation(market_metrics(service.prices("MSFT", 5)), snapshot, data)
    assert output.valuation_metrics["ps_fy"] is None
