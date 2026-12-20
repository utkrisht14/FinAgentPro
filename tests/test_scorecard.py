import pytest

from finsight.data.demo import financials
from finsight.models.schemas import Company, ResearchReport, ScoreCheck
from finsight.tools.calculations import fundamental_metrics
from finsight.tools.scorecard import build_scorecard, rate


def card(change=None, years=5, industry=None):
    data = financials("MSFT", years)
    if change:
        for i, period in enumerate(data.periods):
            change(i, period.values)
    company = Company(ticker="MSFT", name="Test", cik="1", industry=industry)
    return build_scorecard(company, fundamental_metrics(data))


def checks(result):
    return {c.name: c for a in result.areas for c in a.checks}


def flags(result):
    return {f.name for f in result.red_flags}


def test_demo_scorecard_is_complete_and_cited():
    result = card(years=10)
    assert (result.first_period, result.last_period) == ("2016-12-31", "2025-12-31")
    assert len(result.areas) == 5
    assert all(c.status != "unavailable" and c.source_ids for c in checks(result).values())
    assert result.unchecked_flags == []


def test_rating_rules():
    def build(*statuses):
        return [ScoreCheck(name="x", status=s, detail="", rule="") for s in statuses]

    assert rate(build("good", "good", "watch")) == "Strong"
    assert rate(build("good", "good", "poor")) == "Mixed"
    assert rate(build("good", "watch")) == "Mixed"
    assert rate(build("poor", "watch", "watch")) == "Weak"
    assert rate(build("good", "unavailable", "unavailable")) == "Not enough data"


def test_missing_data_is_not_scored_or_called_clean():
    def remove(i, v):
        v["short_term_debt"] = None
        v["interest_expense"] = None

    result = card(remove)
    found = checks(result)
    assert found["Debt burden"].status == found["Interest cover"].status == "unavailable"
    strength = next(a for a in result.areas if a.name == "Financial strength")
    assert strength.rating == "Not enough data"
    assert {"Debt outgrowing sales", "Thin interest cover"} <= set(result.unchecked_flags)


def test_red_flags_trigger_on_bad_figures():
    def worsen(i, v):
        v["revenue"] = 100e9 - i * 5e9
        v["operating_income"] = v["revenue"] * (0.3 - i * 0.05)
        v["interest_expense"] = 20e9
        v["long_term_debt"] = (20 + i * 20) * 1e9
        v["operating_cash_flow"] = 5e9
        v["diluted_shares"] = 1e9 * 1.06**i
        v["equity"] = -1e9

    result = card(worsen)
    assert flags(result) == {
        "Falling margins",
        "Shrinking sales",
        "Debt outgrowing sales",
        "Profit without cash",
        "Thin interest cover",
        "Heavy dilution",
        "Negative equity",
    }
    assert all(f.source_ids for f in result.red_flags)


def test_unexplained_share_jump_is_not_called_dilution():
    def jump(i, v):
        v["diluted_shares"] = 1e9 if i < 2 else 4e9

    result = card(jump)
    assert checks(result)["Share count"].status == "unavailable"
    assert "Heavy dilution" not in flags(result)
    assert "Heavy dilution" in result.unchecked_flags


@pytest.mark.parametrize(
    ("industry", "supported"),
    [
        ("National Commercial Banks", False),
        ("Fire, Marine & Casualty Insurance", False),
        ("Insurance Agents, Brokers & Service", True),
        ("Services-Prepackaged Software", True),
    ],
)
def test_financial_companies_are_not_rated(industry, supported):
    assert (card(industry=industry).unavailable_reason is None) is supported


def test_reports_saved_before_scorecards_still_load():
    assert ResearchReport.model_fields["scorecard"].default is None
