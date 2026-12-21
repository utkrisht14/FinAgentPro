import pytest

from finsight.data.http import DataUnavailable
from finsight.data.normalization import normalize_facts
from finsight.models.schemas import Company


def test_sec_annual_restated_comparatives_and_tag_provenance():
    def row(value, start="2023-01-01", filed="2024-02-01", fy=2023):
        return dict(
            start=start, end="2023-12-31", val=value, form="10-K", filed=filed, fy=fy, accn="1-2-3"
        )

    raw = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            row(100),
                            row(105, filed="2025-02-01", fy=2024),
                            row(35, start="2023-10-01"),
                        ]
                    }
                }
            }
        }
    }
    result = normalize_facts(Company(ticker="MSFT", name="Test", cik="0000789019"), raw)
    assert len(result.periods) == 1
    annual = result.periods[0]
    assert annual.values["revenue"] == 105
    assert annual.sources["revenue"].filing_date.isoformat() == "2025-02-01"
    assert annual.values["capex"] is None
    assert annual.end.year == 2023


def test_missing_revenue_retains_other_annual_fields_and_eps_units():
    raw = {
        "facts": {
            "us-gaap": {
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            dict(
                                start="2025-01-01",
                                end="2025-12-31",
                                val=20,
                                form="10-K",
                                filed="2026-02-01",
                            )
                        ]
                    }
                },
                "EarningsPerShareDiluted": {
                    "units": {
                        "USD/shares": [
                            dict(
                                start="2025-01-01",
                                end="2025-12-31",
                                val=2,
                                form="10-K",
                                filed="2026-02-01",
                            )
                        ]
                    }
                },
            }
        }
    }
    result = normalize_facts(
        Company(ticker="JPM", name="Example", cik="0000019617", industry="Commercial banks"), raw
    )
    assert result.periods[0].values["net_income"] == 20
    assert result.periods[0].values["revenue"] is None
    assert result.periods[0].values["eps_diluted"] == 2
    assert result.periods[0].sources["eps_diluted"].unit == "USD/shares"
    assert any("Bank accounting" in warning for warning in result.warnings)


def _fact(value, **overrides):
    """Create a raw SEC annual fact with optional fixture-specific overrides."""
    return {
        "start": "2023-01-01",
        "end": "2023-12-31",
        "val": value,
        "form": "10-K",
        "filed": "2024-02-01",
        "accn": "0000789019-24-000001",
        **overrides,
    }


def _normalize_tags(tags, years=5, industry=None):
    """Normalize US-GAAP fixtures through the public API."""
    return normalize_facts(
        Company(ticker="MSFT", name="Test", cik="0000789019", industry=industry),
        {"facts": {"us-gaap": tags}},
        years=years,
    )


def test_longest_annual_period_instant_facts_and_source_metadata():
    balance = _fact(250)
    balance.pop("start")
    result = _normalize_tags(
        {
            "Revenues": {
                "units": {"USD": [_fact(100), _fact(95, start="2023-01-15", filed="2025-02-01")]}
            },
            "Assets": {"units": {"USD": [balance]}},
            "NetIncomeLoss": {"units": {"USD": [_fact(20, start="2023-01-15")]}},
        }
    )
    period = result.periods[0]
    assert period.start.isoformat() == "2023-01-01"
    assert period.values["revenue"] == 100
    assert period.values["assets"] == 250
    assert period.values["net_income"] is None
    assert "net_income" not in period.sources
    source = period.sources["revenue"]
    assert source.id == "sec:MSFT:2023-12-31:revenue"
    assert source.tag == "Revenues"
    assert source.unit == "USD"
    assert source.period == "2023-01-01/2023-12-31"
    assert source.accession == "0000789019-24-000001"
    assert source.url == (
        "https://www.sec.gov/Archives/edgar/data/789019/"
        "000078901924000001/0000789019-24-000001-index.html"
    )


@pytest.mark.parametrize("later_filing", [False, True])
def test_tag_priority_breaks_ties_but_latest_filing_takes_precedence(later_filing):
    result = _normalize_tags(
        {
            "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [_fact(100)]}},
            "Revenues": {
                "units": {"USD": [_fact(110, filed="2025-02-01" if later_filing else "2024-02-01")]}
            },
        }
    )
    period = result.periods[0]
    assert period.values["revenue"] == (110 if later_filing else 100)
    assert period.sources["revenue"].tag == (
        "Revenues" if later_filing else "RevenueFromContractWithCustomerExcludingAssessedTax"
    )


def test_invalid_facts_and_other_units_cannot_anchor_an_annual_period():
    missing_start = _fact(100)
    missing_start.pop("start")
    missing_value = _fact(100)
    missing_value.pop("val")
    invalid = [
        _fact(float("nan")),
        _fact(float("inf")),
        _fact("not-a-number"),
        _fact(100, end="invalid-date"),
        _fact(100, start="2023-10-01"),
        _fact(100, form="10-Q"),
        missing_start,
        missing_value,
    ]
    with pytest.raises(DataUnavailable, match="No supported annual USD duration facts"):
        _normalize_tags({"Revenues": {"units": {"USD": invalid, "EUR": [_fact(100)]}}})


