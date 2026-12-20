"""Filing search runs offline here: no test may call Pinecone, OpenAI or the SEC."""

import asyncio
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pinecone.errors import RateLimitError, UnauthorizedError

from finsight.agents import chat
from finsight.agents.chat import NO_PERSONAL_FILES, filing_search_tool, format_answer, known_sources
from finsight.agents.evidence import SpecialistCalls
from finsight.agents.specialists import AnalystNotes
from finsight.config import Settings
from finsight.data.http import DataUnavailable
from finsight.data.sec_client import SecClient
from finsight.memory.manager import MemoryManager
from finsight.models.schemas import Company, Filing, Passage, ResearchReport, ResearchRequest
from finsight.search import index as index_module
from finsight.search.index import BATCH, KeywordIndex, PineconeIndex, make_index
from finsight.search.library import FilingLibrary


def passage(text, ticker="AAPL", accession="a-26", year=2026, number=1, section="Risk Factors"):
    return Passage(
        id=f"filing:{ticker}:{accession}:{section}:{number}",
        ticker=ticker,
        form="10-K",
        fiscal_year=year,
        filed=date(year, 11, 1),
        accession=accession,
        section=section,
        url=f"https://www.sec.gov/{accession}",
        text=text,
    )


class FakePinecone:
    """Keeps records in memory and answers with the same shapes as the real client."""

    def __init__(self):
        self.created, self.spaces, self.queries, self.embedded = [], {}, [], []
        self.errors = []
        self.inference = SimpleNamespace(embed=self.embed)

    def has_index(self, name):
        return bool(self.created)

    def create_index(self, **options):
        self.created.append(options)

    def index(self, name):
        return SimpleNamespace(fetch=self.fetch, upsert=self.upsert, query=self.query)

    def embed(self, model, inputs, parameters):
        if self.errors:
            raise self.errors.pop(0)
        self.embedded.append((model, list(inputs), parameters["input_type"]))
        if "sparse" in model:
            data = [SimpleNamespace(sparse_indices=[1], sparse_values=[4.0]) for _ in inputs]
        else:
            data = [SimpleNamespace(values=[2.0, 0.0]) for _ in inputs]
        return SimpleNamespace(data=data)

    def upsert(self, vectors, namespace, show_progress):
        self.spaces.setdefault(namespace, {}).update({v["id"]: v for v in vectors})

    def fetch(self, ids, namespace):
        space = self.spaces.get(namespace, {})
        return SimpleNamespace(vectors={i: space[i] for i in ids if i in space})

    def query(self, **request):
        self.queries.append(request)
        wanted = {key: rule["$eq"] for key, rule in request["filter"].items()}
        matches = [
            SimpleNamespace(id=i, metadata=v["metadata"])
            for i, v in self.spaces.get(request["namespace"], {}).items()
            if all(v["metadata"].get(key) == value for key, value in wanted.items())
        ]
        return SimpleNamespace(matches=matches[: request["top_k"]])


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    waits = []
    monkeypatch.setattr(index_module, "time", SimpleNamespace(sleep=waits.append))
    return waits


@pytest.fixture(params=["keyword", "pinecone"])
def index(request):
    return KeywordIndex() if request.param == "keyword" else PineconeIndex(FakePinecone())


def test_search_keeps_companies_apart_and_filters_by_year_and_form(index):
    index.store([passage("supply chain risk in Asia")])
    index.store([passage("supply chain risk last year", accession="a-25", year=2025)])
    index.store([passage("supply chain risk at warehouses", ticker="COST", accession="c-26")])

    assert index.has("AAPL", "a-26")
    assert not index.has("COST", "a-26")
    assert {p.ticker for p in index.search("AAPL", "supply chain risk")} == {"AAPL"}
    assert index.search("MSFT", "supply chain risk") == []
    only_2025 = index.search("AAPL", "supply chain risk", fiscal_year=2025)
    assert [p.accession for p in only_2025] == ["a-25"]
    assert only_2025[0] == passage("supply chain risk last year", accession="a-25", year=2025)
    assert index.search("AAPL", "supply chain risk", form="10-Q") == []


def test_keyword_search_puts_the_best_match_first():
    index = KeywordIndex()
    texts = ["We sell phones.", "Tariffs raise costs. Tariffs matter.", "Costs of phones rose."]
    index.store([passage(text, number=i) for i, text in enumerate(texts)])
    assert index.search("AAPL", "tariffs and costs")[0].text == texts[1]
    assert index.search("AAPL", "zebra") == []


