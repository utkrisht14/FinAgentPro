import uuid

from finsight.comparison_ui import comparison_target
from finsight.config import Settings
from finsight.data.service import FinanceService
from finsight.models.schemas import ResearchReport, ResearchRequest
from finsight.tools.calculations import fundamental_metrics
from finsight.workflows.comparison import ComparisonReport, compare_reports, render_comparison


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


def test_comparison_keeps_yearly_history_and_plain_names(tmp_path):
    result = compare_reports(make_report(tmp_path, "MSFT"), make_report(tmp_path, "GOOGL"))
    revenue = result.history["MSFT"]["revenue"]
    assert len(revenue) == 5 and all(value for value in revenue.values())
    assert set(result.history["GOOGL"]) == {"revenue", "operating_margin", "fcf_margin", "roic"}
    text = render_comparison(result)
    assert "| Operating margin |" in text and "operating_margin" not in text
    assert "billion" in text
    # Comparisons saved before the history was added still load.
    old = result.model_dump(mode="json")
    del old["history"]
    assert ComparisonReport.model_validate(old).history == {}


def test_dashboard_comparison_shows_plain_names_and_charts(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    result = compare_reports(make_report(tmp_path, "MSFT"), make_report(tmp_path, "GOOGL"))
    app = AppTest.from_file("../app.py", default_timeout=60)
    app.session_state["report"] = make_report(tmp_path, "MSFT").model_dump(mode="json")
    app.session_state["comparison"] = result.model_dump(mode="json")
    app.run()
    assert not app.exception
    table = next(f.value for f in app.dataframe if "What it means" in f.value.columns)
    assert "Revenue growth" in list(table["Measure"])
    assert all("_" not in name for name in table["Measure"])
    assert any("How they compare over the years" in m.value for m in app.markdown)
