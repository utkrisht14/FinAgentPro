import uuid

from finsight.comparison_ui import comparison_target
from finsight.config import Settings
from finsight.data.service import FinanceService
from finsight.models.schemas import ResearchReport, ResearchRequest
from finsight.tools.calculations import fundamental_metrics
from finsight.workflows.comparison import compare_reports


def make_report(tmp_path, ticker):
    service = FinanceService(Settings(FINSIGHT_DATA_DIR=tmp_path, _env_file=None))
    data = service.financials(ticker, 5)
    fundamental = fundamental_metrics(data)
    return ResearchReport(
        run_id=str(uuid.uuid4()),
        request=ResearchRequest(ticker=ticker),
        company=data.company,
        demo=True,
        executive_summary="Synthetic",
        fundamental=fundamental,
        sources=fundamental.sources,
    )


def test_comparison_has_periods_and_citations(tmp_path):
    result = compare_reports(make_report(tmp_path, "MSFT"), make_report(tmp_path, "GOOGL"))
    revenue = next(row for row in result.rows if row.metric == "revenue")
    assert revenue.left_period == revenue.right_period == "2025-12-31"
    assert revenue.left_value != revenue.right_value
    assert revenue.left_sources and revenue.right_sources
    assert "not an overall ranking" in result.warnings[0]


def test_no_common_year_is_explicit(tmp_path):
    left, right = make_report(tmp_path, "MSFT"), make_report(tmp_path, "GOOGL")
    right.fundamental.periods = []
    result = compare_reports(left, right)
    assert result.rows == []
    assert "No common annual" in result.warnings[0]


def test_contextual_comparison_requests():
    assert comparison_target("Compare this with Google.", "MSFT") == "GOOGL"
    assert (
        comparison_target("Compare Microsoft and Google on revenue growth and FCF.", "MSFT")
        == "GOOGL"
    )
    assert comparison_target("Why are margins higher?", "MSFT") is None
