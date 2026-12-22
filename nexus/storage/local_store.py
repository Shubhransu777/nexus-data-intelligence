"""Local SQLite + Graph Traversal Store (Zero-Docker Phase 1 MVP)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any

from nexus.storage.base import GraphStore
from packages.schemas.ir import ProvenanceRef, SourceDocument, utc_now_iso


def stable_edge_id(
    workspace_id: str, source_id: str, target_id: str, link_type: str, directed: bool
) -> str:
    a, b = (source_id, target_id) if directed else tuple(sorted((source_id, target_id)))
    digest = hashlib.sha256(f"{workspace_id}|{a}|{b}|{link_type}|{int(directed)}".encode()).hexdigest()
    return f"edg_{digest[:16]}"


def stable_entity_id(workspace_id: str, canonical_key: str) -> str:
    digest = hashlib.sha256(f"{workspace_id}|{canonical_key}".encode()).hexdigest()
    return f"ent_{digest[:16]}"


class LocalGraphStore(GraphStore):
    """Thread-safe SQLite-backed store with full provenance, FTS, and BFS graph engine."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;

                CREATE TABLE IF NOT EXISTS source_documents (
                    doc_id        TEXT PRIMARY KEY,
                    workspace_id  TEXT NOT NULL,
                    filename      TEXT NOT NULL,
                    mime_type     TEXT NOT NULL,
                    extension     TEXT NOT NULL,
                    size_bytes    INTEGER NOT NULL,
                    sha256        TEXT NOT NULL,
                    storage_uri   TEXT NOT NULL,
                    trust_tier    INTEGER NOT NULL DEFAULT 2,
                    markings      TEXT NOT NULL DEFAULT '["INTERNAL"]',
                    status        TEXT NOT NULL,
                    chunk_count   INTEGER NOT NULL DEFAULT 0,
                    entity_count  INTEGER NOT NULL DEFAULT 0,
                    edge_count    INTEGER NOT NULL DEFAULT 0,
                    error_detail  TEXT,
                    ingested_at   TEXT NOT NULL,
                    UNIQUE (workspace_id, sha256)
                );

                CREATE TABLE IF NOT EXISTS entities (
                    entity_id      TEXT PRIMARY KEY,
                    workspace_id   TEXT NOT NULL,
                    object_type    TEXT NOT NULL,
                    canonical_key  TEXT NOT NULL,
                    display_name   TEXT NOT NULL,
                    properties     TEXT NOT NULL DEFAULT '{}',
                    markings       TEXT NOT NULL DEFAULT '["INTERNAL"]',
                    timestamp      TEXT,
                    geo_json       TEXT,
                    merged_into    TEXT,
                    created_at     TEXT NOT NULL,
                    updated_at     TEXT NOT NULL,
                    UNIQUE (workspace_id, canonical_key)
                );

                CREATE INDEX IF NOT EXISTS idx_entities_ws_type
                    ON entities(workspace_id, object_type);

                CREATE TABLE IF NOT EXISTS edges (
                    edge_id          TEXT PRIMARY KEY,
                    workspace_id     TEXT NOT NULL,
                    source_id        TEXT NOT NULL,
                    target_id        TEXT NOT NULL,
                    link_type        TEXT NOT NULL,
                    discovery_method TEXT NOT NULL,
                    confidence       REAL NOT NULL,
                    directed         INTEGER NOT NULL DEFAULT 1,
                    markings         TEXT NOT NULL DEFAULT '["INTERNAL"]',
                    properties       TEXT NOT NULL DEFAULT '{}',
                    timestamp        TEXT,
                    review_status    TEXT NOT NULL DEFAULT 'auto',
                    evidence_count   INTEGER NOT NULL DEFAULT 1,
                    created_at       TEXT NOT NULL,
                    updated_at       TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_edges_ws_src ON edges(workspace_id, source_id);
                CREATE INDEX IF NOT EXISTS idx_edges_ws_tgt ON edges(workspace_id, target_id);
                CREATE INDEX IF NOT EXISTS idx_edges_ws_type ON edges(workspace_id, link_type);

                CREATE TABLE IF NOT EXISTS er_candidates (
                    candidate_id    TEXT PRIMARY KEY,
                    workspace_id    TEXT NOT NULL,
                    entity_a        TEXT NOT NULL,
                    entity_b        TEXT NOT NULL,
                    object_type     TEXT NOT NULL,
                    name_a          TEXT NOT NULL,
                    name_b          TEXT NOT NULL,
                    score           REAL NOT NULL,
                    band            TEXT NOT NULL,
                    breakdown       TEXT NOT NULL,
                    status          TEXT NOT NULL DEFAULT 'pending',
                    created_at      TEXT NOT NULL,
                    UNIQUE (workspace_id, entity_a, entity_b)
                );

                CREATE TABLE IF NOT EXISTS er_decisions (
                    decision_id      TEXT PRIMARY KEY,
                    workspace_id     TEXT NOT NULL,
                    entity_a         TEXT NOT NULL,
                    entity_b         TEXT NOT NULL,
                    survivor_id      TEXT,
                    absorbed_id      TEXT,
                    decision         TEXT NOT NULL,
                    score            REAL,
                    reason           TEXT,
                    repointed_edges  TEXT NOT NULL DEFAULT '[]',
                    active           INTEGER NOT NULL DEFAULT 1,
                    created_at       TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS provenance_refs (
                    prov_id           TEXT PRIMARY KEY,
                    subject_kind      TEXT NOT NULL,
                    subject_id        TEXT NOT NULL,
                    property_key      TEXT,
                    doc_id            TEXT NOT NULL,
                    filename          TEXT NOT NULL,
                    sha256            TEXT NOT NULL,
                    locator           TEXT NOT NULL,
                    raw_snippet       TEXT NOT NULL,
                    extractor_version TEXT NOT NULL,
                    confidence        REAL NOT NULL,
                    created_at        TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_prov_subject
                    ON provenance_refs(subject_kind, subject_id);
                CREATE INDEX IF NOT EXISTS idx_prov_doc
                    ON provenance_refs(doc_id);

                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id      TEXT PRIMARY KEY,
                    doc_id        TEXT NOT NULL,
                    workspace_id  TEXT NOT NULL,
                    filename      TEXT NOT NULL,
                    locator       TEXT NOT NULL,
                    text          TEXT NOT NULL,
                    created_at    TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def clear_workspace(self, workspace_id: str) -> None:
        with self._lock, self._conn:
            doc_ids = [
                r["doc_id"]
                for r in self._conn.execute(
                    "SELECT doc_id FROM source_documents WHERE workspace_id = ?", (workspace_id,)
                ).fetchall()
            ]
            if doc_ids:
                placeholders = ",".join("?" for _ in doc_ids)
                self._conn.execute(
                    f"DELETE FROM provenance_refs WHERE doc_id IN ({placeholders})", doc_ids
                )
            self._conn.execute("DELETE FROM er_candidates WHERE workspace_id = ?", (workspace_id,))
            self._conn.execute("DELETE FROM er_decisions WHERE workspace_id = ?", (workspace_id,))
            self._conn.execute("DELETE FROM chunks WHERE workspace_id = ?", (workspace_id,))
            self._conn.execute("DELETE FROM edges WHERE workspace_id = ?", (workspace_id,))
            self._conn.execute("DELETE FROM entities WHERE workspace_id = ?", (workspace_id,))
            self._conn.execute("DELETE FROM source_documents WHERE workspace_id = ?", (workspace_id,))

    # --- Documents & Chunks ---

    def get_document_by_hash(self, workspace_id: str, sha256: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM source_documents WHERE workspace_id = ? AND sha256 = ?",
                (workspace_id, sha256),
            ).fetchone()
            return self._row_to_doc(row) if row else None

    def upsert_document(self, doc: SourceDocument) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO source_documents (
                    doc_id, workspace_id, filename, mime_type, extension, size_bytes,
                    sha256, storage_uri, trust_tier, markings, status, chunk_count,
                    entity_count, edge_count, error_detail, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    status = excluded.status,
                    chunk_count = excluded.chunk_count,
                    entity_count = excluded.entity_count,
                    edge_count = excluded.edge_count,
                    error_detail = excluded.error_detail
                """,
                (
                    doc.doc_id,
                    doc.workspace_id,
                    doc.filename,
                    doc.mime_type,
                    doc.extension,
                    doc.size_bytes,
                    doc.sha256,
                    doc.storage_uri,
                    doc.trust_tier,
                    json.dumps(doc.markings),
                    doc.status,
                    doc.chunk_count,
                    doc.entity_count,
                    doc.edge_count,
                    json.dumps(doc.error_detail) if doc.error_detail is not None else None,
                    doc.ingested_at,
                ),
            )

    def list_documents(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM source_documents WHERE workspace_id = ? ORDER BY ingested_at DESC",
                (workspace_id,),
            ).fetchall()
            return [self._row_to_doc(r) for r in rows]

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM source_documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            return self._row_to_doc(row) if row else None

    def store_chunk(
        self, chunk_id: str, doc_id: str, workspace_id: str, filename: str, locator: dict[str, Any], text: str
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO chunks (chunk_id, doc_id, workspace_id, filename, locator, text, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (chunk_id, doc_id, workspace_id, filename, json.dumps(locator), text[:20000], utc_now_iso()),
            )

    # --- Entities ---

    def upsert_entity(
        self,
        *,
        entity_id: str,
        workspace_id: str,
        object_type: str,
        canonical_key: str,
        display_name: str,
        properties: dict[str, Any],
        markings: list[str],
        timestamp: str | None = None,
        geo: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT * FROM entities WHERE workspace_id = ? AND canonical_key = ?",
                (workspace_id, canonical_key),
            ).fetchone()
            if existing:
                old_props = json.loads(existing["properties"])
                merged_props = {**old_props}
                for k, v in properties.items():
                    if v is not None and v != "":
                        if k not in merged_props or merged_props[k] in (None, ""):
                            merged_props[k] = v
                        elif merged_props[k] != v:
                            # Keep alternate values under _alt_keys without losing data
                            alt = merged_props.get(f"{k}_all")
                            if isinstance(alt, list):
                                if v not in alt:
                                    alt.append(v)
                            else:
                                merged_props[f"{k}_all"] = [merged_props[k], v]
                merged_markings = sorted(set(json.loads(existing["markings"])) | set(markings))
                best_name = (
                    display_name
                    if len(display_name) > len(existing["display_name"]) and not display_name.isupper()
                    else existing["display_name"]
                )
                self._conn.execute(
                    """
                    UPDATE entities
                    SET display_name = ?, properties = ?, markings = ?,
                        timestamp = COALESCE(timestamp, ?),
                        geo_json = COALESCE(geo_json, ?),
                        updated_at = ?
                    WHERE entity_id = ?
                    """,
                    (
                        best_name,
                        json.dumps(merged_props),
                        json.dumps(merged_markings),
                        timestamp,
                        json.dumps(geo) if geo else None,
                        now,
                        existing["entity_id"],
                    ),
                )
                row = self._conn.execute(
                    "SELECT * FROM entities WHERE entity_id = ?", (existing["entity_id"],)
                ).fetchone()
            else:
                self._conn.execute(
                    """
                    INSERT INTO entities (
                        entity_id, workspace_id, object_type, canonical_key, display_name,
                        properties, markings, timestamp, geo_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entity_id,
                        workspace_id,
                        object_type,
                        canonical_key,
                        display_name,
                        json.dumps(properties),
                        json.dumps(sorted(set(markings))),
                        timestamp,
                        json.dumps(geo) if geo else None,
                        now,
                        now,
                    ),
                )
                row = self._conn.execute(
                    "SELECT * FROM entities WHERE entity_id = ?", (entity_id,)
                ).fetchone()
            return self._row_to_entity(row)

    def get_entity_by_key(self, workspace_id: str, canonical_key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM entities WHERE workspace_id = ? AND canonical_key = ?",
                (workspace_id, canonical_key),
            ).fetchone()
            return self._row_to_entity(row) if row else None

    def get_entity(self, entity_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM entities WHERE entity_id = ?", (entity_id,)
            ).fetchone()
            return self._row_to_entity(row) if row else None

    # --- Edges ---

    def upsert_edge(
        self,
        *,
        edge_id: str,
        workspace_id: str,
        source_id: str,
        target_id: str,
        link_type: str,
        discovery_method: str,
        confidence: float,
        directed: bool,
        markings: list[str],
        properties: dict[str, Any] | None = None,
        timestamp: str | None = None,
        review_status: str = "auto",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        props = properties or {}
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT * FROM edges WHERE edge_id = ?", (edge_id,)
            ).fetchone()
            if existing:
                old_conf = float(existing["confidence"])
                # Noisy-OR bounded confidence combination on distinct evidence
                new_conf = min(0.999, 1.0 - (1.0 - old_conf) * (1.0 - min(confidence, 0.99) * 0.5))
                merged_props = {**json.loads(existing["properties"]), **props}
                merged_markings = sorted(set(json.loads(existing["markings"])) | set(markings))
                self._conn.execute(
                    """
                    UPDATE edges
                    SET confidence = ?, markings = ?, properties = ?,
                        timestamp = COALESCE(timestamp, ?),
                        evidence_count = evidence_count + 1,
                        updated_at = ?
                    WHERE edge_id = ?
                    """,
                    (
                        round(new_conf, 4),
                        json.dumps(merged_markings),
                        json.dumps(merged_props),
                        timestamp,
                        now,
                        edge_id,
                    ),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO edges (
                        edge_id, workspace_id, source_id, target_id, link_type,
                        discovery_method, confidence, directed, markings, properties,
                        timestamp, review_status, evidence_count, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        edge_id,
                        workspace_id,
                        source_id,
                        target_id,
                        link_type,
                        discovery_method,
                        round(float(confidence), 4),
                        int(directed),
                        json.dumps(sorted(set(markings))),
                        json.dumps(props),
                        timestamp,
                        review_status,
                        now,
                        now,
                    ),
                )
            row = self._conn.execute("SELECT * FROM edges WHERE edge_id = ?", (edge_id,)).fetchone()
            return self._row_to_edge(row)

    # --- Provenance ---

    def add_provenance(self, prov: ProvenanceRef) -> None:
        with self._lock, self._conn:
            # Avoid duplicate identical provenance entries on same subject/doc/locator
            locator_json = json.dumps(prov.locator, sort_keys=True)
            exists = self._conn.execute(
                """
                SELECT 1 FROM provenance_refs
                WHERE subject_kind = ? AND subject_id = ? AND doc_id = ?
                  AND locator = ? AND COALESCE(property_key, '') = ?
                LIMIT 1
                """,
                (prov.subject_kind, prov.subject_id, prov.doc_id, locator_json, prov.property_key or ""),
            ).fetchone()
            if exists:
                return
            self._conn.execute(
                """
                INSERT INTO provenance_refs (
                    prov_id, subject_kind, subject_id, property_key, doc_id, filename,
                    sha256, locator, raw_snippet, extractor_version, confidence, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    prov.prov_id,
                    prov.subject_kind,
                    prov.subject_id,
                    prov.property_key,
                    prov.doc_id,
                    prov.filename,
                    prov.sha256,
                    locator_json,
                    prov.raw_snippet[:2000],
                    prov.extractor_version,
                    float(prov.confidence),
                    prov.created_at,
                ),
            )

    def get_provenance(self, subject_kind: str, subject_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM provenance_refs
                WHERE subject_kind = ? AND subject_id = ?
                ORDER BY created_at DESC
                """,
                (subject_kind, subject_id),
            ).fetchall()
            return [self._row_to_prov(r) for r in rows]

    def count_provenance_coverage(self, workspace_id: str) -> dict[str, Any]:
        """Verify our #1 invariant: 100% of entities and edges cite provenance."""
        with self._lock:
            total_entities = self._conn.execute(
                "SELECT COUNT(*) AS c FROM entities WHERE workspace_id = ?", (workspace_id,)
            ).fetchone()["c"]
            covered_entities = self._conn.execute(
                """
                SELECT COUNT(DISTINCT e.entity_id) AS c
                FROM entities e
                JOIN provenance_refs p ON p.subject_kind = 'entity' AND p.subject_id = e.entity_id
                WHERE e.workspace_id = ?
                """,
                (workspace_id,),
            ).fetchone()["c"]
            total_edges = self._conn.execute(
                "SELECT COUNT(*) AS c FROM edges WHERE workspace_id = ?", (workspace_id,)
            ).fetchone()["c"]
            covered_edges = self._conn.execute(
                """
                SELECT COUNT(DISTINCT g.edge_id) AS c
                FROM edges g
                JOIN provenance_refs p ON p.subject_kind = 'edge' AND p.subject_id = g.edge_id
                WHERE g.workspace_id = ?
                """,
                (workspace_id,),
            ).fetchone()["c"]
            return {
                "total_entities": total_entities,
                "covered_entities": covered_entities,
                "entity_coverage_pct": round(100.0 * covered_entities / total_entities, 2) if total_entities else 100.0,
                "total_edges": total_edges,
                "covered_edges": covered_edges,
                "edge_coverage_pct": round(100.0 * covered_edges / total_edges, 2) if total_edges else 100.0,
            }

    # --- Search ---

    def search(
        self,
        workspace_id: str,
        query: str = "",
        object_types: list[str] | None = None,
        doc_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        q = query.strip().lower()
        with self._lock:
            sql = "SELECT * FROM entities WHERE workspace_id = ? AND merged_into IS NULL"
            params: list[Any] = [workspace_id]
            if object_types:
                placeholders = ",".join("?" for _ in object_types)
                sql += f" AND object_type IN ({placeholders})"
                params.extend(object_types)
            if doc_id:
                sql += (
                    " AND entity_id IN (SELECT subject_id FROM provenance_refs "
                    "WHERE subject_kind = 'entity' AND doc_id = ?)"
                )
                params.append(doc_id)
            if q:
                sql += " AND (LOWER(display_name) LIKE ? OR LOWER(properties) LIKE ? OR LOWER(canonical_key) LIKE ?)"
                like = f"%{q}%"
                params.extend([like, like, like])
            sql += " ORDER BY updated_at DESC LIMIT ?"
            params.append(limit)
            entity_rows = self._conn.execute(sql, params).fetchall()
            entities = [self._row_to_entity(r) for r in entity_rows]

            # Attach degree + source doc count
            deg_map = self._degree_map(workspace_id)
            doc_counts = self._entity_doc_counts(workspace_id)
            for ent in entities:
                ent["degree"] = deg_map.get(ent["entity_id"], 0)
                ent["source_doc_count"] = doc_counts.get(ent["entity_id"], 0)

            chunk_hits: list[dict[str, Any]] = []
            if q:
                chunk_rows = self._conn.execute(
                    """
                    SELECT chunk_id, doc_id, filename, locator, text
                    FROM chunks
                    WHERE workspace_id = ? AND LOWER(text) LIKE ?
                    LIMIT 20
                    """,
                    (workspace_id, f"%{q}%"),
                ).fetchall()
                for cr in chunk_rows:
                    chunk_hits.append(
                        {
                            "chunk_id": cr["chunk_id"],
                            "doc_id": cr["doc_id"],
                            "filename": cr["filename"],
                            "locator": json.loads(cr["locator"]),
                            "snippet": self._highlight_window(cr["text"], q),
                        }
                    )

            return {"entities": entities, "chunks": chunk_hits, "total": len(entities)}

    # --- Graph Queries ---

    def get_graph(
        self,
        workspace_id: str,
        center_id: str | None = None,
        hops: int = 2,
        object_types: list[str] | None = None,
        link_types: list[str] | None = None,
        min_confidence: float = 0.0,
        doc_id: str | None = None,
        limit_nodes: int = 250,
    ) -> dict[str, Any]:
        with self._lock:
            e_rows = self._conn.execute(
                "SELECT * FROM entities WHERE workspace_id = ? AND merged_into IS NULL", (workspace_id,)
            ).fetchall()
            all_entities = {r["entity_id"]: self._row_to_entity(r) for r in e_rows}

            g_rows = self._conn.execute(
                "SELECT * FROM edges WHERE workspace_id = ? AND confidence >= ? AND review_status != 'rejected'",
                (workspace_id, float(min_confidence)),
            ).fetchall()
            all_edges = [self._row_to_edge(r) for r in g_rows]

            if link_types:
                lt_set = set(link_types)
                all_edges = [e for e in all_edges if e["link_type"] in lt_set]

            if doc_id:
                doc_ent_ids = {
                    r["subject_id"]
                    for r in self._conn.execute(
                        "SELECT DISTINCT subject_id FROM provenance_refs WHERE subject_kind='entity' AND doc_id=?",
                        (doc_id,),
                    ).fetchall()
                }
                doc_edge_ids = {
                    r["subject_id"]
                    for r in self._conn.execute(
                        "SELECT DISTINCT subject_id FROM provenance_refs WHERE subject_kind='edge' AND doc_id=?",
                        (doc_id,),
                    ).fetchall()
                }
                all_edges = [e for e in all_edges if e["edge_id"] in doc_edge_ids]
                allowed_by_doc = doc_ent_ids | {e["source_id"] for e in all_edges} | {e["target_id"] for e in all_edges}
                all_entities = {k: v for k, v in all_entities.items() if k in allowed_by_doc}

            # Compute full-workspace degree before filtering
            degree: Counter[str] = Counter()
            adj: dict[str, list[tuple[str, str]]] = defaultdict(list)
            for edge in all_edges:
                s, t = edge["source_id"], edge["target_id"]
                if s in all_entities and t in all_entities:
                    degree[s] += 1
                    degree[t] += 1
                    adj[s].append((t, edge["edge_id"]))
                    adj[t].append((s, edge["edge_id"]))

            # Optional BFS neighborhood slice
            if center_id and center_id in all_entities:
                visited: set[str] = {center_id}
                queue: deque[tuple[str, int]] = deque([(center_id, 0)])
                while queue and len(visited) < limit_nodes:
                    cur, depth = queue.popleft()
                    if depth >= hops:
                        continue
                    for nbr, _ in adj.get(cur, []):
                        if nbr not in visited:
                            visited.add(nbr)
                            queue.append((nbr, depth + 1))
                            if len(visited) >= limit_nodes:
                                break
                selected_ids = visited
            else:
                # Prioritize highest-degree / most connected entities (excluding noise if > limit)
                ranked = sorted(
                    all_entities.keys(),
                    key=lambda eid: (degree.get(eid, 0), all_entities[eid]["object_type"] != "Document"),
                    reverse=True,
                )
                selected_ids = set(ranked[:limit_nodes])

            if object_types:
                ot_set = set(object_types)
                selected_ids = {eid for eid in selected_ids if all_entities[eid]["object_type"] in ot_set}

            doc_counts = self._entity_doc_counts(workspace_id)
            nodes = []
            for eid in selected_ids:
                ent = dict(all_entities[eid])
                ent["degree"] = degree.get(eid, 0)
                ent["source_doc_count"] = doc_counts.get(eid, 0)
                ent["is_bridge"] = ent["source_doc_count"] >= 2
                nodes.append(ent)

            edges = [
                e for e in all_edges if e["source_id"] in selected_ids and e["target_id"] in selected_ids
            ]

            return {
                "nodes": nodes,
                "edges": edges,
                "truncated": len(all_entities) > limit_nodes,
                "total_workspace_nodes": len(all_entities),
                "total_workspace_edges": len(all_edges),
            }

    def shortest_path(
        self, workspace_id: str, source_id: str, target_id: str, max_hops: int = 6
    ) -> dict[str, Any]:
        with self._lock:
            if source_id == target_id:
                return {"found": True, "node_ids": [source_id], "edge_ids": [], "hops": 0}
            g_rows = self._conn.execute(
                "SELECT edge_id, source_id, target_id FROM edges WHERE workspace_id = ?", (workspace_id,)
            ).fetchall()
            adj: dict[str, list[tuple[str, str]]] = defaultdict(list)
            for r in g_rows:
                adj[r["source_id"]].append((r["target_id"], r["edge_id"]))
                adj[r["target_id"]].append((r["source_id"], r["edge_id"]))

            visited = {source_id}
            queue: deque[tuple[str, list[str], list[str]]] = deque([(source_id, [source_id], [])])
            while queue:
                cur, path_nodes, path_edges = queue.popleft()
                if len(path_edges) >= max_hops:
                    continue
                for nbr, eid in adj.get(cur, []):
                    if nbr in visited:
                        continue
                    next_nodes = path_nodes + [nbr]
                    next_edges = path_edges + [eid]
                    if nbr == target_id:
                        return {
                            "found": True,
                            "node_ids": next_nodes,
                            "edge_ids": next_edges,
                            "hops": len(next_edges),
                        }
                    visited.add(nbr)
                    queue.append((nbr, next_nodes, next_edges))
            return {"found": False, "node_ids": [], "edge_ids": [], "hops": None}

    def stats(self, workspace_id: str) -> dict[str, Any]:
        with self._lock:
            doc_count = self._conn.execute(
                "SELECT COUNT(*) AS c FROM source_documents WHERE workspace_id = ? AND status = 'indexed'",
                (workspace_id,),
            ).fetchone()["c"]
            failed_count = self._conn.execute(
                "SELECT COUNT(*) AS c FROM source_documents WHERE workspace_id = ? AND status = 'failed'",
                (workspace_id,),
            ).fetchone()["c"]
            entity_count = self._conn.execute(
                "SELECT COUNT(*) AS c FROM entities WHERE workspace_id = ? AND merged_into IS NULL", (workspace_id,)
            ).fetchone()["c"]
            edge_count = self._conn.execute(
                "SELECT COUNT(*) AS c FROM edges WHERE workspace_id = ? AND review_status != 'rejected'", (workspace_id,)
            ).fetchone()["c"]
            pending_er = self._conn.execute(
                "SELECT COUNT(*) AS c FROM er_candidates WHERE workspace_id = ? AND status = 'pending'", (workspace_id,)
            ).fetchone()["c"]
            pending_inf = self._conn.execute(
                "SELECT COUNT(*) AS c FROM edges WHERE workspace_id = ? AND review_status = 'inferred'", (workspace_id,)
            ).fetchone()["c"]
            active_merges = self._conn.execute(
                "SELECT COUNT(*) AS c FROM er_decisions WHERE workspace_id = ? AND decision IN ('manual_merge','auto_merge') AND active = 1", (workspace_id,)
            ).fetchone()["c"]
            prov_count = self._conn.execute(
                """
                SELECT COUNT(*) AS c FROM provenance_refs p
                JOIN source_documents d ON d.doc_id = p.doc_id
                WHERE d.workspace_id = ?
                """,
                (workspace_id,),
            ).fetchone()["c"]

            by_type = {
                r["object_type"]: r["c"]
                for r in self._conn.execute(
                    "SELECT object_type, COUNT(*) AS c FROM entities WHERE workspace_id = ? AND merged_into IS NULL GROUP BY object_type ORDER BY c DESC",
                    (workspace_id,),
                ).fetchall()
            }
            by_link = {
                r["link_type"]: r["c"]
                for r in self._conn.execute(
                    "SELECT link_type, COUNT(*) AS c FROM edges WHERE workspace_id = ? AND review_status != 'rejected' GROUP BY link_type ORDER BY c DESC",
                    (workspace_id,),
                ).fetchall()
            }
            by_method = {
                r["discovery_method"]: r["c"]
                for r in self._conn.execute(
                    "SELECT discovery_method, COUNT(*) AS c FROM edges WHERE workspace_id = ? AND review_status != 'rejected' GROUP BY discovery_method ORDER BY c DESC",
                    (workspace_id,),
                ).fetchall()
            }

            doc_counts = self._entity_doc_counts(workspace_id)
            bridge_entities = sum(1 for c in doc_counts.values() if c >= 2)
            deg_map = self._degree_map(workspace_id)
            top_hubs = []
            for eid, deg in deg_map.most_common(8):
                ent = self.get_entity(eid)
                if ent:
                    top_hubs.append(
                        {
                            "entity_id": eid,
                            "display_name": ent["display_name"],
                            "object_type": ent["object_type"],
                            "degree": deg,
                            "source_doc_count": doc_counts.get(eid, 0),
                        }
                    )

            return {
                "documents_indexed": doc_count,
                "documents_failed": failed_count,
                "entities": entity_count,
                "edges": edge_count,
                "provenance_refs": prov_count,
                "cross_file_bridges": bridge_entities,
                "review_pending": pending_er + pending_inf,
                "pending_er": pending_er,
                "pending_inferred_edges": pending_inf,
                "active_merges": active_merges,
                "entities_by_type": by_type,
                "edges_by_type": by_link,
                "edges_by_method": by_method,
                "top_hubs": top_hubs,
                "provenance_coverage": self.count_provenance_coverage(workspace_id),
            }

    # --- Export helpers ---

    def export_graphml(self, workspace_id: str) -> str:
        from xml.sax.saxutils import escape

        graph = self.get_graph(workspace_id, limit_nodes=5000)
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
            '  <key id="d0" for="node" attr.name="label" attr.type="string"/>',
            '  <key id="d1" for="node" attr.name="object_type" attr.type="string"/>',
            '  <key id="d2" for="edge" attr.name="link_type" attr.type="string"/>',
            '  <key id="d3" for="edge" attr.name="confidence" attr.type="double"/>',
            '  <key id="d4" for="edge" attr.name="discovery_method" attr.type="string"/>',
            '  <graph id="nexus" edgedefault="directed">',
        ]
        for n in graph["nodes"]:
            lines.append(f'    <node id="{escape(n["entity_id"])}">')
            lines.append(f'      <data key="d0">{escape(n["display_name"])}</data>')
            lines.append(f'      <data key="d1">{escape(n["object_type"])}</data>')
            lines.append("    </node>")
        for e in graph["edges"]:
            lines.append(
                f'    <edge id="{escape(e["edge_id"])}" source="{escape(e["source_id"])}" target="{escape(e["target_id"])}">'
            )
            lines.append(f'      <data key="d2">{escape(e["link_type"])}</data>')
            lines.append(f'      <data key="d3">{e["confidence"]}</data>')
            lines.append(f'      <data key="d4">{escape(e["discovery_method"])}</data>')
            lines.append("    </edge>")
        lines.append("  </graph>")
        lines.append("</graphml>")
        return "\n".join(lines)

    # --- Private helpers ---

    def _degree_map(self, workspace_id: str) -> Counter[str]:
        rows = self._conn.execute(
            "SELECT source_id, target_id FROM edges WHERE workspace_id = ?", (workspace_id,)
        ).fetchall()
        deg: Counter[str] = Counter()
        for r in rows:
            deg[r["source_id"]] += 1
            deg[r["target_id"]] += 1
        return deg

    def _entity_doc_counts(self, workspace_id: str) -> dict[str, int]:
        rows = self._conn.execute(
            """
            SELECT p.subject_id, COUNT(DISTINCT p.doc_id) AS c
            FROM provenance_refs p
            JOIN source_documents d ON d.doc_id = p.doc_id
            WHERE d.workspace_id = ? AND p.subject_kind = 'entity'
            GROUP BY p.subject_id
            """,
            (workspace_id,),
        ).fetchall()
        return {r["subject_id"]: r["c"] for r in rows}

    @staticmethod
    def _highlight_window(text: str, q: str, radius: int = 90) -> str:
        idx = text.lower().find(q)
        if idx < 0:
            return text[: radius * 2]
        start = max(0, idx - radius)
        end = min(len(text), idx + len(q) + radius)
        return ("..." if start > 0 else "") + text[start:end] + ("..." if end < len(text) else "")

    @staticmethod
    def _row_to_doc(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "doc_id": r["doc_id"],
            "workspace_id": r["workspace_id"],
            "filename": r["filename"],
            "mime_type": r["mime_type"],
            "extension": r["extension"],
            "size_bytes": r["size_bytes"],
            "sha256": r["sha256"],
            "storage_uri": r["storage_uri"],
            "trust_tier": r["trust_tier"],
            "markings": json.loads(r["markings"]),
            "status": r["status"],
            "chunk_count": r["chunk_count"],
            "entity_count": r["entity_count"],
            "edge_count": r["edge_count"],
            "error_detail": json.loads(r["error_detail"]) if r["error_detail"] else None,
            "ingested_at": r["ingested_at"],
        }

    @staticmethod
    def _row_to_entity(r: sqlite3.Row) -> dict[str, Any]:
        keys = set(r.keys())
        return {
            "entity_id": r["entity_id"],
            "workspace_id": r["workspace_id"],
            "object_type": r["object_type"],
            "canonical_key": r["canonical_key"],
            "display_name": r["display_name"],
            "properties": json.loads(r["properties"]),
            "markings": json.loads(r["markings"]),
            "timestamp": r["timestamp"],
            "geo": json.loads(r["geo_json"]) if r["geo_json"] else None,
            "merged_into": r["merged_into"] if "merged_into" in keys else None,
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    @staticmethod
    def _row_to_edge(r: sqlite3.Row) -> dict[str, Any]:
        keys = set(r.keys())
        return {
            "edge_id": r["edge_id"],
            "workspace_id": r["workspace_id"],
            "source_id": r["source_id"],
            "target_id": r["target_id"],
            "link_type": r["link_type"],
            "discovery_method": r["discovery_method"],
            "confidence": float(r["confidence"]),
            "directed": bool(r["directed"]),
            "markings": json.loads(r["markings"]),
            "properties": json.loads(r["properties"]),
            "timestamp": r["timestamp"],
            "review_status": r["review_status"] if "review_status" in keys else "auto",
            "evidence_count": r["evidence_count"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    # --- Phase 2: Entity Resolution, Reversible Merge Ledger & Review Queue ---

    def get_do_not_merge_pairs(self, workspace_id: str) -> set[tuple[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT entity_a, entity_b FROM er_decisions
                WHERE workspace_id = ? AND decision IN ('reject', 'split') AND active = 1
                """,
                (workspace_id,),
            ).fetchall()
            return {tuple(sorted((r["entity_a"], r["entity_b"]))) for r in rows}

    def is_edge_rejected(self, edge_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT review_status FROM edges WHERE edge_id = ?", (edge_id,)
            ).fetchone()
            return bool(row and row["review_status"] == "rejected")

    def sync_er_candidates(self, workspace_id: str, candidates: list[dict[str, Any]]) -> int:
        from packages.schemas.ir import new_id

        added = 0
        now = utc_now_iso()
        with self._lock, self._conn:
            for c in candidates:
                a, b = sorted((c["entity_a"], c["entity_b"]))
                existing = self._conn.execute(
                    "SELECT status FROM er_candidates WHERE workspace_id = ? AND entity_a = ? AND entity_b = ?",
                    (workspace_id, a, b),
                ).fetchone()
                if existing:
                    if existing["status"] == "pending":
                        self._conn.execute(
                            """
                            UPDATE er_candidates SET score = ?, band = ?, breakdown = ?
                            WHERE workspace_id = ? AND entity_a = ? AND entity_b = ?
                            """,
                            (c["score"], c["band"], json.dumps(c["breakdown"]), workspace_id, a, b),
                        )
                    continue
                self._conn.execute(
                    """
                    INSERT INTO er_candidates (
                        candidate_id, workspace_id, entity_a, entity_b, object_type,
                        name_a, name_b, score, band, breakdown, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        new_id("erc"),
                        workspace_id,
                        a,
                        b,
                        c["object_type"],
                        c["name_a"],
                        c["name_b"],
                        c["score"],
                        c["band"],
                        json.dumps(c["breakdown"]),
                        now,
                    ),
                )
                added += 1
        return added

    def merge_entities(
        self,
        workspace_id: str,
        entity_a: str,
        entity_b: str,
        *,
        candidate_id: str | None = None,
        reason: str = "Human-approved merge",
        score: float | None = None,
    ) -> dict[str, Any]:
        """Reversibly merge entity_b (absorbed) into entity_a (survivor), preserving both records."""
        from packages.schemas.ir import new_id

        with self._lock, self._conn:
            ea = self._conn.execute("SELECT * FROM entities WHERE entity_id = ?", (entity_a,)).fetchone()
            eb = self._conn.execute("SELECT * FROM entities WHERE entity_id = ?", (entity_b,)).fetchone()
            if not ea or not eb:
                raise ValueError("Both entities must exist to merge.")
            if ea["merged_into"] or eb["merged_into"]:
                raise ValueError("One of the entities is already merged.")
            if entity_a == entity_b:
                raise ValueError("Cannot merge an entity with itself.")

            # Pick survivor as longer / higher-quality display name
            survivor, absorbed = (ea, eb) if len(ea["display_name"]) >= len(eb["display_name"]) else (eb, ea)
            surv_id, abs_id = survivor["entity_id"], absorbed["entity_id"]
            now = utc_now_iso()

            # Track exact edge repoints so split/unmerge restores 100% cleanly!
            repointed: list[dict[str, str]] = []
            rel_edges = self._conn.execute(
                "SELECT edge_id, source_id, target_id FROM edges WHERE workspace_id = ? AND (source_id = ? OR target_id = ?)",
                (workspace_id, abs_id, abs_id),
            ).fetchall()
            for re_row in rel_edges:
                old_s, old_t = re_row["source_id"], re_row["target_id"]
                new_s = surv_id if old_s == abs_id else old_s
                new_t = surv_id if old_t == abs_id else old_t
                if new_s == new_t:
                    continue
                self._conn.execute(
                    "UPDATE edges SET source_id = ?, target_id = ?, updated_at = ? WHERE edge_id = ?",
                    (new_s, new_t, now, re_row["edge_id"]),
                )
                repointed.append({"edge_id": re_row["edge_id"], "old_source": old_s, "old_target": old_t})

            # Propagate markings & aliases onto survivor
            s_props = json.loads(survivor["properties"])
            aliases = list(s_props.get("aliases", []))
            if absorbed["display_name"] not in aliases and absorbed["display_name"] != survivor["display_name"]:
                aliases.append(absorbed["display_name"])
            s_props["aliases"] = aliases
            merged_markings = sorted(set(json.loads(survivor["markings"])) | set(json.loads(absorbed["markings"])))
            self._conn.execute(
                "UPDATE entities SET properties = ?, markings = ?, updated_at = ? WHERE entity_id = ?",
                (json.dumps(s_props), json.dumps(merged_markings), now, surv_id),
            )
            # Mark absorbed entity as merged (never deleted!)
            self._conn.execute(
                "UPDATE entities SET merged_into = ?, updated_at = ? WHERE entity_id = ?",
                (surv_id, now, abs_id),
            )

            # Copy absorbed provenance onto survivor so 100% lineage is preserved
            abs_provs = self._conn.execute(
                "SELECT * FROM provenance_refs WHERE subject_kind = 'entity' AND subject_id = ?", (abs_id,)
            ).fetchall()
            for p in abs_provs:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO provenance_refs (
                        prov_id, subject_kind, subject_id, property_key, doc_id, filename,
                        sha256, locator, raw_snippet, extractor_version, confidence, created_at
                    ) VALUES (?, 'entity', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("prv"), surv_id, p["property_key"], p["doc_id"], p["filename"],
                        p["sha256"], p["locator"], p["raw_snippet"], p["extractor_version"],
                        p["confidence"], now,
                    ),
                )

            decision_id = new_id("dec")
            pa, pb = sorted((entity_a, entity_b))
            self._conn.execute(
                """
                INSERT INTO er_decisions (
                    decision_id, workspace_id, entity_a, entity_b, survivor_id, absorbed_id,
                    decision, score, reason, repointed_edges, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'manual_merge', ?, ?, ?, 1, ?)
                """,
                (decision_id, workspace_id, pa, pb, surv_id, abs_id, score, reason, json.dumps(repointed), now),
            )
            if candidate_id:
                self._conn.execute("UPDATE er_candidates SET status = 'merged' WHERE candidate_id = ?", (candidate_id,))
            else:
                self._conn.execute(
                    "UPDATE er_candidates SET status = 'merged' WHERE workspace_id = ? AND entity_a = ? AND entity_b = ?",
                    (workspace_id, pa, pb),
                )
            return {
                "decision_id": decision_id,
                "survivor_id": surv_id,
                "absorbed_id": abs_id,
                "repointed_edges": len(repointed),
            }

    def split_decision(self, workspace_id: str, decision_id: str, reason: str = "Reversed by analyst") -> dict[str, Any]:
        """Reversibly undo a merge and add a permanent do_not_merge constraint."""
        from packages.schemas.ir import new_id

        with self._lock, self._conn:
            dec = self._conn.execute(
                "SELECT * FROM er_decisions WHERE decision_id = ? AND workspace_id = ?",
                (decision_id, workspace_id),
            ).fetchone()
            if not dec or dec["decision"] not in ("manual_merge", "auto_merge") or not dec["active"]:
                raise ValueError("Active merge decision not found.")
            now = utc_now_iso()
            abs_id = dec["absorbed_id"]
            repointed = json.loads(dec["repointed_edges"])
            for item in repointed:
                self._conn.execute(
                    "UPDATE edges SET source_id = ?, target_id = ?, updated_at = ? WHERE edge_id = ?",
                    (item["old_source"], item["old_target"], now, item["edge_id"]),
                )
            self._conn.execute("UPDATE entities SET merged_into = NULL, updated_at = ? WHERE entity_id = ?", (now, abs_id))
            self._conn.execute("UPDATE er_decisions SET active = 0 WHERE decision_id = ?", (decision_id,))
            # Store permanent negative constraint
            neg_id = new_id("dec")
            self._conn.execute(
                """
                INSERT INTO er_decisions (
                    decision_id, workspace_id, entity_a, entity_b, decision, reason, active, created_at
                ) VALUES (?, ?, ?, ?, 'split', ?, 1, ?)
                """,
                (neg_id, workspace_id, dec["entity_a"], dec["entity_b"], reason, now),
            )
            return {"status": "split", "restored_entity_id": abs_id, "restored_edges": len(repointed)}

    def reject_er_candidate(self, workspace_id: str, candidate_id: str, reason: str = "Not the same entity") -> dict[str, Any]:
        from packages.schemas.ir import new_id

        with self._lock, self._conn:
            c = self._conn.execute(
                "SELECT * FROM er_candidates WHERE candidate_id = ? AND workspace_id = ?",
                (candidate_id, workspace_id),
            ).fetchone()
            if not c:
                raise ValueError("Candidate not found.")
            now = utc_now_iso()
            self._conn.execute("UPDATE er_candidates SET status = 'rejected' WHERE candidate_id = ?", (candidate_id,))
            dec_id = new_id("dec")
            self._conn.execute(
                """
                INSERT INTO er_decisions (
                    decision_id, workspace_id, entity_a, entity_b, decision, score, reason, active, created_at
                ) VALUES (?, ?, ?, ?, 'reject', ?, ?, 1, ?)
                """,
                (dec_id, workspace_id, c["entity_a"], c["entity_b"], c["score"], reason, now),
            )
            return {"status": "rejected", "decision_id": dec_id}

    def review_edge(self, workspace_id: str, edge_id: str, status: str) -> dict[str, Any]:
        if status not in ("verified", "rejected", "inferred"):
            raise ValueError("Invalid edge review status.")
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM edges WHERE edge_id = ? AND workspace_id = ?", (edge_id, workspace_id)
            ).fetchone()
            if not row:
                raise ValueError("Edge not found.")
            new_conf = max(float(row["confidence"]), 0.98) if status == "verified" else float(row["confidence"])
            self._conn.execute(
                "UPDATE edges SET review_status = ?, confidence = ?, updated_at = ? WHERE edge_id = ?",
                (status, new_conf, utc_now_iso(), edge_id),
            )
            updated = self._conn.execute("SELECT * FROM edges WHERE edge_id = ?", (edge_id,)).fetchone()
            return self._row_to_edge(updated)

    def get_review_queue(self, workspace_id: str) -> dict[str, Any]:
        with self._lock:
            er_rows = self._conn.execute(
                """
                SELECT * FROM er_candidates
                WHERE workspace_id = ? AND status = 'pending'
                ORDER BY score DESC
                """,
                (workspace_id,),
            ).fetchall()
            er_candidates = [
                {
                    "candidate_id": r["candidate_id"],
                    "entity_a": r["entity_a"],
                    "entity_b": r["entity_b"],
                    "object_type": r["object_type"],
                    "name_a": r["name_a"],
                    "name_b": r["name_b"],
                    "score": float(r["score"]),
                    "band": r["band"],
                    "breakdown": json.loads(r["breakdown"]),
                    "created_at": r["created_at"],
                }
                for r in er_rows
            ]

            inf_rows = self._conn.execute(
                """
                SELECT g.*, a.display_name AS src_name, a.object_type AS src_type,
                       b.display_name AS tgt_name, b.object_type AS tgt_type
                FROM edges g
                JOIN entities a ON a.entity_id = g.source_id
                JOIN entities b ON b.entity_id = g.target_id
                WHERE g.workspace_id = ? AND g.review_status = 'inferred'
                ORDER BY g.confidence DESC
                LIMIT 40
                """,
                (workspace_id,),
            ).fetchall()
            inferred_edges = []
            for r in inf_rows:
                prov = self.get_provenance("edge", r["edge_id"])
                inferred_edges.append(
                    {
                        "edge_id": r["edge_id"],
                        "source_id": r["source_id"],
                        "target_id": r["target_id"],
                        "src_name": r["src_name"],
                        "src_type": r["src_type"],
                        "tgt_name": r["tgt_name"],
                        "tgt_type": r["tgt_type"],
                        "link_type": r["link_type"],
                        "discovery_method": r["discovery_method"],
                        "confidence": float(r["confidence"]),
                        "evidence": prov[:1],
                    }
                )

            hist_rows = self._conn.execute(
                """
                SELECT d.*, a.display_name AS name_a, b.display_name AS name_b
                FROM er_decisions d
                LEFT JOIN entities a ON a.entity_id = d.entity_a
                LEFT JOIN entities b ON b.entity_id = d.entity_b
                WHERE d.workspace_id = ?
                ORDER BY d.created_at DESC
                LIMIT 30
                """,
                (workspace_id,),
            ).fetchall()
            history = [
                {
                    "decision_id": r["decision_id"],
                    "entity_a": r["entity_a"],
                    "entity_b": r["entity_b"],
                    "name_a": r["name_a"] or r["entity_a"],
                    "name_b": r["name_b"] or r["entity_b"],
                    "decision": r["decision"],
                    "score": float(r["score"]) if r["score"] is not None else None,
                    "reason": r["reason"],
                    "active": bool(r["active"]),
                    "created_at": r["created_at"],
                }
                for r in hist_rows
            ]
            return {
                "er_candidates": er_candidates,
                "inferred_edges": inferred_edges,
                "history": history,
                "pending_total": len(er_candidates) + len(inferred_edges),
            }

    @staticmethod
    def _row_to_prov(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "prov_id": r["prov_id"],
            "subject_kind": r["subject_kind"],
            "subject_id": r["subject_id"],
            "property_key": r["property_key"],
            "doc_id": r["doc_id"],
            "filename": r["filename"],
            "sha256": r["sha256"],
            "locator": json.loads(r["locator"]),
            "raw_snippet": r["raw_snippet"],
            "extractor_version": r["extractor_version"],
            "confidence": float(r["confidence"]),
            "created_at": r["created_at"],
        }
