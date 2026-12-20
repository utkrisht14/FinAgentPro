import pytest
from deepagents.middleware.filesystem import _check_fs_permission
from langgraph.store.memory import InMemoryStore

from finsight.backends.factory import build_backend, read_only_persistent_paths
from finsight.config import Settings
from finsight.data.artifacts import artifact_folder
from finsight.data.service import FinanceService


def test_filesystem_routes_and_persistent_write_policy(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, _env_file=None).prepare()
    service = FinanceService(settings)
    reference = service.offload("MSFT", "large filing content", ".txt")
    backend = build_backend(tmp_path, InMemoryStore(), artifact_folder(settings.mode, "MSFT"))
    result = backend.read("/artifacts/" + reference)
    assert not result.error
    assert "large filing" in result.file_data["content"]
    rules = read_only_persistent_paths()
    assert _check_fs_permission(rules, "write", "/memories/profile.json") == "deny"
    assert _check_fs_permission(rules, "write", "/reports/report.md") == "deny"
    assert _check_fs_permission(rules, "write", "/research/notes.md") == "allow"
    with pytest.raises(ValueError):
        service.read_artifact("../../outside.txt")
