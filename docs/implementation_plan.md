# Foolproof Execution Plan & Roadmap
## Data Intelligence Engine (Codename: **Nexus**)

> **Core Strategy:** Build a **thin, provably accurate vertical slice first**, lock in a **Golden Ground-Truth Dataset** before tuning AI/ER, and enforce strict **Exit Gates** at the end of every phase so technical debt and hallucinated links never compound.

---

## 1. Guiding Engineering Principles

1. **Deterministic Before Probabilistic:** Solve file parsing, schema mapping, exact ID pivoting, and provenance *before* plugging in LLMs or fuzzy ML.
2. **Provenance Before Polish:** No entity or edge enters the database without a valid `ProvenanceRef`. Treat missing provenance as a hard bug / CI failure.
3. **Golden Dataset First:** Create a synthetic 20-file cross-format investigation dataset with *known ground-truth entities and links* in Week 1 so every change is measured objectively (Precision, Recall, F1).
4. **Reversible Decisions:** Never destructively overwrite raw sources or merged records. Everything replays cleanly from Bronze + the Human Decision Ledger.
5. **Dual-Track Quality:** Test both *software correctness* (unit/integration/auth tests) and *intelligence quality* (ER accuracy, span grounding rate, false-link rate).

---

## 2. Roadmap Overview

```mermaid
flowchart LR
    P0["Phase 0: Foundation & Contracts (Weeks 1-2)"] --> G0{"Gate 0: IR + Golden Pack"}
    G0 --> P1["Phase 1: MVP Vertical Slice (Weeks 3-6)"]
    P1 --> G1{"Gate 1: Files -> Verified Graph"}
    G1 --> P2["Phase 2: NLP, LLM & ER (Weeks 7-10)"]
    P2 --> G2{"Gate 2: ER F1 >= 0.85"}
    G2 --> P3["Phase 3: Time, Geo, Cases & Copilot (Weeks 11-14)"]
    P3 --> G3{"Gate 3: Full Analyst Workflow"}
    G3 --> P4["Phase 4: Enterprise ABAC & Universal Formats (Weeks 15-20+)"]
    P4 --> G4{"Gate 4: Scale & Security Ready"}
```

---

## 3. Detailed Phase-by-Phase Plan

### Phase 0: Foundation & Data Contracts (Weeks 1–2)
**Goal:** Lock down the data contracts, local dev environment, and ground-truth evaluation pack so the team moves cleanly without rework.

- **Deliverables:**
  1. Monorepo scaffold (`apps/web`, `services/api`, `services/worker`, `packages/schemas`, `packages/ontology`, `eval/`).
  2. One-command `docker compose up` booting Postgres 16 (with `pgvector` + `postgis`), Neo4j Community, Redis, MinIO, FastAPI, Worker, Next.js.
  3. Canonical IR Pydantic schemas (`SourceDocument`, `SourceChunk`, `EntityMention`, `RelationMention`, `IdentifierSignal`, `ProvenanceRef`).
  4. Core v1 Ontology YAML/JSON (`Person`, `Organization`, `Account`, `Device`, `Location`, `Event`, `Document`, `Identifier`, `Asset` + core link types).
  5. **Golden Evaluation Pack (`eval/golden_v1/`):** ~15–20 realistic synthetic files across CSV, JSON, XLSX, PDF, TXT, and DOCX depicting an interconnected scenario (e.g., corporate shell-company & supply-chain investigation) with **intentional duplicates** (`"Acme Logistics"`, `"ACME Log. LLC"`), typos, shared phone/IBAN pivots, dates, coordinates, and noise — plus `ground_truth.json`.
  6. CI pipeline running lint, type-check (`ruff`, `mypy`, `tsc`), schema validation, and unit tests.
- **Gate 0 Exit Criteria:**
  - Fresh clone starts all services cleanly in < 3 min.
  - Database migrations apply & roll back cleanly.
  - Golden Pack loads and validates against IR schemas.

---

### Phase 1: MVP Vertical Slice — General Formats to Provenance Graph (Weeks 3–6)
**Goal:** Prove the end-to-end loop: *Upload CSV/JSON/XLSX/PDF/DOCX/TXT → Normalize → Resolve Exact IDs → Query Graph → Click Edge to Inspect Exact Source Line/Page.*

