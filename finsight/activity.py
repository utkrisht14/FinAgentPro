"""Plain wording for research steps. Stored names stay technical, so saved reports read well too."""

LABELS = {
    "Research Manager": "Planning the research",
    "get_fundamentals": "Searching for financial figures",
    "get_market_analysis": "Checking share price and valuation",
    "get_filing_evidence": "Reading the latest SEC filing",
    "get_filing_changes": "Comparing with last year's 10-K",
    "delegation": "Giving the AI specialists their tasks",
    "fundamental-analyst": "Analysing the financials",
    "market-analyst": "Analysing market performance",
    "filing-risk-analyst": "Analysing risks in the filing",
    "synthesis-analyst": "Combining the findings",
    "Synthesis": "Writing the report",
}
RESULTS = {
    "Evidence collection plan created": "Plan ready",
    "MCP evidence validated": "Data received and checked",
    "Deep Agent task delegation": "Finished",
    "AI interpretation unavailable": "The AI could not finish this step",
    "Deterministic demo template (no LLM)": "Demo text, no AI used",
}
STATUS = {"running": "Working", "complete": "Done", "failed": "Failed"}
ICONS = {"running": "⏳", "complete": "✅", "failed": "⚠️"}


def label(agent: str) -> str:
    return LABELS.get(agent, agent.replace("_", " ").replace("-", " ").capitalize())


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "Not recorded"
    if seconds < 1:
        return "Under 1 s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def progress_line(item: dict) -> str:
    """One Markdown line for the live progress box."""
    line = f"{ICONS.get(item['status'], '•')} **{label(item['agent'])}**"
    if item["status"] == "running":
        return line + " …"
    result = RESULTS.get(item["detail"], item["detail"])
    time = duration(item.get("seconds")).replace(" ", "\u00a0")  # Keep the time on one line.
    return f"{line} · {result} · {time}"


def activity_rows(activity: list[dict]) -> list[dict]:
    return [
        {
            "Step": label(item["agent"]),
            "Status": STATUS.get(item["status"], item["status"]),
            "Result": RESULTS.get(item["detail"], item["detail"]),
            "Time": duration(item.get("seconds")),
        }
        for item in activity
    ]
