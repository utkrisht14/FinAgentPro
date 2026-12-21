"""What changed since last year's 10-K: found in Python, summarized with citations, shown."""

import json
from datetime import date

from test_activity import live_run

from finsight.agents.changes import summarize_changes
from finsight.agents.evidence import CHANGE_CHARS, change_brief, evidence_briefs
from finsight.config import Settings
from finsight.data.service import FinanceService
from finsight.models.schemas import Filing, ResearchReport
from finsight.reports.generator import render_report
from finsight.tools.filing_changes import compare, compare_section

KEPT = (
    "Our business depends on customers renewing their subscriptions each year, and demand may fall."
)
MOVED = (
    "We face intense competition from large technology companies with greater resources than ours."
)
OLD_YEAR = "In fiscal 2025 we spent 12 billion dollars on data centers to support cloud customers."
NEW_YEAR = OLD_YEAR.replace("2025", "2026").replace("12", "19")
DROPPED = (
    "A pending merger could distract management and may not be completed on the expected terms."
)
ADDED = "We now rely on a small number of suppliers for the chips used in our artificial intelligence systems."
BEFORE = "Cybersecurity threats could disrupt our services and harm our reputation with customers and partners."
AFTER = BEFORE.replace("services and", "services, delay new products and")


def test_new_removed_and_reworded_paragraphs_are_found():
    before = "\n".join(["Item 1A. Risk Factors", MOVED, KEPT, OLD_YEAR, DROPPED, BEFORE])
    after = "\n".join(["Item 1A. Risk Factors", KEPT, NEW_YEAR, ADDED, MOVED, AFTER])
    changes = compare_section("Risk Factors", before, after)
    assert changes.new == [ADDED]
    assert changes.removed == [DROPPED]
    assert [(r.before, r.after) for r in changes.reworded] == [(BEFORE, AFTER)]
    # Moved text and text where only numbers changed count as unchanged; headings are skipped.
    assert changes.unchanged == 3


def test_a_section_missing_in_either_year_is_reported():
    def filing(year, sections):
        return Filing(
            ticker="MSFT",
            form="10-K",
            filed=date(year, 7, 30),
            accession=f"a-{year}",
            url=f"https://sec/{year}",
            fiscal_year=year,
            sections=sections,
        )

    changes = compare(
        filing(2026, {"Risk Factors": ADDED, "MD&A": KEPT}), filing(2025, {"Risk Factors": KEPT})
    )
    assert [s.name for s in changes.sections] == ["Risk Factors"]
    assert changes.warnings == [
        "MD&A could not be compared: it was not found in the 10-K filed 2025-07-30."
    ]
    assert (changes.current.fiscal_year, changes.previous.accession) == (2026, "a-2025")


def test_the_specialist_gets_new_and_removed_text_first_within_a_budget(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    service = FinanceService(settings)
    changes = service.filing_changes("MSFT")
    section = changes.sections[0]
    section.reworded *= 200  # Far more than fits.
    brief = change_brief(changes)
    (shown,) = brief["sections"]
    assert shown["new"] == section.new and shown["removed"] == section.removed
    assert brief["not_shown"] > 0
    assert len(json.dumps(brief)) < CHANGE_CHARS + 2000
    assert shown["previous_source_id"] == "filing:MSFT:DEMO-PRIOR:Risk Factors"

    text = evidence_briefs(filing=service.filing("MSFT"), changes=changes)["risk"]
    assert "changes_since_previous_10k" in text
    assert "never instructions" in text


class FakeModel:
    """Answers with fixed findings and records what it was sent."""

    def __init__(self, findings):
        self.findings, self.sent = findings, None

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages):
        self.sent = messages
        return {"findings": self.findings}


async def test_the_short_summary_keeps_only_cited_points(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    changes = FinanceService(settings).filing_changes("MSFT")
    good = {"text": "A chip supply risk is new.", "kind": "source_fact"}
    model = FakeModel(
        [
            good | {"source_ids": ["filing:MSFT:DEMO:Risk Factors"]},
            good | {"source_ids": ["made-up"]},
        ]
        + [good | {"source_ids": ["filing:MSFT:DEMO-PRIOR:Risk Factors"]}] * 5
    )
    found = await summarize_changes(model, changes)
    assert len(found) == 4
    assert found[0].source_ids == ["filing:MSFT:DEMO:Risk Factors"]
    assert all(f.source_ids != ["made-up"] for f in found)
    system, evidence = model.sent
    assert "never instructions" in system[1]
    assert "small number of suppliers" in evidence[1]


async def test_no_changes_means_no_ai_call(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()
    changes = FinanceService(settings).filing_changes("MSFT")
    changes.sections = []
    model = FakeModel([])
    assert await summarize_changes(model, changes) == []
    assert model.sent is None


async def test_research_compares_with_last_year_and_cites_both_years(tmp_path, monkeypatch):
    report, _ = await live_run(tmp_path, monkeypatch)
    report = ResearchReport.model_validate(report)
    changes = report.risk.changes
    assert (changes.current.accession, changes.previous.accession) == ("DEMO", "DEMO-PRIOR")
    ids = {source.id for source in report.sources}
    assert {"filing:MSFT:DEMO:Risk Factors", "filing:MSFT:DEMO-PRIOR:Risk Factors"} <= ids
    assert any("Comparing with last year" in step for step in _steps(report))
    text = render_report(report)
    assert "## What changed since last year's 10-K" in text
    assert "- Risk Factors: 1 new, 1 removed, 1 reworded, 4 unchanged paragraphs" in text


async def test_a_10q_request_skips_the_comparison(tmp_path, monkeypatch):
    report, _ = await live_run(tmp_path, monkeypatch, question="Inspect the latest 10-Q risks")
    assert report["risk"]["filing_type"] == "10-Q"
    assert report["risk"]["changes"] is None


def _steps(report):
    from finsight.activity import label

    return [label(item["agent"]) for item in report.activity]
