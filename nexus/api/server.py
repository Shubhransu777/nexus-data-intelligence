"""Flask REST API & Built-in Investigation Workspace Server."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from nexus.config import NexusConfig
from nexus.pipeline.ingest import IngestionPipeline
from nexus.storage.bronze import LocalBronzeStore
from nexus.storage.local_store import LocalGraphStore
from packages.ontology import OntologyRegistry


def create_app(config: NexusConfig | None = None) -> Flask:
    cfg = config or NexusConfig.from_env(Path(__file__).resolve().parents[2])
    cfg.ensure_dirs()

    web_dir = Path(__file__).resolve().parents[1] / "web"
    app = Flask(
        __name__,
        template_folder=str(web_dir / "templates"),
        static_folder=str(web_dir / "static"),
    )
    app.config["MAX_CONTENT_LENGTH"] = cfg.max_upload_bytes

    ontology = OntologyRegistry()
    bronze = LocalBronzeStore(cfg.bronze_dir)
    store = LocalGraphStore(cfg.db_path)
    pipeline = IngestionPipeline(cfg, bronze, store)

    # Expose handles for tests
    app.extensions["nexus"] = {
        "config": cfg,
        "ontology": ontology,
        "bronze": bronze,
        "store": store,
        "pipeline": pipeline,
    }

    @app.get("/")
    def index() -> str:
        return render_template("index.html", ontology=ontology.to_dict())

    @app.get("/api/health")
    def health() -> Any:
        return jsonify(
            {
                "status": "ok",
                "backend": cfg.backend,
                "supported_formats": pipeline.parsers.supported_extensions(),
                "ontology_version": ontology.version,
            }
        )

    @app.get("/api/ontology")
    def get_ontology() -> Any:
        return jsonify(ontology.to_dict())

    @app.get("/api/stats")
    def get_stats() -> Any:
        return jsonify(store.stats(cfg.workspace_id))

    @app.get("/api/documents")
    def list_documents() -> Any:
        return jsonify({"documents": store.list_documents(cfg.workspace_id)})

    @app.post("/api/upload")
    def upload_files() -> Any:
        files = request.files.getlist("files")
        if not files:
            single = request.files.get("file")
            if single:
                files = [single]
        if not files:
            return jsonify({"error": "No files provided. Use multipart field 'files'."}), 400

        markings_raw = request.form.get("markings", "INTERNAL")
        markings = [m.strip().upper() for m in markings_raw.split(",") if m.strip()]
        results = []
        for f in files:
            if not f.filename:
                continue
            data = f.read()
            res = pipeline.ingest_bytes(
                f.filename, data, workspace_id=cfg.workspace_id, markings=markings, run_linker=False
            )
            results.append(res)

        from nexus.linkers.cooccurrence import run_phase2_intelligence
        from nexus.linkers.identifier_pivot import run_cross_file_linking

        links_updated = run_cross_file_linking(store, cfg.workspace_id)
        phase2 = run_phase2_intelligence(store, cfg.workspace_id)
        return jsonify({"results": results, "cross_links_updated": links_updated, "phase2": phase2})

    @app.post("/api/load-golden")
    def load_golden() -> Any:
        golden_dir = Path(__file__).resolve().parents[2] / "eval" / "golden_v1" / "files"
        if not golden_dir.exists():
            return jsonify({"error": f"Golden dataset directory not found: {golden_dir}"}), 404
        results = pipeline.ingest_directory(golden_dir, workspace_id=cfg.workspace_id)
        return jsonify({"results": results, "stats": store.stats(cfg.workspace_id)})

    @app.post("/api/reset")
    def reset_workspace() -> Any:
        store.clear_workspace(cfg.workspace_id)
        return jsonify({"status": "cleared", "workspace_id": cfg.workspace_id})

    @app.get("/api/search")
    def search() -> Any:
        q = request.args.get("q", "")
        types_raw = request.args.get("types", "")
        object_types = [t.strip() for t in types_raw.split(",") if t.strip()] or None
        doc_id = request.args.get("doc_id") or None
        limit = min(int(request.args.get("limit", "60")), 250)
        return jsonify(store.search(cfg.workspace_id, query=q, object_types=object_types, doc_id=doc_id, limit=limit))

    @app.get("/api/graph")
    def graph() -> Any:
        center_id = request.args.get("center_id") or None
        hops = max(1, min(int(request.args.get("hops", "2")), 5))
        types_raw = request.args.get("types", "")
        object_types = [t.strip() for t in types_raw.split(",") if t.strip()] or None
        link_raw = request.args.get("link_types", "")
        link_types = [t.strip() for t in link_raw.split(",") if t.strip()] or None
        min_conf = float(request.args.get("min_conf", "0.0"))
        doc_id = request.args.get("doc_id") or None
        limit_nodes = max(10, min(int(request.args.get("limit", "250")), 1000))
        payload = store.get_graph(
            cfg.workspace_id,
            center_id=center_id,
            hops=hops,
            object_types=object_types,
            link_types=link_types,
            min_confidence=min_conf,
            doc_id=doc_id,
            limit_nodes=limit_nodes,
        )
        # Attach colors from Ontology
        for n in payload["nodes"]:
            n["color"] = ontology.get_color(n["object_type"])
        return jsonify(payload)

    @app.get("/api/entities/<entity_id>")
    def get_entity(entity_id: str) -> Any:
        ent = store.get_entity(entity_id)
        if not ent:
            return jsonify({"error": "Entity not found"}), 404
        ent["color"] = ontology.get_color(ent["object_type"])
        prov = store.get_provenance("entity", entity_id)
        nbrs = store.get_graph(cfg.workspace_id, center_id=entity_id, hops=1, limit_nodes=80)
        return jsonify({"entity": ent, "provenance": prov, "neighborhood": nbrs})

    @app.get("/api/edges/<edge_id>/provenance")
    def get_edge_provenance(edge_id: str) -> Any:
        with store._lock:
            row = store._conn.execute("SELECT * FROM edges WHERE edge_id = ?", (edge_id,)).fetchone()
        if not row:
            return jsonify({"error": "Edge not found"}), 404
        edge = store._row_to_edge(row)
        src = store.get_entity(edge["source_id"])
        tgt = store.get_entity(edge["target_id"])
        prov = store.get_provenance("edge", edge_id)
        return jsonify({"edge": edge, "source": src, "target": tgt, "provenance": prov})

    @app.get("/api/shortest-path")
    def shortest_path() -> Any:
        src = request.args.get("source", "")
        tgt = request.args.get("target", "")
        if not src or not tgt:
            return jsonify({"error": "Provide both 'source' and 'target' entity IDs."}), 400
        max_hops = max(1, min(int(request.args.get("max_hops", "6")), 10))
        return jsonify(store.shortest_path(cfg.workspace_id, src, tgt, max_hops=max_hops))

    @app.get("/api/review-queue")
    def get_review_queue() -> Any:
        return jsonify(store.get_review_queue(cfg.workspace_id))

    @app.post("/api/review/er/merge")
    def review_er_merge() -> Any:
        body = request.get_json(force=True, silent=True) or {}
        try:
            res = store.merge_entities(
                cfg.workspace_id,
                body["entity_a"],
                body["entity_b"],
                candidate_id=body.get("candidate_id"),
                reason=body.get("reason", "Human-approved merge"),
                score=body.get("score"),
            )
            return jsonify({"status": "merged", **res, "stats": store.stats(cfg.workspace_id)})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/review/er/reject")
    def review_er_reject() -> Any:
        body = request.get_json(force=True, silent=True) or {}
        try:
            res = store.reject_er_candidate(
                cfg.workspace_id,
                body["candidate_id"],
                reason=body.get("reason", "Rejected by analyst"),
            )
            return jsonify({**res, "stats": store.stats(cfg.workspace_id)})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/review/er/split")
    def review_er_split() -> Any:
        body = request.get_json(force=True, silent=True) or {}
        try:
            res = store.split_decision(
                cfg.workspace_id,
                body["decision_id"],
                reason=body.get("reason", "Split/unmerged by analyst"),
            )
            return jsonify({**res, "stats": store.stats(cfg.workspace_id)})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/review/edges/<edge_id>")
    def review_edge(edge_id: str) -> Any:
        body = request.get_json(force=True, silent=True) or {}
        try:
            edge = store.review_edge(cfg.workspace_id, edge_id, body.get("status", "verified"))
            return jsonify({"edge": edge, "stats": store.stats(cfg.workspace_id)})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/intelligence/run")
    def run_intelligence() -> Any:
        from nexus.linkers.cooccurrence import run_phase2_intelligence
        from nexus.linkers.identifier_pivot import run_cross_file_linking

        links_updated = run_cross_file_linking(store, cfg.workspace_id)
        report = run_phase2_intelligence(store, cfg.workspace_id)
        return jsonify({"cross_links_updated": links_updated, "phase2": report, "stats": store.stats(cfg.workspace_id)})

    @app.get("/api/export/graphml")
    def export_graphml() -> Response:
        xml = store.export_graphml(cfg.workspace_id)
        return Response(
            xml,
            mimetype="application/graphml+xml",
            headers={"Content-Disposition": "attachment; filename=nexus_graph.graphml"},
        )

    @app.get("/api/export/json")
    def export_json() -> Response:
        import json

        data = store.get_graph(cfg.workspace_id, limit_nodes=5000)
        return Response(
            json.dumps(data, indent=2),
            mimetype="application/json",
            headers={"Content-Disposition": "attachment; filename=nexus_graph.json"},
        )

    return app
