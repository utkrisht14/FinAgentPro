"""Saved files are kept per data mode and company, so one run never reads another's."""

import re

from finsight.models.schemas import Company


def artifact_folder(mode: str, ticker: str) -> str:
    return f"{mode}-{Company.valid_ticker(ticker)}"


def belongs_to(reference: str, folder: str) -> bool:
    """Whether a reference (with or without /artifacts/) is a file directly in this folder."""
    return bool(re.fullmatch(rf"(/artifacts/)?{re.escape(folder)}/\w[\w.-]*", str(reference)))
