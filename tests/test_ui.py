from streamlit.testing.v1 import AppTest


def test_dashboard_offline_research_and_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    app = AppTest.from_file("../app.py", default_timeout=60).run()
    assert not app.exception
    next(b for b in app.button if b.label == "Run research →").click().run()
    assert not app.exception
    # Key figures sit beside the research note; the four cards are ROIC in Financials.
    assert len(app.metric) == 4
    assert "ROIC, latest year" in [m.label for m in app.metric]
    shown = "".join(m.value for m in app.markdown)
    assert 'class="note-title"' in shown and "Microsoft" in shown
    assert "<td>ROIC</td>" in shown
    shown = [item.value for item in app.markdown]
    assert "#### What changed since last year's 10-K" in shown
    assert any("now relies on a small number of" in text for text in shown)
    next(b for b in app.button if b.label == "Add MSFT to watchlist…").click().run()
    assert not app.exception
    assert any(b.label == "Approve" for b in app.button)
    next(b for b in app.button if b.label == "Reject").click().run()
    assert not app.exception
    from finsight.memory.manager import MemoryManager

    assert MemoryManager(tmp_path).watchlist() == []

    next(b for b in app.button if b.label == "Compare companies").click().run()
    assert not app.exception
    assert app.session_state["comparison"]["right_ticker"] == "GOOGL"
    assert len(app.session_state["comparison"]["rows"]) >= 9


def test_scorecard_thesis_and_journal_flow(tmp_path, monkeypatch):
    from finsight.memory.manager import MemoryManager

    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    app = AppTest.from_file("../app.py", default_timeout=60).run()

    def click(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception

    def write(label, text):
        next(t for t in app.text_area if t.label == label).set_value(text)

    app.sidebar.select_slider[0].set_value(10)
    click("Run research →")
    assert any(s.value == "Business quality scorecard" for s in app.subheader)
    assert app.session_state["report"]["scorecard"]["first_period"] == "2016-12-31"

    click("Save thesis…")
    assert any("Write why" in e.value for e in app.error)
    write("Why are you interested?", "Strong recurring demand")
    click("Save thesis…")
    click("Approve")
    memory = MemoryManager(tmp_path)
    assert memory.theses(demo=True)[0].reason == "Strong recurring demand"

    write("Reasoning", "Waiting for a lower price")
    click("Add to journal…")
    click("Approve")
    entry = memory.journal("MSFT", True)[0]
    assert entry.scorecard.ratings["Growth"]
    assert any("Waiting for a lower price" in t.value for t in app.text)


def test_digest_check_from_dashboard(tmp_path, monkeypatch):
    from finsight.memory.manager import MemoryManager

    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    memory = MemoryManager(tmp_path)
    memory.apply_approved("a", {"kind": "add_watchlist", "ticker": "KO"})
    app = AppTest.from_file("../app.py", default_timeout=60).run()
    next(b for b in app.button if b.label == "Check now").click().run()
    assert not app.exception
    assert any("Changes found: 0" in s.value for s in app.success)
    assert memory.check_state("KO", True).problems == []
