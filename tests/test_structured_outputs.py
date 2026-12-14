import pytest

from finsight.agents.research_manager import validate_citations
from finsight.agents.specialists import ResearchNarrative
from finsight.models.schemas import Finding


def test_unknown_citation_fails_closed():
    narrative = ResearchNarrative(
        executive_summary="Test",
        fundamental_findings=[
            Finding(text="Claim", kind="interpretation", source_ids=["invented-source"])
        ],
    )
    with pytest.raises(ValueError, match="outside"):
        validate_citations(narrative, {"real-source"})
