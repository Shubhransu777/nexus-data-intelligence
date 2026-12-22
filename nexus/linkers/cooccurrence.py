"""Phase 2 Co-occurrence & Grounded Relation Linker."""
from __future__ import annotations

import json
import re
from typing import Any

from nexus.extractors.relations_grounded import extract_grounded_relations
from nexus.storage.local_store import LocalGraphStore, stable_edge_id
from packages.schemas.ir import ProvenanceRef, new_id


def run_phase2_intelligence(store: LocalGraphStore, workspace_id: str) -> dict[str, Any]:
    """
    Runs Phase 2 unstructured intelligence passes across stored text chunks:
    1) Grounded Relation Extraction (verbatim span verified, zero hallucination)
    2) Co-occurrence discovery for Person/Organization pairs inside same paragraph/page
    3) Probabilistic Fuzzy Entity Resolution blocking & candidate queueing
    """
    from nexus.resolution.er_engine import find_resolution_candidates

    with store._lock:
        entities = [
            store._row_to_entity(r)
            for r in store._conn.execute(
                "SELECT * FROM entities WHERE workspace_id = ? AND merged_into IS NULL",
                (workspace_id,),
            ).fetchall()
        ]
        edges = [
            store._row_to_edge(r)
            for r in store._conn.execute(
                "SELECT * FROM edges WHERE workspace_id = ?", (workspace_id,)
            ).fetchall()
        ]
        chunks = store._conn.execute(
            "SELECT chunk_id, doc_id, filename, locator, text FROM chunks WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()

    ent_by_id = {e["entity_id"]: e for e in entities}
    doc_sha = {
        r["doc_id"]: r["sha256"]
        for r in store._conn.execute(
            "SELECT doc_id, sha256 FROM source_documents WHERE workspace_id = ?", (workspace_id,)
        ).fetchall()
    }
    doc_markings = {
        r["doc_id"]: json.loads(r["markings"])
        for r in store._conn.execute(
            "SELECT doc_id, markings FROM source_documents WHERE workspace_id = ?", (workspace_id,)
        ).fetchall()
    }

    # Pre-compile mention patterns for co-occurrence (Person & Organization only -> high signal, low noise)
    co_targets = []
    for e in entities:
        if e["object_type"] not in ("Person", "Organization"):
            continue
        name = e["display_name"].strip()
        if len(name) < 5:
            continue
        co_targets.append((re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.IGNORECASE), e))

    # Avoid adding noisy CO_OCCURS_WITH if an explicit/inferred edge already connects the pair
    existing_pairs = {tuple(sorted((e["source_id"], e["target_id"]))) for e in edges}

    relations_added = 0
    cooccur_added = 0
    rejected_ungrounded = 0

    for ch in chunks:
        loc = json.loads(ch["locator"])
        if loc.get("format") not in ("pdf", "docx", "txt", "md", "log"):
            continue
        text = ch["text"]
        did = ch["doc_id"]
        sha = doc_sha.get(did, "")
        marks = doc_markings.get(did, ["INTERNAL"])

        # 1) Grounded Relation Extraction
        rel_out = extract_grounded_relations(text, entities)
        rejected_ungrounded += rel_out["rejected_ungrounded"]
        for rel in rel_out["accepted"]:
            edge_id = stable_edge_id(
                workspace_id, rel["source_id"], rel["target_id"], rel["link_type"], directed=rel["directed"]
            )
            if store.is_edge_rejected(edge_id):
                continue
            store.upsert_edge(
                edge_id=edge_id,
                workspace_id=workspace_id,
                source_id=rel["source_id"],
                target_id=rel["target_id"],
                link_type=rel["link_type"],
                discovery_method=rel["discovery_method"],
                confidence=rel["confidence"],
                directed=rel["directed"],
                markings=sorted(
                    set(marks)
                    | set(ent_by_id[rel["source_id"]]["markings"])
                    | set(ent_by_id[rel["target_id"]]["markings"])
                ),
                properties={"span_quote": rel["span_quote"]},
                review_status="inferred",
            )
            store.add_provenance(
                ProvenanceRef(
                    prov_id=new_id("prv"),
                    subject_kind="edge",
                    subject_id=edge_id,
                    doc_id=did,
                    filename=ch["filename"],
                    sha256=sha,
                    locator={**loc, "char_start": rel["char_start"], "char_end": rel["char_end"]},
                    raw_snippet=rel["span_quote"],
                    extractor_version=rel["extractor"],
                    confidence=rel["confidence"],
                )
            )
            existing_pairs.add(tuple(sorted((rel["source_id"], rel["target_id"]))))
            relations_added += 1

        # 2) Co-occurrence discovery within same unstructured chunk
        found: dict[str, tuple[dict[str, Any], int, int]] = {}
        for pat, ent in co_targets:
            m = pat.search(text)
            if m:
                found[ent["entity_id"]] = (ent, m.start(), m.end())
        f_ids = sorted(found.keys())
        if 2 <= len(f_ids) <= 8:
            for i in range(len(f_ids)):
                for j in range(i + 1, len(f_ids)):
                    a_id, b_id = f_ids[i], f_ids[j]
                    if (a_id, b_id) in existing_pairs:
                        continue
                    edge_id = stable_edge_id(workspace_id, a_id, b_id, "CO_OCCURS_WITH", directed=False)
                    if store.is_edge_rejected(edge_id):
                        continue
                    # Compute compact snippet spanning both mentions
                    _, s1, e1 = found[a_id]
                    _, s2, e2 = found[b_id]
                    lo = max(0, min(s1, s2) - 35)
                    hi = min(len(text), max(e1, e2) + 35)
                    snip = text[lo:hi].replace("\n", " ").strip()
                    store.upsert_edge(
                        edge_id=edge_id,
                        workspace_id=workspace_id,
                        source_id=a_id,
                        target_id=b_id,
                        link_type="CO_OCCURS_WITH",
                        discovery_method="cooccurrence",
                        confidence=0.62,
                        directed=False,
                        markings=sorted(
                            set(marks) | set(ent_by_id[a_id]["markings"]) | set(ent_by_id[b_id]["markings"])
                        ),
                        review_status="inferred",
                    )
                    store.add_provenance(
                        ProvenanceRef(
                            prov_id=new_id("prv"),
                            subject_kind="edge",
                            subject_id=edge_id,
                            doc_id=did,
                            filename=ch["filename"],
                            sha256=sha,
                            locator=loc,
                            raw_snippet=snip,
                            extractor_version="cooccurrence-v2",
                            confidence=0.62,
                        )
                    )
                    existing_pairs.add((a_id, b_id))
                    cooccur_added += 1

    # 3) Entity Resolution candidate scan + queue
    do_not_merge = store.get_do_not_merge_pairs(workspace_id)
    candidates = find_resolution_candidates(entities, edges, do_not_merge)
    queued = store.sync_er_candidates(workspace_id, candidates)

    return {
        "inferred_relations_added": relations_added,
        "cooccurrence_links_added": cooccur_added,
        "rejected_ungrounded": rejected_ungrounded,
        "er_candidates_found": len(candidates),
        "er_candidates_queued": queued,
    }
