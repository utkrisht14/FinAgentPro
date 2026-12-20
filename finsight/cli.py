import argparse
import asyncio
import json
import logging
import os
import sys

from finsight.config import Settings
from finsight.errors import error_message
from finsight.logging_config import configure_logging
from finsight.memory.manager import MemoryManager
from finsight.models.schemas import ResearchRequest
from finsight.reports.generator import render_report
from finsight.runtime import run_research
from finsight.workflows.alerts import run_alerts
from finsight.workflows.comparison import create_comparison, render_comparison
from finsight.workflows.digest import render_digest, run_digest
from finsight.workflows.research import route_question


def email_check(settings) -> int:
    """Run the scheduled check; the log file covers runs that have no window."""
    if sys.stdout is None or sys.stderr is None:
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    settings.prepare()
    configure_logging(settings.data_dir / "last_check.log")
    try:
        result, code = run_alerts(settings), 0
    except Exception as exc:
        result, code = error_message(exc), 1
    logging.getLogger(__name__).log(logging.ERROR if code else logging.INFO, result)
    print(result)
    return code


def main():
    parser = argparse.ArgumentParser(description="FinSight research workspace")
    parser.add_argument("ticker", nargs="?", default="MSFT")
    parser.add_argument("--mode", choices=["demo", "live"], default=None)
    parser.add_argument("--years", type=int, default=5)
    parser.add_argument("--resume", help="Resume a persisted run ID")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--question", default="Analyse this company for long-term investment.")
    parser.add_argument("--focus", nargs="+", choices=["fundamentals", "market", "risk", "macro"])
    parser.add_argument("--compare", help="Peer ticker to compare with this research")
    parser.add_argument(
        "--digest", action="store_true", help="Check followed companies and print what changed"
    )
    parser.add_argument(
        "--email", action="store_true", help="With --digest, also email what is new (live mode)"
    )
    args = parser.parse_args()
    if args.email and not args.digest:
        parser.error("--email needs --digest")
    settings = Settings()
    if args.mode:
        settings.mode = args.mode
    if args.email:
        sys.exit(email_check(settings))
    configure_logging()
    if args.digest:
        run_digest(settings)
        print(render_digest(MemoryManager(settings.data_dir), settings.mode == "demo"))
        return
    report = run_research(
        settings,
        None
        if args.resume
        else ResearchRequest(
            ticker=args.ticker,
            years=args.years,
            question=args.question,
            focus=args.focus or route_question(args.question),
        ),
        run_id=args.resume,
    )
    if args.compare:
        comparison = asyncio.run(create_comparison(settings, report, args.compare))
        print(comparison.model_dump_json(indent=2) if args.json else render_comparison(comparison))
        return
    print(
        json.dumps(report.model_dump(mode="json"), indent=2) if args.json else render_report(report)
    )


if __name__ == "__main__":
    main()
