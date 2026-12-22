"""Abstract storage interfaces enabling zero-Docker MVP -> Production Neo4j/Postgres swap."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from packages.schemas.ir import ProvenanceRef, SourceDocument


class BronzeStore(ABC):
    """Immutable raw object storage (Local disk now -> MinIO/S3 in production)."""

    @abstractmethod
    def put_bytes(self, content: bytes, extension: str, sha256: str) -> str:
        """Persist raw bytes idempotently and return storage URI."""

    @abstractmethod
    def get_bytes(self, storage_uri: str) -> bytes:
        """Read back raw bytes by storage URI."""


class GraphStore(ABC):
    """Unified Entity, Edge, Provenance, Search, and Graph Traversal store."""

    @abstractmethod
    def get_document_by_hash(self, workspace_id: str, sha256: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def upsert_document(self, doc: SourceDocument) -> None: ...

    @abstractmethod
    def list_documents(self, workspace_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def get_document(self, doc_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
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
    ) -> dict[str, Any]: ...

    @abstractmethod
    def get_entity_by_key(self, workspace_id: str, canonical_key: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def get_entity(self, entity_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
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
    ) -> dict[str, Any]: ...

    @abstractmethod
    def add_provenance(self, prov: ProvenanceRef) -> None: ...

    @abstractmethod
    def get_provenance(self, subject_kind: str, subject_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def search(
        self,
        workspace_id: str,
        query: str = "",
        object_types: list[str] | None = None,
        doc_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]: ...

    @abstractmethod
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
    ) -> dict[str, Any]: ...

    @abstractmethod
    def shortest_path(
        self, workspace_id: str, source_id: str, target_id: str, max_hops: int = 6
    ) -> dict[str, Any]: ...

    @abstractmethod
    def stats(self, workspace_id: str) -> dict[str, Any]: ...
