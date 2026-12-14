import uuid

from finsight.agents.chat import persistence_intent
from finsight.data.demo import company
from finsight.models.schemas import ResearchReport, ResearchRequest


def report():
    return ResearchReport(
        run_id=str(uuid.uuid4()),
        request=ResearchRequest(ticker="MSFT"),
        company=company("MSFT"),
        demo=True,
        executive_summary="Demo",
    )


def test_explicit_watchlist_request_creates_proposal():
    assert persistence_intent(report(), "Add MSFT to my watchlist.") == {
        "kind": "add_watchlist",
        "ticker": "MSFT",
    }
    assert persistence_intent(report(), "Remove this company from my watchlist") == {
        "kind": "remove_watchlist",
        "ticker": "MSFT",
    }


def test_questions_and_negated_requests_do_not_create_actions():
    assert persistence_intent(report(), "Don't add MSFT to my watchlist") is None
    assert persistence_intent(report(), "Should I add MSFT to my watchlist?") is None
    assert persistence_intent(report(), "How do I save this report?") is None
