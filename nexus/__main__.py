"""CLI entry point: `python -m nexus` launches the Phase 1 Investigation Server."""
from __future__ import annotations

from pathlib import Path

from nexus.api.server import create_app
from nexus.config import NexusConfig


def main() -> None:
    cfg = NexusConfig.from_env(Path(__file__).resolve().parents[1])
    app = create_app(cfg)
    print(f"\n  Nexus Data Intelligence Engine (Phase 1 Local MVP)")
    print(f"  Backend : {cfg.backend} (SQLite + Local Bronze)")
    print(f"  Data Dir: {cfg.data_dir.resolve()}")
    print(f"  Open UI : http://{cfg.host}:{cfg.port}\n")
    app.run(host=cfg.host, port=cfg.port, debug=False)


if __name__ == "__main__":
    main()
