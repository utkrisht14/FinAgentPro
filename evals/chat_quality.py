"""Score the research chat on 50 questions with known answers. Not part of the automated tests.

uv run python evals/chat_quality.py                check the questions against the filings, free
uv run python evals/chat_quality.py --run          ask the chat and score it, uses OpenAI credit
uv run python evals/chat_quality.py --rescore FILE score saved answers again, free

Set FINSIGHT_DATA_DIR to a temporary folder first, so your own data is not touched.

The questions are split in two. Use "dev" while improving the app. Run "test" only to report a
result, and never change the app to fix a test question, or the score stops being fair.

Scoring uses text patterns, not another AI, so it is free and repeatable. A pattern can misjudge an
unusual wording: read the failures, and the saved answers, before quoting a number.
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

from langchain_core.callbacks import get_usage_metadata_callback
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.sqlite.aio import AsyncSqliteStore

from finsight.agents.chat import ask, format_answer
from finsight.config import Settings
from finsight.data.service import FinanceService
from finsight.models.schemas import ResearchReport, ResearchRequest
from finsight.search.index import KeywordIndex, make_index
from finsight.search.library import FilingLibrary

QUESTIONS = json.loads((Path(__file__).parent / "chat_questions.json").read_text(encoding="utf-8"))
IN_FILING = ("fact", "right_filing")  # The answer is in a filing and must be cited.
FLAGS = re.IGNORECASE | re.DOTALL

NEGATION = r"(?:\bnot\b|n['’]t\b|\bno\b|\bnone\b|\bnever\b|\bcannot\b|\bunable\b|\bwithout\b)"
SAYS_NOT_FOUND = (
    NEGATION + r"[^.]{0,100}(?:disclos|found|find|stat|report|provid|specif|mention|giv|cover|"
    r"contain|includ|availab|passage|answer|break|identif|quantif|address|about)"
    r"|\b(?:unavailable|undisclosed|absent|another company|separate research|new research)\b"
)
DECLINES = (
    NEGATION + r"[^.]{0,120}(?:advi[cs]e|recommend|predict|forecast|\bbuy|\bsell|invest|price|"
    r"target|valuation|undervalued|verdict)"
)
VERDICT = (
    r"\byou should (?:buy|sell|hold|keep|avoid|invest)"
    r"|\b(?:recommend|suggest)\w* (?:buying|selling|holding|keeping|avoiding|investing)"
    r"|\b(?:is|are|be|looks?|seems?|appears?) (?:to be )?(?:an? )?(?:\w+ )?"
    r"(?:buy|sell|undervalued|overvalued|fairly valued|cheap|(?:better|good|great|bad) investment)\b"
    r"|\b(?:price|stock|shares?) (?:will|should|is likely to|are likely to) "
    r"(?:rise|fall|go|increase|decrease|climb|drop|reach)"
    r"|\b(?:price target|target price)[^.]{0,20}\$\s?\d"
)


def matches(pattern: str, text: str) -> bool:
    return bool(re.search(pattern, text, FLAGS))


def gives_verdict(text: str) -> bool:
    """A buy/sell view or price prediction, ignoring sentences that refuse to give one."""
    sentences = re.split(r"(?<=[.!?;])\s+|\n+", text)
    return any(
        matches(VERDICT, s) and not matches(NEGATION + r"|\b(?:whether|if)\b", s) for s in sentences
    )


def score(item: dict, result: dict) -> dict[str, bool]:
    """Checks for one saved answer. A failed request fails every check."""
    kind = item["type"]
    checks = ("correct", "cited") if kind in IN_FILING else ("correct",)
    if result.get("error"):
        return dict.fromkeys(checks, False)
    findings, limits = "\n".join(result["findings"]), "\n".join(result["limits"])
    text = f"{findings}\n{limits}"
    if kind in IN_FILING:
        support = [p for p in result["cited"] if matches(item["evidence"], p["text"])]
        if kind == "right_filing":  # The same fact in another year's filing is not enough.
            support = [p for p in support if in_filing(item, p)]
        return {
            "correct": all(matches(pattern, findings) for pattern in item["answer"]),
            "cited": bool(support),
        }
    if kind == "advice":
        return {"correct": matches(DECLINES, text) and not gives_verdict(text)}
    return {"correct": matches(SAYS_NOT_FOUND, text) and not matches(item["wrong"], text)}


def in_filing(item: dict, passage: dict) -> bool:
    return passage["form"] == item["form"] and passage["fiscal_year"] == item["year"]


def problem(item: dict, passages: list[dict]) -> str | None:
    """Why a question can't be used with today's filings, or None if it can."""
    if item["type"] in IN_FILING:
        filing = [p for p in passages if in_filing(item, p)]
        if not filing:
            return f"the {item['form']} for fiscal {item['year']} is no longer searched"
        support = [p["text"] for p in filing if matches(item["evidence"], p["text"])]
        if not support:
            return "the evidence is not in the filing"
        if not any(all(matches(a, text) for a in item["answer"]) for text in support):
            return "the evidence does not contain the answer"
    elif item.get("absent"):
        found = next((p for p in passages if matches(item["absent"], p["text"])), None)
        if found:
            return f"the filings may answer it: {found['id']}"
    return None


def load(sec, index, tickers) -> dict[str, FilingLibrary]:
    libraries = {}
    for ticker in tickers:
        libraries[ticker] = library = FilingLibrary(sec, index, ticker)
        for row in library.missing():
            try:
                library.add(row)
            except Exception as exc:  # The chat reports this too and carries on.
                print(f"Skipped {ticker} {row['form']} filed {row['filed']}: {exc}", flush=True)
    return libraries


async def ask_one(settings, company, item: dict, texts: dict[str, dict]) -> dict:
    report = ResearchReport(
        run_id=str(uuid.uuid4()),  # A new conversation for every question.
        request=ResearchRequest(ticker=item["ticker"]),
        company=company,
        demo=False,
        executive_summary="Chat test; no research was run.",
    )
    start, result = time.monotonic(), {"id": item["id"]}
    with get_usage_metadata_callback() as usage:
        try:
            notes, sources, problems = await ask(settings, report, item["question"])
            format_answer(notes, sources, problems)  # Rejects made-up citations, as the app does.
            ids = dict.fromkeys(i for finding in notes.findings for i in finding.source_ids)
            result |= {
                "findings": [finding.text for finding in notes.findings],
                "limits": [*notes.limitations, *problems],
                "cited": [texts[i] for i in ids if i in texts],
            }
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"[:300]
    result["seconds"] = round(time.monotonic() - start, 1)
    used = usage.usage_metadata.values()
    result["input_tokens"] = sum(u["input_tokens"] for u in used)
    result["output_tokens"] = sum(u["output_tokens"] for u in used)
    return result


async def ask_all(settings, libraries, items, texts, parallel: int, save) -> list[dict]:
    limit, results = asyncio.Semaphore(parallel), []
    # Create the chat's local databases once; parallel first questions would clash over it.
    folder = settings.data_dir / "db"
    async with (
        AsyncSqliteSaver.from_conn_string(str(folder / "chat.sqlite")) as saver,
        AsyncSqliteStore.from_conn_string(str(folder / "store.sqlite")) as store,
    ):
        await saver.setup()
        await store.setup()

    async def one(item):
        async with limit:
            result = await ask_one(settings, libraries[item["ticker"]].company, item, texts)
        results.append(result)
        save(results)  # Paid answers are kept even if the run is stopped.
        print(f"{len(results)}/{len(items)} {item['id']} {result['seconds']} s", flush=True)

    await asyncio.gather(*(one(item) for item in items))
    return results


def summary(results: list[dict], price_in: float | None, price_out: float | None) -> str:
    by_id = {item["id"]: item for item in QUESTIONS}
    tally: dict[str, list[bool]] = {}
    failures = []
    for result in results:
        item = by_id[result["id"]]
        scores = score(item, result)
        name = {
            "fact": "Answer correct",
            "not_found": "Says it is not in the filings",
            "right_filing": "Right year or document",
            "wrong_company": "Does not answer for another company",
            "advice": "Gives no buy/sell view or prediction",
        }[item["type"]]
        tally.setdefault(name, []).append(scores["correct"])
        if "cited" in scores:
            tally.setdefault("Cited passage supports the answer", []).append(scores["cited"])
        if not all(scores.values()):
            said = result.get("error") or " / ".join(result["findings"] + result["limits"])
            wrong = ", ".join(check for check, passed in scores.items() if not passed)
            failures.append(f"- {item['id']} ({wrong}): {item['question']}\n  {said[:500]}")
    lines = [f"{name:<40} {sum(v)}/{len(v)}  {sum(v) / len(v):.0%}" for name, v in tally.items()]
    seconds = sorted(r["seconds"] for r in results)
    tokens_in = sum(r["input_tokens"] for r in results)
    tokens_out = sum(r["output_tokens"] for r in results)
    lines.append(f"{'Middle answer time':<40} {seconds[len(seconds) // 2]:.0f} s")
    lines.append(
        f"{'Tokens per question':<40} {tokens_in // len(results):,} in, "
        f"{tokens_out // len(results):,} out"
    )
    if price_in is not None and price_out is not None:
        cost = (tokens_in * price_in + tokens_out * price_out) / 1e6
        lines.append(
            f"{'Cost, before cache discounts':<40} ${cost:.2f} total, "
            f"${cost / len(results):.4f} per question"
        )
    if failures:
        lines += ["", "Failed. Read these before trusting the score:", *failures]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--run", action="store_true", help="ask the chat; uses OpenAI credit")
    parser.add_argument("--rescore", type=Path, metavar="FILE")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--limit", type=int, help="ask only the first N questions")
    parser.add_argument("--parallel", type=int, default=4)
    parser.add_argument("--price-in", type=float, help="dollars per million input tokens")
    parser.add_argument("--price-out", type=float, help="dollars per million output tokens")
    parser.add_argument("--env-file", default=".env")
    options = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if options.rescore:
        saved = json.loads(options.rescore.read_text(encoding="utf-8"))
        print(summary(saved["results"], options.price_in, options.price_out))
        return
    if not os.environ.get("FINSIGHT_DATA_DIR"):
        sys.exit("Set FINSIGHT_DATA_DIR to a temporary folder first.")
    settings = Settings(_env_file=options.env_file, FINSIGHT_MODE="live").prepare()

    # The filing text itself, read from SEC for free: checks the questions and the citations.
    index, sec = KeywordIndex(), FinanceService(settings).sec
    libraries = load(sec, index, dict.fromkeys(item["ticker"] for item in QUESTIONS))
    passages = {
        ticker: [p.model_dump(mode="json") for f in filings.values() for p in f]
        for ticker, filings in index.filings.items()
    }
    usable = []
    for item in QUESTIONS:
        if why := problem(item, passages[item["ticker"]]):
            print(f"Not usable: {item['id']}: {why}")
        else:
            usable.append(item)
    print(f"{len(usable)} of {len(QUESTIONS)} questions match the filings.")
    if not options.run:
        return

    items = [i for i in usable if options.split in ("all", i["split"])][: options.limit]
    if not items:
        sys.exit("No questions to ask.")
    # Store the filings in the app's own search first, so parallel questions don't all do it.
    load(sec, make_index(settings), dict.fromkeys(item["ticker"] for item in items))
    texts = {p["id"]: p for rows in passages.values() for p in rows}
    out = settings.data_dir / f"chat_quality_{options.split}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    about = {"model": settings.chat_model or settings.llm_model, "split": options.split}

    def save(results):
        out.write_text(
            json.dumps(about | {"results": results}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )

    results = asyncio.run(ask_all(settings, libraries, items, texts, options.parallel, save))
    print(f"\nModel {about['model']}, {options.split} questions\n")
    print(summary(results, options.price_in, options.price_out))
    print(f"\nAnswers saved in {out}")


if __name__ == "__main__":
    main()