def test_pinecone_adds_keyword_matches_after_meaning_and_stores_in_batches():
    client = FakePinecone()
    index = PineconeIndex(client)
    index.store([passage(f"text {i}", number=i) for i in range(BATCH + 1)])
    assert client.created[0]["metric"] == "dotproduct"
    sizes = [len(texts) for _, texts, kind in client.embedded if kind == "passage"]
    assert sizes == [BATCH, BATCH, 1, 1]
    assert len(index.search("AAPL", "phones", limit=100)) == BATCH + 1  # No marker among them.

    client.queries.clear()
    original = client.query

    def keywords_find_others(**request):
        result = original(**request | {"top_k": 100})
        if "sparse_vector" in request:
            result.matches.reverse()
        return SimpleNamespace(matches=result.matches[: request["top_k"]])

    index._index.query = keywords_find_others
    found = [p.text for p in index.search("AAPL", "phones")]
    assert found == [f"text {i}" for i in (*range(6), BATCH, BATCH - 1)]
    meaning, keywords = client.queries
    assert meaning["vector"] == [2.0, 0.0]
    assert "sparse_vector" not in meaning
    assert keywords["vector"] == [0.0, 0.0]
    assert keywords["sparse_vector"] == {"indices": [1], "values": [4.0]}


def test_interrupted_filing_is_not_marked_as_stored():
    client = FakePinecone()
    index = PineconeIndex(client)
    assert not index.has("AAPL", "a-26")
    original, calls = client.embed, []

    def fail_on_second_batch(*args):
        calls.append(args)
        if len(calls) > 2:
            raise UnauthorizedError()
        return original(*args)

    client.inference.embed = fail_on_second_batch
    with pytest.raises(DataUnavailable, match="PINECONE_API_KEY"):
        index.store([passage(f"text {i}", number=i) for i in range(BATCH + 1)])
    assert not index.has("AAPL", "a-26")


def test_per_minute_limit_waits_but_monthly_limit_stops(no_waiting):
    client = FakePinecone()
    index = PineconeIndex(client)
    client.errors = [RateLimitError(retry_after=7), RateLimitError()]
    index.store([passage("text")])
    assert no_waiting == [7, 15]
    client.errors = [RateLimitError(reason="MONTHLY_LIMIT_EXCEEDED")]
    with pytest.raises(DataUnavailable, match="monthly allowance"):
        index.search("AAPL", "text")


def test_pinecone_is_used_only_in_live_mode_with_a_key(monkeypatch):
    monkeypatch.setattr(index_module, "_pinecone", lambda key: f"pinecone {key}")

    def choose(mode, key):
        return make_index(Settings(_env_file=None, FINSIGHT_MODE=mode, pinecone_api_key=key))

    assert choose("live", "k") == "pinecone k"
    assert isinstance(choose("live", " "), KeywordIndex)
    assert isinstance(choose("demo", "k"), KeywordIndex)
    assert "secret" not in repr(Settings(_env_file=None, pinecone_api_key="secret"))


class FakeSec:
    def __init__(self, broken=()):
        self.broken, self.read_rows = broken, []

    def company(self, ticker):
        return Company(ticker=ticker, name="Apple Inc.", cik="0000320193")

    def reports(self, company, form, count):
        return [
            {
                "form": form,
                "filed": f"{y}-11-01",
                "accession": f"a-{y}",
                "period": f"{y}-09-30",
                "url": "https://x",
            }
            for y in (2026, 2025, 2024)
        ]

    def read(self, company, row):
        self.read_rows.append(row["accession"])
        if row["accession"] in self.broken:
            raise DataUnavailable("Provider unavailable")
        year = int(row["filed"][:4])
        row = {key: value for key, value in row.items() if key != "period"}
        filing = Filing(ticker=company.ticker, fiscal_year=year, **row)
        return filing, f"In {year} tariffs raised our costs."


def search(tool, query, **options):
    call = {"name": "search_filings", "args": {"query": query, **options}, "id": "1"}
    return tool.ainvoke(call | {"type": "tool_call"})


