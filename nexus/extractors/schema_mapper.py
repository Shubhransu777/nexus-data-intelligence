"""Heuristic Schema-to-Ontology mapper for structured & unstructured chunks."""
from __future__ import annotations

import re
from typing import Any

from nexus.extractors.deterministic import (
    extract_geo,
    extract_timestamp,
    is_blocked_value,
    normalize_org_name,
    normalize_person_name,
)
from packages.schemas.ir import (
    EntityMention,
    IdentifierSignal,
    RelationMention,
    SourceChunk,
    new_id,
)

# Header aliases -> canonical role
PERSON_COLS = ("full_name", "person", "contact_name", "contact", "employee", "director", "owner", "sender", "recipient", "name")
ORG_COLS = ("company", "organization", "org_name", "org", "vendor", "client", "employer", "entity_name", "counterparty", "supplier", "customer")
ACCOUNT_COLS = ("iban", "account_id", "account_number", "from_account", "to_account", "acct_id")
DEVICE_COLS = ("device_id", "host", "hostname", "endpoint", "server", "asset_tag")
LOCATION_COLS = ("city", "location", "warehouse", "site", "address", "office", "facility", "country")
EVENT_COLS = ("event_id", "tx_id", "transaction_id", "txn_id", "meeting_id", "call_id", "incident_id")
ASSET_COLS = ("invoice_id", "shipment_id", "po_number", "contract_id", "order_id", "asset_id")


def _find_value(kv_lower: dict[str, Any], candidates: tuple[str, ...]) -> tuple[str | None, str | None]:
    for cand in candidates:
        for k, v in kv_lower.items():
            if k == cand or k.endswith(f".{cand}") or (cand in k and len(cand) >= 4):
                sv = str(v).strip()
                if sv and not is_blocked_value(sv):
                    return k, sv
    return None, None


def _entity_key(object_type: str, display_name: str) -> str:
    if object_type == "Organization":
        norm = normalize_org_name(display_name) or display_name.lower().strip()
    elif object_type == "Person":
        norm = normalize_person_name(display_name) or display_name.lower().strip()
    else:
        norm = re.sub(r"\s+", " ", display_name.strip().lower())
    return f"{object_type.lower()}::{norm}"