- **Deliverables:**
  1. **Ingestion Service:** Drag-and-drop & API batch upload, SHA-256 deduplication, magic-byte validation, file-size guardrails, MinIO Bronze persistence, job status polling/SSE updates, Dead-Letter Queue (DLQ) for corrupt files.
  2. **General Format Parsers:**
     - CSV/TSV & XLSX (encoding detection, header sniffing, sheet handling, column type inference, row/cell locators).
     - JSON/JSONL (recursive flattening, array-to-child relations, JSONPath locators).
     - Digital PDF, DOCX, TXT, MD (layout-aware text/table extraction, page & character-offset locators).
  3. **Mapping Studio (Basic):** Auto-suggest column → Ontology property mappings + manual override saved as reusable YAML template.
  4. **Deterministic Extractors & Normalizers:** Regex + validators for email, phone (E.164), IP, domain, URL, IBAN/account, UUID, ISO dates, currency, coordinates.
  5. **Exact Identifier-Pivot Linker & Neo4j Sync:** Automatically merges/links identical strong identifiers across different files and projects entities + edges into Neo4j with **100% provenance references**.
  6. **MVP Investigation UI:**
     - Upload & Job Monitor screen.
     - Global Search (Postgres FTS + filters).
     - Interactive Graph Canvas (`Cytoscape.js`): expand 1–2 hops, filter by node/edge type, node details panel.
     - **Source Evidence Inspector:** Clicking any property or edge opens the exact CSV row, JSON node, or PDF snippet!
- **Gate 1 Exit Criteria:**
  - All Phase-1 general formats ingest cleanly; corrupted test files route to DLQ without crashing workers.
  - Uploading the Golden Pack discovers **100%** of exact cross-file identifier pivots and explicit links.
  - **100%** of displayed entities, properties, and edges link to a valid source locator in the UI.
  - Duplicate file upload is idempotent (no duplicate nodes or double-counted edges).

---

### Phase 2: Intelligence Layer — NLP, LLM & Entity Resolution (Weeks 7–10)
**Goal:** Unlock *hidden* relationships inside unstructured text and resolve messy near-duplicate entities safely with human-in-the-loop oversight.

- **Deliverables:**
  1. **Tiered NLP/NER Pipeline:** `spaCy` + `GLiNER` zero-shot extraction for custom Ontology types across PDF/DOCX/TXT chunks.
  2. **Grounded LLM Relation Extractor:** Schema-constrained extraction (cloud API + local `Ollama` toggle) with **mandatory verbatim `source_span` verification** — unverified quotes are dropped automatically and logged as telemetry.
  3. **Probabilistic Entity Resolution (`Splink` + `RapidFuzz`):**
     - Blocking keys (exact ID, phonetic/Soundex, n-gram prefix, vector similarity via `pgvector`).
     - Placeholder blocklist (`N/A`, `Unknown`, `test@example.com`).
     - Fellegi-Sunter match weights + three-band routing (`≥ 0.95` auto-merge, `0.70–0.94` review queue, `< 0.70` separate).
     - Reversible Merge/Split Ledger + `do_not_merge` negative constraints.
  4. **Additional Relationship Layers:** Statistical Co-occurrence (PMI-weighted) + Multi-Evidence Noisy-OR confidence aggregation.
  5. **Human-in-the-Loop Review Queue UI:** Side-by-side entity comparison, match score explanation chart, one-click Merge / Reject / Unmerge, Verify / Reject inferred edges.
  6. **Automated Evaluation Harness (`eval/run_eval.py`):** Runs on every extraction/ER PR and reports Precision, Recall, F1, Auto-Merge False-Positive Rate, Grounded Quote Rate, and Token Cost per MB.
- **Gate 2 Exit Criteria:**
  - Entity Resolution hits **F1 ≥ 0.85** and **Auto-Merge Precision ≥ 0.97** on Golden Pack.
  - **100%** of persisted LLM relations pass verbatim span check.
  - Unmerging a merged entity restores original edges cleanly; rejected pairs never re-merge on pipeline replay.
  - Visual distinction between *Verified/Explicit* (solid edges) and *Inferred* (dashed edges with confidence badges).

---

