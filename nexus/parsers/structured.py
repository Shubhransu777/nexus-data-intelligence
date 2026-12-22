"""JSON and JSONL/NDJSON parser with recursive flattening and JSONPath locators."""
from __future__ import annotations

import json
from typing import Any

from nexus.parsers.tabular import decode_text_safe
from packages.schemas.ir import SourceChunk, new_id


def _flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                out.update(_flatten(v, key))
            elif isinstance(v, list):
                if all(not isinstance(i, (dict, list)) for i in v):
                    out[key] = ", ".join(str(i) for i in v if i is not None)
                else:
                    out[key] = json.dumps(v, ensure_ascii=False)[:500]
            elif v is not None and str(v).strip() != "":
                out[key] = v
    else:
        if obj is not None and str(obj).strip() != "":
            out[prefix or "value"] = obj
    return out


def _records_from_json_root(payload: Any, base_path: str = "$") -> list[tuple[str, dict[str, Any]]]:
    records: list[tuple[str, dict[str, Any]]] = []
    if isinstance(payload, list):
        for idx, item in enumerate(payload):
            path = f"{base_path}[{idx}]"
            if isinstance(item, dict):
                records.append((path, _flatten(item)))
            else:
                records.append((path, {"value": item}))
    elif isinstance(payload, dict):
        # Detect envelope objects containing record arrays (e.g., {"records": [...], "events": [...]})
        list_keys = [k for k, v in payload.items() if isinstance(v, list) and v and all(isinstance(i, dict) for i in v)]
        if list_keys:
            meta = {k: v for k, v in payload.items() if k not in list_keys and not isinstance(v, (dict, list))}
            for lk in list_keys:
                for idx, item in enumerate(payload[lk]):
                    flat = {**meta, **_flatten(item)}
                    records.append((f"{base_path}.{lk}[{idx}]", flat))
        else:
            records.append((base_path, _flatten(payload)))
    return records


def parse_json(data: bytes, doc_id: str, filename: str, sha256: str) -> list[SourceChunk]:
    text = decode_text_safe(data)
    payload = json.loads(text)
    chunks: list[SourceChunk] = []
    for path, flat in _records_from_json_root(payload):
        if not flat:
            continue
        rec_text = " | ".join(f"{k}: {v}" for k, v in flat.items())
        chunks.append(
            SourceChunk(
                chunk_id=new_id("chk"),
                doc_id=doc_id,
                filename=filename,
                sha256=sha256,
                locator={"json_path": path, "format": "json"},
                text=rec_text,
                structured_kv=flat,
                table_name=filename,
            )
        )
    return chunks


def parse_jsonl(data: bytes, doc_id: str, filename: str, sha256: str) -> list[SourceChunk]:
    text = decode_text_safe(data)
    chunks: list[SourceChunk] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        obj = json.loads(line)
        flat = _flatten(obj)
        if not flat:
            continue
        rec_text = " | ".join(f"{k}: {v}" for k, v in flat.items())
        chunks.append(
            SourceChunk(
                chunk_id=new_id("chk"),
                doc_id=doc_id,
                filename=filename,
                sha256=sha256,
                locator={"line": line_no, "json_path": f"$[{line_no - 1}]", "format": "jsonl"},
                text=rec_text,
                structured_kv=flat,
                table_name=filename,
            )
        )
    return chunks
