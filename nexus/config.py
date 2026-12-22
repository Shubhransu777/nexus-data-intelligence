"""Runtime configuration for Nexus."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class NexusConfig:
    backend: str = "local"  # 'local' | 'production'
    data_dir: Path = Path("data")
    bronze_dir: Path = Path("data/bronze")
    db_path: Path = Path("data/db/nexus.sqlite3")
    workspace_id: str = "default"
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MB guardrail
    host: str = "127.0.0.1"
    port: int = 8080
    # Optional production connection info
    neo4j_uri: str | None = None
    neo4j_user: str | None = None
    neo4j_password: str | None = None
    postgres_dsn: str | None = None

    @classmethod
    def from_env(cls, root: Path | None = None) -> "NexusConfig":
        # Vercel serverless functions have a read-only filesystem except /tmp
        default_data_dir = "/tmp/nexus_data" if os.getenv("VERCEL") else str((root or Path.cwd()) / "data")
        base = Path(os.getenv("NEXUS_DATA_DIR", default_data_dir))
        return cls(
            backend=os.getenv("NEXUS_BACKEND", "local").lower(),
            data_dir=base,
            bronze_dir=base / "bronze",
            db_path=base / "db" / "nexus.sqlite3",
            workspace_id=os.getenv("NEXUS_WORKSPACE", "default"),
            host=os.getenv("NEXUS_HOST", "127.0.0.1"),
            port=int(os.getenv("NEXUS_PORT", "8080")),
            neo4j_uri=os.getenv("NEO4J_URI"),
            neo4j_user=os.getenv("NEO4J_USER"),
            neo4j_password=os.getenv("NEO4J_PASSWORD"),
            postgres_dsn=os.getenv("POSTGRES_DSN"),
        )

    def ensure_dirs(self) -> None:
        self.bronze_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
