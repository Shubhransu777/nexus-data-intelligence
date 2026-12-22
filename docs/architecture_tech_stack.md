# System Architecture & Tech Stack
## Data Intelligence Engine (Codename: **Nexus**)

> **Design Philosophy:** Start **lean and modular** (single Docker Compose stack, zero unnecessary distributed complexity), with clean interface boundaries so every storage, queue, and inference engine can scale horizontally when volume demands it.

---

## 1. High-Level Architecture (Medallion + Ontology Pattern)

```mermaid
flowchart TD
    subgraph Sources["1. Data Sources & Connectors"]
        U["File Upload (CSV, XLSX, JSON, PDF, DOCX, TXT)"]
        C["Connectors (SQL, S3, Email, Logs, REST/Webhooks)"]
    end

    subgraph Bronze["2. Raw Lake (Bronze - Immutable)"]
        MINIO["Object Storage (MinIO / S3)"]
        REG["Ingest Registry & Content Hashes (PostgreSQL)"]
    end

    subgraph Pipeline["3. Parsing & Intelligence Pipeline (Async Workers)"]
        DETECT["Format Router & Sandboxed Parsers"]
        IR["Canonical IR Normalizer"]
        EXT["Tiered Extractors (Regex -> NER -> Grounded LLM)"]
        ER["Entity Resolution & Blocking (Splink + Fuzzy + Vector)"]
        REL["5-Layer Relationship Discovery"]
    end

    subgraph Gold["4. Serving Stores (Gold - Ontology & Indexes)"]
        PG["PostgreSQL 16 (Ontology, Provenance, Merge Ledger, PostGIS)"]
        GRAPH["Graph DB (Neo4j / Apache AGE)"]
        SEARCH["Hybrid Search (OpenSearch / Postgres FTS + Vector)"]
        VEC["Vector Index (pgvector -> Qdrant)"]
    end

    subgraph Control["5. API, Security & Audit Layer"]
        API["FastAPI Gateway (REST / GraphQL)"]
        AUTH["Auth & ABAC Policy (OIDC + OPA/Cedar)"]
        AUDIT["Immutable Audit Log"]
    end

    subgraph UI["6. Analytical Investigation Workspace"]
        CANVAS["Graph Canvas (Cytoscape / Sigma / Cosmograph)"]
        TIME["Timeline & Event Explorer"]
        MAP["Geospatial Map (MapLibre / deck.gl)"]
        INSPECT["Source Evidence Inspector & Review Queue"]
        COPILOT["Grounded NL Query Copilot"]
    end

    U --> MINIO
    C --> MINIO
    MINIO --> REG
    REG --> DETECT
    DETECT --> IR
    IR --> EXT
    EXT --> ER
    ER --> REL
    REL --> PG
    REL --> GRAPH
    REL --> SEARCH
    EXT --> VEC
    PG --> API
    GRAPH --> API
    SEARCH --> API
    VEC --> API
    AUTH --> API
    API --> AUDIT
    API --> CANVAS
    API --> TIME
    API --> MAP
    API --> INSPECT
    API --> COPILOT
```

### Key Architectural Invariant
> **Bronze is immutable; Gold is rebuildable.**
> Every entity, property, and edge in PostgreSQL/Neo4j/OpenSearch is a *projection* of the immutable Bronze raw files plus the append-only Human Decision Ledger (merges, splits, overrides, manual links). Upgrading an extractor or ontology version simply replays the pipeline cleanly without losing analyst work.

---

## 2. Core Subsystem Design

### 2.1 Canonical Intermediate Representation (IR)
Instead of writing N × M integrations between every file format and the graph, **every parser converts raw input into 5 uniform Pydantic/Parquet IR objects**:

