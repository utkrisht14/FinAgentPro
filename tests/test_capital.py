"""ROIC and capital allocation, calculated in Python from SEC figures."""

import uuid

import pytest

from finsight.data.demo import financials
from finsight.models.schemas import ResearchReport
from finsight.reports.generator import render_report
from finsight.tools.calculations import fundamental_metrics
from finsight.tools.capital import cash_rows, tax_rate


def dataset(years=5, **changes):
    """Demo figures with some values replaced; changes maps a field to {year index: value}."""
    data = financials("MSFT", years)
    for field, values in changes.items():
        for index, value in values.items():
            data.periods[index].values[field] = value
    return data


def test_roic_uses_after_tax_operating_profit_and_average_invested_capital():
    data = dataset()
    analysis = fundamental_metrics(data)
    previous, latest = (p.values for p in data.periods[-2:])
    rate = latest["income_tax"] / latest["pretax_income"]
    capital = [
        v["equity"] + v["short_term_debt"] + v["long_term_debt"] - v["cash"]
        for v in (previous, latest)
    ]
    expected = latest["operating_income"] * (1 - rate) / (sum(capital) / 2)
    row = analysis.metrics[analysis.periods[-1]]
    assert row["tax_rate"] == pytest.approx(rate)
    assert row["roic"] == pytest.approx(expected)
    assert analysis.capital.latest_roic == pytest.approx(expected)
    # The first year has no year before it.
    assert analysis.metrics[analysis.periods[0]]["roic"] is None


def test_unusable_tax_rates_fall_back_to_21_percent_and_say_so():
    assert tax_rate({"income_tax": 30, "pretax_income": 100}) == (0.3, False)
    assert tax_rate({"income_tax": -5, "pretax_income": 100}) == (0.21, True)
    assert tax_rate({"income_tax": 70, "pretax_income": 100}) == (0.21, True)
    assert tax_rate({"income_tax": 10, "pretax_income": -100}) == (0.21, True)
    analysis = fundamental_metrics(dataset(income_tax={-1: None}))
    assert analysis.metrics[analysis.periods[-1]]["tax_rate"] == 0.21
    assert any("21% is used" in note for note in analysis.capital.notes)


def test_negative_invested_capital_and_missing_current_debt():
    huge_cash = {i: 1e13 for i in range(5)}
    analysis = fundamental_metrics(dataset(cash=huge_cash))
    assert all(analysis.metrics[p]["roic"] is None for p in analysis.periods)
    assert any("zero or negative" in note for note in analysis.capital.notes)

    no_current = {i: None for i in range(5)}
    analysis = fundamental_metrics(dataset(short_term_debt=no_current))
    assert analysis.capital.latest_roic is not None
    assert any("counts as none" in note for note in analysis.capital.notes)


def test_return_on_new_capital_over_three_years():
    data = dataset()
    analysis = fundamental_metrics(data)
    rows = [analysis.metrics[p] for p in analysis.periods]
    first, last = rows[-4], rows[-1]
    expected = (last["nopat"] - first["nopat"]) / (
        last["invested_capital"] - first["invested_capital"]
    )
    assert analysis.capital.new_capital_return == pytest.approx(expected)
    assert analysis.capital.new_capital_years == f"{analysis.periods[-4]} to {analysis.periods[-1]}"

    shrinking = {i: 300e9 - i * 40e9 for i in range(5)}
    analysis = fundamental_metrics(dataset(equity=shrinking))
    assert analysis.capital.new_capital_return is None
    assert any("did not grow" in note for note in analysis.capital.notes)


def test_where_the_cash_went_keeps_gaps_visible():
    gaps = {0: None, 1: None, 2: None, 3: None, 4: None}
    analysis = fundamental_metrics(dataset(acquisitions=gaps, dividends={0: None}))
    capital = analysis.capital
    rows = [analysis.metrics[p] for p in analysis.periods]
    uses = {use.name: use for use in capital.uses}
    assert capital.operating_cash_flow == pytest.approx(sum(r["operating_cash_flow"] for r in rows))
    assert uses["Acquisitions"].total is None and uses["Acquisitions"].years_reported == 0
    assert uses["Dividends"].years_reported == 4
    assert uses["Buybacks"].share_of_operating_cash == pytest.approx(
        sum(r["share_repurchases"] for r in rows) / capital.operating_cash_flow
    )
    assert capital.net_buybacks == pytest.approx(
        sum(r["share_repurchases"] - r["stock_compensation"] for r in rows)
    )
    assert any("dividends" in note for note in capital.notes)
    table = {row["Use"]: row for row in cash_rows(capital)}
    assert table["Acquisitions"]["Total"] == "Not reported"
    assert table["Dividends"]["Years reported"] == "4 of 5"


def test_banks_get_no_roic_or_cash_shares():
    data = dataset()
    data.company.industry = "National commercial banks"
    capital = fundamental_metrics(data).capital
    assert capital.latest_roic is None and capital.new_capital_return is None
    assert all(use.share_of_operating_cash is None for use in capital.uses)
    assert capital.net_buybacks is not None
    assert "not meaningful for banks" in capital.notes[0]


def test_share_change_uses_the_first_year_with_a_count():
    analysis = fundamental_metrics(dataset(diluted_shares={0: None}))
    capital = analysis.capital
    rows = [analysis.metrics[p] for p in analysis.periods]
    assert capital.share_change == pytest.approx(
        rows[-1]["diluted_shares"] / rows[1]["diluted_shares"] - 1
    )
    assert capital.share_change_years == f"{analysis.periods[1]} to {analysis.periods[-1]}"


def test_older_saved_reports_still_load_and_new_ones_export_the_section():
    analysis = fundamental_metrics(dataset())
    old = analysis.model_dump(mode="json")
    old.pop("capital")
    assert type(analysis).model_validate(old).capital is None

    from finsight.data.demo import company
    from finsight.models.schemas import ResearchRequest

    report = ResearchReport(
        run_id=str(uuid.uuid4()),
        request=ResearchRequest(ticker="MSFT"),
        company=company("MSFT"),
        demo=True,
        executive_summary="Test",
        fundamental=analysis,
    )
    text = render_report(report)
    assert "## Return on capital and capital allocation" in text
    assert "| Buybacks |" in text
