# Product Requirements Document (PRD)
## Data Intelligence Engine (Codename: **Nexus**)

> **Reference Inspiration:** Palantir Gotham (Ontology-driven entity graph, provenance-first evidence linking, temporal/geospatial analysis, human-in-the-loop curation, object-level access control).
> **Status:** Draft v1.0 | **Target:** Modular MVP → Production Intelligence Platform

---

## 1. Executive Summary & Vision

**Nexus** is a universal, provenance-first data intelligence engine that ingests heterogeneous data (structured, semi-structured, and unstructured), normalizes it into a living **Dynamic Ontology**, automatically resolves duplicate real-world entities across sources, discovers explicit and hidden relationships, and exposes an interactive analytical workspace (graph, timeline, map, search, and case dossier).

Unlike traditional BI dashboards (which require rigid pre-built schemas) or standalone LLM RAG chatbots (which lose structure and hallucinate connections), Nexus treats **real-world objects, events, documents, and their verifiable relationships** as first-class citizens — where *every single fact and link traces back to exact source evidence*.

### North Star Outcome
An analyst drops 10 disconnected files (CSVs, PDFs, Excel sheets, JSON logs, text reports) into Nexus and, within minutes, can search a person/organization/asset/event, see its unified profile across every file, explore multi-hop hidden relationships with confidence scores and exact source citations, filter by time and location, and export an auditable intelligence dossier.

---

## 2. Problem Statement

Organizations hold critical knowledge across fragmented silos and incompatible formats:
- Spreadsheets with inconsistent column names and duplicate records (`"Acme Corp"`, `"ACME Inc."`, `"acme.com"`).
- Narrative PDFs, emails, and reports mentioning entities that never appear in relational foreign keys.
- Event logs and JSON feeds containing identifiers (IPs, phone numbers, account IDs, dates, coordinates) that connect seemingly unrelated records.
- Analysts spend **60–80% of their time** manually cleaning, cross-referencing, and copying data between tools instead of analyzing relationships.
- Existing LLM tools summarize text fluently but fail at **cross-document graph reasoning, deterministic deduplication, strict auditability, and access control**.

---

## 3. What We Adopt from Palantir Gotham (and What We Defer)

| Gotham Principle | Adopt in Nexus? | Rationale |
| :--- | :--- | :--- |
| **Dynamic Ontology** (Object Types, Properties, Link Types) | **Yes (Core P0)** | Decouples raw file formats from analytical reasoning. |
| **Source-to-Object Provenance / Lineage** | **Yes (Core P0)** | Every entity, property, and edge must cite its exact origin (file, row, page, span). |
| **Entity Resolution & Reversible Merge/Split** | **Yes (Core P0/P1)** | Core differentiator over generic ETL + BI tools. |
| **Graph Investigation Canvas + Search Around** | **Yes (Core P0)** | Essential UX for relationship discovery. |
| **Temporal & Geospatial Dimensions** | **Yes (P1)** | Critical for "who was where, when" reasoning. |
| **Human-in-the-Loop Curation** | **Yes (Core P1)** | Analysts must confirm/reject inferred links and resolve ambiguities. |
| **Data Markings / ABAC Cell-Level Security** | **Design Day 1, Enforce P2** | Schema carries markings from v1; full policy enforcement scales in Phase 4. |
| **Custom Distributed MapReduce/Spark Cluster** | **Defer** | Use DuckDB/Polars/Postgres on single-node first; scale horizontally only when volume demands it. |
| **Proprietary Hardware / Edge Tactical Deployment** | **Out of Scope** | Containerized cloud/on-prem/air-gapped Docker/K8s is sufficient. |

---

## 4. Target Personas & Primary Use Cases

