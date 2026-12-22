"""Generates real multi-format Golden Investigation Pack (CSV, XLSX, JSON, JSONL, PDF, DOCX, TXT).

Uses only Python stdlib so it works offline with zero extra packages.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape


def _make_xlsx(path: Path, sheet_name: str, rows: list[list[str]]) -> None:
    """Create a valid minimal OpenXML .xlsx workbook."""
    def col_letter(idx: int) -> str:
        s = ""
        n = idx + 1
        while n > 0:
            n, r = divmod(n - 1, 26)
            s = chr(65 + r) + s
        return s

    strings: list[str] = []
    str_idx: dict[str, int] = {}

    def intern(val: str) -> int:
        if val not in str_idx:
            str_idx[val] = len(strings)
            strings.append(val)
        return str_idx[val]

    sheet_rows_xml = []
    for r_i, row in enumerate(rows, start=1):
        cells = []
        for c_i, val in enumerate(row):
            ref = f"{col_letter(c_i)}{r_i}"
            si = intern(str(val))
            cells.append(f'<c r="{ref}" t="s"><v>{si}</v></c>')
        sheet_rows_xml.append(f'<row r="{r_i}">{"".join(cells)}</row>')

    ss_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(strings)}" uniqueCount="{len(strings)}">'
        + "".join(f"<si><t>{escape(s)}</t></si>" for s in strings)
        + "</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows_xml)}</sheetData>'
        "</worksheet>"
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{escape(sheet_name)}" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        "</Relationships>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        "</Types>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/sharedStrings.xml", ss_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


def _make_docx(path: Path, paragraphs: list[str]) -> None:
    """Create a valid minimal OpenXML .docx Word document."""
    body = "".join(
        f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("word/document.xml", doc_xml)


def _make_pdf(path: Path, lines: list[str]) -> None:
    """Create a valid minimal %PDF-1.4 document with searchable BT/ET text stream."""
    escaped_lines = [l.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for l in lines]
    content_lines = ["BT", "/F1 11 Tf", "50 750 Td", "15 TL"]
    for i, el in enumerate(escaped_lines):
        if i == 0:
            content_lines.append(f"({el}) Tj")
        else:
            content_lines.append(f"T* ({el}) Tj")
    content_lines.append("ET")
    stream = "\n".join(content_lines).encode("latin-1")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream\nendobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("latin-1"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    path.write_bytes(bytes(out))


def generate(out_dir: Path | None = None) -> Path:
    base = out_dir or (Path(__file__).resolve().parent / "golden_v1" / "files")
    base.mkdir(parents=True, exist_ok=True)

    # 1. CSV: People, Orgs, Phones, Emails, Accounts, Locations (with intentional placeholder noise)
    (base / "contacts.csv").write_text(
        "\n".join([
            "full_name,company,role,email,phone,city,account_id,date",
            "Elena Vance,Acme Logistics LLC,Director,elena.vance@acmelogistics.io,+1 (415) 555-0199,San Francisco,DE89370400440532013000,2026-03-14",
            "Marcus Sterling,Meridian Holdings Inc,CFO,m.sterling@meridianhold.com,+1-212-555-0144,New York,GB82WEST12345698765432,2026-03-20",
            "Priya Nair,Kestrel Freight Ltd,Ops Manager,priya.nair@kestrelfreight.net,+1 (415) 555-0199,Singapore,ACCT-77821,2026-04-02",
            "David Chen,Northstar Systems Corp,Engineer,d.chen@northstar-sys.io,+1-650-555-0188,Seattle,ACCT-99012,2026-04-10",
            "Sofia Morales,Harborline Trading LLC,Consultant,test@test.com,000-000-0000,Miami,N/A,2026-04-12",
        ]),
        encoding="utf-8",
    )

    # 2. XLSX: Real OpenXML workbook with wire transfers & invoices
    _make_xlsx(
        base / "transfers.xlsx",
        "WireTransfers",
        [
            ["tx_id", "from_account", "to_account", "amount", "currency", "invoice_id", "organization", "date"],
            ["TX-9001", "DE89370400440532013000", "GB82WEST12345698765432", "245000", "USD", "INV-4410", "Acme Logistics", "2026-04-15"],
            ["TX-9002", "GB82WEST12345698765432", "CY17002001280000001200527600", "198500", "EUR", "INV-4418", "Meridian Holdings", "2026-04-19"],
            ["TX-9003", "ACCT-77821", "DE89370400440532013000", "64200", "USD", "INV-4425", "Kestrel Freight", "2026-04-22"],
        ],
    )

    # 3. JSON: Nested vendor registry (tests suffix normalization + tax_id + domains + geo)
    vendors = {
        "source": "vendor_registry_q2",
        "records": [
            {
                "org_name": "Acme Logistics Corp",
                "tax_id": "94-3829104",
                "domain": "acmelogistics.io",
                "phone": "+1 415 555 0199",
                "hq": {"city": "San Francisco", "lat": 37.7749, "lon": -122.4194},
                "status": "Under Review",
            },
            {
                "org_name": "Helios Offshore Holdings Ltd",
                "tax_id": "88-7712049",
                "iban": "CY17002001280000001200527600",
                "domain": "helios-offshore.biz",
                "hq": {"city": "Limassol", "lat": 34.7071, "lon": 33.0226},
                "status": "Flagged",
            },
        ],
    }
    (base / "vendors.json").write_text(json.dumps(vendors, indent=2), encoding="utf-8")

    # 4. JSONL: Server access logs tying device, IP, email, and event timestamp
    logs = [
        {"event_id": "EV-101", "device_id": "SRV-AUTH-07", "ip": "198.51.100.42", "email": "elena.vance@acmelogistics.io", "location": "San Francisco", "timestamp": "2026-04-14T22:18:05Z", "action": "bulk_export"},
        {"event_id": "EV-102", "device_id": "SRV-AUTH-07", "ip": "198.51.100.42", "email": "m.sterling@meridianhold.com", "location": "New York", "timestamp": "2026-04-15T01:04:19Z", "action": "wire_approval"},
        {"event_id": "EV-103", "device_id": "LAPTOP-DN-12", "ip": "203.0.113.19", "email": "d.chen@northstar-sys.io", "location": "Seattle", "timestamp": "2026-04-18T11:45:00Z", "action": "ssh_login"},
    ]
    (base / "server_events.jsonl").write_text("\n".join(json.dumps(x) for x in logs), encoding="utf-8")

    # 5. PDF: Real %PDF-1.4 field compliance report mentioning entities & shared pivots
    _make_pdf(
        base / "field_report.pdf",
        [
            "COMPLIANCE FIELD REPORT - CASE 2026-04",
            "Date: 2026-04-25 | Lead Reviewer: Internal Audit",
            "During invoice reconciliation for INV-4410 and INV-4418, auditors observed",
            "that Elena Vance of Acme Logistics LLC coordinated directly with Marcus Sterling.",
            "Callback logs confirmed repeated contact via +1 (415) 555-0199 from a Singapore",
            "office linked to Kestrel Freight Ltd and destination IBAN CY17002001280000001200527600.",
            "Additional portal traffic originated from IP 198.51.100.42 referencing helios-offshore.biz.",
        ],
    )

    # 6. DOCX: Real OpenXML Word meeting minutes
    _make_docx(
        base / "meeting_minutes.docx",
        [
            "Executive Steering Committee Minutes - 2026-04-27",
            "Attendees: Elena Vance, Priya Nair, and Marcus Sterling.",
            "Agenda Item 1: Expedite payment on INV-4425 between Kestrel Freight Ltd and Acme Logistics.",
            "Agenda Item 2: Verify tax registration 94-3829104 before clearing Q2 shipments to Limassol.",
            "Action: Finance confirmed transfer from GB82WEST12345698765432 to CY17002001280000001200527600 is pending sign-off.",
        ],
    )

    # 7. TXT: Analyst narrative linking cross-file identifiers
    (base / "analyst_note.txt").write_text(
        "Field Intelligence Note (2026-04-29)\n\n"
        "Cross-check indicates both elena.vance@acmelogistics.io and m.sterling@meridianhold.com "
        "authenticated from shared gateway 198.51.100.42 within three hours of TX-9001.\n\n"
        "Follow up with David Chen at Northstar Systems Corp regarding gateway logs on SRV-AUTH-07 "
        "and confirm ownership of Helios Offshore Holdings Ltd (tax ID 88-7712049).\n",
        encoding="utf-8",
    )

    # 8. CSV (Phase 2): Intentional fuzzy near-duplicates for Human-in-the-Loop ER Review Queue
    (base / "partners.csv").write_text(
        "\n".join([
            "full_name,company,role,phone,city,date",
            "Elena V. Vance,Acme Logistcs LLC,Advisor,+1 (415) 555-0199,San Francisco,2026-05-01",
            "M. Sterling,Meridian Holding Inc,Board Member,+1-212-555-0144,New York,2026-05-02",
            "Priya Nair,Kestrel Fright Ltd,Operations Lead,+1 (415) 555-0199,Singapore,2026-05-03",
        ]),
        encoding="utf-8",
    )

    # 9. TXT (Phase 2): Unstructured prose with verifiable predicate relations & co-occurrence
    (base / "audit_memo.txt").write_text(
        "Special Audit Memorandum (2026-05-05)\n\n"
        "Internal filings indicate Elena Vance serves as director of Acme Logistics Corp "
        "and Marcus Sterling coordinated directly with Priya Nair prior to invoice settlement.\n\n"
        "Separately, Helios Offshore Holdings Ltd controls CY17002001280000001200527600, while "
        "David Chen and Northstar Systems Corp appear only in supporting gateway logs.\n",
        encoding="utf-8",
    )

    ground_truth = {
        "version": "1.0",
        "formats": ["csv", "xlsx", "json", "jsonl", "pdf", "docx", "txt"],
        "expected_bridge_entities": [
            "Elena Vance",
            "Marcus Sterling",
            "Acme Logistics",
            "Kestrel Freight",
            "Meridian Holdings",
            "Helios Offshore Holdings Ltd",
            "+14155550199",
            "198.51.100.42",
            "DE89370400440532013000",
            "GB82WEST12345698765432",
            "CY17002001280000001200527600",
            "INV-4410",
            "INV-4418",
        ],
        "blocked_placeholders": ["n/a", "000-000-0000", "test@test.com"],
    }
    (base.parent / "ground_truth.json").write_text(json.dumps(ground_truth, indent=2), encoding="utf-8")
    return base


if __name__ == "__main__":
    out = generate()
    print(f"Generated Golden Investigation Pack in: {out}")
