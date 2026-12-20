"""Keep one company's recent 10-Ks, latest 10-Q and annual-report letters searchable."""

import re
from typing import Literal

from finsight.data.annual_report import letter_passages
from finsight.data.filing_text import make_passages
from finsight.data.http import DataUnavailable
from finsight.data.sec_client import SecClient
from finsight.models.schemas import Passage
from finsight.search.index import FilingIndex

YEARS = 3
LETTERS = 2  # Annual reports to shareholders (ARS), for the management letter.
QUERY_CHARS = 200
FORMS = {"10-K": "10-K", "10-Q": "10-Q", "annual report": "ARS"}
Document = Literal["10-K", "10-Q", "annual report"]


class FilingLibrary:
    """Search for a single company. The company is fixed here, so the AI cannot change it."""

    def __init__(self, sec: SecClient, index: FilingIndex, ticker: str):
        self.sec = sec
        self.index = index
        self.company = sec.company(ticker)
        self.recent: list[dict] = []
        self.quarter: dict | None = None  # The latest 10-Q, if newer than the latest 10-K.
        self.reports: list[dict] = []
        self.notes: dict[str, str] = {}  # Annual reports with nothing to search, and why.

    def missing(self) -> list[dict]:
        """Current filings that still need to be stored: 10-Ks, the 10-Q, annual reports."""
        self.recent = self.sec.reports(self.company, "10-K", YEARS)
        try:
            quarter = self.sec.reports(self.company, "10-Q", 1)[0]
        except DataUnavailable:
            quarter = None
        # Right after a 10-K, the latest 10-Q covers a quarter the 10-K already includes.
        newer = quarter and quarter["filed"] > self.recent[0]["filed"]
        self.quarter = quarter if newer else None
        try:
            self.reports = self.sec.reports(self.company, "ARS", LETTERS)
        except DataUnavailable:
            self.reports = []  # Some companies, such as Apple, send no separate report.
        return [
            row
            for row in self.current()
            if not self.index.has(self.company.ticker, row["accession"])
        ]

    def current(self) -> list[dict]:
        return self.recent + ([self.quarter] if self.quarter else []) + self.reports

    def coverage(self) -> str:
        """What the search covers, so "latest" can be read correctly."""
        periods = [f"fiscal year ending {row['period'] or 'unknown'}" for row in self.recent]
        text = "Searchable 10-Ks, newest first: " + "; ".join(periods) + "."
        if self.quarter:
            text += (
                f" Latest 10-Q: quarter ending {self.quarter['period'] or 'unknown'}, filed "
                f"{self.quarter['filed']}."
            )
        else:
            text += " No 10-Q was filed after the latest 10-K."
        if not self.reports:
            return text + " The company sends no separate annual report to shareholders."
        reports = []
        for row in self.reports:
            tenk = self._tenk(row)
            year = (
                f", for the fiscal year ending {tenk['period']}" if tenk and tenk["period"] else ""
            )
            note = f" ({self.notes[row['accession']]})" if row["accession"] in self.notes else ""
            reports.append(f"filed {row['filed']}{year}{note}")
        return (
            f"{text} Annual reports with the management letter, newest first: {'; '.join(reports)}."
        )

    def letters(self) -> list[dict]:
        """Annual reports whose management letter can be searched."""
        return [row for row in self.reports if row["accession"] not in self.notes]

    def _tenk(self, report: dict) -> dict | None:
        """The 10-K an annual report goes with: the latest one filed before it."""
        return next((row for row in self.recent if row["filed"] <= report["filed"]), None)

    def add(self, row: dict) -> None:
        if row["form"] != "ARS":
            period = row.get("period") or None
            passages = make_passages(*self.sec.read(self.company, row))
            self.index.store(
                [Passage.model_validate(p.model_dump() | {"period": period}) for p in passages]
            )
            return
        result = self.sec.letter(self.company, row, self._tenk(row))
        if "problem" in result:
            self.notes[row["accession"]] = "could not be read"
            raise DataUnavailable(f"the PDF could not be read because {result['problem']}")
        if not result["parts"]:
            self.notes[row["accession"]] = "only repeats the 10-K, nothing to search"
            return
        passages = letter_passages(row, self.company.ticker, result["fiscal_year"], result["parts"])
        self.index.store(passages)

    def search(
        self, query: str, fiscal_year: int | None = None, document: Document | None = None
    ) -> list[Passage]:
        # The search text leaves this computer: keep it short and without email addresses.
        query = " ".join(re.sub(r"\S+@\S+", " ", query).split())[:QUERY_CHARS]
        if not query:
            return []
        current = [row["accession"] for row in self.current()]
        found = self.index.search(
            self.company.ticker,
            query,
            fiscal_year=fiscal_year,
            form=FORMS[document] if document else None,
            accessions=current or None,  # Unknown before missing() runs.
        )
        if any(passage.ticker != self.company.ticker for passage in found):
            raise ValueError("Search returned another company's filing.")
        if document and fiscal_year is None and found:
            # A chosen document without a year means the newest one: letters repeat themes
            # each year, and a search falling back to the 10-K should not pick an old one.
            newest = max(passage.fiscal_year or 0 for passage in found)
            found = [passage for passage in found if (passage.fiscal_year or 0) == newest]
        return found


def describe(passage: Passage) -> str:
    if passage.form == "10-Q" and passage.period:
        return f"10-Q for the quarter ending {passage.period} · {passage.section}"
    name = "Annual report" if passage.form == "ARS" else passage.form
    year = f"for fiscal {passage.fiscal_year}" if passage.fiscal_year else f"filed {passage.filed}"
    return f"{name} {year} · {passage.section}"
