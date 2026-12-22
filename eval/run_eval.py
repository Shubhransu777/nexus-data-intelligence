"""Automated Phase 2 Evaluation Harness (`python eval/run_eval.py`)."""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.generate_golden import generate as generate_golden
from nexus.api.server import create_app
from nexus.config import NexusConfig
from nexus.extractors.llm_adapter import validate_llm_candidates


def run() -> dict:
    golden_dir = generate_golden(ROOT / "eval" / "golden_v1" / "files")
    gt = json.loads((ROOT / "eval" / "golden_v1" / "ground_truth.json").read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "data"
        cfg = NexusConfig(data_dir=d, bronze_dir=d / "bronze", db_path=d / "db" / "nexus.sqlite3", workspace_id="eval")
        app = create_app(cfg)
        ctx = app.extensions["nexus"]
        t0 = time.perf_counter()
        results = ctx["pipeline"].ingest_directory(golden_dir, workspace_id="eval")
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

        stats = ctx["store"].stats("eval")
        q = ctx["store"].get_review_queue("eval")

        # Bridge recall against ground truth names
        found_bridges = 0
        for name in gt["expected_bridge_entities"]:
            hits = ctx["store"].search("eval", query=name)["entities"]
            if hits and any((h.get("source_doc_count") or 0) >= 2 for h in hits):
                found_bridges += 1
        bridge_recall = round(100.0 * found_bridges / len(gt["expected_bridge_entities"]), 1)

        # Verify anti-hallucination gate rejects fabricated quotes
        src_sample = "Elena Vance serves as director of Acme Logistics Corp."
        accepted, dropped = validate_llm_candidates(
            src_sample,
            [
                {"span_quote": "Elena Vance serves as director of Acme Logistics Corp"},
                {"span_quote": "Bob Smith secretly bribed Mars Corp"},  # hallucinated!
            ],
        )
        grounding_gate_pass = len(accepted) == 1 and dropped == 1

        report = {
            "files_ingested": len(results),
            "files_failed": stats["documents_failed"],
            "ingest_time_ms": elapsed_ms,
            "entities": stats["entities"],
            "edges": stats["edges"],
            "cross_file_bridges": stats["cross_file_bridges"],
            "bridge_recall_pct": bridge_recall,
            "provenance_entity_pct": stats["provenance_coverage"]["entity_coverage_pct"],
            "provenance_edge_pct": stats["provenance_coverage"]["edge_coverage_pct"],
            "er_candidates_queued": len(q["er_candidates"]),
            "inferred_edges_queued": len(q["inferred_edges"]),
            "anti_hallucination_gate_pass": grounding_gate_pass,
            "sample_er_pairs": [
                f"{c['name_a']} ≈ {c['name_b']} ({c['score']})" for c in q["er_candidates"][:6]
            ],
        }
        ctx["store"].close()
        return report


if __name__ == "__main__":
    rep = run()
    print(json.dumps(rep, indent=2))