def test_cash_flow_fallback_recent_period_limit_and_warning_order():
    result = _normalize_tags(
        {
            "NetCashProvidedByUsedInOperatingActivities": {
                "units": {
                    "USD": [
                        _fact(year, start=f"{year}-01-01", end=f"{year}-12-31")
                        for year in (2023, 2019, 2021)
                    ]
                }
            }
        },
        years=2,
        industry="Commercial banks",
    )
    assert [period.end.year for period in result.periods] == [2021, 2023]
    assert all(period.values["revenue"] is None for period in result.periods)
    assert result.warnings[0].startswith("Revenue is unavailable")
    assert result.warnings[1].startswith("Bank accounting")
    assert result.warnings[2].startswith("2021-12-31: unavailable fields:")
    assert result.warnings[3].startswith("2023-12-31: unavailable fields:")
    assert result.warnings[4].startswith("Annual series contains gaps")
    assert result.warnings[5].startswith("Debt uses")
    assert result.warnings[6].startswith("Acquisition spending is not reported")
    assert "acquisitions" not in result.warnings[2]
    assert len(result.warnings) == 7


def test_amended_annual_filings_are_accepted_with_insufficient_history_warning():
    result = _normalize_tags({"Revenues": {"units": {"USD": [_fact(100, form="10-K/A")]}}})
    assert result.periods[0].sources["revenue"].form == "10-K/A"
    assert result.warnings[-1] == "Only 1 comparable annual periods available; requested 5."


def _shares_history(counts):
    """Build 10-Ks that each report three years, as (year, {period year: shares})."""
    shares, eps, revenue = [], [], []
    for filed_year, values in counts.items():
        for year, count in values.items():
            dates = dict(
                start=f"{year}-01-01", end=f"{year}-12-31", filed=f"{filed_year + 1}-02-01"
            )
            shares.append(_fact(count, **dates))
            eps.append(_fact(1000 / count, **dates))
            revenue.append(_fact(100, **dates))
    return {
        "Revenues": {"units": {"USD": revenue}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": eps}},
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": shares}},
    }


def test_older_share_counts_and_eps_are_adjusted_for_each_split_once():
    result = _normalize_tags(
        _shares_history(
            {
                2018: {2016: 100, 2017: 99, 2018: 98},
                2019: {2017: 99, 2018: 98, 2019: 97},
                2020: {2018: 392, 2019: 388, 2020: 384},  # 4-for-1 split
                2021: {2019: 388, 2020: 384, 2021: 380},
                2022: {2020: 768, 2021: 760, 2022: 752},  # 2-for-1 split
            }
        ),
        years=10,
    )
    by_year = {p.end.year: p for p in result.periods}
    assert {y: p.values["diluted_shares"] for y, p in by_year.items()} == {
        2016: 800,
        2017: 792,
        2018: 784,
        2019: 776,
        2020: 768,
        2021: 760,
        2022: 752,
    }
    assert by_year[2016].values["eps_diluted"] == pytest.approx(1000 / 800)
    assert "split-adjusted ×8" in by_year[2016].sources["diluted_shares"].label
    assert by_year[2016].values["revenue"] == 100
    assert by_year[2022].sources["diluted_shares"].unit == "shares"
    assert any("stock splits" in w for w in result.warnings)


def test_ordinary_restatement_is_not_a_split():
    result = _normalize_tags(
        _shares_history({2022: {2021: 100, 2022: 101}, 2023: {2022: 109, 2023: 110}})
    )
    assert [p.values["diluted_shares"] for p in result.periods] == [100, 109, 110]


def test_related_tags_fill_only_missing_years():
    def balance(year, value, filed=None):
        fact = _fact(value, end=f"{year}-12-31", filed=filed or f"{year + 1}-02-01")
        fact.pop("start")
        return fact

    years = (2022, 2023)
    result = _normalize_tags(
        {
            "Revenues": {
                "units": {"USD": [_fact(100, start=f"{y}-01-01", end=f"{y}-12-31") for y in years]}
            },
            "LongTermDebtNoncurrent": {"units": {"USD": [balance(2022, 50)]}},
            "LongTermDebtAndCapitalLeaseObligations": {
                "units": {"USD": [balance(2022, 55, "2025-02-01"), balance(2023, 60)]}
            },
        }
    )
    assert [p.values["long_term_debt"] for p in result.periods] == [50, 60]
    assert result.periods[1].sources["long_term_debt"].tag.endswith("LeaseObligations")
    assert any("closely related SEC tag" in w for w in result.warnings)