1. `SourceDocument`: `doc_id`, `workspace_id`, `sha256`, `mime_type`, `storage_uri`, `classification_markings[]`, `trust_tier`, `ingested_at`.
2. `SourceChunk`: `chunk_id`, `doc_id`, `locator` (`{row, sheet}` | `{page, bbox}` | `{json_path}` | `{char_start, char_end}`), `text`, `structured_kv`, `timestamp?`, `geo?`.
3. `EntityMention`: `mention_id`, `chunk_id`, `candidate_type`, `raw_value`, `normalized_value`, `span_quote`, `char_offset?`, `extractor`, `confidence`.
4. `RelationMention`: `rel_id`, `chunk_id`, `subject_mention_id`, `predicate`, `object_mention_id`, `span_quote`, `method`, `confidence`, `valid_from?`, `valid_to?`.
5. `IdentifierSignal`: `type` (`email | phone | domain | ip | iban | tax_id | uuid | hash`), `normalized_value`, `mention_id`.

### 2.2 Dynamic Ontology Model
Start with **10 universal base Object Types** that can cover almost any domain before adding specialized subtypes:

- **Agents:** `Person`, `Organization`
- **Assets / Objects:** `Account`, `Device`, `Asset` (vehicle, product, property, contract), `Identifier` (email, phone, IP, domain)
- **Context:** `Location`, `Event` (transaction, call, meeting, log event, shipment), `Document`, `Case` (analyst workspace artifact)

**Core Link Schema (Every Edge Carries Provenance & Truth State):**
```json
{
  "edge_id": "edge_01J9XYZ...",
  "source_id": "ent_person_882",
  "target_id": "ent_org_104",
  "link_type": "DIRECTOR_OF",
  "direction": "directed",
  "discovery_method": "llm_extracted",
  "confidence": 0.91,
  "review_status": "inferred",
  "valid_from": "2023-04-01T00:00:00Z",
  "valid_to": null,
  "markings": ["INTERNAL", "PII"],
  "evidence": [
    {
      "doc_id": "doc_991",
      "sha256": "a3f1...",
      "locator": {"page": 4, "char_start": 1120, "char_end": 1194},
      "raw_snippet": "...Jane Doe was appointed Director of Acme Logistics Ltd on April 1, 2023...",
      "extractor_version": "llm-rel-v1.2"
    }
  ],
  "created_at": "2026-12-22T06:00:00Z"
}
```

### 2.3 Entity Resolution (ER) Pipeline

```mermaid
flowchart LR
    M["Entity Mentions"] --> N["Normalize & Blocklist Filter"]
    N --> B["Blocking Keys (prefix, phonetic, exact ID, ANN vector)"]
    B --> S["Pairwise Scoring (Exact ID + Jaro-Winkler + Token Jaccard + Embedding + Neighbor Overlap)"]
    S --> T{"Confidence Band?"}
    T -->|">= 0.95"| AUTO["Auto-Link Cluster (Reversible)"]
    T -->|"0.70 - 0.94"| Q["Human Review Queue"]
    T -->|"< 0.70"| SEP["Keep Separate"]
    AUTO --> L["Append-Only Merge/Split Ledger"]
    Q -->|"Analyst Approves"| L
    Q -->|"Analyst Rejects"| NEG["Negative Constraint (Never Re-merge)"]
```

**Anti-Corruption Safeguards:**
- **Placeholder Blocklist:** Never merge on `""`, `"N/A"`, `"null"`, `"unknown"`, `"none"`, `"000-000-0000"`, `"example.com"`, or generic roles (`"Manager"`, `"Admin"`).
- **Negative Constraints:** Once an analyst splits two entities or rejects a merge candidate, that pair is stored in a `do_not_merge` table so future pipeline re-runs never re-merge them.
- **Type Compatibility Matrix:** Prevent merging a `Person` with an `Organization` unless explicitly overridden.
- **Transitive Closure Guard:** Before collapsing A–B–C via transitive linking, check A–C similarity (prevents "chaining" errors where two unrelated entities merge through a weak bridge).

### 2.4 Five-Layer Relationship Discovery Engine

| Layer | Method | Default Confidence | Example |
| :--- | :--- | :--- | :--- |
| **1. Explicit / Structural** | Foreign keys, nested JSON, table columns | `0.95 – 1.00` | `orders.customer_id → customers.id`, `email.from → email.to` |
| **2. Identifier Pivot** | Cross-source match on normalized strong IDs | `0.90 – 0.99` | Same phone number in CRM CSV and Incident PDF |
| **3. Semantic / NLP** | Schema-constrained LLM / relation model with verbatim quote verification | `0.65 – 0.92` | *"Acme acquired BetaSoft in May 2024"* → `ACQUIRED` |
| **4. Co-occurrence** | Shared document/paragraph/event window scored by PMI | `0.40 – 0.75` | Two people named in the same meeting notes (suppressing frequent stopwords) |
| **5. Spatio-Temporal** | PostGIS/H3 radius + time window proximity | `0.50 – 0.85` | Device A and Event B within 200m and 15 minutes |

