"""Agent scratch state, durable memory, and local artifacts have separate ownership."""

from pathlib import Path

from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend, StoreBackend
from deepagents.middleware.filesystem import FilesystemPermission


def build_backend(data_dir: Path, store):
    return CompositeBackend(
        default=StateBackend(),
        routes={
            "/memories/": StoreBackend(store=store, namespace=lambda _: ("finsight", "local")),
            "/reports/": FilesystemBackend(root_dir=str(data_dir / "reports"), virtual_mode=True),
            "/artifacts/": FilesystemBackend(
                root_dir=str(data_dir / "artifacts"), virtual_mode=True
            ),
            "/skills/": FilesystemBackend(
                root_dir=str(Path(__file__).parents[1] / "skills"), virtual_mode=True
            ),
        },
    )


def read_only_persistent_paths():
    # All persistent writes pass through the application's checkpointed approval workflow.
    # Scratch files remain writable in StateBackend, including middleware offloading.
    return [
        FilesystemPermission(
            operations=["write"],
            paths=["/memories/**", "/reports/**", "/artifacts/**", "/skills/**"],
            mode="deny",
        )
    ]
