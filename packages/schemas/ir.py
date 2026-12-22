"""Canonical Intermediate Representation (IR) schemas shared across Nexus."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
import uuid


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


@dataclass
class ProvenanceRef:
    """Immutable pointer linking any entity, property, or edge back to exact source evidence."""
    prov_id: str
    subject_kind: str  # 'entity' | 'property' | 'edge'
    subject_id: str
    doc_id: str
    filename: str
    sha256: str
    locator: dict[str, Any]  # {row, sheet} | {page, line} | {json_path} | {char_start, char_end}
    raw_snippet: str
    extractor_version: str
    confidence: float = 1.0
    property_key: str | None = None
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SourceDocument:
    """Bronze registry record representing an immutable uploaded/ingested file."""
    doc_id: str
    workspace_id: str
    filename: str
    mime_type: str
    extension: str
    size_bytes: int
    sha256: str
    storage_uri: str
    trust_tier: int = 2
    markings: list[str] = field(default_factory=lambda: ["INTERNAL"])
    status: str = "queued"  # queued | parsing | indexed | duplicate | failed
    chunk_count: int = 0
    entity_count: int = 0
    edge_count: int = 0
    error_detail: dict[str, Any] | None = None
    ingested_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SourceChunk:
    """Uniform unit of extracted content from any format (row, JSON object, page/paragraph)."""
    chunk_id: str
    doc_id: str
    filename: str
    sha256: str
    locator: dict[str, Any]
    text: str
    structured_kv: dict[str, Any] = field(default_factory=dict)
    table_name: str | None = None
    timestamp: str | None = None
    geo: dict[str, float] | None = None  # {"lat": ..., "lon": ...}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IdentifierSignal:
    """High-signal normalized identifier usable for cross-source pivoting."""
    signal_id: str
    id_type: str  # email | phone | ip | domain | url | iban | uuid | sha256_hash | account_id | invoice_id | tax_id
    raw_value: str
    normalized_value: str
    chunk_id: str
    doc_id: str
    filename: str
    sha256: str
    locator: dict[str, Any]
    raw_snippet: str
    confidence: float = 0.98
    extractor: str = "regex-v1"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EntityMention:
    """Candidate entity extracted from a chunk before cross-source resolution."""
    mention_id: str
    chunk_id: str
    doc_id: str
    filename: str
    sha256: str
    object_type: str
    display_name: str
    normalized_key: str
    properties: dict[str, Any] = field(default_factory=dict)
    identifiers: list[tuple[str, str]] = field(default_factory=list)  # [(id_type, normalized_value)]
    locator: dict[str, Any] = field(default_factory=dict)
    raw_snippet: str = ""
    extractor: str = "structured-v1"
    confidence: float = 1.0
    timestamp: str | None = None
    geo: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RelationMention:
    """Candidate relationship extracted from a chunk."""
    rel_id: str
    source_key: str  # normalized entity key or local ref
    target_key: str
    link_type: str
    discovery_method: str  # explicit | id_pivot | mention
    confidence: float
    doc_id: str
    filename: str
    sha256: str
    locator: dict[str, Any]
    raw_snippet: str
    extractor: str = "linker-v1"
    directed: bool = True
    timestamp: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
