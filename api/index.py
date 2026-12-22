"""Vercel Python Serverless entrypoint for Nexus Data Intelligence Engine."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nexus.api.server import create_app
from nexus.config import NexusConfig

config = NexusConfig.from_env(ROOT)
app = create_app(config)

# Pre-load the multi-format Golden Investigation Pack on cold start so visitors
# immediately explore a live cross-file intelligence graph on first load.
try:
    ctx = app.extensions["nexus"]
    if ctx["store"].stats(config.workspace_id)["documents_indexed"] == 0:
        golden_dir = ROOT / "eval" / "golden_v1" / "files"
        if golden_dir.exists():
            ctx["pipeline"].ingest_directory(golden_dir, workspace_id=config.workspace_id)
except Exception as exc:  # pragma: no cover - never block WSGI startup
    print(f"[nexus] Golden auto-seed skipped: {exc}", file=sys.stderr)
