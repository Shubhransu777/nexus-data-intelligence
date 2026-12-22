"""Content-addressed local Bronze object store (mirrors MinIO/S3 layout)."""
from __future__ import annotations

from pathlib import Path

from nexus.storage.base import BronzeStore


class LocalBronzeStore(BronzeStore):
    """Stores immutable raw files under `<bronze_dir>/<sha[:2]>/<sha><ext>`."""

    def __init__(self, bronze_dir: Path) -> None:
        self.bronze_dir = bronze_dir.resolve()
        self.bronze_dir.mkdir(parents=True, exist_ok=True)

    def put_bytes(self, content: bytes, extension: str, sha256: str) -> str:
        ext = extension.lower() if extension.startswith(".") else (f".{extension.lower()}" if extension else "")
        shard = self.bronze_dir / sha256[:2]
        shard.mkdir(parents=True, exist_ok=True)
        dest = shard / f"{sha256}{ext}"
        if not dest.exists():
            dest.write_bytes(content)
        return f"bronze://{sha256[:2]}/{sha256}{ext}"

    def get_bytes(self, storage_uri: str) -> bytes:
        rel = storage_uri.replace("bronze://", "", 1)
        path = (self.bronze_dir / rel).resolve()
        if not str(path).startswith(str(self.bronze_dir)):
            raise ValueError("Invalid bronze storage URI")
        return path.read_bytes()
