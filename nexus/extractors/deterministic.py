"""Deterministic extractors & normalizers for high-signal pivot identifiers."""
from __future__ import annotations

import ipaddress
import re
from typing import Iterable

from packages.schemas.ir import IdentifierSignal, SourceChunk, new_id

# Placeholder values that must NEVER pivot or merge unrelated entities
PLACEHOLDER_BLOCKLIST = frozenset(
    {
        "",
        "n/a",
        "na",
        "none",
        "null",
        "nil",
        "unknown",
        "tbd",
        "-",
        "--",
        "000-000-0000",
        "0000000000",
        "+10000000000",
        "test@test.com",
        "example@example.com",
        "noreply@example.com",
        "example.com",
        "localhost",
        "127.0.0.1",
        "0.0.0.0",
    }
)

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(?<!\w)(?:\+\d{1,3}[\s.\-]?)?(?:\(?\d{3}\)?[\s.\-])\d{3}[\s.\-]\d{4}(?!\w)")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
URL_RE = re.compile(r"https?://[A-Za-z0-9.\-]+(?::\d+)?(?:/[^\s|,;\"'<>)]*)?")
DOMAIN_RE = re.compile(r"\b(?:[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?\.)+(?:com|org|net|io|co|uk|de|in|gov|edu|ai|xyz|biz|info)\b", re.IGNORECASE)
UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
INVOICE_RE = re.compile(r"\b(?:INV|PO|TX|TXN|SHP|CASE|ACCT|ACC)[\-]\d{3,10}\b", re.IGNORECASE)
TAX_ID_RE = re.compile(r"\b\d{2}-\d{7}\b")
ISO_DATE_RE = re.compile(r"\b(20\d{2}|19\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(?:[T ](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?Z?)?\b")
LATLON_RE = re.compile(r"\b(-?\d{1,2}\.\d{3,6})\s*,\s*(-?\d{1,3}\.\d{3,6})\b")

COMMON_NOISE_DOMAINS = frozenset({"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com", "example.com"})


def is_blocked_value(val: str) -> bool:
    v = val.strip().lower()
    return v in PLACEHOLDER_BLOCKLIST or len(v) < 3


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 10:
        return f"+1{digits}"
    if 11 <= len(digits) <= 15:
        return f"+{digits}"
    return digits


def normalize_org_name(raw: str) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", raw.lower())
    s = re.sub(r"\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|plc|gmbh|pvt|private)\b", "", s)
    return " ".join(s.split())


def normalize_person_name(raw: str) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", raw.lower())
    return " ".join(s.split())


def normalize_identifier(id_type: str, raw: str) -> str:
    v = raw.strip()
    if id_type in ("email", "domain", "uuid", "sha256_hash"):
        return v.lower()
    if id_type == "phone":
        return normalize_phone(v)
    if id_type in ("iban", "invoice_id", "account_id", "tax_id"):
        return re.sub(r"\s+", "", v).upper()
    if id_type == "ip":
        return str(ipaddress.ip_address(v))
    return v


def extract_timestamp(text: str) -> str | None:
    m = ISO_DATE_RE.search(text)
    return m.group(0) if m else None


def extract_geo(kv: dict, text: str) -> dict[str, float] | None:
    lat_keys = ("lat", "latitude")
    lon_keys = ("lon", "lng", "longitude")
    lower = {k.lower(): v for k, v in kv.items()}
    lat_val = next((lower[k] for k in lat_keys if k in lower), None)
    lon_val = next((lower[k] for k in lon_keys if k in lower), None)
    if lat_val is not None and lon_val is not None:
        try:
            lat, lon = float(lat_val), float(lon_val)
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return {"lat": lat, "lon": lon}
        except (TypeError, ValueError):
            pass
    m = LATLON_RE.search(text)
    if m:
        try:
            lat, lon = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return {"lat": lat, "lon": lon}
        except ValueError:
            pass
    return None