**Multi-Evidence Confidence Aggregation (Noisy-OR):**
When independent evidence items $e_1, \dots, e_k$ with confidences $p_i$ support the same link, combine them monotonically without exceeding 1.0:
$$P(\text{link}) = 1 - \prod_{i=1}^{k} (1 - p_i)$$
*(De-duplicate evidence from the same source file or copy so a duplicated document does not artificially inflate confidence.)*

### 2.5 Tiered Cost-Efficient Extraction Funnel
Never send raw bulk data straight to an LLM:
1. **Tier 0 (Free / µs):** Schema mapping, foreign keys, CSV/JSON/SQL structure.
2. **Tier 1 (Free / ms):** Regex + validator library (emails, phones, IPs, IBAN, UUID, URLs, dates, coordinates).
3. **Tier 2 (Local CPU/GPU / fast):** `spaCy` / `GLiNER` zero-shot NER + `Presidio` PII tagging + `RapidFuzz`/`Splink` ER.
4. **Tier 3 (LLM — Targeted Only):** Only run structured LLM extraction on unstructured text chunks that *either* contain entities, match high-value document types, or are flagged for deep analysis. Supports **both cloud APIs and local air-gapped models (Ollama / vLLM)**.

### 2.6 Security Marking Propagation
Every raw file receives classification markings (e.g., `PUBLIC`, `INTERNAL`, `CONFIDENTIAL`, `PII`, `LEGAL_HOLD`).
- When an entity or link is computed from sources $S_1, S_2$, its effective markings equal the **most restrictive union** of its supporting evidence (`markings = union(e.markings)`).
- Queries run through an **ABAC Policy Gate (OPA/Cedar)** injecting mandatory filter predicates into SQL/Cypher/Search *before* results leave the database.
- **No Side-Channel Leakage:** Unauthorized edges, node counts, and snippets are filtered server-side (never hidden only in the browser UI).

---

## 3. Required Tech Stack (Lean MVP vs. Production Scale)

Choose the **Lean MVP** column on Day 1 to ship fast with low operational overhead. Every component has a clean interface to upgrade to the **Production Scale** column without rewriting business logic.

