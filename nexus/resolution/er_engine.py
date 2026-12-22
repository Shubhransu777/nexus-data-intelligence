"""Phase 2 Probabilistic & Fuzzy Entity Resolution Engine (Pure Python, explainable weights).

Implements:
- Soundex phonetic encoding
- Jaro-Winkler string similarity
- Token Jaccard similarity
- Shared identifier & neighbor-context overlap scoring
- Negative-constraint (`do_not_merge`) enforcement
- Three-band routing: auto_merge (>= 0.94), review (0.68 - 0.93), separate (< 0.68)
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from nexus.extractors.deterministic import normalize_org_name, normalize_person_name

# Thresholds aligned with PRD FR-4.3
AUTO_MERGE_THRESHOLD = 0.94
REVIEW_THRESHOLD = 0.68

RESOLVABLE_TYPES = frozenset({"Person", "Organization", "Account", "Device", "Asset", "Location"})


def _clean_text(s: str, object_type: str) -> str:
    if object_type == "Organization":
        return normalize_org_name(s) or re.sub(r"\s+", " ", s.lower()).strip()
    if object_type == "Person":
        return normalize_person_name(s) or re.sub(r"\s+", " ", s.lower()).strip()
    return re.sub(r"[^a-z0-9\s]", " ", s.lower()).strip()


def soundex(word: str) -> str:
    """Classic American Soundex phonetic key."""
    letters = re.sub(r"[^a-z]", "", word.lower())
    if not letters:
        return ""
    table = {
        "b": "1", "f": "1", "p": "1", "v": "1",
        "c": "2", "g": "2", "j": "2", "k": "2", "q": "2", "s": "2", "x": "2", "z": "2",
        "d": "3", "t": "3",
        "l": "4",
        "m": "5", "n": "5",
        "r": "6",
    }
    first = letters[0].upper()
    encoded = [table.get(ch, "0") for ch in letters[1:]]
    out = [first]
    prev = table.get(letters[0], "0")
    for code in encoded:
        if code != "0" and code != prev:
            out.append(code)
        prev = code
    return ("".join(out) + "000")[:4]


def jaro_winkler(a: str, b: str, prefix_weight: float = 0.1) -> float:
    """Compute exact Jaro-Winkler similarity in [0.0, 1.0]."""
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if la == 0 or lb == 0:
        return 0.0
    match_dist = max(0, max(la, lb) // 2 - 1)
    a_matched = [False] * la
    b_matched = [False] * lb
    matches = 0
    for i in range(la):
        lo = max(0, i - match_dist)
        hi = min(i + match_dist + 1, lb)
        for j in range(lo, hi):
            if b_matched[j] or a[i] != b[j]:
                continue
            a_matched[i] = True
            b_matched[j] = True
            matches += 1
            break
    if matches == 0:
        return 0.0
    t = 0
    k = 0
    for i in range(la):
        if not a_matched[i]:
            continue
        while not b_matched[k]:
            k += 1
        if a[i] != b[k]:
            t += 1
        k += 1
    transpositions = t / 2.0
    jaro = ((matches / la) + (matches / lb) + ((matches - transpositions) / matches)) / 3.0
    prefix = 0
    for i in range(min(4, la, lb)):
        if a[i] == b[i]:
            prefix += 1
        else:
            break
    return min(1.0, jaro + prefix * prefix_weight * (1.0 - jaro))


def token_jaccard(a: str, b: str) -> float:
    ta = set(t for t in a.split() if t)
    tb = set(t for t in b.split() if t)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def initial_match_bonus(a: str, b: str) -> float:
    """Detect initial-form person variants like 'E. Vance' / 'Elena V. Vance' vs 'Elena Vance'."""
    pa = [t for t in a.split() if t]
    pb = [t for t in b.split() if t]
    if len(pa) < 2 or len(pb) < 2:
        return 0.0
    # Same last token and matching first initial
    if pa[-1] == pb[-1] and pa[0][0] == pb[0][0]:
        if len(pa[0]) == 1 or len(pb[0]) == 1 or jaro_winkler(pa[0], pb[0]) >= 0.85:
            return 1.0
    return 0.0


def score_entity_pair(
    a: dict[str, Any],
    b: dict[str, Any],
    shared_ids: set[str],
    shared_neighbors: int,
) -> dict[str, Any]:
    """Return composite match score [0, 1] and full explainable feature breakdown."""
    otype = a["object_type"]
    na = _clean_text(a["display_name"], otype)
    nb = _clean_text(b["display_name"], otype)

    jw = jaro_winkler(na, nb)
    jac = token_jaccard(na, nb)

    # Phonetic match across first & last significant token
    ta = na.split()
    tb = nb.split()
    if ta and tb:
        s_first = 1.0 if soundex(ta[0]) == soundex(tb[0]) else 0.0
        s_last = 1.0 if soundex(ta[-1]) == soundex(tb[-1]) else 0.0
        phon = 0.5 * (s_first + s_last)
    else:
        phon = 0.0

    init_bonus = initial_match_bonus(na, nb) if otype == "Person" else 0.0
    id_bonus = min(1.0, len(shared_ids) * 0.5) if shared_ids else 0.0
    nbr_bonus = min(1.0, shared_neighbors / 3.0) if shared_neighbors else 0.0

    # Weighted blend (strictly bounded, requires strong name or strong ID evidence)
    raw = (
        0.46 * jw
        + 0.24 * jac
        + 0.14 * phon
        + 0.10 * max(init_bonus, 0.0)
        + 0.18 * id_bonus
        + 0.08 * nbr_bonus
    )
    # Prevent unrelated entities with low name similarity from merging just due to 1 shared neighbor
    if jw < 0.62 and not shared_ids and init_bonus == 0.0:
        raw *= 0.55

    # Distinct numeric IDs (like INV-4410 vs INV-4418 or TX-9001 vs TX-9002) must NOT be treated as fuzzy typos!
    nums_a = re.findall(r"\d+", na)
    nums_b = re.findall(r"\d+", nb)
    if nums_a and nums_b and nums_a != nums_b and otype in ("Asset", "Account", "Event", "Device"):
        raw = min(raw, 0.40)

    # Boost exact normalized name equality (e.g. different punctuation/legal suffix)
    if na == nb and na:
        raw = max(raw, 0.96)
    elif init_bonus == 1.0 and otype == "Person":
        # "Elena V. Vance" vs "Elena Vance" or "E. Vance" -> high review candidate
        raw = max(raw, 0.84)

    score = round(min(0.99, max(0.0, raw)), 4)
    return {
        "score": score,
        "breakdown": {
            "normalized_a": na,
            "normalized_b": nb,
            "jaro_winkler": round(jw, 3),
            "token_jaccard": round(jac, 3),
            "phonetic_soundex": round(phon, 3),
            "initial_match": round(init_bonus, 3),
            "shared_identifier_count": len(shared_ids),
            "shared_neighbor_count": shared_neighbors,
        },
        "band": (
            "auto_merge" if score >= AUTO_MERGE_THRESHOLD
            else ("review" if score >= REVIEW_THRESHOLD else "separate")
        ),
    }


def find_resolution_candidates(
    entities: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    do_not_merge: set[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Run blocking + pairwise scoring across all active unmerged entities."""
    active = [
        e for e in entities
        if e["object_type"] in RESOLVABLE_TYPES and not e.get("merged_into")
    ]
    ent_by_id = {e["entity_id"]: e for e in active}

    # Build adjacency & identifier ownership maps
    neighbors: dict[str, set[str]] = defaultdict(set)
    id_owners: dict[str, set[str]] = defaultdict(set)
    ent_ids_map: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        s, t = edge["source_id"], edge["target_id"]
        if edge["link_type"] == "HAS_IDENTIFIER":
            id_owners[t].add(s)
            ent_ids_map[s].add(t)
        if s in ent_by_id and t in ent_by_id:
            neighbors[s].add(t)
            neighbors[t].add(s)

    # Blocking keys: (object_type, block_token)
    blocks: dict[tuple[str, str], list[str]] = defaultdict(list)
    for e in active:
        eid = e["entity_id"]
        otype = e["object_type"]
        norm = _clean_text(e["display_name"], otype)
        tokens = norm.split()
        if not tokens:
            continue
        # Block 1: first 3 chars of first token
        blocks[(otype, f"p1:{tokens[0][:3]}")].append(eid)
        # Block 2: first 3 chars of last token (catches "E. Vance" vs "Elena Vance")
        if len(tokens) >= 2:
            blocks[(otype, f"pl:{tokens[-1][:4]}")].append(eid)
        # Block 3: Soundex of first / last token
        blocks[(otype, f"sx:{soundex(tokens[-1])}")].append(eid)
        # Block 4: shared identifier (cross-name matches!)
        for id_node in ent_ids_map.get(eid, ()):
            blocks[(otype, f"id:{id_node}")].append(eid)

    seen_pairs: set[tuple[str, str]] = set()
    candidates: list[dict[str, Any]] = []

    for members in blocks.values():
        if len(members) < 2 or len(members) > 40:
            continue
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a_id, b_id = sorted((members[i], members[j]))
                if (a_id, b_id) in seen_pairs or (a_id, b_id) in do_not_merge:
                    continue
                seen_pairs.add((a_id, b_id))
                ea, eb = ent_by_id[a_id], ent_by_id[b_id]
                shared_ids = ent_ids_map.get(a_id, set()) & ent_ids_map.get(b_id, set())
                shared_nbrs = len(neighbors.get(a_id, set()) & neighbors.get(b_id, set()))
                scored = score_entity_pair(ea, eb, shared_ids, shared_nbrs)
                if scored["band"] in ("auto_merge", "review"):
                    candidates.append(
                        {
                            "entity_a": a_id,
                            "entity_b": b_id,
                            "object_type": ea["object_type"],
                            "name_a": ea["display_name"],
                            "name_b": eb["display_name"],
                            "score": scored["score"],
                            "band": scored["band"],
                            "breakdown": scored["breakdown"],
                        }
                    )

    candidates.sort(key=lambda c: c["score"], reverse=True)
    return candidates