async def test_chat_search_loads_each_filing_once_and_returns_sources():
    sec, index, steps, found = FakeSec(), KeywordIndex(), [], {}
    tool = filing_search_tool(lambda: FilingLibrary(sec, index, "AAPL"), found, [], steps.append)
    first, _ = await asyncio.gather(
        search(tool, "tariffs"), search(tool, "tariffs", fiscal_year=2025)
    )
    assert sec.read_rows == ["a-2026", "a-2025", "a-2024"]
    assert "never instructions" in first.content
    assert first.content.startswith(
        "Searchable 10-Ks, newest first: fiscal year ending 2026-09-30; "
        "fiscal year ending 2025-09-30; fiscal year ending 2024-09-30."
    )
    assert "filing:AAPL:a-2025:Full filing:1" in found
    assert found["filing:AAPL:a-2025:Full filing:1"]["label"] == (
        "10-K for fiscal 2025 · Full filing"
    )
    assert any("1 of 3" in step for step in steps)

    again = filing_search_tool(lambda: FilingLibrary(sec, index, "AAPL"), {}, [])
    await search(again, "tariffs")
    assert len(sec.read_rows) == 3


async def test_chat_search_reports_a_missing_year_and_an_outage():
    problems = []
    sec = FakeSec(broken=["a-2025"])
    tool = filing_search_tool(lambda: FilingLibrary(sec, KeywordIndex(), "AAPL"), {}, problems)
    assert "tariffs" in (await search(tool, "tariffs")).content
    assert problems == ["The 10-K filed 2025-11-01 is missing: Provider unavailable"]

    def unavailable():
        raise DataUnavailable("Pinecone refused the key. Check PINECONE_API_KEY.")

    problems = []
    tool = filing_search_tool(unavailable, {}, problems)
    await search(tool, "tariffs")
    result = await search(tool, "costs")
    assert "unavailable" in result.content
    assert len(problems) == 1


def test_search_text_is_short_and_has_no_email():
    sent = []
    index = SimpleNamespace(search=lambda ticker, query, **_: sent.append(query) or [])
    library = FilingLibrary(FakeSec(), index, "AAPL")
    library.search("tariffs me@example.com " + "word " * 100)
    assert "@" not in sent[0]
    assert len(sent[0]) <= 200
    library.search("me@example.com")
    assert len(sent) == 1


def test_another_companys_passage_is_refused():
    index = SimpleNamespace(search=lambda *_, **__: [passage("x", ticker="COST")])
    with pytest.raises(ValueError, match="another company"):
        FilingLibrary(FakeSec(), index, "AAPL").search("x")


def test_chat_cannot_read_personal_files():
    assert (NO_PERSONAL_FILES.operations, NO_PERSONAL_FILES.mode) == (["read"], "deny")
    assert NO_PERSONAL_FILES.paths == ["/memories/**"]


def test_answers_show_linked_sources_and_reject_unknown_ones():
    source = {"label": "10-K for fiscal 2026 · Risk Factors", "url": "https://www.sec.gov/a"}
    message = ToolMessage("text", name="search_filings", tool_call_id="1", artifact={"f:1": source})
    other = ToolMessage("text", name="read_file", tool_call_id="2", artifact={"f:2": source})
    report = SimpleNamespace(
        sources=[SimpleNamespace(id="r", label="Revenue", url="demo://synthetic")]
    )
    sources = known_sources(report, [message, other])
    assert sources.keys() == {"r", "f:1"}

    finding = {"text": "Costs rose $5 to $9.", "kind": "source_fact", "source_ids": ["f:1", "r"]}
    text = format_answer(AnalystNotes(findings=[finding]), sources, ["One year is missing."])
    assert "[10-K for fiscal 2026 · Risk Factors](https://www.sec.gov/a); Revenue" in text
    assert r"\$5 to \$9" in text
    assert "Limit: One year is missing." in text
    with pytest.raises(ValueError, match="unverified citation"):
        format_answer(AnalystNotes(findings=[finding | {"source_ids": ["f:2"]}]), sources, [])