### Phase 3: Analytical Power — Time, Geo, Cases & Grounded Copilot (Weeks 11–14)
**Goal:** Deliver the full Palantir-style multi-modal analytical workflow across Graph, Time, Space, Tables, and Narratives.

- **Deliverables:**
  1. **Temporal Intelligence:** `valid_from` / `valid_to` indexing, interactive **Timeline scrubber** synchronized with Graph Canvas ("Show network as of Q2 2024"), event sequence view.
  2. **Geospatial Intelligence:** Coordinate/address geocoding (pluggable offline geocoder option), `PostGIS` + H3 indexing, **MapLibre GL + deck.gl** map view synchronized with Graph Canvas, spatio-temporal proximity linker (configurable radius + time window).
  3. **Hybrid Search & Object Explorer:** BM25 + `pgvector` Reciprocal Rank Fusion (RRF), high-density **TanStack Table** grid with bulk tagging/export.
  4. **Advanced Graph Analytics:** Shortest path between any 2 entities, common neighbors, PageRank/betweenness centrality ("key brokers"), community clustering, supernode auto-collapsing & pagination guards.
  5. **Investigation Cases & Dossiers:** Save curated subgraphs, analyst notes, hypotheses, pinned evidence; export **PDF Dossier**, **GraphML**, **JSON-LD**, and **CSV**.
  6. **Grounded NL Query Copilot:** Natural-language → validated read-only graph/search query planner; shows executed Cypher/SQL, returns cited entity cards, refuses to speculate outside retrieved evidence.
- **Gate 3 Exit Criteria:**
  - End-to-end analyst scenario completed in < 10 minutes on a 50k-node test dataset.
  - 2-hop graph expansion p95 < 1.5 s; hybrid search p95 < 400 ms.
  - Copilot passes hallucination test suite (zero fabricated entity IDs or citations).

---

### Phase 4: Enterprise Hardening, Security & Universal Formats (Weeks 15–20+)
**Goal:** Expand to universal data formats, enforce strict object-level security, and prepare for production / air-gapped scale.

- **Deliverables:**
  1. **Security & ABAC Governance:** OIDC (`Keycloak`) + Policy Engine (`OPA` / `Cedar`), Classification Marking propagation across edges/entities, immutable Audit Log dashboard, GDPR cascade deletion with evidence recomputation.
  2. **Universal Format Connector SDK:**
     - Phase 2/3 connectors: PostgreSQL/MySQL/SQLite CDC/watermarking, Parquet, XML, Email (`.eml`/`.mbox` thread graphs), Syslog/Web Logs, GeoJSON/KML/GPX, REST/Webhook streams.
     - Rich Media workers (isolated GPU optional): OCR for scanned PDFs/images (`PaddleOCR`/`Tesseract` + bounding-box provenance), EXIF metadata, Speech-to-Text (`Whisper`) with speaker/timestamp segments.
  3. **Production Scale & Resilience:** OpenSearch migration path for >1M docs, Temporal workflow orchestration for long DAGs, incremental delta updates, rate limits, parser sandboxing (non-root, memory/CPU caps, no network egress), prompt-injection guards.
  4. **Air-Gapped & HA Packaging:** Kubernetes Helm charts, Terraform templates, self-hosted PMTiles basemaps, local `vLLM` model bundle, automated backup/restore drill.
- **Gate 4 Exit Criteria:**
  - Automated authorization leakage matrix passes **100%** (zero cross-workspace or restricted-marking leaks, including aggregate counts & search facets).
  - Load test passes target SLA (e.g., 1M+ nodes / 5M+ edges, concurrent analyst sessions).
  - Full backup + restore + replay drill verified.

---

## 4. Recommended Monorepo Structure

```text
d:\Data Intelligence\
├── apps/
│   └── web/                      # Next.js 19 + TS + Cytoscape + MapLibre + Timeline
├── services/
│   ├── api/                      # FastAPI gateway, Auth/ABAC, Graph/Search/Case endpoints
│   └── worker/                   # Async ingestion, parsers, extractors, ER, linkers
│       ├── parsers/              # csv, json, xlsx, pdf, docx, txt (plugin registry)
│       ├── extractors/           # regex, spacy/gliner, llm_grounded, embeddings
│       ├── resolution/           # blocking, splink_model, merge_ledger
│       └── linkers/              # explicit, id_pivot, cooccurrence, spatio_temporal
├── packages/
│   ├── schemas/                  # Shared Pydantic Canonical IR + OpenAPI TS generator
│   └── ontology/                 # Versioned core ontology YAML + mapping templates
├── eval/
│   ├── golden_v1/                # Synthetic multi-format files + ground_truth.json
│   └── run_eval.py               # Precision/Recall/F1 + grounding + regression checks
├── infra/
│   ├── docker/                   # docker-compose.yml (MVP), Dockerfiles
│   └── helm/                     # K8s charts (Phase 4)
└── docs/                         # PRD, Architecture, ADRs, Runbooks
```

