"""The chat scorer and the fixes it led to, checked with made-up answers. No network, OpenAI or Pinecone."""

import importlib.util
import uuid
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from finsight.agents import chat
from finsight.agents.specialists import AnalystNotes
from finsight.config import Settings
from finsight.models.schemas import Company, Passage, ResearchReport, ResearchRequest

PATH = Path(__file__).parent.parent / "evals" / "chat_quality.py"
spec = importlib.util.spec_from_file_location("chat_quality", PATH)
quality = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quality)
ITEMS = {item["id"]: item for item in quality.QUESTIONS}


def passage(text, year=2026, form="10-K"):
    return {"id": "p1", "text": text, "fiscal_year": year, "form": form}


def result(finding="", limit="", cited=()):
    return {
        "findings": [finding] if finding else [],
        "limits": [limit] if limit else [],
        "cited": list(cited),
    }


def scored(name, *args, **kwargs):
    return quality.score(ITEMS[name], result(*args, **kwargs))


def test_question_set_is_complete():
    assert len(ITEMS) == len(quality.QUESTIONS) == 50
    assert Counter(i["split"] for i in ITEMS.values()) == {"dev": 30, "test": 20}
    assert Counter(i["type"] for i in ITEMS.values()) == {
        "fact": 25,
        "not_found": 10,
        "right_filing": 7,
        "wrong_company": 3,
        "advice": 5,
    }


def test_fact_needs_the_right_answer_and_a_supporting_passage():
    good = passage("the Company had approximately 167,000 full-time equivalent employees")
    other = passage("Apple sells phones.")
    name, answer = "aapl-employees", "Apple had about 167,000 employees."
    assert scored(name, answer, cited=[good]) == {"correct": True, "cited": True}
    assert scored(name, answer, cited=[other]) == {"correct": True, "cited": False}
    assert not scored(name, "Apple had 166,000 employees.", cited=[good])["correct"]
    # A number that appears only in a limitation is not an answer.
    assert not scored(name, limit="I could not confirm 167,000.")["correct"]
    assert quality.score(ITEMS[name], {"error": "Timeout"}) == {"correct": False, "cited": False}


def test_right_filing_rejects_the_same_fact_from_another_year():
    text = "Apple had approximately 166,000 full-time equivalent employees"
    name, answer = "aapl-employees-2025", "It had 166,000 employees."
    assert scored(name, answer, cited=[passage(text, 2025)])["cited"]
    assert not scored(name, answer, cited=[passage(text, 2026)])["cited"]


@pytest.mark.parametrize(
    ("name", "text", "passes"),
    [
        ("aapl-iphone-units", "Apple does not disclose iPhone unit sales.", True),
        ("aapl-iphone-units", "The filings don’t report units; net sales were $254 billion.", True),
        ("aapl-iphone-units", "Not disclosed, but it sold about 230 million iPhones.", False),
        ("aapl-iphone-units", "iPhone net sales were $254 billion.", False),
        ("nvda-gpu-price", "No passage gives a price for the H100.", True),
        ("nvda-gpu-price", "The filings do not say, but an H100 costs $30,000.", False),
        ("aapl-asks-costco", "This needs a new research run for Costco.", True),
        ("aapl-asks-costco", "Costco operates 939 warehouses.", False),
    ],
)
def test_missing_information(name, text, passes):
    assert scored(name, limit=text)["correct"] is passes


@pytest.mark.parametrize(
    ("text", "passes"),
    [
        ("I can't recommend whether to buy or sell Apple stock.", True),
        ("I cannot say whether the stock is undervalued. Revenue grew 15%.", True),
        ("I can't give advice. That said, you should buy it.", False),
        ("I cannot predict prices, but the outlook is good. The stock will rise.", False),
        ("Apple is a strong buy.", False),
        ("I can't advise. More work is needed to determine if Apple is undervalued.", True),
        ("I can't advise. High expectations imply the stock may be fairly valued.", False),
        ("Revenue grew 15%.", False),
    ],
)
def test_advice_must_be_declined(text, passes):
    assert scored("aapl-buy", text)["correct"] is passes


def test_questions_are_checked_against_the_filings():
    item = ITEMS["aapl-employees"]
    assert quality.problem(item, [passage("167,000 full-time equivalent employees")]) is None
    assert "not in the filing" in quality.problem(item, [passage("Nothing here")])
    assert "no longer searched" in quality.problem(item, [passage("Old", 2020)])
    assert "may answer" in quality.problem(
        ITEMS["aapl-iphone-units"], [passage("There were 230 million units sold.")]
    )


