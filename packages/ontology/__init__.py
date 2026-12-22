"""Core Ontology v1 definitions for Nexus Data Intelligence Engine."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ObjectTypeDef:
    name: str
    label: str
    color: str
    icon: str
    description: str
    strong_id_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class LinkTypeDef:
    name: str
    label: str
    directed: bool = True
    description: str = ""


class OntologyRegistry:
    """Loads and validates core Object Types and Link Types."""

    def __init__(self, spec_path: Path | None = None) -> None:
        self.spec_path = spec_path or (
            Path(__file__).resolve().parents[2] / "packages" / "ontology" / "core_v1.json"
        )
        self.object_types: dict[str, ObjectTypeDef] = {}
        self.link_types: dict[str, LinkTypeDef] = {}
        self.version: str = "1.0"
        self._load()

    def _load(self) -> None:
        raw = json.loads(self.spec_path.read_text(encoding="utf-8"))
        self.version = str(raw.get("version", "1.0"))
        for item in raw.get("object_types", []):
            defn = ObjectTypeDef(
                name=item["name"],
                label=item.get("label", item["name"]),
                color=item.get("color", "#94a3b8"),
                icon=item.get("icon", "circle"),
                description=item.get("description", ""),
                strong_id_fields=tuple(item.get("strong_id_fields", [])),
            )
            self.object_types[defn.name] = defn
        for item in raw.get("link_types", []):
            defn = LinkTypeDef(
                name=item["name"],
                label=item.get("label", item["name"]),
                directed=bool(item.get("directed", True)),
                description=item.get("description", ""),
            )
            self.link_types[defn.name] = defn

    def is_valid_object_type(self, name: str) -> bool:
        return name in self.object_types

    def is_valid_link_type(self, name: str) -> bool:
        return name in self.link_types

    def get_color(self, object_type: str) -> str:
        defn = self.object_types.get(object_type)
        return defn.color if defn else "#94a3b8"

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "object_types": [
                {
                    "name": t.name,
                    "label": t.label,
                    "color": t.color,
                    "icon": t.icon,
                    "description": t.description,
                    "strong_id_fields": list(t.strong_id_fields),
                }
                for t in self.object_types.values()
            ],
            "link_types": [
                {
                    "name": l.name,
                    "label": l.label,
                    "directed": l.directed,
                    "description": l.description,
                }
                for l in self.link_types.values()
            ],
        }
