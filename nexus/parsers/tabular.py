"""Encoding detection, CSV/TSV, and real XLSX parser (stdlib + optional openpyxl)."""
from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from packages.schemas.ir import SourceChunk, new_id


def decode_text_safe(data: bytes) -> str:
    """Decode bytes handling BOM and common legacy encodings cleanly."""
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_csv_like(
    data: bytes, doc_id: str, filename: str, sha256: str, delimiter: str | None = None
) -> list[SourceChunk]:
    text = decode_text_safe(data)
    if not text.strip():
        return []
    sample = text[:4096]
    if delimiter is None:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = "\t" if filename.lower().endswith(".tsv") else ","

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        return []

    chunks: list[SourceChunk] = []
    for row_idx, row in enumerate(reader, start=2):  # 1-indexed header -> data starts line 2
        clean: dict[str, Any] = {}
        for k, v in row.items():
            if k is None:
                continue
            key = k.strip()
            val = v.strip() if isinstance(v, str) else v
            if val not in (None, ""):
                clean[key] = val
        if not clean:
            continue
        row_text = " | ".join(f"{k}: {v}" for k, v in clean.items())
        chunks.append(
            SourceChunk(
                chunk_id=new_id("chk"),
                doc_id=doc_id,
                filename=filename,
                sha256=sha256,
                locator={"row": row_idx, "format": "csv"},
                text=row_text,
                structured_kv=clean,
                table_name=filename,
            )
        )
    return chunks


def _col_letters_to_idx(ref: str) -> int:
    m = re.match(r"([A-Za-z]+)", ref)
    if not m:
        return 0
    idx = 0
    for ch in m.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _parse_xlsx_stdlib(data: bytes, doc_id: str, filename: str, sha256: str) -> list[SourceChunk]:
    """Parse real .xlsx OpenXML zip archive using only Python stdlib."""
    ns_main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ns_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    chunks: list[SourceChunk] = []

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = set(zf.namelist())
        # Shared strings
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall(f"{{{ns_main}}}si"):
                parts = [t.text or "" for t in si.iter(f"{{{ns_main}}}t")]
                shared.append("".join(parts))

        # Sheet names & target paths
        sheets: list[tuple[str, str]] = []
        if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            rid_to_target: dict[str, str] = {}
            for rel in rels_root:
                rid = rel.attrib.get("Id")
                target = rel.attrib.get("Target", "")
                if rid and target:
                    if not target.startswith("xl/"):
                        target = "xl/" + target.lstrip("/")
                    rid_to_target[rid] = target
            for sh in wb_root.iter(f"{{{ns_main}}}sheet"):
                sh_name = sh.attrib.get("name", "Sheet")
                rid = sh.attrib.get(f"{{{ns_rel}}}id", "")
                target = rid_to_target.get(rid)
                if target and target in names:
                    sheets.append((sh_name, target))
        if not sheets:
            for n in sorted(names):
                if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"):
                    sheets.append((n.split("/")[-1].replace(".xml", ""), n))

        for sheet_name, target in sheets:
            root = ET.fromstring(zf.read(target))
            rows_parsed: list[tuple[int, dict[int, str]]] = []
            for row_el in root.iter(f"{{{ns_main}}}row"):
                rnum = int(row_el.attrib.get("r", len(rows_parsed) + 1))
                cells: dict[int, str] = {}
                for c_el in row_el.findall(f"{{{ns_main}}}c"):
                    ref = c_el.attrib.get("r", "A1")
                    cidx = _col_letters_to_idx(ref)
                    ctype = c_el.attrib.get("t", "")
                    val_str = ""
                    if ctype == "s":
                        v_el = c_el.find(f"{{{ns_main}}}v")
                        if v_el is not None and v_el.text is not None:
                            sidx = int(v_el.text)
                            val_str = shared[sidx] if 0 <= sidx < len(shared) else v_el.text
                    elif ctype == "inlineStr":
                        val_str = "".join(t.text or "" for t in c_el.iter(f"{{{ns_main}}}t"))
                    else:
                        v_el = c_el.find(f"{{{ns_main}}}v")
                        if v_el is not None and v_el.text is not None:
                            val_str = v_el.text
                    if val_str.strip():
                        cells[cidx] = val_str.strip()
                if cells:
                    rows_parsed.append((rnum, cells))

            if len(rows_parsed) < 2:
                continue
            header_map = rows_parsed[0][1]
            for rnum, cells in rows_parsed[1:]:
                clean: dict[str, Any] = {}
                for cidx, val in cells.items():
                    hname = header_map.get(cidx, f"col_{cidx + 1}").strip()
                    if hname:
                        clean[hname] = val
                if not clean:
                    continue
                row_text = " | ".join(f"{k}: {v}" for k, v in clean.items())
                chunks.append(
                    SourceChunk(
                        chunk_id=new_id("chk"),
                        doc_id=doc_id,
                        filename=filename,
                        sha256=sha256,
                        locator={"sheet": sheet_name, "row": rnum, "format": "xlsx"},
                        text=row_text,
                        structured_kv=clean,
                        table_name=sheet_name,
                    )
                )
    return chunks


def parse_xlsx(data: bytes, doc_id: str, filename: str, sha256: str) -> list[SourceChunk]:
    """Use openpyxl if installed; otherwise use built-in OpenXML zip parser."""
    try:
        import openpyxl  # type: ignore
    except ImportError:
        return _parse_xlsx_stdlib(data, doc_id, filename, sha256)

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    chunks: list[SourceChunk] = []
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            continue
        headers = [str(h).strip() if h is not None else f"col_{i+1}" for i, h in enumerate(rows[0])]
        for rnum, values in enumerate(rows[1:], start=2):
            clean: dict[str, Any] = {}
            for h, v in zip(headers, values):
                if v is not None and str(v).strip() != "":
                    clean[h] = str(v).strip()
            if not clean:
                continue
            row_text = " | ".join(f"{k}: {v}" for k, v in clean.items())
            chunks.append(
                SourceChunk(
                    chunk_id=new_id("chk"),
                    doc_id=doc_id,
                    filename=filename,
                    sha256=sha256,
                    locator={"sheet": sheet_name, "row": rnum, "format": "xlsx"},
                    text=row_text,
                    structured_kv=clean,
                    table_name=sheet_name,
                )
            )
    wb.close()
    return chunks
