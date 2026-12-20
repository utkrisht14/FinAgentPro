import re
from datetime import date, timedelta

from finsight.data.annual_report import LARGEST_PDF, letter, pdf_pages
from finsight.data.cache import cache_key
from finsight.data.filing_text import (
    KEY_SECTIONS,
    html_to_text,
    section_warnings,
    split_sections,
)
from finsight.data.http import CachedHttp, DataUnavailable
from finsight.models.schemas import Company, Filing

DIRECTORY_URL = "https://www.sec.gov/files/company_tickers.json"
# The company's own fiscal year, which can differ from the year it ends in.
FISCAL_YEAR = re.compile(r'name="dei:DocumentFiscalYearFocus"[^>]*>(?:\s*<[^>]+>)*\s*(\d{4})')


class SecClient:
    def __init__(self, http: CachedHttp, user_agent: str):
        if "@" not in user_agent:
            raise DataUnavailable(
                "Set SEC_USER_AGENT to your application name and contact email in .env."
            )
        self.http = http

    def directory(self) -> dict:
        """Every company name and ticker the SEC lists."""
        return self.http.get(DIRECTORY_URL)

    def company(self, ticker: str) -> Company:
        ticker = Company.valid_ticker(ticker)
        mapping = self.directory()
        row = next((v for v in mapping.values() if v["ticker"].upper() == ticker), None)
        if row is None:
            raise DataUnavailable(f"Ticker {ticker} was not found in the SEC company directory.")
        cik = str(row["cik_str"]).zfill(10)
        metadata = self.http.get(f"https://data.sec.gov/submissions/CIK{cik}.json", ttl=3600)
        return Company(
            ticker=ticker,
            name=metadata.get("name", row["title"]),
            cik=cik,
            industry=metadata.get("sicDescription"),
            fiscal_year_end=metadata.get("fiscalYearEnd"),
        )

    def facts(self, company: Company) -> dict:
        return self.http.get(
            f"https://data.sec.gov/api/xbrl/companyfacts/CIK{company.cik}.json", ttl=3600
        )

    def filings(self, company: Company) -> list[dict]:
        """Recent 10-Ks and 10-Qs."""
        return self._rows(company, self._submissions(company).get("recent", {}))

    def _submissions(self, company: Company) -> dict:
        url = f"https://data.sec.gov/submissions/CIK{company.cik}.json"
        return self.http.get(url, ttl=3600).get("filings", {})

    @staticmethod
    def _rows(company: Company, table: dict, forms=("10-K", "10-Q")) -> list[dict]:
        rows = []
        for i, form in enumerate(table.get("form", [])):
            if form in forms:
                accession = table["accessionNumber"][i]
                document = table["primaryDocument"][i]
                rows.append(
                    {
                        "form": form,
                        "filed": table["filingDate"][i],
                        "accession": accession,
                        "period": table.get("reportDate", [""] * (i + 1))[i],
                        "url": f"https://www.sec.gov/Archives/edgar/data/{int(company.cik)}/"
                        f"{accession.replace('-', '')}/{document}",
                    }
                )
        return rows

    def reports(self, company: Company, form: str = "10-K", count: int = 1) -> list[dict]:
        """The latest filings of one form, newest first."""
        submissions = self._submissions(company)
        rows = self._rows(company, submissions.get("recent", {}), (form,))
        if not rows:
            raise DataUnavailable(
                f"The SEC lists no recent {form} for {company.ticker}. "
                "This can happen after a company changes its registration."
            )
        rows.sort(key=lambda r: r["filed"], reverse=True)
        if form == "10-K" and len(rows) < count:
            # Banks file so much that last year's 10-K is in an older list. There can be dozens,
            # so open only the lists around the date when a 10-K is due.
            newest = date.fromisoformat(rows[0]["filed"])
            due = [newest - timedelta(days=365 * year) for year in range(1, count)]
            for older in submissions.get("files", []):
                first = date.fromisoformat(older["filingFrom"]) - timedelta(days=15)
                last = date.fromisoformat(older["filingTo"]) + timedelta(days=15)
                if any(first <= day <= last for day in due):
                    table = self.http.get(f"https://data.sec.gov/submissions/{older['name']}")
                    rows += self._rows(company, table, (form,))
            rows.sort(key=lambda r: r["filed"], reverse=True)
        return rows[:count]

    def filing(self, company: Company, form: str = "10-K") -> tuple[Filing, str]:
        return self.read(company, self.reports(company, form)[0])

    def read(self, company: Company, row: dict) -> tuple[Filing, str]:
        """Download one filing listed by reports()."""
        form = row["form"]
        row = {key: value for key, value in row.items() if key != "period"}
        html = self.http.get(row["url"], text=True, ttl=30 * 86400)
        text = html_to_text(html)
        found = split_sections(text, form)
        sections = {name: found[name] for name in KEY_SECTIONS[form] if name in found}
        warnings = section_warnings(sections, form)
        year = FISCAL_YEAR.search(html)
        filing = Filing(
            ticker=company.ticker,
            **row,
            fiscal_year=int(year[1]) if year else None,
            sections=sections,
            warnings=warnings,
        )
        return filing, text

    def letter(self, company: Company, row: dict, tenk: dict | None) -> dict:
        """What an annual report (ARS) adds to its 10-K.

        Returns {"parts": [...], "fiscal_year": ...}, or {"problem": "..."} if the PDF is unreadable.

        The result is kept for 30 days, a failure too, so a PDF is downloaded only once.
        """

        def read():
            # A failed download or 10-K is not kept: it may work next time.
            data = self.http.download(row["url"])
            if len(data) > LARGEST_PDF:
                return {"problem": f"it is larger than {LARGEST_PDF // 1_000_000} MB"}
            filing, known = self.read(company, tenk) if tenk else (None, "")
            try:
                parts = letter(pdf_pages(data), known)
                return {"parts": parts, "fiscal_year": filing and filing.fiscal_year}
            except DataUnavailable as exc:
                return {"problem": str(exc)}

        return self.http.cache.remember(cache_key(f"letter:v3:{row['url']}"), read, 30 * 86400)
