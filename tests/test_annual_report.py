"""Reading the management letter from an annual report PDF, offline."""

import pytest

from finsight.data.annual_report import garbled, letter, letter_passages, pdf_pages
from finsight.data.http import DataUnavailable

# Sentences long enough to count as pages, each different so nothing repeats by accident.
LETTER = [
    "Dear shareholders, this was a year of progress for our company and for the people we serve. "
    f"In part {n} of this letter we describe how we invest in the business for the long term, "
    "which matters more to us than any single quarter."
    for n in range(1, 4)
]
TENK = [
    f"Item {n}. The company is subject to risks that are described in detail in this section "
    f"of the annual filing, and section {n} lists the factors that could affect the results."
    for n in range(1, 6)
]


def make_pdf(pages: list[str]) -> bytes:
    """A minimal PDF with one line of text per page."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for text in pages:
        stream = f"BT /F1 10 Tf 20 700 Td ({text}) Tj ET".encode()
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
        kids.append(len(objects) + 1)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objects)} 0 R "
            "/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> "
            ">> >> >>".encode()
        )
    objects[1] = (
        f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
    )
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode()
    )
    return bytes(out)


def test_pdf_text_is_read_page_by_page():
    assert pdf_pages(make_pdf(["Dear shareholders", "Item 1. Business"])) == [
        "Dear shareholders",
        "Item 1. Business",
    ]


def test_a_damaged_pdf_is_reported():
    with pytest.raises(DataUnavailable, match="damaged"):
        pdf_pages(b"%PDF-1.4 not really a pdf")


def test_only_the_letter_before_the_reprinted_10k_is_kept():
    pages = ["", *LETTER, *TENK, "Shareholder information: our transfer agent " * 3]
    parts = letter(pages, "\n".join(TENK))
    text = "\n".join(parts)
    assert all(page in text for page in LETTER)
    assert "Item 1." not in text and "transfer agent" not in text


def test_the_proxy_statement_is_left_out():
    proxy = "NOTICE OF 2026 ANNUAL MEETING OF STOCKHOLDERS. " + LETTER[0].replace("Dear", "Our")
    parts = letter([*LETTER, proxy, *TENK], "\n".join(TENK))
    assert "ANNUAL MEETING" not in "\n".join(parts)


def test_a_report_that_only_repeats_the_10k_gives_nothing():
    assert letter(["Annual report 2026, cover page with a title", *TENK], "\n".join(TENK)) == []


def test_garbled_and_picture_pages_are_reported():
    symbols = "#C9>86I:7N8=:8@B6G@L=:I=:GI=:G:<>HIG6CI =6H;>A:96AAG:EDGIHG:FJ>G:9ID7:;" * 3
    with pytest.raises(DataUnavailable, match="symbols"):
        letter([symbols] * 5 + [LETTER[0]], "")
    with pytest.raises(DataUnavailable, match="pictures"):
        letter([""] * 5 + [LETTER[0]], "")
    # A garbled 10-K after a readable letter does not matter.
    assert letter([*LETTER, *[symbols] * 10], "")


def test_garbled_text_is_recognised():
    assert not garbled(LETTER[0])
    assert garbled("2024 also saŏ imĨortant Ĩrogress that is advancing science and the ŏorld " * 3)
    assert garbled("#C9>86I:7N8=:8@B6G@L=:I=:GI=:G:<>HIG6CI " * 3)


def test_letter_passages_are_labelled_as_managements_view():
    row = {"filed": "2026-10-21", "accession": "0001", "url": "https://www.sec.gov/a.pdf"}
    (passage,) = letter_passages(row, "MSFT", 2026, ["Dear shareholders"])
    assert (passage.id, passage.form, passage.section, passage.fiscal_year) == (
        "filing:MSFT:0001:Management says:1",
        "ARS",
        "Management says",
        2026,
    )