| Layer | Lean MVP Stack (Day 1 — Docker Compose) | Production / Enterprise Scale | Why This Choice & Alternatives |
| :--- | :--- | :--- | :--- |
| **Backend API** | **Python 3.12 + FastAPI + Pydantic v2** | FastAPI microservices + optional **Rust/Go** high-throughput ingestion workers | Python dominates data parsing, NLP, ER, and AI ecosystems; FastAPI gives strong typing, OpenAPI, and async speed. |
| **Job Queue / Orchestration** | **Redis + Celery** (or **ARQ** / **Dramatiq**) | **Temporal** (durable DAGs/retries) + **Redpanda / Kafka** (streaming) | Start simple with Redis + ARQ/Celery; adopt Temporal when multi-step replay & long-running connectors matter. |
| **Tabular & Data Processing** | **DuckDB + Polars + PyArrow** | **Spark / Ray** or distributed DuckDB/Trino | DuckDB + Polars handle 10s of millions of rows on a *single machine* in seconds — no Spark cluster tax early on. |
| **Document Parsing & OCR** | **PyMuPDF (fitz) + Docling + python-docx + openpyxl** (+ **Tesseract/PaddleOCR** optional) | **Docling / Unstructured** worker pool on GPU | Docling gives superior table/layout preservation for PDFs; PyMuPDF is blazing fast for digital PDFs and bounding boxes. |
| **NLP & Zero-Shot NER** | **spaCy + GLiNER + Microsoft Presidio** | Fine-tuned GLiNER / domain Transformers on vLLM/Triton | GLiNER extracts arbitrary custom ontology entity types without expensive LLM calls per paragraph. |
| **LLM Extraction & Copilot** | **Structured Outputs via Instructor / Pydantic** (Cloud API *or* local **Ollama**) | **vLLM** hosting Qwen/Llama/Mistral locally (air-gapped) or enterprise gateway | Strict Pydantic validation + verbatim span check stops hallucinated links. |
| **Entity Resolution** | **Splink (Fellegi-Sunter on DuckDB) + RapidFuzz** | Splink on Spark/DuckDB + **pgvector/Qdrant** ANN blocking | Splink is battle-tested open-source probabilistic record linkage used by governments & enterprises with explainable match weights. |
| **Metadata, Ontology & Ledger** | **PostgreSQL 16** (+ **JSONB**, **PostGIS**, **pgvector**, **pg_trgm**) | Managed/HA **PostgreSQL (Patroni/RDS)** + **TimescaleDB** | One rock-solid database handles Ontology, Provenance, Merge Ledger, Geospatial, Vector, and initial FTS! |
| **Graph Database** | **Neo4j Community** *(or **Apache AGE** extension on Postgres for ultra-lean)* | **Neo4j Enterprise / Memgraph** (in-memory speed) | Neo4j has unmatched Cypher ergonomics, APOC algorithms, and community tooling. Start Neo4j Community unless you strictly want single-DB Postgres+AGE. |
| **Hybrid Search Engine** | **PostgreSQL FTS (`tsvector`) + `pgvector` (RRF)** | **OpenSearch** (BM25 + k-NN + Facets + Document-level security) | Avoid running OpenSearch on Day 1; switch when document counts exceed ~500k–1M or complex faceting is needed. |
| **Raw Lake / Object Store** | **MinIO** (S3-compatible) + **Parquet** | **AWS S3 / GCS / MinIO Distributed** + **Apache Iceberg** | Immutable Bronze files + Parquet Intermediate Representation give cheap, portable storage. |
| **Auth & Policy (ABAC)** | **JWT / OIDC (Keycloak or Auth.js)** + Python RBAC | **Keycloak + Open Policy Agent (OPA)** or **AWS Cedar** | Policy-as-code enables auditable classification marking rules and unit-testable access control. |
| **Frontend Framework** | **Next.js (App Router) + React 19 + TypeScript + Tailwind + shadcn/ui** | Same | Rich ecosystem, rapid iteration, strong typing shared with OpenAPI client generation. |
| **Graph Visualization UI** | **Cytoscape.js** (investigation UX) or **Sigma.js (WebGL)** | **Cosmograph / Sigma.js / Linkurious/KeyLines** (for 50k+ nodes) | Cytoscape.js is easiest for interactive investigative layouts (cose, dagre, hierarchical); Sigma.js/Cosmograph scale via WebGL. |
| **Map & Timeline UI** | **MapLibre GL + deck.gl**, **vis-timeline / ECharts**, **TanStack Table** | Same (add PMTiles self-hosted basemaps for air-gap) | Zero vendor lock-in, open-source vector maps, high-density virtualized tables. |
| **Deployment & DevOps** | **Docker Compose** + GitHub Actions | **Kubernetes (Helm) + Terraform + ArgoCD** | Single `docker compose up` gets developers running in < 5 minutes. |
| **Observability** | **OpenTelemetry + Structlog + Prometheus + Grafana** | Full OTel stack (+ Loki logs, Tempo traces, Sentry) | Essential for tracking pipeline throughput, LLM token costs, and slow graph queries. |
| **Testing & Eval** | **pytest + Playwright + Golden Accuracy Benchmark** | + **k6** load tests + CI auth-leakage matrix | Evaluates *extraction & ER accuracy*, not just HTTP 200 status codes. |

### Recommended MVP Service Footprint (Only 6 Containers!)
To keep Day-1 complexity tiny:
1. `web` (Next.js UI)
2. `api` (FastAPI)
3. `worker` (Celery/ARQ ingestion + NLP + ER)
4. `postgres` (Postgres 16 with `pgvector`, `postgis`, `pg_trgm`)
5. `neo4j` (Neo4j Community — or drop this to 5 containers by using Apache AGE!)
6. `redis` + `minio` (broker + immutable S3 raw store)