def map_chunk_to_mentions(
    chunk: SourceChunk, signals: list[IdentifierSignal]
) -> tuple[list[EntityMention], list[RelationMention]]:
    """Convert a parsed chunk + its identifier signals into Ontology EntityMentions & RelationMentions."""
    mentions: list[EntityMention] = []
    relations: list[RelationMention] = []
    ts = chunk.timestamp or extract_timestamp(chunk.text)
    geo = chunk.geo or extract_geo(chunk.structured_kv, chunk.text)
    kv = chunk.structured_kv
    kv_lower = {k.lower(): v for k, v in kv.items()}
    sig_pairs = [(s.id_type, s.normalized_value) for s in signals]

    if kv:
        primary_entities: dict[str, EntityMention] = {}

        # 1. Person
        p_col, p_val = _find_value(kv_lower, PERSON_COLS)
        # Avoid classifying "company name" as Person
        if p_col and any(tok in p_col for tok in ("company", "org", "vendor", "client", "supplier", "bank")):
            p_col, p_val = None, None
        if p_val and len(p_val.split()) <= 5 and "@" not in p_val:
            props = {"source_column": p_col}
            for k in ("role", "title", "department", "nationality"):
                if k in kv_lower:
                    props[k] = kv_lower[k]
            em = EntityMention(
                mention_id=new_id("m"),
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                filename=chunk.filename,
                sha256=chunk.sha256,
                object_type="Person",
                display_name=p_val,
                normalized_key=_entity_key("Person", p_val),
                properties=props,
                identifiers=sig_pairs,
                locator=chunk.locator,
                raw_snippet=chunk.text[:400],
                timestamp=ts,
            )
            mentions.append(em)
            primary_entities["Person"] = em

        # 2. Organization
        o_col, o_val = _find_value(kv_lower, ORG_COLS)
        if o_val and "@" not in o_val:
            props = {"source_column": o_col}
            for k in ("industry", "country", "jurisdiction", "status", "registration_no"):
                if k in kv_lower:
                    props[k] = kv_lower[k]
            em = EntityMention(
                mention_id=new_id("m"),
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                filename=chunk.filename,
                sha256=chunk.sha256,
                object_type="Organization",
                display_name=o_val,
                normalized_key=_entity_key("Organization", o_val),
                properties=props,
                identifiers=sig_pairs if "Person" not in primary_entities else [],
                locator=chunk.locator,
                raw_snippet=chunk.text[:400],
                timestamp=ts,
            )
            mentions.append(em)
            primary_entities["Organization"] = em

        # 3. Account (support from/to transfers!)
        from_acc = kv_lower.get("from_account") or kv_lower.get("sender_account") or kv_lower.get("source_account")
        to_acc = kv_lower.get("to_account") or kv_lower.get("recipient_account") or kv_lower.get("dest_account") or kv_lower.get("beneficiary_account")
        if from_acc and to_acc:
            a1 = EntityMention(
                mention_id=new_id("m"),
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                filename=chunk.filename,
                sha256=chunk.sha256,
                object_type="Account",
                display_name=str(from_acc).strip(),
                normalized_key=_entity_key("Account", str(from_acc)),
                properties={"role": "origin"},
                locator=chunk.locator,
                raw_snippet=chunk.text[:400],
                timestamp=ts,
            )
            a2 = EntityMention(
                mention_id=new_id("m"),
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                filename=chunk.filename,
                sha256=chunk.sha256,
                object_type="Account",
                display_name=str(to_acc).strip(),
                normalized_key=_entity_key("Account", str(to_acc)),
                properties={"role": "destination"},
                locator=chunk.locator,
                raw_snippet=chunk.text[:400],
                timestamp=ts,
            )
            mentions.extend([a1, a2])
            tx_props = {}
            for k in ("amount", "currency", "date", "timestamp", "tx_id", "reference", "notes", "memo"):
                if k in kv_lower:
                    tx_props[k] = kv_lower[k]
            relations.append(
                RelationMention(
                    rel_id=new_id("r"),
                    source_key=a1.normalized_key,
                    target_key=a2.normalized_key,
                    link_type="TRANSFERRED_TO",
                    discovery_method="explicit",
                    confidence=0.98,
                    doc_id=chunk.doc_id,
                    filename=chunk.filename,
                    sha256=chunk.sha256,
                    locator=chunk.locator,
                    raw_snippet=chunk.text[:400],
                    timestamp=ts,
                    properties=tx_props,
                )
            )
            primary_entities["Account"] = a1
        else:
            a_col, a_val = _find_value(kv_lower, ACCOUNT_COLS)
            if a_val:
                em = EntityMention(
                    mention_id=new_id("m"),
                    chunk_id=chunk.chunk_id,
                    doc_id=chunk.doc_id,
                    filename=chunk.filename,
                    sha256=chunk.sha256,
                    object_type="Account",
                    display_name=a_val,
                    normalized_key=_entity_key("Account", a_val),
                    properties={"source_column": a_col},
                    locator=chunk.locator,
                    raw_snippet=chunk.text[:400],
                    timestamp=ts,
                )
                mentions.append(em)
                primary_entities["Account"] = em

        # 4. Asset (invoice, shipment, contract, order)
        as_col, as_val = _find_value(kv_lower, ASSET_COLS)
        if as_val:
            props = {"source_column": as_col}
            for k in ("amount", "total", "currency", "status", "description", "product", "quantity"):
                if k in kv_lower:
                    props[k] = kv_lower[k]
            em = EntityMention(
                mention_id=new_id("m"),
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                filename=chunk.filename,
                sha256=chunk.sha256,
                object_type="Asset",
                display_name=as_val,
                normalized_key=_entity_key("Asset", as_val),
                properties=props,
                locator=chunk.locator,
                raw_snippet=chunk.text[:400],
                timestamp=ts,
            )
            mentions.append(em)
            primary_entities["Asset"] = em

        # 5. Event
        ev_col, ev_val = _find_value(kv_lower, EVENT_COLS)
        if ev_val:
            props = {"source_column": ev_col}
            for k in ("amount", "currency", "type", "event_type", "action", "summary", "notes", "memo"):
                if k in kv_lower:
                    props[k] = kv_lower[k]
            em = EntityMention(
                mention_id=new_id("m"),
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                filename=chunk.filename,
                sha256=chunk.sha256,
                object_type="Event",
                display_name=ev_val,
                normalized_key=_entity_key("Event", ev_val),
                properties=props,
                locator=chunk.locator,
                raw_snippet=chunk.text[:400],
                timestamp=ts,
                geo=geo,
            )
            mentions.append(em)
            primary_entities["Event"] = em

        # 6. Device
        dv_col, dv_val = _find_value(kv_lower, DEVICE_COLS)
        if dv_val:
            em = EntityMention(
                mention_id=new_id("m"),
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                filename=chunk.filename,
                sha256=chunk.sha256,
                object_type="Device",
                display_name=dv_val,
                normalized_key=_entity_key("Device", dv_val),
                properties={"source_column": dv_col},
                locator=chunk.locator,
                raw_snippet=chunk.text[:400],
                timestamp=ts,
            )
            mentions.append(em)
            primary_entities["Device"] = em

        # 7. Location
        loc_col, loc_val = _find_value(kv_lower, LOCATION_COLS)
        if loc_val and len(loc_val) <= 64:
            em = EntityMention(
                mention_id=new_id("m"),
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                filename=chunk.filename,
                sha256=chunk.sha256,
                object_type="Location",
                display_name=loc_val,
                normalized_key=_entity_key("Location", loc_val),
                properties={"source_column": loc_col},
                locator=chunk.locator,
                raw_snippet=chunk.text[:400],
                geo=geo,
            )
            mentions.append(em)
            primary_entities["Location"] = em

        # Emit explicit structured relations between co-present typed columns in same row
        p = primary_entities.get("Person")
        o = primary_entities.get("Organization")
        a = primary_entities.get("Account")
        ast = primary_entities.get("Asset")
        ev = primary_entities.get("Event")
        dv = primary_entities.get("Device")
        loc = primary_entities.get("Location")

        def _rel(src: EntityMention, tgt: EntityMention, ltype: str, conf: float = 0.96, directed: bool = True) -> None:
            relations.append(
                RelationMention(
                    rel_id=new_id("r"),
                    source_key=src.normalized_key,
                    target_key=tgt.normalized_key,
                    link_type=ltype,
                    discovery_method="explicit",
                    confidence=conf,
                    doc_id=chunk.doc_id,
                    filename=chunk.filename,
                    sha256=chunk.sha256,
                    locator=chunk.locator,
                    raw_snippet=chunk.text[:400],
                    timestamp=ts,
                    directed=directed,
                )
            )

        if p and o:
            _rel(p, o, "WORKS_FOR", 0.95)
        if o and a:
            _rel(o, a, "OWNS", 0.96)
        elif p and a:
            _rel(p, a, "OWNS", 0.95)
        if o and ast:
            _rel(o, ast, "ASSOCIATED_WITH", 0.94, directed=False)
        elif p and ast:
            _rel(p, ast, "ASSOCIATED_WITH", 0.92, directed=False)
        if ev and o:
            _rel(o, ev, "PARTICIPATED_IN", 0.94)
        if ev and p:
            _rel(p, ev, "PARTICIPATED_IN", 0.94)
        if ev and ast:
            _rel(ast, ev, "ASSOCIATED_WITH", 0.92, directed=False)
        if p and dv:
            _rel(p, dv, "OWNS", 0.93)
        elif o and dv:
            _rel(o, dv, "OWNS", 0.93)
        if loc:
            anchor = ev or o or p or ast or dv
            if anchor:
                _rel(anchor, loc, "LOCATED_AT", 0.93)

    # Emit Identifier nodes + link to anchor entity (enables cross-file pivoting!)
    anchor_entity = mentions[0] if mentions else None
    for sig in signals:
        id_key = f"identifier::{sig.id_type}:{sig.normalized_value}"
        id_mention = EntityMention(
            mention_id=new_id("m"),
            chunk_id=chunk.chunk_id,
            doc_id=chunk.doc_id,
            filename=chunk.filename,
            sha256=chunk.sha256,
            object_type="Identifier",
            display_name=sig.normalized_value,
            normalized_key=id_key,
            properties={"id_type": sig.id_type, "raw_value": sig.raw_value},
            locator=sig.locator,
            raw_snippet=sig.raw_snippet,
            extractor=sig.extractor,
            confidence=sig.confidence,
        )
        mentions.append(id_mention)
        if anchor_entity:
            relations.append(
                RelationMention(
                    rel_id=new_id("r"),
                    source_key=anchor_entity.normalized_key,
                    target_key=id_key,
                    link_type="HAS_IDENTIFIER",
                    discovery_method="explicit" if kv else "id_pivot",
                    confidence=sig.confidence,
                    doc_id=chunk.doc_id,
                    filename=chunk.filename,
                    sha256=chunk.sha256,
                    locator=sig.locator,
                    raw_snippet=sig.raw_snippet,
                    extractor=sig.extractor,
                )
            )
    return mentions, relations
