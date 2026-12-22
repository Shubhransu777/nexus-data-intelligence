"""Phase 1 Verification Suite: Multi-format parsing, provenance, idempotency, DLQ, pivots, API."""
from __future__ import annotations

import io
import json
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


class TestNexusPhase1(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        data_dir = Path(self.tmp.name) / "data"
        self.cfg = NexusConfig(
            backend="local",
            data_dir=data_dir,
            bronze_dir=data_dir / "bronze",
            db_path=data_dir / "db" / "nexus.sqlite3",
            workspace_id="test_ws",
        )
        self.app = create_app(self.cfg)
        self.client = self.app.test_client()
        self.ctx = self.app.extensions["nexus"]
        self.golden_dir = generate_golden(ROOT / "eval" / "golden_v1" / "files")

    def tearDown(self) -> None:
        self.ctx["store"].close()
        self.tmp.cleanup()

    def test_all_7_formats_and_100pct_provenance(self) -> None:
        res = self.ctx["pipeline"].ingest_directory(self.golden_dir, workspace_id="test_ws")
        self.assertEqual(len(res), 9)
        for r in res:
            self.assertEqual(r["status"], "indexed", f"Failed ingest for {r['filename']}: {r.get('error')}")

        stats = self.ctx["store"].stats("test_ws")
        self.assertEqual(stats["documents_indexed"], 9)
        self.assertEqual(stats["documents_failed"], 0)
        self.assertGreaterEqual(stats["cross_file_bridges"], 8)

        # Hard invariant: 100% of entities and edges MUST have provenance
        cov = stats["provenance_coverage"]
        self.assertEqual(cov["entity_coverage_pct"], 100.0)
        self.assertEqual(cov["edge_coverage_pct"], 100.0)

        # Verify blocked placeholders never entered the graph as Identifiers
        search_test = self.ctx["store"].search("test_ws", query="test@test.com")
        self.assertEqual(len([e for e in search_test["entities"] if e["object_type"] == "Identifier"]), 0)
        search_zero = self.ctx["store"].search("test_ws", query="000-000-0000")
        self.assertEqual(len([e for e in search_zero["entities"] if e["object_type"] == "Identifier"]), 0)

        # Verify normalized phone pivoted Elena Vance (CSV) <-> Priya Nair (CSV) & field_report.pdf
        phone_hits = self.ctx["store"].search("test_ws", query="+14155550199", object_types=["Identifier"])
        self.assertEqual(len(phone_hits["entities"]), 1)
        phone_ent = phone_hits["entities"][0]
        self.assertGreaterEqual(phone_ent["source_doc_count"], 3)  # CSV + JSON + PDF!

        # Verify shortest path across completely different files (Elena Vance -> CY1700... IBAN)
        elena = self.ctx["store"].search("test_ws", query="Elena Vance", object_types=["Person"])["entities"][0]
        cy_iban = self.ctx["store"].search("test_ws", query="CY17002001280000001200527600", object_types=["Account"])["entities"][0]
        path = self.ctx["store"].shortest_path("test_ws", elena["entity_id"], cy_iban["entity_id"], max_hops=6)
        self.assertTrue(path["found"], "Expected cross-file path from Elena Vance to offshore IBAN")
        self.assertLessEqual(path["hops"], 5)

        # Verify organization suffix normalization unified Acme Logistics LLC / Acme Logistics / Acme Logistics Corp
        acme_hits = self.ctx["store"].search("test_ws", query="Acme Logistics", object_types=["Organization"])["entities"]
        self.assertEqual(len(acme_hits), 1, f"Expected 1 unified Acme org, got: {[e['display_name'] for e in acme_hits]}")

    def test_idempotency_and_dlq(self) -> None:
        csv_bytes = (self.golden_dir / "contacts.csv").read_bytes()
        r1 = self.ctx["pipeline"].ingest_bytes("contacts.csv", csv_bytes, workspace_id="test_ws")
        self.assertEqual(r1["status"], "indexed")
        s1 = self.ctx["store"].stats("test_ws")

        # Uploading identical content must return duplicate without creating extra nodes/edges
        r2 = self.ctx["pipeline"].ingest_bytes("contacts_copy.csv", csv_bytes, workspace_id="test_ws")
        self.assertEqual(r2["status"], "duplicate")
        s2 = self.ctx["store"].stats("test_ws")
        self.assertEqual(s1["entities"], s2["entities"])
        self.assertEqual(s1["edges"], s2["edges"])

        # Corrupt PDF routes safely to DLQ
        bad_pdf = self.ctx["pipeline"].ingest_bytes("corrupt.pdf", b"not really a pdf", workspace_id="test_ws")
        self.assertEqual(bad_pdf["status"], "failed")

        # Unsupported extension routes safely to DLQ
        bad_ext = self.ctx["pipeline"].ingest_bytes("payload.exe", b"MZ\x90\x00", workspace_id="test_ws")
        self.assertEqual(bad_ext["status"], "failed")

        s3 = self.ctx["store"].stats("test_ws")
        self.assertEqual(s3["documents_failed"], 2)

    def test_api_endpoints_and_ui(self) -> None:
        # UI renders
        ui = self.client.get("/")
        self.assertEqual(ui.status_code, 200)
        self.assertIn(b"NEXUS", ui.data)

        # Health check
        h = self.client.get("/api/health").get_json()
        self.assertEqual(h["status"], "ok")
        self.assertIn(".pdf", h["supported_formats"])
        self.assertIn(".xlsx", h["supported_formats"])
        self.assertIn(".docx", h["supported_formats"])

        # Load golden pack via API
        lg = self.client.post("/api/load-golden")
        self.assertEqual(lg.status_code, 200)
        stats = lg.get_json()["stats"]
        self.assertEqual(stats["documents_indexed"], 9)

        # Upload a brand new file via multipart
        up = self.client.post(
            "/api/upload",
            data={"files": (io.BytesIO(b"Follow up with Elena Vance regarding INV-4410 and phone +1-415-555-0199."), "extra_note.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(up.status_code, 200)
        self.assertEqual(up.get_json()["results"][0]["status"], "indexed")

        # Graph & provenance endpoints
        g = self.client.get("/api/graph?limit=200").get_json()
        self.assertGreater(len(g["nodes"]), 15)
        self.assertGreater(len(g["edges"]), 15)

        first_edge = g["edges"][0]["edge_id"]
        ep = self.client.get(f"/api/edges/{first_edge}/provenance").get_json()
        self.assertGreaterEqual(len(ep["provenance"]), 1)

        first_ent = g["nodes"][0]["entity_id"]
        ent_detail = self.client.get(f"/api/entities/{first_ent}").get_json()
        self.assertGreaterEqual(len(ent_detail["provenance"]), 1)

        # Export GraphML & JSON
        gm = self.client.get("/api/export/graphml")
        self.assertEqual(gm.status_code, 200)
        self.assertIn(b"<graphml", gm.data)

        js = self.client.get("/api/export/json")
        self.assertEqual(js.status_code, 200)
        parsed = json.loads(js.data)
        self.assertIn("nodes", parsed)

        # Reset workspace
        rst = self.client.post("/api/reset")
        self.assertEqual(rst.status_code, 200)
        self.assertEqual(self.client.get("/api/stats").get_json()["entities"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
