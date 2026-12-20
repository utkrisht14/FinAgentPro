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
import time
import uuid
from pathlib import Path

from finsight.agents.chat import answer
from finsight.config import Settings
from finsight.data.http import DataUnavailable
from finsight.data.service import FinanceService
from finsight.models.schemas import ResearchReport, ResearchRequest
from finsight.search.index import (
    BY_KEYWORDS,
    BY_MEANING,
    KeywordIndex,
    PineconeIndex,
    make_index,
)
from finsight.search.library import FilingLibrary

QUESTIONS = json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))
LIMIT = BY_MEANING + BY_KEYWORDS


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


def rerank(client, query: str, passages):
    result = client.inference.rerank(
        "bge-reranker-v2-m3",
        query,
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
            kind = "annual report" if row["form"] == "ARS" else row["form"]
            try:
                library.add(row)
                print(f"Stored {ticker} {kind} filed {row['filed']}", flush=True)
            except DataUnavailable as exc:  # The chat reports this too and carries on.
                print(f"Skipped {ticker} {kind} filed {row['filed']}: {exc}", flush=True)
    return libraries


def check_search(index) -> None:
    for style in ("question", "phrase"):  # As a person asks, and as the AI searches.
        print(f"\nSearching with each {style}")

        def find(item, style=style, by_meaning=BY_MEANING, by_keywords=BY_KEYWORDS):
            return index.combined(
                item["ticker"], item[style], by_meaning, by_keywords, fiscal_year=item["year"]
            )

        if isinstance(index, KeywordIndex):
            score(
                "offline keywords",
                lambda i, s=style: index.search(i["ticker"], i[s], fiscal_year=i["year"]),
            )
            continue
        score("meaning only", lambda i, f=find: f(i, by_meaning=LIMIT, by_keywords=0))
        score("keywords only", lambda i, f=find: f(i, by_meaning=0, by_keywords=LIMIT))
        score("both, as in the app", find)
        score(
            "both + reranking",
            lambda i, f=find, s=style: rerank(
                index.client, i[s], f(i, by_meaning=15, by_keywords=5)
            ),
        )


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
        question = item.get("ask") or f"{item['question']} Use the fiscal {item['year']} 10-K."
        print(f"\n### {ticker} {item['year']}: {item['question']}\nExpected: {item['answer']}\n")
        start = time.monotonic()
        try:
            text = await answer(settings, report, question)
            print(f"{text}\n\nTime: {time.monotonic() - start:.0f} s", flush=True)
        except Exception as exc:
            print(f"FAILED after {time.monotonic() - start:.0f} s: {type(exc).__name__}: {exc}")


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
        check_search(index)


if __name__ == "__main__":
    main()
