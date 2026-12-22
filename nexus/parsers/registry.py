"""Format detection & pluggable parser registry."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from nexus.parsers.documents import parse_docx, parse_pdf, parse_text
from nexus.parsers.structured import parse_json, parse_jsonl
from nexus.parsers.tabular import parse_csv_like, parse_xlsx
from packages.schemas.ir import SourceChunk

ParserFn = Callable[[bytes, str, str, str], list[SourceChunk]]


def detect_mime_and_ext(filename: str, data: bytes) -> tuple[str, str]:
    ext = Path(filename).suffix.lower()
    if data.startswith(b"%PDF"):
        return "application/pdf", ".pdf"
    if data.startswith(b"PK\x03\x04"):
        if ext == ".xlsx":
            return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"
        if ext == ".docx":
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"
    mime_map = {
        ".csv": "text/csv",
        ".tsv": "text/tab-separated-values",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".json": "application/json",
        ".jsonl": "application/x-ndjson",
        ".ndjson": "application/x-ndjson",
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".log": "text/plain",
    }
    return mime_map.get(ext, "application/octet-stream"), ext


class ParserRegistry:
    """Routes any supported file format into Canonical IR SourceChunks."""

    def __init__(self) -> None:
        self._parsers: dict[str, ParserFn] = {
            ".csv": lambda d, i, f, s: parse_csv_like(d, i, f, s),
            ".tsv": lambda d, i, f, s: parse_csv_like(d, i, f, s, delimiter="\t"),
            ".xlsx": parse_xlsx,
            ".json": parse_json,
            ".jsonl": parse_jsonl,
            ".ndjson": parse_jsonl,
            ".pdf": parse_pdf,
            ".docx": parse_docx,
            ".txt": lambda d, i, f, s: parse_text(d, i, f, s, fmt="txt"),
            ".md": lambda d, i, f, s: parse_text(d, i, f, s, fmt="md"),
            ".log": lambda d, i, f, s: parse_text(d, i, f, s, fmt="log"),
        }

    def supported_extensions(self) -> list[str]:
        return sorted(self._parsers.keys())

    def parse(self, data: bytes, doc_id: str, filename: str, sha256: str) -> tuple[str, str, list[SourceChunk]]:
        mime, ext = detect_mime_and_ext(filename, data)
        parser = self._parsers.get(ext)
        if not parser:
            raise ValueError(
                f"Unsupported format '{ext or 'unknown'}' for '{filename}'. "
                f"Supported: {', '.join(self.supported_extensions())}"
            )
        chunks = parser(data, doc_id, filename, sha256)
        if not chunks:
            raise ValueError(f"No readable content extracted from '{filename}'")
        return mime, ext, chunks
