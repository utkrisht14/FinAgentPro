"""Agent scratch state, durable memory, and local artifacts have separate ownership."""

from pathlib import Path

from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend, StoreBackend
from deepagents.middleware.filesystem import FilesystemPermission


def build_backend(data_dir: Path, store, folder: str):
    """Give the AI the saved files of one company (see artifact_folder), never the others."""
    files = data_dir / "artifacts" / folder
    files.mkdir(parents=True, exist_ok=True)
    return CompositeBackend(
        default=StateBackend(),
        routes={
            "/memories/": StoreBackend(store=store, namespace=lambda _: ("finsight", "local")),
            f"/artifacts/{folder}/": FilesystemBackend(root_dir=str(files), virtual_mode=True),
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