*(7 lightweight containers total — runs comfortably on a single 16 GB–32 GB RAM dev machine or modest cloud VM.)*

---

## 4. Core PostgreSQL Schema Sketch (Metadata & Provenance Spine)

```sql
-- Immutable raw source files (Bronze registry)
CREATE TABLE source_documents (
    doc_id            UUID PRIMARY KEY,
    workspace_id      UUID NOT NULL,
    filename          TEXT NOT NULL,
    mime_type         TEXT NOT NULL,
    sha256            CHAR(64) NOT NULL,
    storage_uri       TEXT NOT NULL,
    trust_tier        SMALLINT NOT NULL DEFAULT 2,
    markings          TEXT[] NOT NULL DEFAULT ARRAY['INTERNAL'],
    status            TEXT NOT NULL, -- queued | parsing | indexed | failed
    error_detail      JSONB,
    ingested_by       UUID,
    ingested_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, sha256)
);

-- Dynamic Ontology Registry
CREATE TABLE ontology_types (
    type_id           UUID PRIMARY KEY,
    workspace_id      UUID, -- NULL = global core type
    kind              TEXT NOT NULL CHECK (kind IN ('object', 'link')),
    name              TEXT NOT NULL,
    version           INT NOT NULL DEFAULT 1,
    schema_def        JSONB NOT NULL, -- properties, types, validation, icon/color
    UNIQUE (workspace_id, kind, name, version)
);

-- Canonical Resolved Entities
CREATE TABLE entities (
    entity_id         UUID PRIMARY KEY,
    workspace_id      UUID NOT NULL,
    object_type       TEXT NOT NULL,
    display_name      TEXT NOT NULL,
    properties        JSONB NOT NULL DEFAULT '{}',
    markings          TEXT[] NOT NULL DEFAULT ARRAY['INTERNAL'],
    embedding         VECTOR(1024), -- pgvector
    geo_point         GEOGRAPHY(POINT, 4326), -- PostGIS
    valid_from        TIMESTAMPTZ,
    valid_to          TIMESTAMPTZ,
    is_merged_into    UUID REFERENCES entities(entity_id), -- non-null if aliased
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Append-only Provenance Ledger (100% traceability)
CREATE TABLE provenance_refs (
    prov_id           UUID PRIMARY KEY,
    subject_kind      TEXT NOT NULL CHECK (subject_kind IN ('entity', 'property', 'edge')),
    subject_id        UUID NOT NULL,
    property_key      TEXT,
    doc_id            UUID NOT NULL REFERENCES source_documents(doc_id),
    locator           JSONB NOT NULL, -- {row, sheet} | {page, bbox} | {char_start, char_end}
    raw_snippet       TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    confidence        REAL NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Reversible Entity Resolution & Negative Constraint Ledger
CREATE TABLE er_decisions (
    decision_id       UUID PRIMARY KEY,
    workspace_id      UUID NOT NULL,
    entity_a          UUID NOT NULL REFERENCES entities(entity_id),
    entity_b          UUID NOT NULL REFERENCES entities(entity_id),
    decision          TEXT NOT NULL CHECK (decision IN ('auto_merge', 'manual_merge', 'split', 'reject')),
    score             REAL,
    score_breakdown   JSONB, -- Fellegi-Sunter feature weights
    actor_id          UUID, -- NULL = automated pipeline
    reason            TEXT,
    active            BOOLEAN NOT NULL DEFAULT true,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

---

## 5. What NOT to Build on Day 1 (Complexity Traps)

- **Do NOT start with Kubernetes, Kafka, Spark, or Elasticsearch.** They triple setup time before a single cross-file relationship is proven.
- **Do NOT skip PostgreSQL by putting everything in Neo4j.** Graph DBs are great for traversals, terrible as your sole transactional metadata, provenance, merge-ledger, and audit store.
- **Do NOT let the LLM write directly to the graph DB.** Always pass through strict Pydantic schema validation, ontology constraints, verbatim quote checking, and the provenance writer.
- **Do NOT auto-render 10,000 nodes at once.** Server-side pagination, neighborhood caps, and supernode collapsing keep the canvas responsive at any graph size.
