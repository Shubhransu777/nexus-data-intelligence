"""Phase 2 Grounded Relation Extractor with Mandatory Verbatim Span Verification.

Extracts typed relations from unstructured prose (PDF, DOCX, TXT, MD) and enforces:
  HARD RULE: Every extracted relation MUST contain an exact verbatim `span_quote`
  present inside the source chunk text. Any unverified quote is rejected and logged.
"""
from __future__ import annotations

import re
from typing import Any

# Ordered predicate patterns: (link_type, regex_with_src_and_tgt, confidence, directed)
PREDICATE_PATTERNS: list[tuple[str, re.Pattern[str], float, bool]] = [
    (
        "DIRECTOR_OF",
        re.compile(
            r"\b(?P<src>[A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?(?:\s+[A-Z][a-z]+)?)\s+"
            r"(?:was appointed\s+|is\s+|serves as\s+|directed\s+)?(?:director|ceo|cfo|executive|head|lead)\s+(?:of|at)\s+"
            r"(?P<tgt>[A-Z][A-Za-z0-9&\s]{2,40}?(?:LLC|Ltd|Inc|Corp|Holdings|Systems|Logistics|Freight|Trading)?)(?=[.,;\n]|$|\s+(?:and|with|who|on|in|from|to)\b)",
        ),
        0.87,
        True,
    ),
    (
        "WORKS_FOR",
        re.compile(
            r"\b(?P<src>[A-Z][a-z]+\s+[A-Z][a-z]+)\s+(?:of|at|from|works for|employed by)\s+"
            r"(?P<tgt>[A-Z][A-Za-z0-9&\-]+(?:\s+[A-Z][A-Za-z0-9&\-]+){0,3}(?:\s+(?:LLC|Ltd|Inc|Corp))?)",
        ),
        0.84,
        True,
    ),
    (
        "COMMUNICATED_WITH",
        re.compile(
            r"\b(?P<src>[A-Z][a-z]+\s+[A-Z][a-z]+)\s+(?:coordinated directly with|communicated with|met with|spoke with|emailed|called)\s+"
            r"(?P<tgt>[A-Z][a-z]+\s+[A-Z][a-z]+)",
        ),
        0.82,
        False,
    ),
    (
        "OWNS",
        re.compile(
            r"\b(?P<src>[A-Z][A-Za-z0-9&\s]{2,35}?)\s+(?:owns|controls|acquired|beneficial owner of)\s+"
            r"(?P<tgt>[A-Z][A-Za-z0-9&\s]{2,35}?)(?=[.,;\n]|$|\s+(?:and|via|through|since)\b)",
        ),
        0.85,
        True,
    ),
]


def verify_verbatim_span(source_text: str, span_quote: str) -> tuple[bool, int, int]:
    """Strict anti-hallucination gate: quote must exist verbatim in source text."""
    q = (span_quote or "").strip()
    if len(q) < 6:
        return False, -1, -1
    idx = source_text.find(q)
    if idx >= 0:
        return True, idx, idx + len(q)
    # Allow single-whitespace normalization (line breaks inside PDFs)
    norm_src = re.sub(r"\s+", " ", source_text)
    norm_q = re.sub(r"\s+", " ", q)
    idx2 = norm_src.find(norm_q)
    if idx2 >= 0:
        return True, idx2, idx2 + len(norm_q)
    return False, -1, -1


def extract_grounded_relations(
    source_text: str,
    known_entities: list[dict[str, Any]],
) -> dict[str, Any]:
    """Extract typed relations matched to known entities with 100% verbatim span verification."""
    name_to_ent: dict[str, dict[str, Any]] = {}
    for ent in known_entities:
        if ent["object_type"] not in ("Person", "Organization", "Account", "Asset"):
            continue
        if ent.get("merged_into"):
            continue
        key = ent["display_name"].strip().lower()
        if len(key) >= 4:
            name_to_ent[key] = ent

    def resolve_ent(raw: str) -> dict[str, Any] | None:
        rl = re.sub(r"\s+", " ", raw.strip(" .,;:()")).lower()
        if rl in name_to_ent:
            return name_to_ent[rl]
        for k, ent in name_to_ent.items():
            if len(rl) >= 5 and (rl in k or k in rl):
                return ent
        return None

    accepted: list[dict[str, Any]] = []
    rejected_ungrounded = 0
    seen_triples: set[tuple[str, str, str]] = set()

    for link_type, pattern, conf, directed in PREDICATE_PATTERNS:
        for m in pattern.finditer(source_text):
            quote = m.group(0).strip()
            ok, cstart, cend = verify_verbatim_span(source_text, quote)
            if not ok:
                rejected_ungrounded += 1
                continue
            src_ent = resolve_ent(m.group("src"))
            tgt_ent = resolve_ent(m.group("tgt"))
            if not src_ent or not tgt_ent or src_ent["entity_id"] == tgt_ent["entity_id"]:
                continue
            triple = (src_ent["entity_id"], tgt_ent["entity_id"], link_type)
            if triple in seen_triples:
                continue
            seen_triples.add(triple)
            accepted.append(
                {
                    "source_id": src_ent["entity_id"],
                    "target_id": tgt_ent["entity_id"],
                    "link_type": link_type,
                    "confidence": conf,
                    "directed": directed,
                    "span_quote": quote,
                    "char_start": cstart,
                    "char_end": cend,
                    "discovery_method": "nlp_inferred",
                    "extractor": "grounded-rel-v2",
                }
            )

    return {"accepted": accepted, "rejected_ungrounded": rejected_ungrounded}
