"""What changed between two filings, found in plain Python.

Paragraphs are compared by their wording: a paragraph counts as new only if little of it appears
anywhere in last year's section, so a paragraph that moved or was split is not reported. Numbers
are ignored, so "2025" becoming "2026" is not a change.
"""

import re

from finsight.models.schemas import Filing, FilingChanges, FilingRef, Rewording, SectionChanges

COMPARED = ("Risk Factors", "MD&A")
SHINGLE = 5  # Words in a row that must match.
SHORTEST = 60  # Characters. Shorter lines are headings or table labels.
SAME = 0.75  # Share of a paragraph found last year above which it counts as unchanged.
# One or two changed words in a paragraph already break about a fifth of its 5-word runs.
NEW = 0.3  # Share below which it counts as new (or, for last year's text, removed).


def compare(current: Filing, previous: Filing) -> FilingChanges:
    sections, warnings = [], []
    for name in COMPARED:
        if name not in current.sections or name not in previous.sections:
            missing = [f.filed.isoformat() for f in (current, previous) if name not in f.sections]
            warnings.append(
                f"{name} could not be compared: it was not found in the 10-K filed "
                f"{' and '.join(missing)}."
            )
            continue
        sections.append(compare_section(name, previous.sections[name], current.sections[name]))
    return FilingChanges(
        ticker=current.ticker,
        current=_ref(current),
        previous=_ref(previous),
        sections=sections,
        warnings=warnings,
    )


def compare_section(name: str, before: str, after: str) -> SectionChanges:
    old, new = _paragraphs(before), _paragraphs(after)
    old_shingles = [_shingles(p) for p in old]
    new_shingles = [_shingles(p) for p in new]
    old_all = set().union(*old_shingles) if old_shingles else set()
    new_all = set().union(*new_shingles) if new_shingles else set()
    result = SectionChanges(name=name)
    for text, own in zip(new, new_shingles, strict=True):
        found = _share(own, old_all)
        if found >= SAME:
            result.unchanged += 1
        elif found < NEW:
            result.new.append(text)
        else:
            closest = max(range(len(old)), key=lambda i: len(own & old_shingles[i]))
            result.reworded.append(Rewording(before=old[closest], after=text))
    result.removed = [
        text for text, own in zip(old, old_shingles, strict=True) if _share(own, new_all) < NEW
    ]
    return result


def _paragraphs(text: str) -> list[str]:
    """Paragraphs of text. Table rows are left out: the figures come from the financial data."""
    lines = (line.strip() for line in text.splitlines())
    return [
        line for line in lines if len(line) >= SHORTEST and " | " not in line and _shingles(line)
    ]


def _shingles(text: str) -> set[str]:
    words = re.findall(r"[a-z]+|\d+", text.lower())
    words = ["#" if word.isdigit() else word for word in words]
    return {" ".join(words[i : i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}


def _share(own: set[str], other: set[str]) -> float:
    return len(own & other) / len(own)


def _ref(filing: Filing) -> FilingRef:
    return FilingRef(
        form=filing.form,
        filed=filing.filed,
        accession=filing.accession,
        url=filing.url,
        fiscal_year=filing.fiscal_year,
    )