| Persona | Core Goal | Key Workflows |
| :--- | :--- | :--- |
| **Intelligence / Business Analyst** | Uncover hidden links, patterns, and anomalies across messy data. | Upload files → Search entities → Expand graph hops → Filter by timeline/map → Validate inferred links → Build Case Board → Export dossier. |
| **Data Engineer / Integrator** | Onboard new data formats and recurring sources reliably. | Configure connectors → Map columns to Ontology → Monitor ingestion pipelines & dead-letter queues → Validate schema drift. |
| **Reviewer / Lead Investigator** | Audit findings and verify evidence before acting. | Inspect provenance trail → Approve/reject suggested merges & AI links → Review access audit logs. |
| **System Administrator / Security Officer** | Enforce least privilege, data classification, and retention. | Manage roles/attributes → Configure marking propagation → Run retention/deletion jobs → Audit queries. |
| **Downstream App / AI Agent (API)** | Query structured intelligence programmatically. | REST/GraphQL entity & neighborhood lookup → Webhook alerts on new high-confidence links. |

---

## 5. Phased Data Format Support

The ingestion layer uses a **pluggable adapter architecture** so any new format only needs to emit the Canonical Intermediate Representation (IR).

| Phase | Format Category | Specific Formats | Key Extraction Capabilities |
| :--- | :--- | :--- | :--- |
| **Phase 1 (General MVP)** | Tabular & Structured | `.csv`, `.tsv`, `.xlsx` / `.xls`, `.json`, `.jsonl` / `.ndjson` | Header & type inference, nested JSON flattening, primary/foreign key heuristics, row provenance. |
| **Phase 1 (General MVP)** | Text & Office Docs | `.txt`, `.md`, `.pdf` (digital text), `.docx` | Layout-aware chunking, table extraction, page/paragraph offsets, metadata extraction. |
| **Phase 2 (Common Enterprise)** | Semi-Structured & Databases | PostgreSQL, MySQL, SQLite, `.xml`, `.parquet`, `.eml` / `.mbox` | Incremental sync (watermarking), email thread/sender-recipient graphs, nested schema mapping. |
| **Phase 2 (Common Enterprise)** | Logs & Feeds | Syslog, Apache/Nginx logs, structured app logs, RSS/Atom | Timestamp normalization, IP/domain/hash/error extraction, session correlation. |
| **Phase 3 (Universal / Rich Media)** | Scanned Docs & Images | Scanned `.pdf`, `.png`, `.jpg`, `.tiff` | OCR (text + bounding boxes), EXIF metadata (GPS/timestamp/device), visual doc layout parsing. |
| **Phase 3 (Universal / Rich Media)** | Geospatial & Domain | `.geojson`, `.kml`, `.gpx`, `.shp`, STIX/TAXII, `.pcap` | Geometry indexing, track segmentation, cyber indicator graphs, packet-to-flow linking. |
| **Phase 3 (Universal / Rich Media)** | Audio / Video & Streaming | `.mp3`, `.wav`, `.mp4`, Kafka/Webhook REST APIs | Speech-to-text transcripts with speaker diarization & timestamps, continuous event ingestion. |

---

## 6. Functional Requirements

Priority Legend: **P0** = Must-have for MVP, **P1** = High-value Intelligence Release, **P2** = Enterprise/Scale Release.

### FR-1: Universal Ingestion & Connector Framework
- **FR-1.1 (P0):** Drag-and-drop and API upload supporting multi-file batches with SHA-256 content hashing for idempotency (duplicate files are detected, not re-processed blindly).
- **FR-1.2 (P0):** Immutable Raw Storage ("Bronze") retaining the exact original file with upload metadata, uploader ID, timestamp, and initial classification marking.
- **FR-1.3 (P0):** Automated format detection (MIME + magic bytes, not just file extension), schema inference, encoding detection (UTF-8/Latin-1/BOM), and corruption quarantine (dead-letter queue with actionable errors).
- **FR-1.4 (P1):** Connector SDK with polling/watermarking for SQL databases, S3 buckets, REST APIs, and webhooks.
- **FR-1.5 (P2):** Streaming ingestion and incremental delta re-indexing (only changed rows/docs re-run extraction).

