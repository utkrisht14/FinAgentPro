from deepagents.backends import StoreBackend
from langgraph.store.sqlite import SqliteStore

from finsight.config import Settings
from finsight.memory.manager import MemoryManager
from finsight.runtime import approval


def test_preferences_persist_and_store_backend_reads(tmp_path):
    settings = Settings(FINSIGHT_DATA_DIR=tmp_path, _env_file=None).prepare()
    aid, _ = approval(settings, action={"kind": "preferences", "preferences": {"years": 3}})
    approval(settings, action_id=aid, decision=True)
    assert MemoryManager(tmp_path).preferences().years == 3
    with SqliteStore.from_conn_string(str(tmp_path / "db" / "store.sqlite")) as store:
        backend = StoreBackend(store=store, namespace=lambda _: ("finsight", "local"))
        result = backend.read("/profile.json")
        assert not result.error
        assert '"years": 3' in result.file_data["content"]
