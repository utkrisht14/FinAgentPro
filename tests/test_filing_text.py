from datetime import date

from finsight.data.filing_text import (
    html_to_text,
    make_passages,
    section_warnings,
    split_passages,
    split_sections,
)
from finsight.data.sec_client import SecClient
from finsight.models.schemas import Company, Filing

BODY = "The company sells software to many customers around the world. " * 12

TEN_K = f"""<html><body><ix:header>hidden data</ix:header>
<table><tr><td>Item 1.</td><td>Business</td><td>3</td></tr>
<tr><td>Item 1A.</td><td>Risk Factors</td><td>9</td></tr>
<tr><td>Item 3.</td><td>Legal Proceedings</td><td>20</td></tr>
<tr><td>Item 7.</td><td>Management’s Discussion and Analysis</td><td>30</td></tr>
<tr><td>Item 7A.</td><td>Quantitative and Qualitative Disclosures</td><td>40</td></tr></table>
<p><b>ITEM 1. B</b><span>USINESS</span></p><p>About us: {BODY}</p>
<div>4</div><div>PART I</div><div>Item 1</div><p>More business: {BODY}</p>
<p>Item&#160;1A.</p><p>Risk Factors</p><p>Main risk: {BODY}</p>
<p>Item 7. Management’s Discussion and Analysis of this Form 10-K has more.</p>
<p>Second risk: {BODY}</p>
<p>Item 3. Legal Proceedings</p><p>See Note 12 for our legal matters and claims.</p>
<p>Item 7. Management’s Discussion and Analysis</p><p>Revenue grew. {BODY}{BODY}</p>
<table><tr><td>Sales</td><td>$</td><td>245</td><td></td><td>12</td><td>%</td></tr>
<tr><td>•</td><td>Cloud growth</td></tr></table>
<p>Item 7A. Quantitative and Qualitative Disclosures</p><p>Rates matter to us. {BODY}</p>
</body></html>"""


def test_sections_skip_contents_page_headers_and_mentions():
    sections = split_sections(html_to_text(TEN_K), "10-K")
    assert list(sections) == [
        "Business",
        "Risk Factors",
        "Legal Proceedings",
        "MD&A",
        "Market Risk",
    ]
    assert sections["Business"].startswith("About us")
    assert "More business" in sections["Business"]
    assert "PART I" not in sections["Business"]
    assert "Second risk" in sections["Risk Factors"]
    assert sections["Legal Proceedings"] == "See Note 12 for our legal matters and claims."
    assert section_warnings(sections, "10-K") == []


def test_tables_keep_one_row_per_line():
    text = html_to_text(TEN_K)
    assert "Sales | $245 | 12%" in text.split("\n")
    assert "• Cloud growth" in text.split("\n")
    assert "hidden data" not in text


def test_quarterly_items_with_the_same_number_are_told_apart():
    text = "\n".join(
        [
            "Item 1. Financial Statements",
            BODY,
            "Item 2. Management's Discussion and Analysis",
            f"Sales rose. {BODY}",
            "Item 1. Legal Proceedings",
            f"No cases. {BODY}",
            "Item 2. Unregistered Sales of Equity Securities",
            f"Bought shares. {BODY}",
        ]
    )
    sections = split_sections(text, "10-Q")
    assert list(sections) == [
        "Financial Statements",
        "MD&A",
        "Legal Proceedings",
        "Share Repurchases",
    ]
    assert "Risk Factors" in section_warnings(sections, "10-Q")[0]


def filing(**changes):
    values = dict(
        ticker="MSFT",
        form="10-K",
        filed=date(2026, 7, 30),
        accession="1-2-3",
        url="https://www.sec.gov/x",
        fiscal_year=2026,
    )
    return Filing(**(values | changes))


def test_unrecognised_layout_is_kept_as_the_full_filing():
    # Only the contents list uses item headings; the text itself does not.
    text = "\n".join(
        [
            "Item 1. Business | 3",
            "Item 7. Management's Discussion",
            "Pages 4-20 and 30-41 hold this.",
        ]
        + ["Item 16. Form 10-K Summary", "Page 90", "OUR BUSINESS", *[BODY] * 10]
    )
    assert split_sections(text, "10-K") == {}
    passages = make_passages(filing(), text)
    assert {p.section for p in passages} == {"Full filing"}
    assert "OUR BUSINESS" in "".join(p.text for p in passages)


def test_mda_that_only_points_elsewhere_is_reported():
    sections = {
        "Business": BODY,
        "Risk Factors": BODY,
        "MD&A": "See pages 40-90 of the annual report.",
        "Market Risk": "See page 91.",
        "Legal Proceedings": "See Note 30.",
    }
    assert "MD&A only points" in section_warnings(sections, "10-K")[0]


def test_passages_are_short_complete_and_citable():
    passages = make_passages(filing(), html_to_text(TEN_K))
    assert all(len(p.text) <= 2400 for p in passages)
    assert len({p.id for p in passages}) == len(passages)
    first = passages[0]
    assert first.id == "filing:MSFT:1-2-3:Business:1"
    assert (first.ticker, first.fiscal_year, first.form) == ("MSFT", 2026, "10-K")
    assert first.url == "https://www.sec.gov/x"


def test_passage_split_keeps_headings_and_table_columns():
    paragraph = ("Sentence one is here. " * 8).strip()
    parts = split_passages("\n".join([paragraph, paragraph, "New heading", paragraph]), 400)
    assert parts[0].endswith("here.")
    assert any(p.startswith("New heading\n") for p in parts)

    rows = ["Segment | 2026 | 2025", *[f"Region {i} | {i}00 | {i}50" for i in range(40)]]
    tables = split_passages("\n".join(rows), 300)
    assert len(tables) > 2
    assert all(t.startswith("Segment | 2026 | 2025") for t in tables)
    assert all(any(row in t for t in tables) for row in rows)


def test_overlong_text_is_split_without_losing_words():
    text = "word " * 2000
    parts = split_passages(text, 400)
    assert all(len(p) <= 400 for p in parts)
    assert " ".join(parts).split() == text.split()


def test_filing_reads_sections_and_the_companys_fiscal_year():
    html = TEN_K.replace(
        "<html>",
        '<html><ix:nonNumeric name="dei:DocumentFiscalYearFocus" id="a"><span>2026</span></ix:nonNumeric>',
    )

    class Http:
        def get(self, url, text=False, ttl=None):
            if text:
                return html
            recent = {
                "form": ["10-K"],
                "accessionNumber": ["1-2-3"],
                "primaryDocument": ["a.htm"],
                "filingDate": ["2026-07-30"],
            }
            return {"filings": {"recent": recent}}

    client = SecClient(Http(), "Test test@example.com")
    result, text = client.filing(Company(ticker="MSFT", name="Test", cik="0000789019"))
    assert result.fiscal_year == 2026
    assert list(result.sections) == [
        "Business",
        "Risk Factors",
        "MD&A",
        "Market Risk",
        "Legal Proceedings",
    ]
    assert result.warnings == []
    assert "Cloud growth" in text
