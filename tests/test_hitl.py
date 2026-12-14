import pytest

from finsight.config import Settings
from finsight.memory.manager import MemoryManager
from finsight.runtime import approval, pending_approvals


@pytest.fixture
def settings(tmp_path):
    return Settings(FINSIGHT_DATA_DIR=tmp_path, FINSIGHT_MODE="demo", _env_file=None).prepare()


def test_reject_does_not_persist(settings):
    action_id, state = approval(settings, action={"kind": "add_watchlist", "ticker": "MSFT"})
    assert state.get("__interrupt__")
    assert MemoryManager(settings.data_dir).watchlist() == []
    _, state = approval(settings, action_id=action_id, decision=False)
    assert "Rejected" in state["result"]
    assert MemoryManager(settings.data_dir).watchlist() == []


def test_restart_and_approval(settings):
    action_id, _ = approval(settings, action={"kind": "add_watchlist", "ticker": "NVDA"})
    assert action_id in pending_approvals(settings)
    # New graph/checkpointer/connection per call represents a process restart.
    _, state = approval(settings, action_id=action_id, decision=True)
    assert "completed" in state["result"]
    assert MemoryManager(settings.data_dir).watchlist() == ["NVDA"]
    assert action_id not in pending_approvals(settings)


def test_truthy_nonboolean_resume_does_not_approve(settings):
    action_id, _ = approval(settings, action={"kind": "add_watchlist", "ticker": "AAPL"})
    approval(settings, action_id=action_id, decision="yes")
    assert MemoryManager(settings.data_dir).watchlist() == []
