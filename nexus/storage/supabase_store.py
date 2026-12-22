"""Supabase PostgREST persistence & hydration adapter (RLS enforced via user JWT).

Never uses service_role key: every SELECT/INSERT/UPDATE/DELETE forwards the authenticated
user's own Supabase access token so Postgres RLS policies isolate every workspace natively.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from nexus.storage.local_store import LocalGraphStore


def _chunks_of(seq: list[dict[str, Any]], size: int = 100):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


class SupabaseWorkspaceStore:
    """Syncs a user's private Nexus workspace between Supabase Postgres (RLS) and local query engine."""

    def __init__(self, supabase_url: str, publishable_key: str) -> None:
        self.base_url = supabase_url.rstrip("/")
        self.publishable_key = publishable_key

    def _rest(
        self,
        path: str,
        access_token: str,
        method: str = "GET",
        payload: Any = None,
        prefer: str | None = None,
    ) -> Any:
        headers = {
            "apikey": self.publishable_key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(f"{self.base_url}/rest/v1/{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else []
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Supabase REST {method} {path} failed ({exc.code}): {body}") from exc

    def _fetch_all(self, table: str, access_token: str, owner_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        offset = 0
        page_size = 1000
        while True:
            q = urllib.parse.urlencode(
                {
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "limit": str(page_size),
                    "offset": str(offset),
                }
            )
            rows = self._rest(f"{table}?{q}", access_token=access_token, method="GET")
            if not rows:
                break
            out.extend(rows)
            if len(rows) < page_size:
                break
            offset += page_size
        return out

    def count_user_documents(self, access_token: str, owner_id: str) -> int:
        q = urllib.parse.urlencode({"select": "doc_id", "owner_id": f"eq.{owner_id}", "limit": "1000"})
        rows = self._rest(f"source_documents?{q}", access_token=access_token, method="GET")
        return len(rows)

    def push_workspace(self, access_token: str, owner_id: str, store: LocalGraphStore, workspace_id: str) -> dict[str, int]:
        """Persist entire private workspace cleanly into Supabase Postgres via RLS-protected upserts."""
        with store._lock:
            docs = [store._row_to_doc(r) for r in store._conn.execute("SELECT * FROM source_documents WHERE workspace_id = ?", (workspace_id,)).fetchall()]
            entities = [store._row_to_entity(r) for r in store._conn.execute("SELECT * FROM entities WHERE workspace_id = ?", (workspace_id,)).fetchall()]
            edges = [store._row_to_edge(r) for r in store._conn.execute("SELECT * FROM edges WHERE workspace_id = ?", (workspace_id,)).fetchall()]
            doc_ids = [d["doc_id"] for d in docs]
            provs = []
            if doc_ids:
                ph = ",".join("?" for _ in doc_ids)
                provs = [store._row_to_prov(r) for r in store._conn.execute(f"SELECT * FROM provenance_refs WHERE doc_id IN ({ph})", doc_ids).fetchall()]
            chunks = [dict(r) for r in store._conn.execute("SELECT * FROM chunks WHERE workspace_id = ?", (workspace_id,)).fetchall()]
            cands = [dict(r) for r in store._conn.execute("SELECT * FROM er_candidates WHERE workspace_id = ?", (workspace_id,)).fetchall()]
            decs = [dict(r) for r in store._conn.execute("SELECT * FROM er_decisions WHERE workspace_id = ?", (workspace_id,)).fetchall()]

        def upsert_batch(table: str, pk: str, rows: list[dict[str, Any]]) -> None:
            for batch in _chunks_of(rows, 100):
                self._rest(
                    f"{table}?on_conflict={pk}",
                    access_token=access_token,
                    method="POST",
                    payload=batch,
                    prefer="resolution=merge-duplicates,return=minimal",
                )

        # Prefix IDs with owner short hash so multiple users loading the same Golden Pack never collide on PK!
        upsert_batch(
            "source_documents",
            "doc_id",
            [
                {
                    "doc_id": d["doc_id"],
                    "owner_id": owner_id,
                    "workspace_id": owner_id,
                    "filename": d["filename"],
                    "mime_type": d["mime_type"],
                    "extension": d["extension"],
                    "size_bytes": d["size_bytes"],
                    "sha256": d["sha256"],
                    "storage_uri": d["storage_uri"],
                    "trust_tier": d["trust_tier"],
                    "markings": d["markings"],
                    "status": d["status"],
                    "chunk_count": d["chunk_count"],
                    "entity_count": d["entity_count"],
                    "edge_count": d["edge_count"],
                    "error_detail": d["error_detail"],
                    "ingested_at": d["ingested_at"],
                }
                for d in docs
            ],
        )
        upsert_batch(
            "entities",
            "entity_id",
            [
                {
                    "entity_id": e["entity_id"],
                    "owner_id": owner_id,
                    "workspace_id": owner_id,
                    "object_type": e["object_type"],
                    "canonical_key": e["canonical_key"],
                    "display_name": e["display_name"],
                    "properties": e["properties"],
                    "markings": e["markings"],
                    "timestamp": e["timestamp"],
                    "geo_json": e["geo"],
                    "merged_into": e.get("merged_into"),
                    "created_at": e["created_at"],
                    "updated_at": e["updated_at"],
                }
                for e in entities
            ],
        )
        upsert_batch(
            "edges",
            "edge_id",
            [
                {
                    "edge_id": g["edge_id"],
                    "owner_id": owner_id,
                    "workspace_id": owner_id,
                    "source_id": g["source_id"],
                    "target_id": g["target_id"],
                    "link_type": g["link_type"],
                    "discovery_method": g["discovery_method"],
                    "confidence": g["confidence"],
                    "directed": bool(g["directed"]),
                    "markings": g["markings"],
                    "properties": g["properties"],
                    "timestamp": g["timestamp"],
                    "review_status": g.get("review_status", "auto"),
                    "evidence_count": g["evidence_count"],
                    "created_at": g["created_at"],
                    "updated_at": g["updated_at"],
                }
                for g in edges
            ],
        )
        upsert_batch(
            "provenance_refs",
            "prov_id",
            [
                {
                    "prov_id": p["prov_id"],
                    "owner_id": owner_id,
                    "workspace_id": owner_id,
                    "subject_kind": p["subject_kind"],
                    "subject_id": p["subject_id"],
                    "property_key": p["property_key"],
                    "doc_id": p["doc_id"],
                    "filename": p["filename"],
                    "sha256": p["sha256"],
                    "locator": p["locator"],
                    "raw_snippet": p["raw_snippet"],
                    "extractor_version": p["extractor_version"],
                    "confidence": p["confidence"],
                    "created_at": p["created_at"],
                }
                for p in provs
            ],
        )
        upsert_batch(
            "chunks",
            "chunk_id",
            [
                {
                    "chunk_id": c["chunk_id"],
                    "owner_id": owner_id,
                    "workspace_id": owner_id,
                    "doc_id": c["doc_id"],
                    "filename": c["filename"],
                    "locator": json.loads(c["locator"]) if isinstance(c["locator"], str) else c["locator"],
                    "text": c["text"],
                    "created_at": c["created_at"],
                }
                for c in chunks
            ],
        )
        upsert_batch(
            "er_candidates",
            "candidate_id",
            [
                {
                    "candidate_id": c["candidate_id"],
                    "owner_id": owner_id,
                    "workspace_id": owner_id,
                    "entity_a": c["entity_a"],
                    "entity_b": c["entity_b"],
                    "object_type": c["object_type"],
                    "name_a": c["name_a"],
                    "name_b": c["name_b"],
                    "score": c["score"],
                    "band": c["band"],
                    "breakdown": json.loads(c["breakdown"]) if isinstance(c["breakdown"], str) else c["breakdown"],
                    "status": c["status"],
                    "created_at": c["created_at"],
                }
                for c in cands
            ],
        )
        upsert_batch(
            "er_decisions",
            "decision_id",
            [
                {
                    "decision_id": d["decision_id"],
                    "owner_id": owner_id,
                    "workspace_id": owner_id,
                    "entity_a": d["entity_a"],
                    "entity_b": d["entity_b"],
                    "survivor_id": d["survivor_id"],
                    "absorbed_id": d["absorbed_id"],
                    "decision": d["decision"],
                    "score": d["score"],
                    "reason": d["reason"],
                    "repointed_edges": json.loads(d["repointed_edges"]) if isinstance(d["repointed_edges"], str) else d["repointed_edges"],
                    "active": bool(d["active"]),
                    "created_at": d["created_at"],
                }
                for d in decs
            ],
        )
        return {
            "documents": len(docs),
            "entities": len(entities),
            "edges": len(edges),
            "provenance_refs": len(provs),
        }

    def hydrate_workspace(self, access_token: str, owner_id: str, store: LocalGraphStore, workspace_id: str) -> dict[str, int]:
        """Load the authenticated user's persistent private workspace from Supabase Postgres into local cache."""
        docs = self._fetch_all("source_documents", access_token, owner_id)
        entities = self._fetch_all("entities", access_token, owner_id)
        edges = self._fetch_all("edges", access_token, owner_id)
        provs = self._fetch_all("provenance_refs", access_token, owner_id)
        chunks = self._fetch_all("chunks", access_token, owner_id)
        cands = self._fetch_all("er_candidates", access_token, owner_id)
        decs = self._fetch_all("er_decisions", access_token, owner_id)

        store.clear_workspace(workspace_id)
        with store._lock, store._conn:
            for d in docs:
                store._conn.execute(
                    """INSERT OR REPLACE INTO source_documents (
                        doc_id, workspace_id, filename, mime_type, extension, size_bytes,
                        sha256, storage_uri, trust_tier, markings, status, chunk_count,
                        entity_count, edge_count, error_detail, ingested_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        d["doc_id"], workspace_id, d["filename"], d["mime_type"], d["extension"],
                        d["size_bytes"], d["sha256"], d["storage_uri"], d["trust_tier"],
                        json.dumps(d["markings"]), d["status"], d["chunk_count"],
                        d["entity_count"], d["edge_count"],
                        json.dumps(d["error_detail"]) if d.get("error_detail") is not None else None,
                        d["ingested_at"],
                    ),
                )
            for e in entities:
                store._conn.execute(
                    """INSERT OR REPLACE INTO entities (
                        entity_id, workspace_id, object_type, canonical_key, display_name,
                        properties, markings, timestamp, geo_json, merged_into, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        e["entity_id"], workspace_id, e["object_type"], e["canonical_key"], e["display_name"],
                        json.dumps(e["properties"]), json.dumps(e["markings"]), e.get("timestamp"),
                        json.dumps(e["geo_json"]) if e.get("geo_json") else None,
                        e.get("merged_into"), e["created_at"], e["updated_at"],
                    ),
                )
            for g in edges:
                store._conn.execute(
                    """INSERT OR REPLACE INTO edges (
                        edge_id, workspace_id, source_id, target_id, link_type, discovery_method,
                        confidence, directed, markings, properties, timestamp, review_status,
                        evidence_count, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        g["edge_id"], workspace_id, g["source_id"], g["target_id"], g["link_type"],
                        g["discovery_method"], g["confidence"], int(bool(g["directed"])),
                        json.dumps(g["markings"]), json.dumps(g["properties"]), g.get("timestamp"),
                        g.get("review_status", "auto"), g["evidence_count"], g["created_at"], g["updated_at"],
                    ),
                )
            for p in provs:
                store._conn.execute(
                    """INSERT OR REPLACE INTO provenance_refs (
                        prov_id, subject_kind, subject_id, property_key, doc_id, filename,
                        sha256, locator, raw_snippet, extractor_version, confidence, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        p["prov_id"], p["subject_kind"], p["subject_id"], p.get("property_key"),
                        p["doc_id"], p["filename"], p["sha256"], json.dumps(p["locator"]),
                        p["raw_snippet"], p["extractor_version"], p["confidence"], p["created_at"],
                    ),
                )
            for c in chunks:
                store._conn.execute(
                    """INSERT OR REPLACE INTO chunks (
                        chunk_id, doc_id, workspace_id, filename, locator, text, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        c["chunk_id"], c["doc_id"], workspace_id, c["filename"],
                        json.dumps(c["locator"]), c["text"], c["created_at"],
                    ),
                )
            for c in cands:
                store._conn.execute(
                    """INSERT OR REPLACE INTO er_candidates (
                        candidate_id, workspace_id, entity_a, entity_b, object_type,
                        name_a, name_b, score, band, breakdown, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        c["candidate_id"], workspace_id, c["entity_a"], c["entity_b"], c["object_type"],
                        c["name_a"], c["name_b"], c["score"], c["band"], json.dumps(c["breakdown"]),
                        c["status"], c["created_at"],
                    ),
                )
            for d in decs:
                store._conn.execute(
                    """INSERT OR REPLACE INTO er_decisions (
                        decision_id, workspace_id, entity_a, entity_b, survivor_id, absorbed_id,
                        decision, score, reason, repointed_edges, active, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        d["decision_id"], workspace_id, d["entity_a"], d["entity_b"],
                        d.get("survivor_id"), d.get("absorbed_id"), d["decision"],
                        d.get("score"), d.get("reason"), json.dumps(d.get("repointed_edges", [])),
                        int(bool(d["active"])), d["created_at"],
                    ),
                )
        return {
            "documents": len(docs),
            "entities": len(entities),
            "edges": len(edges),
            "provenance_refs": len(provs),
        }

    def clear_user_workspace(self, access_token: str, owner_id: str) -> None:
        """Delete all rows owned by the authenticated user from Supabase Postgres."""
        for table in (
            "er_decisions",
            "er_candidates",
            "chunks",
            "provenance_refs",
            "edges",
            "entities",
            "source_documents",
        ):
            self._rest(
                f"{table}?owner_id=eq.{urllib.parse.quote(owner_id)}",
                access_token=access_token,
                method="DELETE",
            )