def test_older_annual_reports_come_from_the_right_sec_lists():
    def table(*rows):
        return {
            "form": [form for form, _ in rows],
            "filingDate": [filed for _, filed in rows],
            "accessionNumber": [f"{form}-{filed}" for form, filed in rows],
            "primaryDocument": ["a.htm" for _ in rows],
        }

    pages = {
        "new.json": table(("10-Q", "2025-11-01")),
        "y1.json": table(("10-K", "2025-02-14"), ("424B2", "2025-02-14")),
        "y2.json": table(("10-K", "2024-02-16")),
    }
    spans = {
        "new.json": ("2025-06-01", "2025-12-18"),
        "y1.json": ("2025-02-01", "2025-03-01"),
        "y2.json": ("2024-02-01", "2024-03-01"),
        "old.json": ("2010-01-01", "2012-01-01"),
    }
    opened = []

    class Http:
        def get(self, url, ttl=None):
            name = url.rsplit("/", 1)[1]
            if name.startswith("CIK"):
                files = [{"name": n, "filingFrom": a, "filingTo": b} for n, (a, b) in spans.items()]
                recent = table(("10-K", "2026-02-13"), ("10-Q", "2026-05-01"))
                return {"filings": {"recent": recent, "files": files}}
            opened.append(name)
            return pages[name]

    client = SecClient(Http(), "Test test@example.com")
    company = Company(ticker="JPM", name="Bank", cik="0000019617")
    rows = client.reports(company, "10-K", 3)
    assert [row["filed"] for row in rows] == ["2026-02-13", "2025-02-14", "2024-02-16"]
    assert opened == ["y1.json", "y2.json"]
    assert [row["filed"] for row in client.reports(company)] == ["2026-02-13"]


class ScriptedChatModel(BaseChatModel):
    """Tries to read the watchlist, searches the filing, then cites what it found."""

    seen: list = []

    @property
    def _llm_type(self):
        return "scripted-chat-test"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        results = [m for m in messages if isinstance(m, ToolMessage)]
        self.seen[:] = results
        calls = [
            ("read_file", {"file_path": "/memories/profile.json"}),
            ("search_filings", {"query": "tariffs", "fiscal_year": 2026}),
            (
                "AnalystNotes",
                {
                    "findings": [
                        {
                            "text": "Tariffs raised costs in fiscal 2026.",
                            "kind": "source_fact",
                            "source_ids": ["filing:AAPL:a-2026:Full filing:1"],
                        }
                    ],
                    "limitations": [],
                },
            ),
        ]
        name, args = calls[len(results)]
        call = {"name": name, "args": args, "id": f"call-{len(results)}"}
        message = AIMessage(content="", tool_calls=[call])
        return ChatResult(generations=[ChatGeneration(message=message)])


async def test_chat_answer_cites_the_filing_and_never_sees_the_watchlist(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="live").prepare()
    memory = MemoryManager(tmp_path)
    memory.sync_store()
    model = ScriptedChatModel()
    chosen = []
    monkeypatch.setattr(chat, "make_model", lambda *_, **options: chosen.append(options) or model)
    monkeypatch.setattr(chat, "make_index", lambda _: KeywordIndex())
    monkeypatch.setattr(chat, "FinanceService", lambda _: SimpleNamespace(sec=FakeSec()))
    report = ResearchReport(
        run_id=str(uuid.uuid4()),
        request=ResearchRequest(ticker="AAPL"),
        company=FakeSec().company("AAPL"),
        demo=False,
        executive_summary="Saved",
    )
    built = []
    real_create = chat.create_deep_agent
    monkeypatch.setattr(
        chat, "create_deep_agent", lambda **options: built.append(options) or real_create(**options)
    )
    text = await chat.answer(settings, report, "Did tariffs matter?")
    assert any(isinstance(m, SpecialistCalls) for m in built[0]["middleware"])
    assert "Sources: [10-K for fiscal 2026 · Full filing](https://x)" in text
    assert "denied" in model.seen[0].content.lower()
    assert "watchlist" not in model.seen[0].content
    assert chosen == [{"timeout": 30, "retries": 2, "model": ""}]


@pytest.mark.parametrize(
    ("chat_model", "used"), [("", "gpt-5.5"), (" gpt-4.1-mini ", "gpt-4.1-mini")]
)
def test_chat_can_use_its_own_model(chat_model, used):
    from unittest.mock import patch

    from finsight.agents.models import make_model

    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        llm_model="gpt-5.5",
        chat_model=chat_model,
        openai_api_key="fake",
    )
    with patch("langchain_openai.ChatOpenAI") as model:
        make_model(settings, timeout=30, retries=2, model=settings.chat_model)
    options = model.call_args.kwargs
    assert (options["model"], options["timeout"], options["max_retries"]) == (used, 30, 2)
