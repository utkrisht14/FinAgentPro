"""The management letter in an annual report to shareholders (SEC form ARS, usually a PDF).

Such a report starts with the company's own pages, mostly a letter from the chief executive.
Then it usually reprints the 10-K, which is stored already. Only the opening pages are kept,
and of those only text the 10-K does not contain.
"""

import io
import logging
import re

from finsight.data.filing_text import split_passages
from finsight.data.http import DataUnavailable
from finsight.models.schemas import Passage

SECTION = "Management says"
LARGEST_PDF = 150_000_000  # Bytes. Nvidia's reports are 25 to over 60 MB.
MOST_PAGES = 80  # JPMorgan's letters fill about 70 pages.
SHINGLE = 8  # Words. Eight words in the same order rarely match by chance.
REPEATED = 0.5  # Share of a page or passage found in the 10-K above which it is dropped.
# Where the report's own pages end: a proxy statement about the shareholder meeting begins, or
# the contents page of the reprinted 10-K.
END = re.compile(
    r"notice of (the )?(\d{4} )?annual meeting|proxy statement"
    r"|form 10-k.{0,300}(table of contents|item 1\b)",
    re.I | re.S,
)
COMMON = set(
    "the and of to in our we a for is that with on as are this by be it from have was has an "
    "or at their which will its more than not but they all can new year".split()
)


def pdf_pages(data: bytes) -> list[str]:
    """The text of each page. Raises DataUnavailable if the PDF cannot be opened."""
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    logging.getLogger("pypdf").setLevel(logging.ERROR)  # Font warnings fill the log.
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DataUnavailable("it is locked")
        return [_clean(page.extract_text() or "") for page in reader.pages]
    except (PyPdfError, ValueError, KeyError, TypeError) as exc:
        raise DataUnavailable("it is damaged or in an unusual format") from exc


def _clean(text: str) -> str:
    text = re.sub(r"(\w)[-\u2011]\n(\w)", r"\1\2", text)  # Words split across lines.
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def garbled(page: str) -> bool:
    """Text that comes out as symbols, because the PDF uses a font with its own letter codes."""
    letters = sum(c.isalpha() for c in page)
    visible = sum(not c.isspace() for c in page)
    foreign = sum(c.isalpha() and not c.isascii() for c in page)  # "comĨanies" for "companies"
    common = sum(w in COMMON for w in _words(page))
    return (
        letters < 0.7 * visible
        or foreign > 0.03 * letters
        or common < 0.04 * max(len(page.split()), 1)
    )


def letter(pages: list[str], tenk_text: str) -> list[str]:
    """The report's own opening text in passages, without anything the 10-K contains.

    Returns [] when the report only repeats the 10-K. Raises DataUnavailable when its
    opening pages cannot be read.
    """
    known = _shingles(_words(tenk_text))
    kept, symbols, pictures, readable = [], 0, 0, 0
    lost = (0, 0)  # Unreadable pages before the last kept one: (symbols, pictures).
    run = 0  # Pages from the 10-K in a row: three mean the reprinted 10-K has begun.
    for number, page in enumerate(pages[:MOST_PAGES]):
        if len(page) < 50:  # A cover, a photo, or a page scanned as a picture.
            pictures += 1
            continue
        if garbled(page):
            symbols += 1
            continue
        readable += 1
        if _repeated(page, known):
            run += 1
            if run == 3:
                break
            continue
        run = 0
        if kept and number and END.search(page[:400]):
            break  # The cover page may name the proxy statement too, so not page one.
        kept.append(page)
        lost = (symbols, pictures)
    # Unreadable pages after the letter are usually the reprinted 10-K and do not matter.
    if not kept:
        lost = (symbols, pictures) if symbols + pictures > readable else (0, 0)
    if sum(lost) > len(kept):
        if lost[0] >= lost[1]:
            raise DataUnavailable("its text comes out as symbols (it uses unusual fonts)")
        raise DataUnavailable("its pages are pictures without text")
    parts = [part for part in split_passages("\n".join(kept)) if not _repeated(part, known)]
    return parts if sum(map(len, parts)) >= 500 else []


def letter_passages(
    row: dict, ticker: str, fiscal_year: int | None, parts: list[str]
) -> list[Passage]:
    """Passages of one letter, labelled as the company's own words."""
    return [
        Passage(
            id=f"filing:{ticker}:{row['accession']}:{SECTION}:{number}",
            ticker=ticker,
            form="ARS",
            fiscal_year=fiscal_year,
            filed=row["filed"],
            accession=row["accession"],
            section=SECTION,
            url=row["url"],
            text=part,
        )
        for number, part in enumerate(parts, 1)
    ]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _shingles(words: list[str]) -> set[str]:
    return {" ".join(words[i : i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}


def _repeated(text: str, known: set[str]) -> bool:
    own = _shingles(_words(text))
    return bool(own) and len(own & known) >= REPEATED * len(own)