### FR-2: Dynamic Ontology Engine
- **FR-2.1 (P0):** Versioned Ontology Registry defining **Object Types** (e.g., `Person`, `Organization`, `Account`, `Device`, `Location`, `Event`, `Document`, `Asset`, `Identifier`), typed **Properties** (string, number, date, geo, enum, money, array), and **Link Types** (e.g., `WORKS_FOR`, `OWNS`, `TRANSFERRED_TO`, `MENTIONED_IN`, `LOCATED_AT`, `CO_OCCURS_WITH`, `COMMUNICATED_WITH`).
- **FR-2.2 (P0):** Schema mapping UI & YAML/JSON spec allowing analysts/engineers to map tabular columns or extracted patterns to Ontology types (with AI-assisted auto-mapping suggestions).
- **FR-2.3 (P1):** Ontology Evolution without data loss — adding properties/types, deprecating fields, and re-running projection pipelines.
- **FR-2.4 (P1):** Temporal validity (`valid_from`, `valid_to`, `observed_at`) on both properties and links to model facts that change over time (e.g., employment history, ownership transfers).

### FR-3: Multi-Modal Extraction & Normalization
- **FR-3.1 (P0):** Deterministic extractors (regex + validators) for high-signal identifiers: emails, phones (E.164), URLs, domains, IPv4/IPv6, IBAN/account numbers, hashes, ISO dates, coordinates, currency amounts.
- **FR-3.2 (P0):** Normalization rules (case-folding, whitespace/Unicode normalization, legal suffix stripping like `LLC`/`Inc.`, date timezone normalization to UTC, phone/address standardization).
- **FR-3.3 (P1):** NLP/NER & Structured LLM extraction for unstructured text yielding entities and typed relations strictly validated against Pydantic/Ontology schemas.
- **FR-3.4 (P1):** **Strict Grounding Rule:** Every AI-extracted entity or relation must include the exact verbatim `source_span` quote and character offset; any extraction whose quote cannot be verified in the source text is automatically discarded.
- **FR-3.5 (P1):** Vector embedding generation for documents, chunks, and entity descriptions for semantic similarity & hybrid search.
- **FR-3.6 (P2):** Built-in PII detection & optional masking/tagging workflow (email, SSN, credit card, biometric references).

### FR-4: Entity Resolution (ER) & Identity Management
- **FR-4.1 (P0):** Deterministic resolution on exact strong identifiers (e.g., same normalized email, tax ID, UUID, IBAN, phone).
- **FR-4.2 (P1):** Probabilistic & fuzzy resolution using blocking + multi-feature scoring (Jaro-Winkler, phonetic, token overlap, semantic embedding similarity, neighbor overlap, temporal plausibility).
- **FR-4.3 (P1):** Three-band confidence routing:
  - `≥ 0.95` (configurable): Auto-link as candidate same-entity alias (still reversible).
  - `0.70 – 0.94`: Send to **Human Review Queue** with side-by-side diff & match explanation.
  - `< 0.70`: Keep separate.
- **FR-4.4 (P1):** **Reversible Merge/Split Ledger** — Merging preserves *both* raw source entities and records a `MERGED_INTO` decision with actor, reason, and timestamp. Unmerging cleanly restores original state and recomputes links.
- **FR-4.5 (P1):** Alias & property conflict resolution rules (most recent, highest source-trust score, keep all values as history array).

### FR-5: Relationship Discovery Engine
- **FR-5.1 (P0):** **Explicit / Structural Links:** Foreign keys, nested JSON parent-child relations, explicit source columns (e.g., `sender → recipient`, `buyer → seller`).
- **FR-5.2 (P0):** **Identifier-Pivot Links:** Automatically join records from *different* files sharing normalized strong identifiers (e.g., CSV row and PDF report mentioning the same phone number or invoice ID).
- **FR-5.3 (P1):** **Co-occurrence Links:** Entities appearing within the same document, paragraph, transaction, or event window, weighted by statistical significance (PMI / TF-IDF) to suppress generic noise.
- **FR-5.4 (P1):** **Semantic / NLP Links:** Extracted predicates (`A acquired B`, `A reported to B`) from unstructured text with verbatim evidence.
- **FR-5.5 (P1):** **Spatio-Temporal Proximity Links:** Events/entities occurring within configurable distance & time windows (e.g., within 500m and 30 min).
- **FR-5.6 (P1):** **Confidence & Explainability:** Every link stores `discovery_method`, `confidence_score (0–1)`, `evidence_count`, `evidence_refs[]`, and `review_status (auto | inferred | verified | rejected)`.
- **FR-5.7 (P2):** Graph analytics: shortest path, multi-hop neighborhood expansion, centrality/PageRank, community detection, bridge/broker detection, and anomaly/pattern alerts.