def _emit(
    seen: set[tuple[str, str]],
    out: list[IdentifierSignal],
    id_type: str,
    raw: str,
    chunk: SourceChunk,
    confidence: float = 0.98,
) -> None:
    if is_blocked_value(raw):
        return
    try:
        norm = normalize_identifier(id_type, raw)
    except ValueError:
        return
    if is_blocked_value(norm):
        return
    if id_type == "phone":
        digits = re.sub(r"\D", "", norm)
        # Reject repeated dummy phone numbers like 0000000000 or 9999999999
        if len(set(digits)) <= 1 or len(set(digits[-10:])) <= 1:
            return
    if id_type == "domain" and norm in COMMON_NOISE_DOMAINS:
        return
    key = (id_type, norm)
    if key in seen:
        return
    seen.add(key)
    out.append(
        IdentifierSignal(
            signal_id=new_id("sig"),
            id_type=id_type,
            raw_value=raw.strip(),
            normalized_value=norm,
            chunk_id=chunk.chunk_id,
            doc_id=chunk.doc_id,
            filename=chunk.filename,
            sha256=chunk.sha256,
            locator=chunk.locator,
            raw_snippet=chunk.text[:400],
            confidence=confidence,
        )
    )


def extract_identifiers(chunk: SourceChunk) -> list[IdentifierSignal]:
    """Extract all strong pivot identifiers from a chunk with deduplication & blocklisting."""
    text = chunk.text
    seen: set[tuple[str, str]] = set()
    out: list[IdentifierSignal] = []

    emails = EMAIL_RE.findall(text)
    for e in emails:
        _emit(seen, out, "email", e, chunk, 0.99)

    for p in PHONE_RE.findall(text):
        digits = re.sub(r"\D", "", p)
        if 10 <= len(digits) <= 15:
            _emit(seen, out, "phone", p, chunk, 0.96)

    for ip in IPV4_RE.findall(text):
        try:
            addr = ipaddress.ip_address(ip)
            if not addr.is_loopback and not addr.is_unspecified:
                _emit(seen, out, "ip", ip, chunk, 0.97)
        except ValueError:
            pass

    for iban in IBAN_RE.findall(text):
        # Avoid matching plain uppercase words that happen to contain digits
        if len(iban) >= 14:
            _emit(seen, out, "iban", iban, chunk, 0.99)

    for u in UUID_RE.findall(text):
        _emit(seen, out, "uuid", u, chunk, 0.99)

    for inv in INVOICE_RE.findall(text):
        _emit(seen, out, "invoice_id", inv, chunk, 0.97)

    for tax in TAX_ID_RE.findall(text):
        _emit(seen, out, "tax_id", tax, chunk, 0.96)

    email_domains = {e.split("@", 1)[1].lower() for e in emails}
    for d in DOMAIN_RE.findall(text):
        dl = d.lower()
        if dl not in email_domains:
            _emit(seen, out, "domain", d, chunk, 0.92)

    # Also capture explicit identifier columns from structured_kv (e.g., account_id, device_id)
    for k, v in chunk.structured_kv.items():
        if not isinstance(v, (str, int)):
            continue
        kl = k.lower()
        sv = str(v).strip()
        if not sv or is_blocked_value(sv):
            continue
        if any(tok in kl for tok in ("account", "acct", "iban")) and len(sv) >= 6:
            _emit(seen, out, "iban" if IBAN_RE.fullmatch(sv) else "account_id", sv, chunk, 0.96)
        elif any(tok in kl for tok in ("tax_id", "ein", "vat", "tin")) and len(sv) >= 5:
            _emit(seen, out, "tax_id", sv, chunk, 0.96)
        elif "email" in kl and "@" in sv:
            _emit(seen, out, "email", sv, chunk, 0.99)
        elif any(tok in kl for tok in ("phone", "mobile", "tel")):
            digits = re.sub(r"\D", "", sv)
            if 10 <= len(digits) <= 15:
                _emit(seen, out, "phone", sv, chunk, 0.96)

    return out


def extract_all_identifiers(chunks: Iterable[SourceChunk]) -> list[IdentifierSignal]:
    signals: list[IdentifierSignal] = []
    for ch in chunks:
        signals.extend(extract_identifiers(ch))
    return signals
