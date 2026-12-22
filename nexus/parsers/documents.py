"""Text, Markdown, DOCX, and PDF parsers (zero-mandatory-dep stdlib + optional upgrades)."""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib

from nexus.parsers.tabular import decode_text_safe
from packages.schemas.ir import SourceChunk, new_id


def parse_text(data: bytes, doc_id: str, filename: str, sha256: str, fmt: str = "txt") -> list[SourceChunk]:
    text = decode_text_safe(data).replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return []
    # Chunk by paragraph / blank line preserving exact character offsets
    chunks: list[SourceChunk] = []
    cursor = 0
    for block in re.split(r"(\n\s*\n)", text):
        if block.strip():
            start = cursor
            end = cursor + len(block)
            chunks.append(
                SourceChunk(
                    chunk_id=new_id("chk"),
                    doc_id=doc_id,
                    filename=filename,
                    sha256=sha256,
                    locator={"char_start": start, "char_end": end, "format": fmt},
                    text=block.strip(),
                )
            )
        cursor += len(block)
    return chunks


def _parse_docx_stdlib(data: bytes, doc_id: str, filename: str, sha256: str) -> list[SourceChunk]:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    chunks: list[SourceChunk] = []
    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Invalid DOCX archive: missing word/document.xml")
        root = ET.fromstring(zf.read("word/document.xml"))
        p_idx = 0
        for p_el in root.iter(f"{{{ns}}}p"):
            text = "".join(t.text or "" for t in p_el.iter(f"{{{ns}}}t")).strip()
            if not text:
                continue
            p_idx += 1
            chunks.append(
                SourceChunk(
                    chunk_id=new_id("chk"),
                    doc_id=doc_id,
                    filename=filename,
                    sha256=sha256,
                    locator={"paragraph": p_idx, "format": "docx"},
                    text=text,
                )
            )
    return chunks


def parse_docx(data: bytes, doc_id: str, filename: str, sha256: str) -> list[SourceChunk]:
    try:
        import docx  # type: ignore
    except ImportError:
        return _parse_docx_stdlib(data, doc_id, filename, sha256)

    document = docx.Document(io.BytesIO(data))
    chunks: list[SourceChunk] = []
    for idx, para in enumerate(document.paragraphs, start=1):
        txt = para.text.strip()
        if not txt:
            continue
        chunks.append(
            SourceChunk(
                chunk_id=new_id("chk"),
                doc_id=doc_id,
                filename=filename,
                sha256=sha256,
                locator={"paragraph": idx, "format": "docx"},
                text=txt,
            )
        )
    return chunks


def _unescape_pdf_literal(s: str) -> str:
    s = s.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
    s = s.replace(r"\n", "\n").replace(r"\r", " ").replace(r"\t", " ")
    return s


def _extract_pdf_text_stdlib(data: bytes) -> list[str]:
    """Lightweight pure-Python PDF text extractor supporting uncompressed & FlateDecode streams."""
    if not data.startswith(b"%PDF"):
        raise ValueError("Invalid PDF header: missing %PDF magic bytes")

    pages_text: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        raw_stream = match.group(1)
        decoded_bytes = raw_stream
        try:
            decoded_bytes = zlib.decompress(raw_stream)
        except zlib.error:
            pass
        stream_str = decoded_bytes.decode("latin-1", errors="ignore")
        if "BT" not in stream_str or "ET" not in stream_str:
            continue
        lines: list[str] = []
        for bt in re.finditer(r"BT(.*?)ET", stream_str, re.DOTALL):
            block = bt.group(1)
            # Single literal Tj
            for tj in re.finditer(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", block):
                val = _unescape_pdf_literal(tj.group(1)).strip()
                if val:
                    lines.append(val)
            # Array TJ
            for tja in re.finditer(r"\[(.*?)\]\s*TJ", block, re.DOTALL):
                parts = [
                    _unescape_pdf_literal(m.group(1))
                    for m in re.finditer(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)", tja.group(1))
                ]
                joined = "".join(parts).strip()
                if joined:
                    lines.append(joined)
        if lines:
            pages_text.append("\n".join(lines))
    return pages_text


def parse_pdf(data: bytes, doc_id: str, filename: str, sha256: str) -> list[SourceChunk]:
    """Extract text per page via pypdf when installed, otherwise stdlib stream extractor."""
    pages: list[str]
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
    except ImportError:
        pages = _extract_pdf_text_stdlib(data)

    chunks: list[SourceChunk] = []
    for pnum, page_text in enumerate(pages, start=1):
        cleaned = page_text.strip()
        if not cleaned:
            continue
        chunks.append(
            SourceChunk(
                chunk_id=new_id("chk"),
                doc_id=doc_id,
                filename=filename,
                sha256=sha256,
                locator={"page": pnum, "format": "pdf"},
                text=cleaned,
            )
        )
    return chunks
