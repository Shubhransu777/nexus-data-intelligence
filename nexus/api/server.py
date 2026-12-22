"""Flask REST API & Built-in Investigation Workspace Server (with Supabase Auth & RLS Persistence)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, make_response, render_template, request

from nexus.config import NexusConfig
from nexus.pipeline.ingest import IngestionPipeline
from nexus.storage.bronze import LocalBronzeStore
from nexus.storage.local_store import LocalGraphStore
from nexus.storage.supabase_auth import SupabaseAuthClient, SupabaseAuthError
from nexus.storage.supabase_store import SupabaseWorkspaceStore
from packages.ontology import OntologyRegistry

ACCESS_COOKIE = "nexus_access_token"
REFRESH_COOKIE = "nexus_refresh_token"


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

    supa_auth: SupabaseAuthClient | None = None
    supa_store: SupabaseWorkspaceStore | None = None
    if cfg.supabase_enabled:
        supa_auth = SupabaseAuthClient(cfg.supabase_url, cfg.supabase_publishable_key)  # type: ignore[arg-type]
        supa_store = SupabaseWorkspaceStore(cfg.supabase_url, cfg.supabase_publishable_key)  # type: ignore[arg-type]

    # Track hydrated user IDs per warm worker to avoid unnecessary full reloads
    hydrated_users: set[str] = set()
    is_secure_cookie = bool(os.getenv("VERCEL"))

    app.extensions["nexus"] = {
        "config": cfg,
        "ontology": ontology,
        "bronze": bronze,
        "store": store,
        "pipeline": pipeline,
        "supa_auth": supa_auth,
        "supa_store": supa_store,
    }

    # --- Auth & Workspace Helpers ---

    def _set_auth_cookies(resp: Response, session: dict[str, Any]) -> None:
        access = session.get("access_token")
        refresh = session.get("refresh_token")
        if access:
            resp.set_cookie(
                ACCESS_COOKIE,
                access,
                httponly=True,
                secure=is_secure_cookie,
                samesite="Lax",
                max_age=int(session.get("expires_in", 3600)),
                path="/",
            )
        if refresh:
            resp.set_cookie(
                REFRESH_COOKIE,
                refresh,
                httponly=True,
                secure=is_secure_cookie,
                samesite="Lax",
                max_age=60 * 60 * 24 * 14,
                path="/",
            )

    def _clear_auth_cookies(resp: Response) -> None:
        resp.delete_cookie(ACCESS_COOKIE, path="/")
        resp.delete_cookie(REFRESH_COOKIE, path="/")

    def resolve_session() -> tuple[dict[str, Any] | None, str | None, dict[str, Any] | None]:
        """Verify Supabase access token server-side; attempt refresh if expired."""
        if not supa_auth:
            return None, None, None
        access = request.cookies.get(ACCESS_COOKIE)
        refresh = request.cookies.get(REFRESH_COOKIE)
        if access:
            try:
                user = supa_auth.get_user(access)
                if user and user.get("id"):
                    return user, access, None
            except SupabaseAuthError:
                pass
        if refresh:
            try:
                refreshed = supa_auth.refresh(refresh)
                new_access = refreshed.get("access_token")
                if new_access:
                    user = supa_auth.get_user(new_access)
                    if user and user.get("id"):
                        return user, new_access, refreshed
            except SupabaseAuthError:
                pass
        return None, None, None

    def get_context(hydrate: bool = True) -> tuple[str, dict[str, Any] | None, str | None]:
        """Return (active_workspace_id, verified_user_or_none, access_token_or_none)."""
        if not supa_auth or not supa_store:
            return cfg.workspace_id, None, None
        user, token, _ = resolve_session()
        if user and token:
            uid = user["id"]
            if hydrate and uid not in hydrated_users:
                try:
                    supa_store.hydrate_workspace(token, uid, store, uid)
                    hydrated_users.add(uid)
                except Exception as exc:
                    print(f"[nexus] Supabase hydrate error for {uid}: {exc}")
            return uid, user, token
        return cfg.workspace_id, None, None

    def require_auth_for_write() -> tuple[str, dict[str, Any] | None, str | None, Response | None]:
        """Enforce Demo Mode read-only boundary when Supabase Auth is enabled."""
        if not supa_auth or not supa_store:
            return cfg.workspace_id, None, None, None
        ws, user, token = get_context(hydrate=True)
        if not user or not token:
            err = make_response(
                jsonify(
                    {
                        "error": "Sign in to save uploads, merges, and decisions to your private Supabase workspace.",
                        "auth_required": True,
                    }
                ),
                401,
            )
            return ws, None, None, err
        return ws, user, token, None

    def persist_to_supabase(ws: str, user: dict[str, Any] | None, token: str | None) -> dict[str, Any] | None:
        if supa_store and user and token:
            try:
                return supa_store.push_workspace(token, user["id"], store, ws)
            except Exception as exc:
                print(f"[nexus] Supabase persist error: {exc}")
                return {"error": str(exc)}
        return None

    # --- UI & Health ---

    @app.get("/")
    def index() -> str:
        return render_template(
            "index.html",
            ontology=ontology.to_dict(),
            supabase_enabled=cfg.supabase_enabled,
        )

    @app.get("/api/health")
    def health() -> Any:
        return jsonify(
            {
                "status": "ok",
                "backend": "supabase+local" if cfg.supabase_enabled else cfg.backend,
                "supabase_enabled": cfg.supabase_enabled,
                "supported_formats": pipeline.parsers.supported_extensions(),
                "ontology_version": ontology.version,
            }
        )

    # --- Supabase Auth Routes ---

    @app.get("/api/auth/session")
    def auth_session() -> Any:
        if not supa_auth:
            return jsonify({"enabled": False, "authenticated": False, "mode": "local", "user": None})
        user, token, refreshed = resolve_session()
        if user and token:
            resp = make_response(
                jsonify(
                    {
                        "enabled": True,
                        "authenticated": True,
                        "mode": "private",
                        "user": {"id": user["id"], "email": user.get("email")},
                    }
                )
            )
            if refreshed:
                _set_auth_cookies(resp, refreshed)
            return resp
        return jsonify({"enabled": True, "authenticated": False, "mode": "demo", "user": None})

    @app.post("/api/auth/signup")
    def auth_signup() -> Any:
        if not supa_auth or not supa_store:
            return jsonify({"error": "Supabase Auth is not configured."}), 400
        body = request.get_json(force=True, silent=True) or {}
        email = str(body.get("email", "")).strip().lower()
        password = str(body.get("password", ""))
        if not email or len(password) < 6:
            return jsonify({"error": "Provide a valid email and a password of at least 6 characters."}), 400
        try:
            result = supa_auth.sign_up(email, password)
        except SupabaseAuthError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

        session_data = result if result.get("access_token") else result.get("session")
        user = result.get("user") or (session_data.get("user") if isinstance(session_data, dict) else None)
        if session_data and session_data.get("access_token") and user and user.get("id"):
            hydrated_users.add(user["id"])
            resp = make_response(
                jsonify(
                    {
                        "authenticated": True,
                        "confirmation_required": False,
                        "user": {"id": user["id"], "email": user.get("email", email)},
                    }
                )
            )
            _set_auth_cookies(resp, session_data)
            return resp
        return jsonify(
            {
                "authenticated": False,
                "confirmation_required": True,
                "message": "Account created! Please check your email to confirm your address, then sign in.",
            }
        )

    @app.post("/api/auth/signin")
    def auth_signin() -> Any:
        if not supa_auth or not supa_store:
            return jsonify({"error": "Supabase Auth is not configured."}), 400
        body = request.get_json(force=True, silent=True) or {}
        email = str(body.get("email", "")).strip().lower()
        password = str(body.get("password", ""))
        if not email or not password:
            return jsonify({"error": "Email and password are required."}), 400
        try:
            session_data = supa_auth.sign_in(email, password)
        except SupabaseAuthError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

        access = session_data.get("access_token")
        user = session_data.get("user") or {}
        if not access or not user.get("id"):
            return jsonify({"error": "Invalid sign-in response from Supabase."}), 400

        # Hydrate user's persistent private workspace from Supabase Postgres
        synced = None
        try:
            synced = supa_store.hydrate_workspace(access, user["id"], store, user["id"])
            hydrated_users.add(user["id"])
        except Exception as exc:
            print(f"[nexus] Hydrate on sign-in warning: {exc}")

        resp = make_response(
            jsonify(
                {
                    "authenticated": True,
                    "user": {"id": user["id"], "email": user.get("email", email)},
                    "synced": synced,
                }
            )
        )
        _set_auth_cookies(resp, session_data)
        return resp

    @app.post("/api/auth/signout")
    def auth_signout() -> Any:
        if supa_auth:
            access = request.cookies.get(ACCESS_COOKIE)
            if access:
                supa_auth.sign_out(access)
        resp = make_response(jsonify({"authenticated": False, "mode": "demo"}))
        _clear_auth_cookies(resp)
        return resp

    @app.post("/api/auth/sync")
    def auth_sync() -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
        assert supa_store and user and token
        pushed = supa_store.push_workspace(token, user["id"], store, ws)
        return jsonify({"status": "synced", "counts": pushed})

    # --- Read Routes (Private Workspace when Signed In; Golden Demo when Guest) ---

    @app.get("/api/ontology")
    def get_ontology() -> Any:
        return jsonify(ontology.to_dict())

    @app.get("/api/stats")
    def get_stats() -> Any:
        ws, _, _ = get_context()
        return jsonify(store.stats(ws))

    @app.get("/api/documents")
    def list_documents() -> Any:
        ws, _, _ = get_context()
        return jsonify({"documents": store.list_documents(ws)})

    @app.get("/api/search")
    def search() -> Any:
        ws, _, _ = get_context()
        q = request.args.get("q", "")
        types_raw = request.args.get("types", "")
        object_types = [t.strip() for t in types_raw.split(",") if t.strip()] or None
        doc_id = request.args.get("doc_id") or None
        limit = min(int(request.args.get("limit", "60")), 250)
        return jsonify(store.search(ws, query=q, object_types=object_types, doc_id=doc_id, limit=limit))

    @app.get("/api/graph")
    def graph() -> Any:
        ws, _, _ = get_context()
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
            ws,
            center_id=center_id,
            hops=hops,
            object_types=object_types,
            link_types=link_types,
            min_confidence=min_conf,
            doc_id=doc_id,
            limit_nodes=limit_nodes,
        )
        for n in payload["nodes"]:
            n["color"] = ontology.get_color(n["object_type"])
        return jsonify(payload)

    @app.get("/api/entities/<entity_id>")
    def get_entity(entity_id: str) -> Any:
        ws, _, _ = get_context()
        ent = store.get_entity(entity_id)
        if not ent or ent["workspace_id"] != ws:
            return jsonify({"error": "Entity not found"}), 404
        ent["color"] = ontology.get_color(ent["object_type"])
        prov = store.get_provenance("entity", entity_id)
        nbrs = store.get_graph(ws, center_id=entity_id, hops=1, limit_nodes=80)
        return jsonify({"entity": ent, "provenance": prov, "neighborhood": nbrs})

    @app.get("/api/edges/<edge_id>/provenance")
    def get_edge_provenance(edge_id: str) -> Any:
        ws, _, _ = get_context()
        with store._lock:
            row = store._conn.execute(
                "SELECT * FROM edges WHERE edge_id = ? AND workspace_id = ?", (edge_id, ws)
            ).fetchone()
        if not row:
            return jsonify({"error": "Edge not found"}), 404
        edge = store._row_to_edge(row)
        src = store.get_entity(edge["source_id"])
        tgt = store.get_entity(edge["target_id"])
        prov = store.get_provenance("edge", edge_id)
        return jsonify({"edge": edge, "source": src, "target": tgt, "provenance": prov})

    @app.get("/api/shortest-path")
    def shortest_path() -> Any:
        ws, _, _ = get_context()
        src = request.args.get("source", "")
        tgt = request.args.get("target", "")
        if not src or not tgt:
            return jsonify({"error": "Provide both 'source' and 'target' entity IDs."}), 400
        max_hops = max(1, min(int(request.args.get("max_hops", "6")), 10))
        return jsonify(store.shortest_path(ws, src, tgt, max_hops=max_hops))

    @app.get("/api/review-queue")
    def get_review_queue() -> Any:
        ws, _, _ = get_context()
        return jsonify(store.get_review_queue(ws))

    @app.get("/api/export/graphml")
    def export_graphml() -> Response:
        ws, _, _ = get_context()
        xml = store.export_graphml(ws)
        return Response(
            xml,
            mimetype="application/graphml+xml",
            headers={"Content-Disposition": "attachment; filename=nexus_graph.graphml"},
        )

    @app.get("/api/export/json")
    def export_json() -> Response:
        ws, _, _ = get_context()
        data = store.get_graph(ws, limit_nodes=5000)
        return Response(
            json.dumps(data, indent=2),
            mimetype="application/json",
            headers={"Content-Disposition": "attachment; filename=nexus_graph.json"},
        )

    # --- Protected Write Routes (Persisted to Supabase Postgres via RLS) ---

    @app.post("/api/upload")
    def upload_files() -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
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
            res = pipeline.ingest_bytes(f.filename, data, workspace_id=ws, markings=markings, run_linker=False)
            results.append(res)

        from nexus.linkers.cooccurrence import run_phase2_intelligence
        from nexus.linkers.identifier_pivot import run_cross_file_linking

        links_updated = run_cross_file_linking(store, ws)
        phase2 = run_phase2_intelligence(store, ws)
        cloud_sync = persist_to_supabase(ws, user, token)
        return jsonify(
            {
                "results": results,
                "cross_links_updated": links_updated,
                "phase2": phase2,
                "cloud_sync": cloud_sync,
            }
        )

    @app.post("/api/load-golden")
    def load_golden() -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
        golden_dir = Path(__file__).resolve().parents[2] / "eval" / "golden_v1" / "files"
        if not golden_dir.exists():
            return jsonify({"error": f"Golden dataset directory not found: {golden_dir}"}), 404
        results = pipeline.ingest_directory(golden_dir, workspace_id=ws)
        cloud_sync = persist_to_supabase(ws, user, token)
        return jsonify({"results": results, "stats": store.stats(ws), "cloud_sync": cloud_sync})

    @app.post("/api/reset")
    def reset_workspace() -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
        store.clear_workspace(ws)
        if supa_store and user and token:
            try:
                supa_store.clear_user_workspace(token, user["id"])
            except Exception as exc:
                print(f"[nexus] Supabase clear error: {exc}")
        return jsonify({"status": "cleared", "workspace_id": ws})

    @app.post("/api/review/er/merge")
    def review_er_merge() -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
        body = request.get_json(force=True, silent=True) or {}
        try:
            res = store.merge_entities(
                ws,
                body["entity_a"],
                body["entity_b"],
                candidate_id=body.get("candidate_id"),
                reason=body.get("reason", "Human-approved merge"),
                score=body.get("score"),
            )
            cloud_sync = persist_to_supabase(ws, user, token)
            return jsonify({"status": "merged", **res, "stats": store.stats(ws), "cloud_sync": cloud_sync})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/review/er/reject")
    def review_er_reject() -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
        body = request.get_json(force=True, silent=True) or {}
        try:
            res = store.reject_er_candidate(ws, body["candidate_id"], reason=body.get("reason", "Rejected by analyst"))
            cloud_sync = persist_to_supabase(ws, user, token)
            return jsonify({**res, "stats": store.stats(ws), "cloud_sync": cloud_sync})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/review/er/split")
    def review_er_split() -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
        body = request.get_json(force=True, silent=True) or {}
        try:
            res = store.split_decision(ws, body["decision_id"], reason=body.get("reason", "Split/unmerged by analyst"))
            cloud_sync = persist_to_supabase(ws, user, token)
            return jsonify({**res, "stats": store.stats(ws), "cloud_sync": cloud_sync})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/review/edges/<edge_id>")
    def review_edge(edge_id: str) -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
        body = request.get_json(force=True, silent=True) or {}
        try:
            edge = store.review_edge(ws, edge_id, body.get("status", "verified"))
            cloud_sync = persist_to_supabase(ws, user, token)
            return jsonify({"edge": edge, "stats": store.stats(ws), "cloud_sync": cloud_sync})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/intelligence/run")
    def run_intelligence() -> Any:
        ws, user, token, err = require_auth_for_write()
        if err:
            return err
        from nexus.linkers.cooccurrence import run_phase2_intelligence
        from nexus.linkers.identifier_pivot import run_cross_file_linking

        links_updated = run_cross_file_linking(store, ws)
        report = run_phase2_intelligence(store, ws)
        cloud_sync = persist_to_supabase(ws, user, token)
        return jsonify({"cross_links_updated": links_updated, "phase2": report, "stats": store.stats(ws), "cloud_sync": cloud_sync})

    return app
