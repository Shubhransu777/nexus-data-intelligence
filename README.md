# NEXUS — Data Intelligence Engine

A provenance-first, Gotham-inspired data intelligence engine that ingests heterogeneous data formats, resolves shared identifiers and entities across sources, maps relationships into a unified Ontology graph, and provides an interactive Investigation Workspace with **100% source evidence traceability**.

## Documentation
- [PRD](docs/prd.md)
- [Architecture & Tech Stack](docs/architecture_tech_stack.md)
- [Execution Plan & Roadmap](docs/implementation_plan.md)

## Quick Start (Zero-Docker Local MVP)

Requires only **Python 3.12+** and **Flask** (no Docker or Node.js required for Phase 1):

```powershell
python -m nexus
```

Then open **http://127.0.0.1:8080** in your browser and click **Load Golden Pack** (or drag-and-drop your own CSV, TSV, XLSX, JSON, JSONL, PDF, DOCX, TXT, or MD files).

## Verify Everything (Automated Suite)

```powershell
python eval/generate_golden.py
python -m unittest discover -s tests -v
```

## Supported Phase-1 Formats (Built-in + Optional Upgrade Libraries)
- **Tabular:** `.csv`, `.tsv`, `.xlsx` (built-in OpenXML parser; auto-upgrades to `openpyxl`)
- **Structured:** `.json`, `.jsonl`, `.ndjson` (recursive flattening + JSONPath locators)
- **Documents:** `.pdf` (built-in text stream extractor; auto-upgrades to `pypdf`), `.docx` (built-in OpenXML parser; auto-upgrades to `python-docx`), `.txt`, `.md`, `.log`

## Production Scale Blueprint (Docker Compose)
When you are ready to scale from local SQLite + Bronze disk to PostgreSQL (`pgvector` + `PostGIS`), Neo4j Community, Redis, and MinIO:

```powershell
docker compose -f infra/docker/docker-compose.yml up -d
```

See `.env.example` and `nexus/storage/neo4j_adapter.py`.
