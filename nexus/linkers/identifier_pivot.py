"""Cross-file identifier pivot & unstructured entity mention linker."""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from nexus.storage.local_store import LocalGraphStore, stable_edge_id
from packages.schemas.ir import ProvenanceRef, new_id

# Ignore very short generic names when scanning unstructured text
STOP_MENTIONS = frozenset({"inc", "ltd", "llc", "corp", "the", "and", "bank", "group", "services", "office", "admin", "info", "new"})


def run_cross_file_linking(store: LocalGraphStore, workspace_id: str) -> int:
    """
    Discover cross-document links across the entire workspace regardless of upload order:
    1) Shared Identifier Pivots: if two non-Identifier/non-Document entities connect to the same
       Identifier node, create a direct `LINKED_VIA_IDENTIFIER` edge citing the pivot evidence.
    2) Unstructured Text Mentions: scan stored text chunks for known strong entity names (Person,
       Organization, Asset, Account, Device) and link `MENTIONED_IN` + cite exact snippet!
    """
    created_or_updated = 0
    with store._lock:
        entities = {
            r["entity_id"]: store._row_to_entity(r)
            for r in store._conn.execute(
                "SELECT * FROM entities WHERE workspace_id = ?", (workspace_id,)
            ).fetchall()
        }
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

    # Map Document doc_id -> Document entity_id
    doc_entity_by_doc_id: dict[str, str] = {}
    doc_sha_by_doc_id: dict[str, str] = {}
    for ent in entities.values():
        if ent["object_type"] == "Document":
            did = ent["properties"].get("doc_id")
            if did:
                doc_entity_by_doc_id[did] = ent["entity_id"]
                doc_sha_by_doc_id[did] = ent["properties"].get("sha256", "")

    # 1. Shared Identifier Pivots: Identifier -> list[(entity_id, edge_id)]
    id_to_owners: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for edge in edges:
        if edge["link_type"] != "HAS_IDENTIFIER":
            continue
        tgt = entities.get(edge["target_id"])
        src = entities.get(edge["source_id"])
        if tgt and src and tgt["object_type"] == "Identifier" and src["object_type"] not in ("Identifier", "Document"):
            id_to_owners[tgt["entity_id"]].append((src["entity_id"], edge["edge_id"]))

    for id_ent_id, owners in id_to_owners.items():
        # Deduplicate owner entity IDs
        unique_owners = sorted({eid for eid, _ in owners})
        if len(unique_owners) < 2 or len(unique_owners) > 15:
            # Guard against accidental supernode explosion (>15 entities sharing one ID)
            continue
        id_ent = entities[id_ent_id]
        id_prov = store.get_provenance("entity", id_ent_id)
        for i in range(len(unique_owners)):
            for j in range(i + 1, len(unique_owners)):
                a, b = unique_owners[i], unique_owners[j]
                eid = stable_edge_id(workspace_id, a, b, "LINKED_VIA_IDENTIFIER", directed=False)
                markings = sorted(set(entities[a]["markings"]) | set(entities[b]["markings"]) | set(id_ent["markings"]))
                store.upsert_edge(
                    edge_id=eid,
                    workspace_id=workspace_id,
                    source_id=a,
                    target_id=b,
                    link_type="LINKED_VIA_IDENTIFIER",
                    discovery_method="id_pivot",
                    confidence=0.95,
                    directed=False,
                    markings=markings,
                    properties={
                        "pivot_id_type": id_ent["properties"].get("id_type", "id"),
                        "pivot_value": id_ent["display_name"],
                    },
                )
                # Cite provenance from the shared identifier evidence
                if id_prov:
                    for p in id_prov[:3]:
                        store.add_provenance(
                            ProvenanceRef(
                                prov_id=new_id("prv"),
                                subject_kind="edge",
                                subject_id=eid,
                                doc_id=p["doc_id"],
                                filename=p["filename"],
                                sha256=p["sha256"],
                                locator=p["locator"],
                                raw_snippet=f"Shared {id_ent['properties'].get('id_type', 'id')} ({id_ent['display_name']}): {p['raw_snippet']}",
                                extractor_version="id-pivot-linker-v1",
                                confidence=0.95,
                            )
                        )
                created_or_updated += 1

    # 2. Scan unstructured text chunks for exact mentions of known strong entities
    import json

    match_targets: list[tuple[re.Pattern[str], dict[str, Any]]] = []
    for ent in entities.values():
        if ent["object_type"] not in ("Person", "Organization", "Asset", "Account", "Device"):
            continue
        name = ent["display_name"].strip()
        if len(name) < 4 or name.lower() in STOP_MENTIONS:
            continue
        # Avoid matching tiny numeric strings as false positives
        if name.isdigit() and len(name) < 6:
            continue
        pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.IGNORECASE)
        match_targets.append((pattern, ent))

    for ch in chunks:
        locator = json.loads(ch["locator"])
        fmt = locator.get("format", "")
        if fmt not in ("pdf", "docx", "txt", "md", "log"):
            continue
        text = ch["text"]
        doc_ent_id = doc_entity_by_doc_id.get(ch["doc_id"])
        if not doc_ent_id:
            continue
        doc_sha = doc_sha_by_doc_id.get(ch["doc_id"], "")
        matched_in_chunk: list[dict[str, Any]] = []
        for pat, ent in match_targets:
            m = pat.search(text)
            if not m:
                continue
            start = max(0, m.start() - 70)
            end = min(len(text), m.end() + 70)
            snippet = text[start:end].replace("\n", " ").strip()
            matched_in_chunk.append(ent)

            # Attach provenance to entity itself from this document!
            store.add_provenance(
                ProvenanceRef(
                    prov_id=new_id("prv"),
                    subject_kind="entity",
                    subject_id=ent["entity_id"],
                    doc_id=ch["doc_id"],
                    filename=ch["filename"],
                    sha256=doc_sha,
                    locator={**locator, "match_start": m.start(), "match_end": m.end()},
                    raw_snippet=snippet,
                    extractor_version="text-mention-linker-v1",
                    confidence=0.92,
                )
            )
            # Edge: Entity -> MENTIONED_IN -> Document
            edge_id = stable_edge_id(
                workspace_id, ent["entity_id"], doc_ent_id, "MENTIONED_IN", directed=True
            )
            store.upsert_edge(
                edge_id=edge_id,
                workspace_id=workspace_id,
                source_id=ent["entity_id"],
                target_id=doc_ent_id,
                link_type="MENTIONED_IN",
                discovery_method="mention",
                confidence=0.92,
                directed=True,
                markings=sorted(set(ent["markings"]) | set(entities[doc_ent_id]["markings"])),
            )
            store.add_provenance(
                ProvenanceRef(
                    prov_id=new_id("prv"),
                    subject_kind="edge",
                    subject_id=edge_id,
                    doc_id=ch["doc_id"],
                    filename=ch["filename"],
                    sha256=doc_sha,
                    locator={**locator, "match_start": m.start(), "match_end": m.end()},
                    raw_snippet=snippet,
                    extractor_version="text-mention-linker-v1",
                    confidence=0.92,
                )
            )
            created_or_updated += 1

        # Link any Identifiers extracted inside this exact unstructured chunk to the entities mentioned in it
        if matched_in_chunk:
            # Find identifiers whose provenance came from this doc + locator
            with store._lock:
                id_prov_rows = store._conn.execute(
                    """
                    SELECT DISTINCT p.subject_id, p.raw_snippet
                    FROM provenance_refs p
                    JOIN entities e ON e.entity_id = p.subject_id
                    WHERE p.subject_kind = 'entity' AND p.doc_id = ? AND p.locator = ?
                      AND e.object_type = 'Identifier'
                    """,
                    (ch["doc_id"], json.dumps(locator, sort_keys=True)),
                ).fetchall()
            for row in id_prov_rows:
                id_ent_id = row["subject_id"]
                for ent in matched_in_chunk[:3]:
                    if ent["object_type"] not in ("Person", "Organization", "Account"):
                        continue
                    eid = stable_edge_id(
                        workspace_id, ent["entity_id"], id_ent_id, "HAS_IDENTIFIER", directed=True
                    )
                    store.upsert_edge(
                        edge_id=eid,
                        workspace_id=workspace_id,
                        source_id=ent["entity_id"],
                        target_id=id_ent_id,
                        link_type="HAS_IDENTIFIER",
                        discovery_method="id_pivot",
                        confidence=0.86,
                        directed=True,
                        markings=ent["markings"],
                    )
                    store.add_provenance(
                        ProvenanceRef(
                            prov_id=new_id("prv"),
                            subject_kind="edge",
                            subject_id=eid,
                            doc_id=ch["doc_id"],
                            filename=ch["filename"],
                            sha256=doc_sha,
                            locator=locator,
                            raw_snippet=row["raw_snippet"],
                            extractor_version="text-mention-linker-v1",
                            confidence=0.86,
                        )
                    )
                    created_or_updated += 1

    return created_or_updated