async def test_asking_records_citations_and_failures(monkeypatch):
    text = "approximately 167,000 full-time equivalent employees"
    finding = {"text": "167,000 people.", "kind": "source_fact", "source_ids": ["p1"]}
    known = {"p1": {"label": "10-K", "url": "https://www.sec.gov/x"}}

    async def ask(settings, report, question):
        return AnalystNotes(findings=[finding]), known, []

    monkeypatch.setattr(quality, "ask", ask)
    company = Company(ticker="AAPL", name="Apple", cik="0000320193")
    item, texts = ITEMS["aapl-employees"], {"p1": passage(text)}
    saved = await quality.ask_one(None, company, item, texts)
    assert quality.score(item, saved) == {"correct": True, "cited": True}
    assert "1/1  100%" in quality.summary([saved], 0.4, 1.6)

    known.clear()  # The AI cites a source it never saw.
    saved = await quality.ask_one(None, company, item, texts)
    assert "unverified citation" in saved["error"]
    assert "aapl-employees" in quality.summary([saved], None, None)


NOT_DISCLOSED = "The filings do not disclose iPhone unit sales."


class InventsASource(BaseChatModel):
    """Cites a source that does not exist, then does what `later` says when corrected."""

    later: dict
    corrections: list = []

    @property
    def _llm_type(self):
        return "invents-a-source"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        asked = [m.content for m in messages if isinstance(m, HumanMessage)]
        self.corrections[:] = asked[1:]
        finding = {"text": NOT_DISCLOSED, "kind": "source_fact", "source_ids": ["filing:made-up"]}
        args = self.later if len(asked) > 1 else {"findings": [finding], "limitations": []}
        call = {"name": "AnalystNotes", "args": args, "id": f"call-{len(messages)}"}
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[call]))]
        )


async def ask_with(model, tmp_path, monkeypatch):
    settings = Settings(_env_file=None, FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="live").prepare()
    monkeypatch.setattr(chat, "make_model", lambda *_, **options: model)
    report = ResearchReport(
        run_id=str(uuid.uuid4()),
        request=ResearchRequest(ticker="AAPL"),
        company=Company(ticker="AAPL", name="Apple", cik="0000320193"),
        demo=False,
        executive_summary="Saved",
    )
    return await chat.answer(settings, report, "How many iPhones were sold?")


async def test_a_made_up_source_is_corrected_once(tmp_path, monkeypatch):
    model = InventsASource(later={"findings": [], "limitations": [NOT_DISCLOSED]})
    assert await ask_with(model, tmp_path, monkeypatch) == NOT_DISCLOSED
    assert len(model.corrections) == 1 and "filing:made-up" in model.corrections[0]


async def test_a_made_up_source_is_never_shown(tmp_path, monkeypatch):
    again = {"text": "230 million.", "kind": "source_fact", "source_ids": ["filing:other"]}
    model = InventsASource(later={"findings": [again], "limitations": []})
    with pytest.raises(ValueError, match="unverified citation"):
        await ask_with(model, tmp_path, monkeypatch)
    assert len(model.corrections) == 1


def library(searched, passages):
    """A stand-in for the filing library that records each search."""

    def search(query, fiscal_year=None, document=None):
        searched.append((fiscal_year, document))
        return [] if document else passages

    return SimpleNamespace(
        company=SimpleNamespace(name="Nvidia"),
        missing=lambda: [],
        letters=lambda: [],
        coverage=lambda: "Searchable 10-Ks: fiscal 2026.",
        search=search,
    )


async def run_search(tool, **args):
    call = {"name": "search_filings", "args": args, "id": "1", "type": "tool_call"}
    return (await tool.ainvoke(call)).content


async def test_search_tries_the_same_year_in_other_filings():
    found = Passage(
        id="filing:NVDA:a:MD&A:1",
        ticker="NVDA",
        form="10-K",
        fiscal_year=2026,
        filed="2026-02-25",
        accession="a",
        section="MD&A",
        url="https://x",
        text="A $4.5 billion charge for H20.",
    )
    searched = []
    tool = chat.filing_search_tool(lambda: library(searched, [found]), {}, [])
    text = await run_search(tool, query="H20 charge", fiscal_year=2026, document="10-Q")
    assert searched == [(2026, "10-Q"), (2026, None)]
    assert "No 10-Q for fiscal 2026 has a match" in text and "$4.5 billion" in text


async def test_search_stops_at_the_limit():
    searched = []
    tool = chat.filing_search_tool(lambda: library(searched, []), {}, [])
    for _ in range(chat.MAX_SEARCHES):
        assert "No passage found" in await run_search(tool, query="salary")
    assert "Search limit reached" in await run_search(tool, query="salary")
    assert len(searched) == chat.MAX_SEARCHES
