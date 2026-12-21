"""My companies: one line per followed company, from stored data only."""

import uuid
from datetime import UTC, date, datetime, timedelta

from streamlit.testing.v1 import AppTest

from finsight.memory.manager import MemoryManager
from finsight.models.digest import CompanyState, DigestEvent
from finsight.models.thesis import Condition, Evidence, Thesis
from finsight.tools.companies import company_statuses

TODAY = date(2026, 12, 21)


def apply(memory, action):
    memory.apply_approved(uuid.uuid4().hex, action)


def thesis(ticker, **fields):
    return Thesis(ticker=ticker, demo=True, reason=f"Why {ticker}", **fields).model_dump(
        mode="json"
    )


def event(ticker, detail, urgent=False):
    return DigestEvent(
        id=uuid.uuid4().hex, ticker=ticker, demo=True, kind="filing", detail=detail, urgent=urgent
    )


def test_companies_needing_attention_come_first_with_their_status(tmp_path):
    memory = MemoryManager(tmp_path)
    for ticker in ("AAPL", "KO", "MSFT"):
        apply(memory, {"kind": "add_watchlist", "ticker": ticker})
    margin = Condition(metric="operating_margin", threshold=0.4)
    apply(
        memory, {"kind": "save_thesis", "thesis": thesis("KO", status="owned", conditions=[margin])}
    )
    apply(memory, {"kind": "save_thesis", "thesis": thesis("NVDA", review_date=TODAY)})
    apply(memory, {"kind": "save_thesis", "thesis": thesis("COST", status="passed")})
    now = datetime.now(UTC)
    memory.record_evidence("KO", True, {"operating_margin": Evidence(value=0.3, researched_at=now)})
    memory.save_check(
        CompanyState(
            ticker="MSFT",
            demo=True,
            ratings={"Growth": "Strong", "Profitability": "Strong", "Cash quality": "Weak"},
            red_flags=["Heavy dilution"],
            latest_filed=date(2026, 7, 30),
        ),
        [event("MSFT", "New 10-K", urgent=True), event("MSFT", "Rating changed")],
    )

    found = company_statuses(memory, demo=True, today=TODAY)
    # Passed theses are not followed; important changes, broken conditions, due reviews first.
    assert [c.ticker for c in found] == ["MSFT", "KO", "NVDA", "AAPL"]
    msft, ko, nvda, aapl = found
    assert msft.urgent == 1 and len(msft.changes) == 2
    assert msft.rating_summary() == "2 Strong · 1 Weak"
    assert msft.red_flags == ["Heavy dilution"] and msft.latest_filed == date(2026, 7, 30)
    assert ko.status == "owned" and ko.condition_summary() == "⚠️ 1 broken · 0 of 1 holding"
    assert nvda.review_overdue and not nvda.on_watchlist
    assert aapl.status == "watching" and aapl.rating_summary() == "Not checked yet"
    assert aapl.condition_summary() == "No thesis"


def test_old_changes_and_other_mode_data_are_left_out(tmp_path):
    memory = MemoryManager(tmp_path)
    apply(memory, {"kind": "add_watchlist", "ticker": "MSFT"})
    old = event("MSFT", "Old news")
    old.created_at = datetime.now(UTC) - timedelta(days=45)
    memory.save_check(CompanyState(ticker="MSFT", demo=True), [old])
    memory.save_check(
        CompanyState(ticker="MSFT", demo=False, ratings={"Growth": "Weak"}),
        [event("MSFT", "Live news").model_copy(update={"demo": False})],
    )
    (msft,) = company_statuses(memory, demo=True, today=TODAY)
    assert msft.changes == [] and msft.ratings == {}


def test_key_numbers_come_from_the_newest_saved_report_of_this_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    app = AppTest.from_file("../app.py", default_timeout=60).run()

    def click(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception

    assert any("No companies yet" in i.value for i in app.info)
    click("Run research →")
    click("Save report…")
    click("Approve")
    click("Add MSFT to watchlist…")
    click("Approve")
    memory = MemoryManager(tmp_path)
    (msft,) = company_statuses(memory, demo=True)
    report = memory.load_report(msft.report_id)
    latest = list(report.fundamental.metrics.values())[-1]
    assert msft.numbers["roic"] == latest["roic"]
    assert msft.numbers["pe_fy"] == report.market.valuation_metrics.get("pe_fy")

    table = app.dataframe[0].value
    assert list(table["Company"]) == ["MSFT"] and table["Status"][0] == "Watching"
    assert any("From the report saved" in m.value for m in app.markdown)

    # Research again runs the same research for the chosen company.
    del app.session_state["report"]
    click("Research again")
    assert app.session_state["report"]["company"]["ticker"] == "MSFT"
    click("Open latest report")
    assert app.session_state["report"]["run_id"] == msft.report_id
    click("Remove from watchlist…")
    click("Approve")
    assert memory.watchlist() == []
