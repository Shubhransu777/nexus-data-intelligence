"""Phase 2 Verification Suite: Fuzzy ER, Reversible Merge/Split, Grounded Relations & Review API."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.generate_golden import generate as generate_golden
from nexus.api.server import create_app
from nexus.config import NexusConfig
from nexus.extractors.llm_adapter import validate_llm_candidates
from nexus.extractors.relations_grounded import extract_grounded_relations, verify_verbatim_span
from nexus.resolution.er_engine import jaro_winkler, score_entity_pair, soundex


class TestNexusPhase2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name) / "data"
        self.cfg = NexusConfig(
            backend="local",
            data_dir=d,
            bronze_dir=d / "bronze",
            db_path=d / "db" / "nexus.sqlite3",
            workspace_id="p2_ws",
        )
        self.app = create_app(self.cfg)
        self.client = self.app.test_client()
        self.ctx = self.app.extensions["nexus"]
        self.golden_dir = generate_golden(ROOT / "eval" / "golden_v1" / "files")

    def tearDown(self) -> None:
        self.ctx["store"].close()
        self.tmp.cleanup()

    def test_fuzzy_scorers_and_numeric_guard(self) -> None:
        self.assertGreater(jaro_winkler("kestrel freight", "kestrel fright"), 0.90)
        self.assertEqual(soundex("Sterling"), soundex("Stirling"))

        # Initial-form person variant scores in review/auto band
        res = score_entity_pair(
            {"object_type": "Person", "display_name": "Elena Vance"},
            {"object_type": "Person", "display_name": "Elena V. Vance"},
            shared_ids={"sig_phone"},
            shared_neighbors=2,
        )
        self.assertGreaterEqual(res["score"], 0.84)
        self.assertIn(res["band"], ("review", "auto_merge"))

        # Distinct numeric Asset IDs MUST NEVER be fuzzy-merged!
        res_inv = score_entity_pair(
            {"object_type": "Asset", "display_name": "INV-4410"},
            {"object_type": "Asset", "display_name": "INV-4418"},
            shared_ids=set(),
            shared_neighbors=0,
        )
        self.assertEqual(res_inv["band"], "separate")

    def test_strict_verbatim_span_anti_hallucination(self) -> None:
        text = "Elena Vance serves as director of Acme Logistics Corp in San Francisco."
        ok, s, e = verify_verbatim_span(text, "Elena Vance serves as director of Acme Logistics Corp")
        self.assertTrue(ok)
        self.assertGreaterEqual(e, s)

        bad, _, _ = verify_verbatim_span(text, "Elena Vance bribed Offshore Shell Co")
        self.assertFalse(bad)

        verified, dropped = validate_llm_candidates(
            text,
            [
                {"span_quote": "Elena Vance serves as director of Acme Logistics Corp", "link_type": "DIRECTOR_OF"},
                {"span_quote": "Completely fabricated quote not in doc", "link_type": "OWNS"},
            ],
        )
        self.assertEqual(len(verified), 1)
        self.assertEqual(dropped, 1)

    def test_review_queue_merge_split_and_negative_constraint(self) -> None:
        res = self.ctx["pipeline"].ingest_directory(self.golden_dir, workspace_id="p2_ws")
        self.assertEqual(len(res), 9)
        self.assertTrue(all(r["status"] == "indexed" for r in res))

        q = self.client.get("/api/review-queue").get_json()
        self.assertGreaterEqual(len(q["er_candidates"]), 2, f"Expected fuzzy candidates, got: {q['er_candidates']}")
        self.assertGreaterEqual(len(q["inferred_edges"]), 1, "Expected grounded inferred links")

        # 1) Merge top ER candidate via API
        cand = q["er_candidates"][0]
        before_count = self.client.get("/api/stats").get_json()["entities"]
        m_res = self.client.post(
            "/api/review/er/merge",
            json={
                "candidate_id": cand["candidate_id"],
                "entity_a": cand["entity_a"],
                "entity_b": cand["entity_b"],
                "score": cand["score"],
            },
        )
        self.assertEqual(m_res.status_code, 200)
        dec_id = m_res.get_json()["decision_id"]
        after_merge_count = m_res.get_json()["stats"]["entities"]
        self.assertEqual(after_merge_count, before_count - 1)

        # 2) Undo / Split the merge -> MUST restore exact entity count & block re-merge
        s_res = self.client.post("/api/review/er/split", json={"decision_id": dec_id})
        self.assertEqual(s_res.status_code, 200)
        after_split_count = s_res.get_json()["stats"]["entities"]
        self.assertEqual(after_split_count, before_count)

        # Re-run intelligence pass -> split pair MUST NOT come back as pending candidate!
        self.client.post("/api/intelligence/run")
        q2 = self.client.get("/api/review-queue").get_json()
        pair_set = {tuple(sorted((c["entity_a"], c["entity_b"]))) for c in q2["er_candidates"]}
        self.assertNotIn(tuple(sorted((cand["entity_a"], cand["entity_b"]))), pair_set)

        # 3) Verify an inferred edge via API
        inf = q["inferred_edges"][0]
        v_res = self.client.post(f"/api/review/edges/{inf['edge_id']}", json={"status": "verified"})
        self.assertEqual(v_res.status_code, 200)
        self.assertEqual(v_res.get_json()["edge"]["review_status"], "verified")


if __name__ == "__main__":
    unittest.main(verbosity=2)
