"""Production Neo4j Graph Store Adapter (activates when NEXUS_BACKEND=production).

Implements Cypher projection for scale deployments alongside PostgreSQL metadata/provenance.
Requires: `pip install neo4j` and running Docker stack (`infra/docker/docker-compose.yml`).
"""
from __future__ import annotations

from typing import Any


class Neo4jGraphAdapter:
    """Thin Cypher client ready to sync Nexus entities & edges into Neo4j 5.x."""

    def __init__(self, uri: str, user: str, password: str) -> None:
        try:
            from neo4j import GraphDatabase  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Neo4j driver not installed. Run `pip install neo4j` or keep NEXUS_BACKEND=local."
            ) from exc
        self._driver = GraphDatabase.driver(uri, auth=(user, password))

    def close(self) -> None:
        self._driver.close()

    def ensure_constraints(self) -> None:
        queries = [
            "CREATE CONSTRAINT nexus_entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.entity_id IS UNIQUE",
            "CREATE INDEX nexus_entity_ws_type IF NOT EXISTS FOR (e:Entity) ON (e.workspace_id, e.object_type)",
        ]
        with self._driver.session() as session:
            for q in queries:
                session.run(q)

    def upsert_entity(self, entity: dict[str, Any]) -> None:
        cypher = """
        MERGE (e:Entity {entity_id: $entity_id})
        SET e.workspace_id = $workspace_id,
            e.object_type = $object_type,
            e.display_name = $display_name,
            e.canonical_key = $canonical_key,
            e.markings = $markings,
            e.updated_at = datetime()
        """
        with self._driver.session() as session:
            session.run(
                cypher,
                entity_id=entity["entity_id"],
                workspace_id=entity["workspace_id"],
                object_type=entity["object_type"],
                display_name=entity["display_name"],
                canonical_key=entity["canonical_key"],
                markings=entity.get("markings", ["INTERNAL"]),
            )

    def upsert_edge(self, edge: dict[str, Any]) -> None:
        rel_type = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in edge["link_type"]).upper()
        cypher = f"""
        MATCH (a:Entity {{entity_id: $source_id}})
        MATCH (b:Entity {{entity_id: $target_id}})
        MERGE (a)-[r:{rel_type} {{edge_id: $edge_id}}]->(b)
        SET r.workspace_id = $workspace_id,
            r.discovery_method = $discovery_method,
            r.confidence = $confidence,
            r.markings = $markings,
            r.evidence_count = $evidence_count
        """
        with self._driver.session() as session:
            session.run(
                cypher,
                edge_id=edge["edge_id"],
                workspace_id=edge["workspace_id"],
                source_id=edge["source_id"],
                target_id=edge["target_id"],
                discovery_method=edge["discovery_method"],
                confidence=edge["confidence"],
                markings=edge.get("markings", ["INTERNAL"]),
                evidence_count=edge.get("evidence_count", 1),
            )

    def sync_from_local(self, workspace_id: str, entities: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, int]:
        self.ensure_constraints()
        for ent in entities:
            self.upsert_entity(ent)
        for edge in edges:
            self.upsert_edge(edge)
        return {"synced_entities": len(entities), "synced_edges": len(edges)}
