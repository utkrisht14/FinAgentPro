"""Turn SEC filing HTML into clean text, named sections and short passages for search."""

import re
import textwrap

from bs4 import BeautifulSoup, NavigableString

from finsight.models.schemas import Filing, Passage

PASSAGE_CHARS = 2400  # About 600 tokens.
BREAK = "\x1e"  # Marks a real line break while the HTML's own line breaks are ignored.
BLOCKS = "p div li ul ol h1 h2 h3 h4 h5 h6 hr table tr".split()

# (item number, start of its title without spaces, section name). Titles are checked because
# 10-Qs reuse numbers, and because page headers often show the item number alone.
ITEMS = {
    "10-K": [
        ("1", "business", "Business"),
        ("1", "description", "Business"),
        ("1a", "riskfactors", "Risk Factors"),
        ("1b", "unresolved", "Unresolved Staff Comments"),
        ("1c", "cyber", "Cybersecurity"),
        ("2", "propert", "Properties"),
        ("2", "description", "Properties"),
        ("3", "legal", "Legal Proceedings"),
        ("4", "mine", "Mine Safety"),
        ("5", "market", "Share Repurchases and Dividends"),
        ("6", "[", "Reserved"),
        ("6", "reserved", "Reserved"),
        ("6", "selected", "Selected Financial Data"),
        ("7", "management", "MD&A"),
        ("7a", "quantitative", "Market Risk"),
        ("7a", "qualitative", "Market Risk"),
        ("8", "financial", "Financial Statements"),
        ("8", "consolidated", "Financial Statements"),
        ("9", "change", "Accountant Changes"),
        ("9a", "control", "Controls and Procedures"),
        ("9b", "other", "Other Information"),
        ("9c", "disclosure", "Foreign Inspections"),
        ("10", "director", "Directors and Governance"),
        ("11", "executive", "Executive Compensation"),
        ("12", "security", "Share Ownership"),
        ("13", "certain", "Related Transactions"),
        ("14", "principal", "Accountant Fees"),
        ("15", "exhibit", "Exhibits and Financial Statements"),
        ("15", "financial", "Exhibits and Financial Statements"),
        # Many companies put their financial statements after the signatures.
        ("16", "form10-k", "Signatures and Attachments"),
        ("16", "10-k", "Signatures and Attachments"),
    ],
    "10-Q": [
        ("1", "financial", "Financial Statements"),
        ("1", "consolidated", "Financial Statements"),
        ("1", "condensed", "Financial Statements"),
        ("1", "unaudited", "Financial Statements"),
        ("1", "legal", "Legal Proceedings"),
        ("1a", "riskfactors", "Risk Factors"),
        ("2", "management", "MD&A"),
        ("2", "unregistered", "Share Repurchases"),
        ("2", "issuer", "Share Repurchases"),
        ("3", "quantitative", "Market Risk"),
        ("3", "qualitative", "Market Risk"),
        ("3", "default", "Defaults"),
        ("4", "control", "Controls and Procedures"),
        ("4", "mine", "Mine Safety"),
        ("5", "other", "Other Information"),
        ("6", "exhibit", "Exhibits and Signatures"),
    ],
}
# Sections handed to the research report.
KEY_SECTIONS = {
    "10-K": ["Business", "Risk Factors", "MD&A", "Market Risk", "Legal Proceedings"],
    "10-Q": ["MD&A", "Risk Factors"],
}
HEADING = re.compile(
    r"(?:part\s+[iv]+\W+)?items?\s*(\d{1,2}\s?[abc]?)(?![\w(])(?:\s*(?:and|&|,)\s*\d\w?\b)*[\W_]*(.*)",
    re.I,
)
# Wording found when a sentence mentions an item, but not in a heading.
MENTION = re.compile(r"\b(of|in|to) (this|our|the) |\b(above|below|elsewhere|see)\b|[,;]$", re.I)
PAGE_NOISE = re.compile(
    r"\d{1,3}|part\s+[iv]+|(part\s+[iv]+\W+)?items?\s*[\d, abc]+\W*|table of contents", re.I
)


def html_to_text(html: str) -> str:
    """Visible text with one line per paragraph and one line per table row."""
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["script", "style", "ix:header"]):
        node.decompose()
    for row in soup("tr"):
        if row.find("table"):
            continue  # A layout table: its inner table holds the rows.
        cells = [" ".join(cell.get_text("").split()) for cell in row(["td", "th"])]
        row.clear()
        row.append(NavigableString(_table_row([cell for cell in cells if cell])))
    for node in soup("br"):
        node.replace_with(BREAK)
    for node in soup(BLOCKS):
        node.insert(0, BREAK)
        node.append(BREAK)
    lines = (" ".join(line.split()) for line in soup.get_text("").split(BREAK))
    return "\n".join(line for line in lines if line)


