"""Operating income estimated as pre-tax income + interest expense, and how it is marked."""

from datetime import UTC, date, datetime

import pytest
from streamlit.testing.v1 import AppTest

from finsight.data.normalization import PRETAX_TAG, normalize_facts
from finsight.models.schemas import Company, ResearchReport, ResearchRequest
from finsight.models.thesis import Condition, Thesis
from finsight.reports.generator import render_report
from finsight.tools.calculations import fundamental_metrics
from finsight.tools.digest import Findings, compare
from finsight.tools.scorecard import build_scorecard
from finsight.tools.thesis import check_thesis, fundamental_evidence, snapshot
from finsight.workflows.comparison import compare_reports, render_comparison

# Merck's filed figures in USD millions: revenue, pre-tax income, interest expense.
MERCK = {
    2022: (59283, 16444, 962),
    2023: (60115, 1889, 1146),
    2024: (64168, 19936, 1271),
    2025: (65011, 21067, 1357),
}


def facts(rows, filed_later=()):
    """Raw SEC facts by tag; tags in `filed_later` are filed a month after the rest."""
    tags = {}
    for tag, values in rows.items():
        tags[tag] = {
            "units": {
                "USD": [
                    {
                        "start": f"{year}-01-01",
                        "end": f"{year}-12-31",
                        "val": value * 1e6,
                        "form": "10-K",
                        "filed": f"{year + 1}-{'03' if tag in filed_later else '02'}-25",
                        "accn": "0000310158-26-000001",
                    }
                    for year, value in values.items()
                ]
            }
        }
    return {"facts": {"us-gaap": tags}}


def merck_rows():
    names = ("Revenues", PRETAX_TAG, "InterestExpenseNonoperating")
    return {n: {y: v[i] for y, v in MERCK.items()} for i, n in enumerate(names)}


def dataset(rows=None, ticker="MRK", industry="Pharmaceutical preparations", **options):
    company = Company(ticker=ticker, name=ticker, cik="0000310158", industry=industry)
    return normalize_facts(company, facts(rows or merck_rows(), **options), years=4)


def report(data, demo=False):
    analysis = fundamental_metrics(data)
    return ResearchReport(
        run_id="00000000-0000-4000-8000-000000000001",
        request=ResearchRequest(ticker=data.company.ticker),
        company=data.company,
        demo=demo,
        executive_summary="x",
        fundamental=analysis,
        sources=analysis.sources,
        limitations=analysis.warnings,
        scorecard=build_scorecard(data.company, analysis),
    )


def test_estimate_is_calculated_cited_and_explained():
    data = dataset(filed_later=("InterestExpenseNonoperating",))
    latest = data.periods[-1]
    assert latest.values["operating_income"] == pytest.approx((21067 + 1357) * 1e6)
    assert latest.estimated == ["operating_income"]
    source = latest.sources["operating_income"]
    assert "estimated" in source.label
    assert source.tag == f"{PRETAX_TAG} + InterestExpenseNonoperating"
    assert source.filing_date == date(2026, 3, 25)
    assert any("estimated as pre-tax income" in w for w in data.warnings)
    assert not any("operating_income" in w for w in data.warnings if "unavailable fields" in w)


def test_reported_figures_are_never_mixed_with_estimates():
    data = dataset({**merck_rows(), "OperatingIncomeLoss": {2022: 17000}})
    assert [p.values["operating_income"] for p in data.periods] == [17000e6, None, None, None]
    assert not any(p.estimated for p in data.periods)
    assert fundamental_metrics(data).estimated_metrics == []


def test_estimate_needs_both_inputs_and_a_suitable_industry():
    rows = merck_rows()
    del rows["InterestExpenseNonoperating"][2024]
    data = dataset(rows)
    assert [p.values["operating_income"] is None for p in data.periods] == [
        False,
        False,
        True,
        False,
    ]
    del rows["InterestExpenseNonoperating"]
    assert not any(p.estimated for p in dataset(rows).periods)
    bank = dataset(industry="National commercial banks")
    assert all(p.values["operating_income"] is None for p in bank.periods)


def test_scorecard_marks_only_checks_that_use_the_estimate():
    result = report(dataset())
    areas = {a.name: a for a in result.scorecard.areas}
    assert areas["Profitability"].rating != "Not enough data"
    assert areas["Profitability"].estimated and not areas["Growth"].estimated
    marked = {c.name for a in areas.values() for c in a.checks if c.estimated}
    assert marked == {"Operating margin", "Margin trend", "Interest cover"}
    for check in (c for a in areas.values() for c in a.checks):
        assert ("estimated" in check.detail) == check.estimated
    saved = snapshot("run", result.scorecard)
    assert saved.estimated_areas == ["Profitability", "Financial strength"]


def test_red_flag_on_an_estimate_is_marked():
    rows = merck_rows()
    rows[PRETAX_TAG] = {2022: 20000, 2023: 10000, 2024: 5000, 2025: 100}
    flags = {f.name: f.detail for f in report(dataset(rows)).scorecard.red_flags}
    assert {"Falling margins", "Thin interest cover"} <= set(flags)
    assert all("estimated" in flags[n] for n in ("Falling margins", "Thin interest cover"))


def test_thesis_and_digest_mark_the_estimate():
    thesis = Thesis(
        ticker="MRK",
        demo=False,
        reason="x",
        conditions=[Condition(metric="operating_margin", threshold=0.2)],
    )

    def findings(rows):
        result = report(dataset(rows))
        evidence = fundamental_evidence(result.fundamental, datetime.now(UTC))
        return Findings(scorecard=result.scorecard, evidence=evidence)

    good = findings(merck_rows())
    assert check_thesis(thesis, good.evidence)[0].label.endswith("(estimated)")
    assert not good.evidence["net_margin"].estimated
    weaker = merck_rows()
    weaker[PRETAX_TAG][2025] = 500
    today = date(2026, 3, 2)
    _, state = compare("MRK", False, None, good, thesis, today)
    events, _ = compare("MRK", False, state, findings(weaker), thesis, today)
    details = {e.kind: e.detail for e in events if "Growth" not in e.detail}
    assert details["condition"] == "Condition broken: Operating margin at least 20.0% (estimated)"
    assert "uses estimated operating income" in details["rating"]


def test_report_and_comparison_mark_the_estimate():
    estimated = report(dataset())
    reported_rows = {**merck_rows(), "OperatingIncomeLoss": {y: 9000 for y in MERCK}}
    other = report(dataset(reported_rows, ticker="PFE"))
    assert "Operating margin (estimated)" in render_report(estimated)
    assert "Operating margin (estimated)" not in render_report(other)
    result = compare_reports(estimated, other)
    row = next(r for r in result.rows if r.metric == "operating_margin")
    assert row.left_estimated and not row.right_estimated
    assert any(w.startswith("MRK does not report operating income") for w in result.warnings)
    assert render_comparison(result).count("(estimated)") == 1


def test_dashboard_marks_the_estimate(tmp_path, monkeypatch):
    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    app = AppTest.from_file("../app.py", default_timeout=60)
    app.session_state["report"] = report(dataset(), demo=True).model_dump(mode="json")
    app.run()
    assert not app.exception
    assert "<td>Operating margin (est.)</td>" in "".join(m.value for m in app.markdown)
    assert any("operating_margin (estimated)" in f.value.columns for f in app.dataframe)
    assert any("Uses estimated operating income" in c.value for c in app.caption)
    assert any("Operating margin is estimated" in c.value for c in app.caption)