### FR-6: Provenance, Lineage & Evidence Grounding
- **FR-6.1 (P0):** Every property value and edge stores an immutable `ProvenanceRef`: `source_file_id`, `file_hash`, `locator` (row/col, JSONPath, page/bbox, char offsets), `raw_snippet`, `pipeline_run_id`, `extractor_version`, `ingested_at`.
- **FR-6.2 (P0):** UI click-through from any graph edge or entity property directly highlights the exact row, JSON node, or PDF text span in a side-by-side **Source Inspector**.
- **FR-6.3 (P1):** Source Trust Tiering (e.g., `Tier 1: Verified System DB`, `Tier 2: Official Document`, `Tier 3: Web/Unverified`) factored into conflict resolution and confidence scoring.

### FR-7: Search, Investigation Workspace & Copilot
- **FR-7.1 (P0):** Global instant search across entity names, aliases, identifiers, properties, and raw document text with faceted filtering (Object Type, Source, Date Range, Confidence, Tag).
- **FR-7.2 (P0):** **Interactive Graph Canvas:** Pan/zoom, expand N-hops, filter by edge type/confidence/time, group/collapse nodes, pin layouts, shortest-path finder, hide/unhide, and edge-evidence preview.
- **FR-7.3 (P1):** **Timeline View:** Synchronized time slider filtering graph nodes/edges and listing chronological events.
- **FR-7.4 (P1):** **Geospatial Map View:** Clustered markers, movement tracks, radius/polygon filtering synchronized with graph selection.
- **FR-7.5 (P1):** **Object Explorer (Table Grid):** High-density spreadsheet view for bulk inspection, sorting, and filtering of Ontology objects.
- **FR-7.6 (P1):** **Investigation Cases / Dossiers:** Save curated subgraphs, notes, pinned evidence, and analyst hypotheses; export to PDF, JSON-LD, GraphML, and CSV.
- **FR-7.7 (P1):** **Grounded NL Query Copilot:** Natural-language questions translated into verifiable structured graph/search queries — always shows the generated query, cites exact evidence objects, and never invents unlinked entities.

### FR-8: Security, Governance & Auditability
- **FR-8.1 (P0):** Workspace/Project isolation with authenticated user sessions and basic Role-Based Access Control (`Admin`, `Analyst`, `Reviewer`, `ReadOnly`).
- **FR-8.2 (P1):** Immutable Audit Log recording uploads, views, searches, queries, merges/splits, link overrides, exports, and permission changes.
- **FR-8.3 (P2):** Attribute-Based Access Control (ABAC) & **Classification Marking Propagation**: if an edge derives from a `RESTRICTED` source, the edge automatically inherits `RESTRICTED` visibility and is masked/omitted for unauthorized users.
- **FR-8.4 (P2):** Data deletion / GDPR "Right to Erasure" cascading from raw file → derived entities/edges (recomputing multi-source entities while preserving non-deleted evidence).
- **FR-8.5 (P2):** Encryption in transit (TLS 1.3) and at rest (AES-256), air-gapped local model support (zero outbound internet calls).

---

## 7. Non-Functional Requirements (NFRs)

