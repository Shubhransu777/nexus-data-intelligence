"""Idempotent ingestion pipeline: Bronze -> Parse -> Extract -> Link -> Provenance."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from nexus.config import NexusConfig
from nexus.extractors.deterministic import extract_identifiers
from nexus.extractors.schema_mapper import map_chunk_to_mentions
from nexus.linkers.cooccurrence import run_phase2_intelligence
from nexus.linkers.identifier_pivot import run_cross_file_linking
from nexus.parsers.registry import ParserRegistry, detect_mime_and_ext
from nexus.storage.bronze import LocalBronzeStore
from nexus.storage.local_store import LocalGraphStore, stable_edge_id, stable_entity_id
from packages.schemas.ir import ProvenanceRef, SourceDocument, new_id


class IngestionPipeline:
    """Orchestrates multi-format ingestion with idempotency, DLQ isolation, and 100% provenance."""

    def __init__(self, config: NexusConfig, bronze: LocalBronzeStore, store: LocalGraphStore) -> None:
        self.config = config
        self.bronze = bronze
        self.store = store
        self.parsers = ParserRegistry()

    def ingest_bytes(
        self,
        filename: str,
        data: bytes,
        *,
        workspace_id: str | None = None,
        markings: list[str] | None = None,
        trust_tier: int = 2,
        run_linker: bool = True,
    ) -> dict[str, Any]:
        ws = workspace_id or self.config.workspace_id
        doc_markings = sorted(set(markings or ["INTERNAL"]))
        sha256 = hashlib.sha256(data).hexdigest()

        # Guardrail 1: file size limit
        if len(data) > self.config.max_upload_bytes:
            return {
                "status": "failed",
                "filename": filename,
                "error": f"File exceeds max upload limit ({self.config.max_upload_bytes} bytes).",
            }

        # Guardrail 2: idempotent SHA-256 deduplication
        existing = self.store.get_document_by_hash(ws, sha256)
        if existing:
            return {
                "status": "duplicate",
                "filename": filename,
                "sha256": sha256,
                "document": existing,
                "message": f"Identical content already ingested as '{existing['filename']}'.",
            }

        mime, ext = detect_mime_and_ext(filename, data)
        storage_uri = self.bronze.put_bytes(data, ext, sha256)
        doc_id = new_id("doc")
        doc = SourceDocument(
            doc_id=doc_id,
            workspace_id=ws,
            filename=filename,
            mime_type=mime,
            extension=ext,
            size_bytes=len(data),
            sha256=sha256,
            storage_uri=storage_uri,
            trust_tier=trust_tier,
            markings=doc_markings,
            status="parsing",
        )
        self.store.upsert_document(doc)

        try:
            mime, ext, chunks = self.parsers.parse(data, doc_id, filename, sha256)
            doc.mime_type = mime
            doc.extension = ext
            doc.chunk_count = len(chunks)

            # Create first-class Document node in graph
            doc_canonical_key = f"document::{sha256}"
            doc_ent_id = stable_entity_id(ws, doc_canonical_key)
            self.store.upsert_entity(
                entity_id=doc_ent_id,
                workspace_id=ws,
                object_type="Document",
                canonical_key=doc_canonical_key,
                display_name=filename,
                properties={
                    "doc_id": doc_id,
                    "sha256": sha256,
                    "mime_type": mime,
                    "size_bytes": len(data),
                    "chunk_count": len(chunks),
                    "trust_tier": trust_tier,
                },
                markings=doc_markings,
            )
            self.store.add_provenance(
                ProvenanceRef(
                    prov_id=new_id("prv"),
                    subject_kind="entity",
                    subject_id=doc_ent_id,
                    doc_id=doc_id,
                    filename=filename,
                    sha256=sha256,
                    locator={"file": filename, "format": ext.lstrip(".")},
                    raw_snippet=f"Source file {filename} ({len(data)} bytes, sha256={sha256[:12]}...)",
                    extractor_version="ingest-v1",
                    confidence=1.0,
                )
            )

            seen_entities: set[str] = {doc_ent_id}
            seen_edges: set[str] = set()
            key_to_entity_id: dict[str, str] = {doc_canonical_key: doc_ent_id}

            for chunk in chunks:
                self.store.store_chunk(
                    chunk.chunk_id, doc_id, ws, filename, chunk.locator, chunk.text
                )
                signals = extract_identifiers(chunk)
                mentions, relations = map_chunk_to_mentions(chunk, signals)

                for m in mentions:
                    eid = stable_entity_id(ws, m.normalized_key)
                    self.store.upsert_entity(
                        entity_id=eid,
                        workspace_id=ws,
                        object_type=m.object_type,
                        canonical_key=m.normalized_key,
                        display_name=m.display_name,
                        properties=m.properties,
                        markings=doc_markings,
                        timestamp=m.timestamp,
                        geo=m.geo,
                    )
                    key_to_entity_id[m.normalized_key] = eid
                    seen_entities.add(eid)
                    self.store.add_provenance(
                        ProvenanceRef(
                            prov_id=new_id("prv"),
                            subject_kind="entity",
                            subject_id=eid,
                            doc_id=doc_id,
                            filename=filename,
                            sha256=sha256,
                            locator=m.locator,
                            raw_snippet=m.raw_snippet,
                            extractor_version=m.extractor,
                            confidence=m.confidence,
                        )
                    )

                    # Connect Identifiers found directly in unstructured text to their source Document
                    if not chunk.structured_kv and m.object_type == "Identifier":
                        ment_edge_id = stable_edge_id(ws, eid, doc_ent_id, "MENTIONED_IN", directed=True)
                        self.store.upsert_edge(
                            edge_id=ment_edge_id,
                            workspace_id=ws,
                            source_id=eid,
                            target_id=doc_ent_id,
                            link_type="MENTIONED_IN",
                            discovery_method="mention",
                            confidence=m.confidence,
                            directed=True,
                            markings=doc_markings,
                        )
                        seen_edges.add(ment_edge_id)
                        self.store.add_provenance(
                            ProvenanceRef(
                                prov_id=new_id("prv"),
                                subject_kind="edge",
                                subject_id=ment_edge_id,
                                doc_id=doc_id,
                                filename=filename,
                                sha256=sha256,
                                locator=m.locator,
                                raw_snippet=m.raw_snippet,
                                extractor_version=m.extractor,
                                confidence=m.confidence,
                            )
                        )

                for r in relations:
                    src_id = key_to_entity_id.get(r.source_key) or stable_entity_id(ws, r.source_key)
                    tgt_id = key_to_entity_id.get(r.target_key) or stable_entity_id(ws, r.target_key)
                    if src_id == tgt_id:
                        continue
                    # Only emit edge if both endpoints exist
                    if not self.store.get_entity(src_id) or not self.store.get_entity(tgt_id):
                        continue
                    edge_id = stable_edge_id(ws, src_id, tgt_id, r.link_type, directed=r.directed)
                    self.store.upsert_edge(
                        edge_id=edge_id,
                        workspace_id=ws,
                        source_id=src_id,
                        target_id=tgt_id,
                        link_type=r.link_type,
                        discovery_method=r.discovery_method,
                        confidence=r.confidence,
                        directed=r.directed,
                        markings=doc_markings,
                        properties=r.properties,
                        timestamp=r.timestamp,
                    )
                    seen_edges.add(edge_id)
                    self.store.add_provenance(
                        ProvenanceRef(
                            prov_id=new_id("prv"),
                            subject_kind="edge",
                            subject_id=edge_id,
                            doc_id=doc_id,
                            filename=filename,
                            sha256=sha256,
                            locator=r.locator,
                            raw_snippet=r.raw_snippet,
                            extractor_version=r.extractor,
                            confidence=r.confidence,
                        )
                    )

            doc.status = "indexed"
            doc.entity_count = len(seen_entities)
            doc.edge_count = len(seen_edges)
            self.store.upsert_document(doc)

            linked_count = 0
            phase2_report: dict[str, Any] = {}
            if run_linker:
                linked_count = run_cross_file_linking(self.store, ws)
                phase2_report = run_phase2_intelligence(self.store, ws)

            return {
                "status": "indexed",
                "filename": filename,
                "doc_id": doc_id,
                "chunks": len(chunks),
                "entities": len(seen_entities),
                "edges": len(seen_edges),
                "cross_links_updated": linked_count,
                "phase2": phase2_report,
                "document": doc.to_dict(),
            }
        except Exception as exc:
            # Dead-Letter Queue: isolate bad/corrupt file cleanly
            doc.status = "failed"
            doc.error_detail = {"type": type(exc).__name__, "message": str(exc)}
            self.store.upsert_document(doc)
            return {
                "status": "failed",
                "filename": filename,
                "doc_id": doc_id,
                "error": str(exc),
                "document": doc.to_dict(),
            }

    def ingest_directory(self, directory: Path, *, workspace_id: str | None = None) -> list[dict[str, Any]]:
        ws = workspace_id or self.config.workspace_id
        results: list[dict[str, Any]] = []
        files = sorted(p for p in directory.iterdir() if p.is_file())
        for path in files:
            res = self.ingest_bytes(
                path.name, path.read_bytes(), workspace_id=ws, run_linker=False
            )
            results.append(res)
        # Single cross-file link + Phase 2 intelligence pass after entire batch is loaded
        run_cross_file_linking(self.store, ws)
        run_phase2_intelligence(self.store, ws)
        return results