def _table_row(cells: list[str]) -> str:
    """Join cells, keeping $, % and brackets with their number and bullets with their text."""
    row = ""
    for cell in cells:
        if not row:
            row = cell
        elif row.endswith(("$", "€", "£", "(")) or re.match(r"[)%]", cell):
            row += cell
        elif row in ("•", "●", "▪", "◦", "–", "-", "*", "·"):
            row += f" {cell}"
        else:
            row += f" | {cell}"
    return row


def _heading(lines: list[str], i: int, form: str) -> tuple[str, int] | None:
    """The section starting at this line and how many lines its heading uses."""
    match = HEADING.fullmatch(lines[i].replace(" | ", " ")) if len(lines[i]) < 300 else None
    if not match:
        return None
    number, title = re.sub(r"\s", "", match[1]).lower(), match[2]
    used = 1
    if not title and i + 1 < len(lines) and len(lines[i + 1]) < 300:
        title, used = lines[i + 1], 2
    if MENTION.search(title):
        return None
    # Styled capitals can leave a space inside a word, as in "B USINESS".
    compact = re.sub(r"\s", "", title).lower()
    for item, start, name in ITEMS[form]:
        if item == number and compact.startswith(start):
            return name, used
    return None


def split_sections(text: str, form: str) -> dict[str, str]:
    """Every section found, in filing order. Empty if the filing has no usable item headings."""
    lines = text.split("\n")
    blocks: list[tuple[str, list[str]]] = []
    i = 0
    while i < len(lines):
        found = _heading(lines, i, form)
        if found:
            name, used = found
            if not blocks or blocks[-1][0] != name:  # Otherwise a repeated page header.
                blocks.append((name, []))
            i += used
            continue
        if blocks and not PAGE_NOISE.fullmatch(lines[i]):
            blocks[-1][1].append(lines[i])
        i += 1
    # The table of contents has the same headings with almost no text, so the longest wins.
    result: dict[str, str] = {}
    for name, body in blocks:
        section = "\n".join(body)
        if len(section) >= 30 and len(section) > len(result.get(name, "")):
            result.pop(name, None)  # Keep filing order.
            result[name] = section
    # Some companies use item headings only in an index. Then the sections are nearly empty, or
    # the last one swallows the whole filing under the wrong name.
    sizes = sorted(map(len, result.values()))
    useful = sum(sizes) >= len(text) / 2 and sum(sizes[:-1]) >= len(text) / 20
    return result if useful else {}


def section_warnings(sections: dict[str, str], form: str) -> list[str]:
    """Say what the research report will not see, so it never claims full coverage."""
    warnings = []
    missing = [name for name in KEY_SECTIONS[form] if name not in sections]
    if missing:
        warnings.append(
            f"Sections not found: {', '.join(missing)}. Use the offloaded filing for these."
        )
    if len(sections.get("MD&A", "")) < 500 and "MD&A" in sections:
        warnings.append(
            "MD&A only points to another part of the filing. Use the offloaded filing for it."
        )
    return warnings


def make_passages(filing: Filing, text: str) -> list[Passage]:
    """Split a whole filing into passages that each know where they came from."""
    sections = split_sections(text, filing.form) or {"Full filing": text}
    return [
        Passage(
            id=f"filing:{filing.ticker}:{filing.accession}:{name}:{number}",
            ticker=filing.ticker,
            form=filing.form,
            fiscal_year=filing.fiscal_year,
            filed=filing.filed,
            accession=filing.accession,
            section=name,
            url=filing.url,
            text=part,
        )
        for name, body in sections.items()
        for number, part in enumerate(split_passages(body), 1)
    ]


def split_passages(text: str, limit: int = PASSAGE_CHARS) -> list[str]:
    """Group whole lines up to the limit, keeping headings with the text they introduce."""
    result: list[str] = []
    current: list[str] = []
    table_top: list[str] = []
    for line in (piece for raw in text.split("\n") for piece in _pieces(raw, limit // 2)):
        in_table = " | " in line
        if current and sum(map(len, current)) + len(current) + len(line) > limit:
            carried = []
            while len(current) > 1 and len(carried) < 3 and _is_title(current[-1]):
                carried.insert(0, current.pop())
            if in_table and not carried:
                carried = table_top[:]  # Repeat the column names when a table is cut.
            result.append("\n".join(current))
            current = carried
        if not in_table:
            table_top = []
        elif len(table_top) < 2 and len(line) < 200:
            table_top.append(line)
        current.append(line)
    if current:
        result.append("\n".join(current))
    return result


def _is_title(line: str) -> bool:
    return 0 < len(line) < 150 and " | " not in line and line[-1] not in ".;,"


def _pieces(line: str, limit: int) -> list[str]:
    """Split an overlong paragraph between sentences, or between words if it has none."""
    if len(line) <= limit:
        return [line]
    pieces = [""]
    for part in re.split(r"(?<=[.;?!])\s+", line):
        for words in [part] if len(part) <= limit else textwrap.wrap(part, limit):
            if pieces[-1] and len(pieces[-1]) + len(words) + 1 > limit:
                pieces.append("")
            pieces[-1] = f"{pieces[-1]} {words}".strip()
    return pieces
