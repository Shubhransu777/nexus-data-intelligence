"""Optional LLM Extraction Adapter Hook (Phase 2+).

Uses local rule-based grounded extractor by default (zero API keys, works offline/Vercel).
When an operator sets `OLLAMA_URL` or `OPENAI_API_KEY`, this adapter routes structured
relation extraction through the same mandatory `verify_verbatim_span` anti-hallucination gate.
"""
from __future__ import annotations

import os
from typing import Any

from nexus.extractors.relations_grounded import verify_verbatim_span


def llm_provider_status() -> dict[str, Any]:
    if os.getenv("OLLAMA_URL"):
        return {"mode": "ollama_local", "enabled": True, "endpoint": os.getenv("OLLAMA_URL")}
    if os.getenv("OPENAI_API_KEY"):
        return {"mode": "openai_compatible", "enabled": True}
    if os.getenv("GEMINI_API_KEY"):
        return {"mode": "gemini", "enabled": True}
    return {"mode": "grounded_rules_offline", "enabled": False}


def validate_llm_candidates(
    source_text: str, candidates: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int]:
    """Filter any external LLM-proposed relations through strict verbatim span verification."""
    verified: list[dict[str, Any]] = []
    dropped = 0
    for c in candidates:
        quote = str(c.get("span_quote", "")).strip()
        ok, start, end = verify_verbatim_span(source_text, quote)
        if not ok:
            dropped += 1
            continue
        verified.append({**c, "char_start": start, "char_end": end, "verified_span": True})
    return verified, dropped