| Category | MVP Target (Phase 1–2) | Production Target (Phase 4) |
| :--- | :--- | :--- |
| **Ingestion Throughput** | 100 MB batch / 100k rows in < 2 min | 10+ GB/hr sustained horizontally |
| **Single-Hop Graph Query** | p95 < 300 ms (up to 100k nodes) | p95 < 250 ms (10M+ nodes, 50M+ edges) |
| **2–3 Hop Neighborhood** | p95 < 1.5 s (capped & paginated) | p95 < 1.0 s with supernode protection |
| **Global Hybrid Search** | p95 < 400 ms | p95 < 250 ms |
| **Provenance Coverage** | **100%** of entities, facts, and edges | **100%** (enforced at schema level) |
| **Entity Resolution Quality** | F1 ≥ 0.85 on Golden Dataset | F1 ≥ 0.92 (Precision ≥ 0.95 for auto-merge) |
| **Relation Extraction Quality** | Grounded quote validity = 100%, F1 ≥ 0.78 | F1 ≥ 0.88 on domain-tuned schemas |
| **Availability & Recovery** | Single-node Docker, daily backups | 99.9% HA, RPO < 5 min, RTO < 30 min |
| **Deployment Portability** | Docker Compose (local/VM) | Kubernetes / Helm + Air-gapped bundle |

---

## 8. Explicit Non-Goals (Out of Scope for v1)

- Building a full real-time operational ERP/CRM replacement or write-back automation system (Palantir Foundry Action apps come later, if needed).
- Training custom foundation LLMs from scratch (we use prompt/schema-constrained models, fine-tuned small NER models, and local open-weights models).
- Autonomous high-stakes decision-making without human review (Nexus is a **decision-support** engine, never an autonomous adjudicator).
- Scraping restricted/authenticated external websites or bypassing access controls.
- Pixel-perfect BI charting suite (simple summary charts suffice; graph/timeline/map/grid are the focus).

---

## 9. Success Metrics & KPIs

1. **Precision of Auto-Merged Entities:** ≥ 97% (false merges corrupt the whole graph and destroy analyst trust).
2. **Evidence Citation Integrity:** 100% of displayed facts resolve to an existing raw source locator.
3. **Time-to-First-Insight:** < 5 minutes from uploading a raw multi-file pack to discovering the first cross-file link.
4. **Analyst Override Rate:** < 15% of reviewed links/merges rejected (tracks real-world extraction quality over time).
5. **Reproducibility:** Re-running the same pipeline version on the same raw input yields identical deterministic entities and links.
6. **Query Safety:** Zero cross-workspace or unauthorized-marking data leaks in automated authorization tests.

---

## 10. Key Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| **False-positive entity merges ("God Node" corruption)** | Critical — links unrelated worlds together | High auto-merge threshold (≥ 0.95), mandatory strong-identifier or multi-signal agreement, reversible merge ledger, blocklist for placeholder values (`"N/A"`, `"Unknown"`, `"test@test.com"`). |
| **LLM hallucinated entities/relationships** | High — destroys trust | Verbatim source-span verification required before persistence; lower default confidence for LLM-inferred edges; clear visual styling (dashed vs. solid lines) in UI. |
| **Graph supernodes** (e.g., `"United States"`, `"Gmail"`, `"INFO"`) | High — UI freeze & slow traversals | Classify generic/high-degree nodes as `Attribute`/`Stopword` or auto-collapse in UI; enforce fan-out caps and pagination per expansion. |
| **Ontology / schema explosion** | Medium — unmaintainable graph | Curate ~10–15 core base Ontology types; put domain-specific extras into typed extension properties or controlled templates. |
| **Cost & latency of LLM over large corpora** | Medium — expensive ingestion | Tiered extraction funnel: regex/deterministic first → fast local NER (spaCy/GLiNER) → LLM *only* for high-value unstructured chunks with schema caching and token budgets. |
| **Corrupted, hostile, or oversized uploads** | High — crashes/security vulnerabilities | File-size limits, magic-byte validation, sandboxed parser worker containers (no shell exec, resource limits), prompt-injection isolation for untrusted text fed to LLMs. |
| **Data privacy / compliance leakage** | Critical | PII tagging, workspace isolation, optional 100% local/air-gapped inference, full delete cascade & immutable audit trail. |
