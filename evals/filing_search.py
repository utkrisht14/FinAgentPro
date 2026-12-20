"""Check filing search with real questions. Not part of the automated tests.

uv run python evals/filing_search.py             keyword search on this computer, free
uv run python evals/filing_search.py --pinecone  Pinecone: meaning, keywords, both and reranking
uv run python evals/filing_search.py --chat      full chat answers, uses OpenAI credit

Set FINSIGHT_DATA_DIR to a temporary folder first, so your own data is not touched.
"""

import argparse
import asyncio
import json
import os
import re
import sys
import uuid
from pathlib import Path

from finsight.agents.chat import answer
from finsight.config import Settings
from finsight.data.service import FinanceService
from finsight.models.schemas import ResearchReport, ResearchRequest
from finsight.search.index import KeywordIndex, PineconeIndex, make_index
from finsight.search.library import FilingLibrary

QUESTIONS = json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))
LIMIT = 6


def rank(passages, pattern: str) -> int | None:
    """Position of the first passage holding the answer, from 1."""
    return next((i for i, p in enumerate(passages, 1) if re.search(pattern, p.text)), None)


def score(name: str, find) -> None:
    ranks = []
    for item in QUESTIONS:
        ranks.append(rank(find(item), item["answer"]))
    hits = [r for r in ranks if r and r <= LIMIT]
    print(
        f"{name:<22} found {len(hits)}/{len(ranks)}   first {ranks.count(1)}/{len(ranks)}   "
        f"average score {sum(1 / r for r in hits) / len(ranks):.2f}   ranks {ranks}"
    )


def rerank(client, item, passages):
    result = client.inference.rerank(
        "bge-reranker-v2-m3",
        item["question"],
        [{"id": str(i), "text": p.text} for i, p in enumerate(passages)],
        top_n=LIMIT,
        return_documents=False,
        parameters={"truncate": "END"},
    )
    return [passages[found.index] for found in result.data]


def load(settings, index) -> dict[str, FilingLibrary]:
    sec = FinanceService(settings).sec
    libraries = {}
    for ticker in dict.fromkeys(item["ticker"] for item in QUESTIONS):
        libraries[ticker] = library = FilingLibrary(sec, index, ticker)
        for row in library.missing():
            library.add(row)
            print(f"Stored {ticker} 10-K filed {row['filed']}", flush=True)
    return libraries


def check_search(libraries, index) -> None:
    def find(item, limit=LIMIT, engine=index):
        return engine.search(
            item["ticker"], item["question"], fiscal_year=item["year"], limit=limit
        )

    if isinstance(index, KeywordIndex):
        for item in QUESTIONS:
            filings = index.filings[item["ticker"]].values()
            year = [p for filing in filings for p in filing if p.fiscal_year == item["year"]]
            assert rank(year, item["answer"]), f"Answer not in the filing: {item['question']}"
        score("offline keywords", find)
        return
    for weight in (1.0, 0.75, 0.5, 0.25, 0.0):
        engine = PineconeIndex(index.client, meaning_weight=weight)
        score(f"meaning weight {weight}", lambda item, e=engine: find(item, engine=e))
    score("default + reranking", lambda i: rerank(index.client, i, find(i, limit=20)))


async def check_chat(settings, libraries, every: int) -> None:
    for item in QUESTIONS[::every]:
        ticker = item["ticker"]
        report = ResearchReport(
            run_id=str(uuid.uuid4()),
            request=ResearchRequest(ticker=ticker),
            company=libraries[ticker].company,
            demo=False,
            executive_summary="Search test; no research was run.",
        )
        question = f"{item['question']} Use the fiscal {item['year']} 10-K."
        print(f"\n### {ticker} {item['year']}: {item['question']}\nExpected: {item['answer']}\n")
        try:
            print(await answer(settings, report, question), flush=True)
        except Exception as exc:
            print(f"FAILED: {type(exc).__name__}: {exc}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pinecone", action="store_true")
    parser.add_argument("--chat", action="store_true")
    parser.add_argument("--every", type=int, default=1, help="chat: ask every Nth question")
    parser.add_argument("--env-file", default=".env")
    options = parser.parse_args()
    if not os.environ.get("FINSIGHT_DATA_DIR"):
        sys.exit("Set FINSIGHT_DATA_DIR to a temporary folder first.")
    sys.stdout.reconfigure(encoding="utf-8")
    settings = Settings(_env_file=options.env_file, FINSIGHT_MODE="live").prepare()
    paid = options.pinecone or options.chat
    index = make_index(settings) if paid else KeywordIndex()
    if options.pinecone and not isinstance(index, PineconeIndex):
        sys.exit("PINECONE_API_KEY is not set.")
    libraries = load(settings, index)
    if options.chat:
        asyncio.run(check_chat(settings, libraries, options.every))
    else:
        check_search(libraries, index)


if __name__ == "__main__":
    main()
