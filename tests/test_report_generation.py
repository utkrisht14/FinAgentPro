import uuid

from finsight.config import Settings
from finsight.data.demo import company
from finsight.memory.manager import MemoryManager
from finsight.models.schemas import ResearchReport, ResearchRequest
from finsight.runtime import approval


def test_report_save_reject_overwrite_and_delete(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, _env_file=None).prepare()
    report = ResearchReport(
        run_id=str(uuid.uuid4()),
        request=ResearchRequest(ticker="MSFT"),
        company=company("MSFT"),
        demo=True,
        executive_summary="First version",
    )
    memory = MemoryManager(tmp_path)
    aid, _ = approval(
        settings, action={"kind": "save_report", "report": report.model_dump(mode="json")}
    )
    assert memory.reports() == []
    approval(settings, action_id=aid, decision=True)
    assert memory.load_report(report.run_id).executive_summary == "First version"
    exported = tmp_path / "reports" / f"{uuid.UUID(report.run_id).hex}.md"
    assert "SYNTHETIC DEMO" in exported.read_text(encoding="utf-8")
    report.executive_summary = "Changed version"
    aid, _ = approval(
        settings, action={"kind": "save_report", "report": report.model_dump(mode="json")}
    )
    approval(settings, action_id=aid, decision=False)
    assert memory.load_report(report.run_id).executive_summary == "First version"
    unrelated = tmp_path / "reports" / ("a" * 32 + ".md")
    unrelated.write_text("User-owned file")
    aid, _ = approval(settings, action={"kind": "delete_report", "run_id": report.run_id})
    approval(settings, action_id=aid, decision=True)
    assert memory.load_report(report.run_id) is None
    assert not exported.exists()
    assert unrelated.exists()


def test_replay_repairs_export_after_failed_write(tmp_path, monkeypatch):
    Settings(FINSIGHT_DATA_DIR=tmp_path, _env_file=None).prepare()
    memory = MemoryManager(tmp_path)
    report = ResearchReport(
        run_id=str(uuid.uuid4()),
        request=ResearchRequest(ticker="MSFT"),
        company=company("MSFT"),
        demo=True,
        executive_summary="Replay safe",
    )
    action = {"kind": "save_report", "report": report.model_dump(mode="json")}
    import pytest

    original = memory.materialize_reports
    monkeypatch.setattr(
        memory, "materialize_reports", lambda: (_ for _ in ()).throw(OSError("disk"))
    )
    with pytest.raises(OSError):
        memory.apply_approved("test-action", action)
    monkeypatch.setattr(memory, "materialize_reports", original)
    memory.apply_approved("test-action", action)
    assert len(memory.reports()) == 1
    assert (tmp_path / "reports" / f"{uuid.UUID(report.run_id).hex}.md").exists()