---

## 5. Multi-Layer Testing & Verification Matrix

| Test Type | What It Catches | Tooling | Frequency |
| :--- | :--- | :--- | :--- |
| **Parser Contract Tests** | Broken locators, encoding bugs, missing provenance | `pytest` over sample edge-case files | Every PR |
| **Idempotency & Replay Tests** | Double-counted edges, lost manual merges on re-run | `pytest` integration (upload twice, replay) | Every PR |
| **Golden Accuracy Benchmark** | Drops in ER F1, false auto-merges, bad LLM prompts | `eval/run_eval.py` | Every extraction/ER PR |
| **Adversarial / Poisoned Input** | Zip bombs, spoofed extensions, malformed PDFs, prompt injection | Sandboxed fuzz suite | Nightly + release |
| **Security & Leakage Matrix** | Cross-workspace or classification-marking leaks | Automated multi-role API suite | Every PR touching API/DB |
| **UI E2E Investigation Flow** | Broken upload → graph → source click-through | `Playwright` | Every PR to `apps/web` |
| **Performance & Supernode** | UI freeze, slow 3-hop Cypher, memory spikes | `k6` + synthetic 100k–1M node generator | Phase gates |

---

## 6. Effort & Team Estimates

| Team Shape | MVP (Phases 0–1) | Intelligence (Phase 2) | Full Analyst Platform (Phase 3) | Enterprise Ready (Phase 4) |
| :--- | :--- | :--- | :--- | :--- |
| **Solo Builder (Full-stack + AI)** | ~6–8 weeks | ~5–6 weeks | ~6–8 weeks | ~8–12+ weeks |
| **Core Team (3–4 eng: 1 BE, 1 Data/ML, 1 FE, 0.5–1 Infra/Sec)** | ~4–5 weeks | ~3–4 weeks | ~3–4 weeks | ~5–6 weeks |

*(Assumes reuse of the open-source stack specified in Architecture doc rather than building databases, OCR, or graph renderers from scratch.)*

---

## 7. Immediate Day-1 First 5 Actions

1. **Decide 3 initial constraints** (domain use case, cloud vs. local-only/air-gapped LLM, single-DB `Postgres + AGE` vs. `Postgres + Neo4j`).
2. **Initialize monorepo + `docker-compose.yml`** inside `d:\Data Intelligence` with health checks for every service.
3. **Write `packages/schemas/ir.py` and `packages/ontology/core_v1.yaml`** — freeze contracts before writing parsers.
4. **Generate `eval/golden_v1/`** (20 messy cross-format synthetic files + ground-truth graph JSON).
5. **Ship your first tracer bullet:** one CSV + one PDF sharing a phone number → normalized IR → `ProvenanceRef` in Postgres → 1 graph edge in Neo4j → visible on screen with click-to-highlight evidence.

---

## 8. Open Decisions to Confirm Before Coding

1. **Primary First Domain:** Financial/Corporate, Cyber/Logs, Supply Chain, Legal/Documents, Research Knowledge, or completely General? *(Sharpens the Golden Dataset & starter Ontology.)*
2. **LLM Privacy Requirement:** Can we call cloud APIs (Gemini/OpenAI/Anthropic), or must inference be **100% local/offline** (`Ollama` / `vLLM`) from Day 1?
3. **Graph Store Preference:** Dedicated **Neo4j Community** (best Cypher UX & algorithms) vs. **PostgreSQL + Apache AGE** (fewer containers, simpler ops)?
4. **Scale Target (Year 1):** Roughly how many files / GB / entities do you expect in your first real deployment?
5. **Deployment Target:** Local Windows/Docker workstation, single cloud VM, or Kubernetes cluster?
