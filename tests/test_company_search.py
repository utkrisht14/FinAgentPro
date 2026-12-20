import pytest
from streamlit.testing.v1 import AppTest

from finsight.company_search import ranked
from finsight.config import Settings
from finsight.data.cache import JsonCache
from finsight.data.demo import COMPANIES
from finsight.data.directory import company_labels, label_for, ticker_from
from finsight.data.http import CachedHttp, DataUnavailable, request_key
from finsight.data.sec_client import DIRECTORY_URL

ROWS = {
    "0": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"},
    "1": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet Inc."},
    "2": {"cik_str": 310158, "ticker": "MRK", "title": "Merck & Co., Inc."},
}
LABELS = ["MSFT · MICROSOFT CORP", "GOOGL · Alphabet Inc. (Google)", "MRK · Merck & Co., Inc."]


def settings(path, mode):
    return Settings(
        FINSIGHT_DATA_DIR=path,
        FINSIGHT_MODE=mode,
        sec_user_agent="Test test@example.com",
        _env_file=None,
    ).prepare()


def save_list(path, ttl=86400):
    JsonCache(path / "cache" / "responses.sqlite").put(request_key(DIRECTORY_URL), ROWS, ttl)


def refuse(*args, **kwargs):
    raise DataUnavailable("offline")


def test_demo_offers_only_its_sample_companies_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(CachedHttp, "get", refuse)
    save_list(tmp_path)
    labels, complete = company_labels(settings(tmp_path, "demo"))
    assert [ticker_from(text) for text in labels] == list(COMPANIES) and not complete


def test_shorter_tickers_then_larger_companies_rank_first():
    labels = ["KOSS · KOSS CORP", "KO · COCA COLA CO (Coca-Cola)", "KOPN · KOPIN CORP"]
    padded = ranked(labels)
    assert [text.strip() for text in sorted(padded, key=len)] == [labels[1], labels[0], labels[2]]
    assert [ticker_from(text) for text in padded] == ["KOSS", "KO", "KOPN"]


def test_live_downloads_the_list_and_falls_back_to_the_saved_one(tmp_path, monkeypatch):
    live = settings(tmp_path, "live")
    asked = []
    monkeypatch.setattr(CachedHttp, "get", lambda self, url: asked.append(url) or ROWS)
    assert company_labels(live) == (LABELS, True)
    assert asked == [DIRECTORY_URL]
    monkeypatch.setattr(CachedHttp, "get", refuse)
    assert company_labels(live)[1] is False
    save_list(tmp_path, ttl=-1)
    assert company_labels(live) == (LABELS, True)


@pytest.mark.parametrize(
    ("choice", "ticker"),
    [(LABELS[0], "MSFT"), (" mrk ", "MRK"), ("BRK-B", "BRK-B"), (None, "")],
)
def test_ticker_from_choice_or_typed_text(choice, ticker):
    assert ticker_from(choice) == ticker


def test_label_for_unknown_ticker_is_the_ticker():
    assert label_for("GOOGL", LABELS) == LABELS[1]
    assert label_for("XYZ", LABELS) == "XYZ"


def test_dashboard_research_and_comparison_use_the_chosen_company(tmp_path, monkeypatch):
    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    app = AppTest.from_file("../app.py", default_timeout=60).run()
    company = next(s for s in app.selectbox if s.label == "Company")
    assert ticker_from(company.value) == "MSFT"
    company.select(next(o for o in company.options if o.startswith("AAPL")))
    next(b for b in app.button if b.label == "Run research →").click().run()
    assert not app.exception
    assert app.session_state["report"]["company"]["ticker"] == "AAPL"
    peer = next(s for s in app.selectbox if s.label == "Compare with")
    peer.select(next(o for o in peer.options if o.startswith("KO ")))
    next(b for b in app.button if b.label == "Compare companies").click().run()
    assert not app.exception
    assert app.session_state["comparison"]["right_ticker"] == "KO"
