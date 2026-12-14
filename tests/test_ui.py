from streamlit.testing.v1 import AppTest


def test_dashboard_offline_research_and_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    app = AppTest.from_file("../app.py", default_timeout=60).run()
    assert not app.exception
    next(b for b in app.button if b.label == "Run research →").click().run()
    assert not app.exception
    assert len(app.metric) == 5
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
