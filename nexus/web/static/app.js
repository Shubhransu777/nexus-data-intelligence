/* NEXUS v2 — Clean Investigation Workspace & Phase 2 Review Queue */
(() => {
  const ONT = window.NEXUS_ONTOLOGY || { object_types: [], link_types: [] };
  const COLOR_MAP = {};
  ONT.object_types.forEach((t) => { COLOR_MAP[t.name] = t.color; });
  const LEAF_NOISE_TYPES = new Set(["Document", "Identifier"]);

  const state = {
    view: "graph",
    nodes: [],
    edges: [],
    nodeById: new Map(),
    allNodesRaw: [],
    cleanView: true, // Calm default: hides Document & Identifier leaf nodes
    activeTypes: new Set(ONT.object_types.map((t) => t.name)),
    minConf: 0,
    docId: "",
    centerId: null,
    selectedNodeId: null,
    selectedEdgeId: null,
    hoveredNode: null,
    hoveredEdge: null,
    showLabels: true,
    physics: true,
    pathFrom: null,
    pathTo: null,
    highlightNodes: new Set(),
    highlightEdges: new Set(),
    cam: { x: 0, y: 0, z: 1 },
    stats: null,
  };

  const $ = (id) => document.getElementById(id);
  const canvas = $("graphCanvas");
  const ctx = canvas.getContext("2d");

  function toast(msg, ms = 3200) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), ms);
  }

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function fmtLoc(loc) {
    if (!loc || typeof loc !== "object") return "";
    return Object.entries(loc).map(([k, v]) => `${k}: ${v}`).join(" · ");
  }

  async function api(url, opts) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      let authReq = false;
      try { const j = await res.json(); msg = j.error || msg; authReq = !!j.auth_required; } catch {}
      if (authReq || res.status === 401) {
        openAuthModal(msg);
      }
      throw new Error(msg);
    }
    return res.json();
  }

  // ---- Supabase Auth & Demo Mode ----
  let authMode = "signin";
  const authModal = $("authModal");
  function openAuthModal(notice) {
    authModal.classList.remove("hidden");
    const msg = $("authMsg");
    if (notice) { msg.textContent = notice; msg.className = "auth-msg"; msg.classList.remove("hidden"); }
    else msg.classList.add("hidden");
  }
  function closeAuthModal() { authModal.classList.add("hidden"); }
  $("btnOpenAuth").addEventListener("click", () => openAuthModal());
  $("btnCloseAuth").addEventListener("click", closeAuthModal);
  authModal.addEventListener("click", (e) => { if (e.target === authModal) closeAuthModal(); });

  $("tabSignIn").addEventListener("click", () => {
    authMode = "signin";
    $("tabSignIn").classList.add("active"); $("tabSignUp").classList.remove("active");
    $("btnAuthSubmit").textContent = "Sign In";
    $("authMsg").classList.add("hidden");
  });
  $("tabSignUp").addEventListener("click", () => {
    authMode = "signup";
    $("tabSignUp").classList.add("active"); $("tabSignIn").classList.remove("active");
    $("btnAuthSubmit").textContent = "Create Account";
    $("authMsg").classList.add("hidden");
  });

  $("authForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = $("authEmail").value.trim();
    const password = $("authPassword").value;
    const msg = $("authMsg");
    const btn = $("btnAuthSubmit");
    btn.disabled = true; btn.textContent = "Working…";
    try {
      const endpoint = authMode === "signin" ? "/api/auth/signin" : "/api/auth/signup";
      const r = await fetch(endpoint, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      const data = await r.json();
      if (!r.ok) {
        msg.textContent = data.error || "Authentication failed.";
        msg.className = "auth-msg"; msg.classList.remove("hidden");
        return;
      }
      if (data.confirmation_required) {
        msg.textContent = data.message || "Check your email to confirm, then sign in.";
        msg.className = "auth-msg ok"; msg.classList.remove("hidden");
        return;
      }
      closeAuthModal();
      await loadAuthSession();
      state.centerId = null;
      await refreshAll();
      fitView();
      toast(`Signed in as ${data.user.email} — private Supabase workspace ready!`);
    } catch (err) {
      msg.textContent = err.message;
      msg.className = "auth-msg"; msg.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = authMode === "signin" ? "Sign In" : "Create Account";
    }
  });

  $("btnSignOut").addEventListener("click", async () => {
    await fetch("/api/auth/signout", { method: "POST" });
    await loadAuthSession();
    state.centerId = null;
    await refreshAll();
    fitView();
    toast("Signed out — viewing public Demo Mode.");
  });

  async function loadAuthSession() {
    try {
      const s = await (await fetch("/api/auth/session")).json();
      if (!s.enabled) {
        $("btnOpenAuth").classList.add("hidden");
        $("userChip").classList.add("hidden");
        return;
      }
      if (s.authenticated && s.user) {
        $("btnOpenAuth").classList.add("hidden");
        $("userChip").classList.remove("hidden");
        $("userEmail").textContent = s.user.email || "Signed In";
      } else {
        $("btnOpenAuth").classList.remove("hidden");
        $("btnOpenAuth").textContent = "Sign In (Demo Mode)";
        $("userChip").classList.add("hidden");
      }
    } catch {}
  }

  // ---- View Switching ----
  function switchView(name) {
    state.view = name;
    document.querySelectorAll(".mode-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${name}`));
    if (name === "graph") resizeCanvas();
    else if (name === "table") renderTable();
    else if (name === "review") loadReviewQueue();
  }
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  // ---- Menu & Ingest Modal ----
  $("btnMenu").addEventListener("click", (e) => {
    e.stopPropagation();
    $("actionMenu").classList.toggle("hidden");
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".menu-wrap")) $("actionMenu").classList.add("hidden");
    if (!e.target.closest(".global-search-wrap")) $("searchDropdown").classList.add("hidden");
  });

  const openIngest = () => { $("ingestModal").classList.remove("hidden"); loadDocuments(); };
  $("btnOpenIngest").addEventListener("click", openIngest);
  $("btnEmptyUpload").addEventListener("click", openIngest);
  $("btnCloseIngest").addEventListener("click", () => $("ingestModal").classList.add("hidden"));
  $("ingestModal").addEventListener("click", (e) => { if (e.target.id === "ingestModal") $("ingestModal").classList.add("hidden"); });

  $("btnToggleRail").addEventListener("click", () => {
    const layout = $("view-graph");
    layout.classList.toggle("rail-collapsed");
    $("btnToggleRail").textContent = layout.classList.contains("rail-collapsed") ? "›" : "‹";
    setTimeout(resizeCanvas, 170);
  });

  // ---- Populate Table Type Select ----
  const tblSel = $("tableTypeFilter");
  ONT.object_types.forEach((t) => {
    const opt = document.createElement("option");
    opt.value = t.name; opt.textContent = t.label;
    tblSel.appendChild(opt);
  });

  // ---- Data Refresh ----
  async function refreshAll() {
    await Promise.all([loadStats(), loadDocuments(), loadGraph()]);
    if (state.view === "review") await loadReviewQueue();
  }

  async function loadStats() {
    const s = await api("/api/stats");
    state.stats = s;
    const cov = s.provenance_coverage || {};
    const pct = Math.min(cov.entity_coverage_pct ?? 100, cov.edge_coverage_pct ?? 100);
    $("statusSummary").textContent = `${s.documents_indexed} docs · ${s.entities} entities · ${s.edges} links · ${pct.toFixed(0)}% prov`;
    const badge = $("reviewBadge");
    const pend = s.review_pending || 0;
    badge.textContent = pend;
    badge.classList.toggle("hidden", pend === 0);
    renderTypeFilters(s.entities_by_type || {});
    renderTopHubs(s.top_hubs || []);
  }

  async function loadDocuments() {
    const data = await api("/api/documents");
    const docs = data.documents || [];
    const sel = $("docFilter");
    const prev = sel.value;
    sel.innerHTML = `<option value="">All documents</option>` + docs
      .filter((d) => d.status === "indexed")
      .map((d) => `<option value="${esc(d.doc_id)}">${esc(d.filename)}</option>`).join("");
    sel.value = prev;

    const list = $("docList");
    if (!docs.length) {
      list.innerHTML = `<div class="muted-sm" style="padding:8px;">No files ingested yet.</div>`;
      return;
    }
    list.innerHTML = docs.map((d) => `
      <div class="doc-row">
        <div style="min-width:0;">
          <div style="font-weight:600;font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(d.filename)}</div>
          <div class="muted-sm">${(d.size_bytes / 1024).toFixed(1)} KB · ${d.chunk_count} chunks · ${d.entity_count} entities</div>
          ${d.error_detail ? `<div style="color:#fb7185;font-size:10.5px;">DLQ: ${esc(d.error_detail.message)}</div>` : ""}
        </div>
        <span class="status-pill status-${esc(d.status)}">${esc(d.status)}</span>
      </div>
    `).join("");
  }

  async function loadGraph(centerOverride) {
    if (centerOverride !== undefined) state.centerId = centerOverride;
    const params = new URLSearchParams();
    if (state.centerId) { params.set("center_id", state.centerId); params.set("hops", "2"); }
    const types = Array.from(state.activeTypes).filter((t) => !(state.cleanView && LEAF_NOISE_TYPES.has(t)));
    if (types.length && types.length < ONT.object_types.length) params.set("types", types.join(","));
    if (state.minConf > 0) params.set("min_conf", String(state.minConf));
    if (state.docId) params.set("doc_id", state.docId);
    params.set("limit", "250");

    const data = await api("/api/graph?" + params.toString());
    state.allNodesRaw = data.nodes || [];

    const prevPos = new Map(state.nodes.map((n) => [n.entity_id, { x: n.x, y: n.y, vx: n.vx, vy: n.vy, pinned: n.pinned }]));
    const W = Math.max(canvas.clientWidth, 640);
    const H = Math.max(canvas.clientHeight, 440);

    state.nodes = (data.nodes || []).map((n, i) => {
      const old = prevPos.get(n.entity_id);
      const angle = (2 * Math.PI * i) / Math.max(data.nodes.length, 1);
      const radius = Math.min(W, H) * (0.16 + (i % 4) * 0.065);
      return {
        ...n,
        x: old ? old.x : Math.cos(angle) * radius,
        y: old ? old.y : Math.sin(angle) * radius,
        vx: old ? old.vx : 0,
        vy: old ? old.vy : 0,
        pinned: old ? old.pinned : false,
        radius: Math.min(22, 9 + Math.sqrt(n.degree || 0) * 2.1),
      };
    });
    state.nodeById = new Map(state.nodes.map((n) => [n.entity_id, n]));
    state.edges = (data.edges || []).filter((e) => state.nodeById.has(e.source_id) && state.nodeById.has(e.target_id));

    $("emptyState").classList.toggle("hidden", state.nodes.length > 0 || (state.stats && state.stats.entities > 0));
    $("graphStatus").textContent = `${state.nodes.length} nodes · ${state.edges.length} links`;
    if (state.view === "table") renderTable();
    if (!prevPos.size && state.nodes.length) fitView();
  }

  function renderTypeFilters(counts) {
    const el = $("typeFilters");
    el.innerHTML = ONT.object_types.map((t) => {
      const isCleanHidden = state.cleanView && LEAF_NOISE_TYPES.has(t.name);
      const active = state.activeTypes.has(t.name) && !isCleanHidden ? "active" : "";
      return `
        <div class="type-chip ${active}" data-type="${esc(t.name)}">
          <span class="dot" style="background:${t.color}"></span>
          <span>${esc(t.label)}</span>
          <span class="chip-num">${counts[t.name] || 0}</span>
        </div>
      `;
    }).join("");
    el.querySelectorAll("[data-type]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const t = chip.dataset.type;
        if (state.cleanView && LEAF_NOISE_TYPES.has(t)) {
          state.cleanView = false;
          $("btnCleanView").classList.remove("active");
          state.activeTypes.add(t);
        } else if (state.activeTypes.has(t)) state.activeTypes.delete(t);
        else state.activeTypes.add(t);
        if (state.activeTypes.size === 0) ONT.object_types.forEach((o) => state.activeTypes.add(o.name));
        renderTypeFilters(state.stats?.entities_by_type || {});
        loadGraph();
      });
    });
  }

  function renderTopHubs(hubs) {
    const el = $("topHubs");
    const filtered = state.cleanView ? hubs.filter((h) => !LEAF_NOISE_TYPES.has(h.object_type)) : hubs;
    const rows = filtered.slice(0, 6);
    if (!rows.length) { el.innerHTML = `<div class="muted-sm">No hubs yet.</div>`; return; }
    el.innerHTML = rows.map((h) => `
      <div class="hub-row" data-eid="${esc(h.entity_id)}">
        <span class="hub-left">
          <span class="dot" style="background:${COLOR_MAP[h.object_type] || "#94a3b8"}"></span>
          <span>${esc(h.display_name)}</span>
        </span>
        <span class="hub-deg">${h.degree}</span>
      </div>
    `).join("");
    el.querySelectorAll("[data-eid]").forEach((r) => {
      r.addEventListener("click", () => inspectEntity(r.dataset.eid, true));
    });
  }

  // ---- Object Table ----
  async function renderTable() {
    const q = $("tableFilter").value.trim().toLowerCase();
    const tFilter = $("tableTypeFilter").value;
    const params = new URLSearchParams({ limit: "200" });
    if (q) params.set("q", q);
    if (tFilter) params.set("types", tFilter);
    const data = await api("/api/search?" + params.toString());
    const ents = (data.entities || []).sort((a, b) => (b.degree || 0) - (a.degree || 0));
    $("objectTableBody").innerHTML = ents.map((n) => {
      const props = Object.entries(n.properties || {})
        .filter(([k]) => !["source_column", "sha256", "doc_id"].includes(k))
        .slice(0, 3).map(([k, v]) => `${k}=${v}`).join(", ");
      return `
        <tr data-eid="${esc(n.entity_id)}">
          <td><strong>${esc(n.display_name)}</strong>${(n.source_doc_count || 0) >= 2 ? ` <span class="badge-bridge">BRIDGE</span>` : ""}</td>
          <td><span class="badge-type" style="background:${COLOR_MAP[n.object_type] || "#94a3b8"}">${esc(n.object_type)}</span></td>
          <td class="muted-sm">${n.degree || 0}</td>
          <td class="muted-sm">${n.source_doc_count || 1}</td>
          <td>${(n.markings || []).map((m) => `<span class="badge-mark">${esc(m)}</span>`).join(" ")}</td>
          <td class="muted-sm">${esc(props)}</td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="6" class="muted-sm">No matching entities.</td></tr>`;
    $("objectTableBody").querySelectorAll("[data-eid]").forEach((tr) => {
      tr.addEventListener("click", () => { switchView("graph"); inspectEntity(tr.dataset.eid, true); });
    });
  }
  $("tableFilter").addEventListener("input", renderTable);
  $("tableTypeFilter").addEventListener("change", renderTable);

  // ---- Global Search ----
  let searchTimer = null;
  $("globalSearch").addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = $("globalSearch").value.trim();
    if (!q) { $("searchDropdown").classList.add("hidden"); return; }
    searchTimer = setTimeout(async () => {
      const res = await api(`/api/search?q=${encodeURIComponent(q)}&limit=12`);
      const dd = $("searchDropdown");
      const entItems = (res.entities || []).map((e) => `
        <div class="search-item" data-eid="${esc(e.entity_id)}">
          <div class="search-item-title">
            <span class="dot" style="background:${COLOR_MAP[e.object_type] || "#94a3b8"}"></span>
            <span>${esc(e.display_name)}</span>
          </div>
          <div class="search-item-meta">${esc(e.object_type)} · ${e.degree || 0} links · ${e.source_doc_count || 1} doc(s)</div>
        </div>
      `).join("");
      const chItems = (res.chunks || []).slice(0, 4).map((c) => `
        <div class="search-item">
          <div class="search-item-title"><span class="status-pill status-indexed">TEXT</span>${esc(c.filename)}</div>
          <div class="search-item-meta">${esc(fmtLoc(c.locator))} — ${esc(c.snippet.slice(0, 90))}</div>
        </div>
      `).join("");
      dd.innerHTML = entItems + chItems || `<div class="muted-sm" style="padding:10px;">No matches found.</div>`;
      dd.classList.remove("hidden");
      dd.querySelectorAll("[data-eid]").forEach((el) => {
        el.addEventListener("click", () => {
          dd.classList.add("hidden");
          switchView("graph");
          inspectEntity(el.dataset.eid, true);
        });
      });
    }, 180);
  });

  // ---- Inspector ----
  $("btnCloseInspector").addEventListener("click", () => {
    state.selectedNodeId = null; state.selectedEdgeId = null;
    $("btnCloseInspector").classList.add("hidden");
    $("inspectorKind").textContent = "INSPECTOR";
    $("inspectorBody").innerHTML = `<div class="ins-empty">Select a <strong>node</strong> or <strong>edge</strong> to inspect properties and source evidence.</div>`;
  });

  async function inspectEntity(entityId, focusNode = false) {
    state.selectedNodeId = entityId; state.selectedEdgeId = null;
    $("btnCloseInspector").classList.remove("hidden");
    $("inspectorKind").textContent = "ENTITY";
    const data = await api(`/api/entities/${encodeURIComponent(entityId)}`);
    const ent = data.entity;
    const prov = data.provenance || [];
    const nbrs = data.neighborhood?.nodes || [];
    const nbrEdges = data.neighborhood?.edges || [];

    const propRows = Object.entries(ent.properties || {})
      .filter(([k]) => !["source_column"].includes(k))
      .map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</td></tr>`).join("");

    const provHtml = prov.map((p) => `
      <div class="prov-card">
        <div class="prov-top"><span>${esc(p.filename)}</span><span>${Math.round(p.confidence * 100)}%</span></div>
        <div class="prov-loc">${esc(fmtLoc(p.locator))}</div>
        <div class="prov-snip">${esc(p.raw_snippet)}</div>
        <div class="prov-meta"><span>${esc(p.extractor_version)}</span><span>${esc((p.sha256 || "").slice(0, 10))}</span></div>
      </div>
    `).join("") || `<div class="muted-sm">No provenance.</div>`;

    const nbrHtml = nbrEdges.slice(0, 14).map((e) => {
      const otherId = e.source_id === entityId ? e.target_id : e.source_id;
      const other = nbrs.find((n) => n.entity_id === otherId);
      if (!other) return "";
      return `
        <div class="nbr-row" data-edge-id="${esc(e.edge_id)}">
          <span style="display:flex;align-items:center;gap:6px;overflow:hidden;">
            <span class="dot" style="background:${COLOR_MAP[other.object_type] || "#94a3b8"}"></span>
            <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(other.display_name)}</strong>
          </span>
          <span class="muted-sm">${esc(e.link_type)}</span>
        </div>
      `;
    }).join("");

    $("inspectorBody").innerHTML = `
      <div class="ins-badges">
        <span class="badge-type" style="background:${ent.color}">${esc(ent.object_type)}</span>
        ${(ent.markings || []).map((m) => `<span class="badge-mark">${esc(m)}</span>`).join("")}
        ${new Set(prov.map((p) => p.doc_id)).size >= 2 ? `<span class="badge-bridge">BRIDGE</span>` : ""}
      </div>
      <div class="ins-title">${esc(ent.display_name)}</div>
      <div class="ins-sub">${esc(ent.canonical_key)}</div>
      <div class="ins-actions">
        <button class="btn btn-sm btn-primary" id="btnExpandEnt">Expand</button>
        <button class="btn btn-sm btn-secondary" id="btnSetA">Set A</button>
        <button class="btn btn-sm btn-secondary" id="btnSetB">Set B</button>
      </div>
      ${propRows ? `<div class="ins-section">PROPERTIES</div><table class="kv-table">${propRows}</table>` : ""}
      <div class="ins-section">CONNECTIONS (${nbrEdges.length})</div>
      ${nbrHtml || `<div class="muted-sm">No connections.</div>`}
      <div class="ins-section">SOURCE EVIDENCE (${prov.length})</div>
      ${provHtml}
    `;
    $("btnExpandEnt").addEventListener("click", () => loadGraph(entityId));
    $("btnSetA").addEventListener("click", () => { state.pathFrom = ent; $("pathFromLabel").textContent = ent.display_name; toast(`Path A: ${ent.display_name}`); });
    $("btnSetB").addEventListener("click", () => { state.pathTo = ent; $("pathToLabel").textContent = ent.display_name; toast(`Path B: ${ent.display_name}`); });
    $("inspectorBody").querySelectorAll("[data-edge-id]").forEach((el) => el.addEventListener("click", () => inspectEdge(el.dataset.edgeId)));

    if (focusNode && state.nodeById.has(entityId)) {
      const n = state.nodeById.get(entityId);
      state.cam.x = -n.x * state.cam.z;
      state.cam.y = -n.y * state.cam.z;
    }
  }

  async function inspectEdge(edgeId) {
    state.selectedEdgeId = edgeId; state.selectedNodeId = null;
    $("btnCloseInspector").classList.remove("hidden");
    $("inspectorKind").textContent = "RELATIONSHIP";
    const data = await api(`/api/edges/${encodeURIComponent(edgeId)}/provenance`);
    const e = data.edge, src = data.source || {}, tgt = data.target || {}, prov = data.provenance || [];
    const statusBadge = e.review_status === "verified" ? `<span class="badge-ok">VERIFIED</span>`
      : (e.review_status === "inferred" ? `<span class="badge-inferred">INFERRED</span>` : "");

    const provHtml = prov.map((p) => `
      <div class="prov-card">
        <div class="prov-top"><span>${esc(p.filename)}</span><span>${Math.round(p.confidence * 100)}%</span></div>
        <div class="prov-loc">${esc(fmtLoc(p.locator))}</div>
        <div class="prov-snip">${esc(p.raw_snippet)}</div>
        <div class="prov-meta"><span>${esc(p.extractor_version)}</span><span>${esc(p.subject_kind)}</span></div>
      </div>
    `).join("");

    $("inspectorBody").innerHTML = `
      <div class="ins-badges">
        <span class="badge-type" style="background:#38bdf8">${esc(e.link_type)}</span>
        <span class="badge-mark">${esc(e.discovery_method)}</span>
        ${statusBadge}
      </div>
      <div class="ins-title" style="font-size:14.5px;margin-bottom:8px;">
        <a href="#" id="edgeSrc" style="color:${COLOR_MAP[src.object_type] || "#38bdf8"}">${esc(src.display_name || e.source_id)}</a>
        <span style="color:var(--subtle)"> → </span>
        <a href="#" id="edgeTgt" style="color:${COLOR_MAP[tgt.object_type] || "#38bdf8"}">${esc(tgt.display_name || e.target_id)}</a>
      </div>
      <div class="field-lbl">Confidence <strong>${Math.round(e.confidence * 100)}%</strong> · ${e.evidence_count} evidence record(s)</div>
      <div class="conf-bar"><div class="conf-fill" style="width:${Math.round(e.confidence * 100)}%"></div></div>
      <div class="ins-actions">
        <button class="btn btn-sm btn-ok" id="btnVerifyEdge">✓ Verify</button>
        <button class="btn btn-sm btn-danger" id="btnRejectEdge">✕ Reject Link</button>
      </div>
      <div class="ins-section">VERBATIM EVIDENCE (${prov.length})</div>
      ${provHtml}
    `;
    $("edgeSrc").addEventListener("click", (ev) => { ev.preventDefault(); inspectEntity(e.source_id, true); });
    $("edgeTgt").addEventListener("click", (ev) => { ev.preventDefault(); inspectEntity(e.target_id, true); });
    $("btnVerifyEdge").addEventListener("click", async () => {
      await api(`/api/review/edges/${encodeURIComponent(edgeId)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "verified" }) });
      toast("Relationship marked verified."); await refreshAll(); inspectEdge(edgeId);
    });
    $("btnRejectEdge").addEventListener("click", async () => {
      await api(`/api/review/edges/${encodeURIComponent(edgeId)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "rejected" }) });
      toast("Relationship rejected and hidden."); $("btnCloseInspector").click(); await refreshAll();
    });
  }

  // ---- Phase 2 Review Queue ----
  async function loadReviewQueue() {
    const q = await api("/api/review-queue");
    $("rvPendingEr").textContent = q.er_candidates.length;
    $("rvPendingEdges").textContent = q.inferred_edges.length;
    $("rvActiveMerges").textContent = state.stats?.active_merges ?? 0;
    const cov = state.stats?.provenance_coverage || {};
    $("rvProvPct").textContent = `${Math.min(cov.entity_coverage_pct ?? 100, cov.edge_coverage_pct ?? 100).toFixed(0)}%`;

    const erEl = $("erCandidatesList");
    erEl.innerHTML = q.er_candidates.map((c) => {
      const b = c.breakdown || {};
      return `
        <div class="er-card">
          <div class="er-pair">
            <div class="er-names">
              <span class="badge-type" style="background:${COLOR_MAP[c.object_type] || "#94a3b8"}">${esc(c.object_type)}</span>
              <span>${esc(c.name_a)}</span>
              <span class="er-arrow">≈</span>
              <span>${esc(c.name_b)}</span>
            </div>
            <span class="er-score">${Math.round(c.score * 100)}%</span>
          </div>
          <div class="feat-chips">
            <span class="feat-chip">JW ${b.jaro_winkler}</span>
            <span class="feat-chip">Jaccard ${b.token_jaccard}</span>
            <span class="feat-chip">Soundex ${b.phonetic_soundex}</span>
            <span class="feat-chip">IDs ${b.shared_identifier_count}</span>
            <span class="feat-chip">Neighbors ${b.shared_neighbor_count}</span>
          </div>
          <div class="row-gap">
            <button class="btn btn-sm btn-ok" data-merge="${esc(c.candidate_id)}" data-a="${esc(c.entity_a)}" data-b="${esc(c.entity_b)}" data-score="${c.score}">Merge Entities</button>
            <button class="btn btn-sm btn-danger" data-reject-er="${esc(c.candidate_id)}">Keep Separate</button>
          </div>
        </div>
      `;
    }).join("") || `<div class="muted-sm" style="padding:10px;">No pending fuzzy entity merge candidates.</div>`;

    erEl.querySelectorAll("[data-merge]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api("/api/review/er/merge", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ candidate_id: btn.dataset.merge, entity_a: btn.dataset.a, entity_b: btn.dataset.b, score: parseFloat(btn.dataset.score) }),
        });
        toast("Entities merged reversibly!"); await refreshAll();
      });
    });
    erEl.querySelectorAll("[data-reject-er]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api("/api/review/er/reject", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ candidate_id: btn.dataset.rejectEr }),
        });
        toast("Pair rejected (blocked from future auto-merges)."); await refreshAll();
      });
    });

    const infEl = $("inferredEdgesList");
    infEl.innerHTML = q.inferred_edges.map((e) => {
      const ev = (e.evidence || [])[0];
      return `
        <div class="er-card">
          <div class="er-pair">
            <div class="er-names" style="font-size:12.5px;">
              <span>${esc(e.src_name)}</span>
              <span class="badge-inferred">${esc(e.link_type)}</span>
              <span>${esc(e.tgt_name)}</span>
            </div>
            <span class="er-score" style="color:#c4b5fd;background:rgba(167,139,250,0.16);">${Math.round(e.confidence * 100)}%</span>
          </div>
          ${ev ? `<div class="prov-snip" style="margin-bottom:8px;">“${esc(ev.raw_snippet)}”<div class="prov-meta"><span>${esc(ev.filename)} · ${esc(fmtLoc(ev.locator))}</span><span>${esc(e.discovery_method)}</span></div></div>` : ""}
          <div class="row-gap">
            <button class="btn btn-sm btn-ok" data-vedge="${esc(e.edge_id)}">Verify</button>
            <button class="btn btn-sm btn-danger" data-redge="${esc(e.edge_id)}">Reject</button>
          </div>
        </div>
      `;
    }).join("") || `<div class="muted-sm" style="padding:10px;">All inferred relationships have been reviewed.</div>`;

    infEl.querySelectorAll("[data-vedge]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/review/edges/${encodeURIComponent(btn.dataset.vedge)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "verified" }) });
        toast("Link verified."); await refreshAll();
      });
    });
    infEl.querySelectorAll("[data-redge]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/review/edges/${encodeURIComponent(btn.dataset.redge)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "rejected" }) });
        toast("Link rejected."); await refreshAll();
      });
    });

    const histEl = $("decisionHistoryList");
    histEl.innerHTML = q.history.map((h) => `
      <div class="hist-row">
        <div>
          <span class="status-pill ${h.decision.includes("merge") ? "status-indexed" : "status-failed"}">${esc(h.decision)}</span>
          <strong style="margin-left:6px;">${esc(h.name_a)}</strong>
          <span style="color:var(--subtle)"> / </span>
          <strong>${esc(h.name_b)}</strong>
          <span class="muted-sm" style="margin-left:6px;">${esc(h.reason || "")}</span>
        </div>
        ${h.active && h.decision.includes("merge") ? `<button class="btn btn-sm btn-ghost" data-split="${esc(h.decision_id)}">Undo / Split</button>` : `<span class="muted-sm">${h.active ? "active" : "reversed"}</span>`}
      </div>
    `).join("") || `<div class="muted-sm" style="padding:8px;">No review decisions recorded yet.</div>`;

    histEl.querySelectorAll("[data-split]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api("/api/review/er/split", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision_id: btn.dataset.split }) });
        toast("Merge reversed — entities restored cleanly!"); await refreshAll();
      });
    });
  }

  // ---- Upload & Actions ----
  async function uploadFiles(fileList) {
    if (!fileList || !fileList.length) return;
    const fd = new FormData();
    for (const f of fileList) fd.append("files", f);
    fd.append("markings", $("markingSelect").value);
    toast(`Ingesting ${fileList.length} file(s)…`);
    const res = await api("/api/upload", { method: "POST", body: fd });
    const idx = res.results.filter((r) => r.status === "indexed").length;
    const dup = res.results.filter((r) => r.status === "duplicate").length;
    const fail = res.results.filter((r) => r.status === "failed").length;
    toast(`Indexed ${idx} · Duplicate ${dup} · Failed ${fail} · ${res.phase2?.er_candidates_queued || 0} ER candidates`);
    await refreshAll();
  }
  $("modalFileInput").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });
  const dz = $("dropZone");
  ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("drag"); }));
  dz.addEventListener("drop", (e) => uploadFiles(e.dataTransfer.files));

  async function loadGolden() {
    $("actionMenu").classList.add("hidden");
    toast("Loading Golden Investigation Pack…");
    const res = await api("/api/load-golden", { method: "POST" });
    toast(`Loaded ${res.stats.entities} entities · ${res.stats.edges} links · ${res.stats.review_pending} review items`);
    state.centerId = null; await refreshAll(); fitView();
  }
  $("menuLoadGolden").addEventListener("click", loadGolden);
  $("btnEmptyGolden").addEventListener("click", loadGolden);

  async function runPhase2Pass() {
    $("actionMenu").classList.add("hidden");
    toast("Running Phase 2 ER & grounded extraction…");
    const res = await api("/api/intelligence/run", { method: "POST" });
    toast(`Phase 2 complete: ${res.phase2.inferred_relations_added} rels · ${res.phase2.cooccurrence_links_added} co-occ · ${res.phase2.er_candidates_found} ER candidates`);
    await refreshAll();
  }
  $("menuRunPhase2").addEventListener("click", runPhase2Pass);
  $("btnRunPhase2Header").addEventListener("click", runPhase2Pass);

  $("menuReset").addEventListener("click", async () => {
    $("actionMenu").classList.add("hidden");
    if (!confirm("Clear all data from this workspace?")) return;
    await api("/api/reset", { method: "POST" });
    state.centerId = null; state.selectedNodeId = null; state.selectedEdgeId = null;
    state.highlightNodes.clear(); state.highlightEdges.clear();
    $("btnCloseInspector").click();
    await refreshAll(); toast("Workspace reset.");
  });

  // ---- Controls ----
  $("btnCleanView").addEventListener("click", (e) => {
    state.cleanView = !state.cleanView;
    e.target.classList.toggle("active", state.cleanView);
    renderTypeFilters(state.stats?.entities_by_type || {});
    renderTopHubs(state.stats?.top_hubs || []);
    loadGraph();
  });
  $("btnAllTypes").addEventListener("click", () => {
    ONT.object_types.forEach((t) => state.activeTypes.add(t.name));
    state.cleanView = true; $("btnCleanView").classList.add("active");
    renderTypeFilters(state.stats?.entities_by_type || {}); loadGraph();
  });
  $("confSlider").addEventListener("input", (e) => {
    state.minConf = parseFloat(e.target.value);
    $("confVal").textContent = `${Math.round(state.minConf * 100)}%`;
    loadGraph();
  });
  $("docFilter").addEventListener("change", (e) => { state.docId = e.target.value; loadGraph(); });
  $("btnFullGraph").addEventListener("click", () => loadGraph(null));
  $("btnFitView").addEventListener("click", fitView);
  $("btnToggleLabels").addEventListener("click", (e) => { state.showLabels = !state.showLabels; e.target.classList.toggle("active", state.showLabels); });
  $("btnTogglePhysics").addEventListener("click", (e) => { state.physics = !state.physics; e.target.classList.toggle("active", state.physics); });

  $("btnFindPath").addEventListener("click", async () => {
    if (!state.pathFrom || !state.pathTo) return toast("Pick Path A and Path B from node inspector first.");
    const res = await api(`/api/shortest-path?source=${encodeURIComponent(state.pathFrom.entity_id)}&target=${encodeURIComponent(state.pathTo.entity_id)}`);
    state.highlightNodes = new Set(res.node_ids || []);
    state.highlightEdges = new Set(res.edge_ids || []);
    $("pathResult").textContent = res.found ? `Connected in ${res.hops} hop(s).` : "No path within 6 hops.";
  });
  $("btnClearPath").addEventListener("click", () => {
    state.pathFrom = null; state.pathTo = null;
    state.highlightNodes.clear(); state.highlightEdges.clear();
    $("pathFromLabel").textContent = "Select node → Set A";
    $("pathToLabel").textContent = "Select node → Set B";
    $("pathResult").textContent = "";
  });

  // ---- Clean Force Graph Canvas ----
  function resizeCanvas() {
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, rect.width * dpr);
    canvas.height = Math.max(1, rect.height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  window.addEventListener("resize", resizeCanvas);

  function screenToWorld(sx, sy) {
    return {
      x: (sx - canvas.clientWidth / 2 - state.cam.x) / state.cam.z,
      y: (sy - canvas.clientHeight / 2 - state.cam.y) / state.cam.z,
    };
  }

  function fitView() {
    if (!state.nodes.length) return;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of state.nodes) { minX = Math.min(minX, n.x); maxX = Math.max(maxX, n.x); minY = Math.min(minY, n.y); maxY = Math.max(maxY, n.y); }
    const spanX = Math.max(140, maxX - minX + 120), spanY = Math.max(140, maxY - minY + 120);
    const z = Math.min(1.45, Math.max(0.3, Math.min(canvas.clientWidth / spanX, canvas.clientHeight / spanY)));
    state.cam.z = z;
    state.cam.x = -((minX + maxX) / 2) * z;
    state.cam.y = -((minY + maxY) / 2) * z;
  }

  function stepPhysics() {
    if (!state.physics || state.nodes.length < 2) return;
    const nodes = state.nodes;
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      if (!a.pinned) { a.vx -= a.x * 0.0026; a.vy -= a.y * 0.0026; }
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        const dx = a.x - b.x, dy = a.y - b.y;
        const d2 = dx * dx + dy * dy + 1;
        if (d2 > 260000) continue;
        const d = Math.sqrt(d2), f = 5200 / d2;
        const fx = (dx / d) * f, fy = (dy / d) * f;
        if (!a.pinned) { a.vx += fx; a.vy += fy; }
        if (!b.pinned) { b.vx -= fx; b.vy -= fy; }
      }
    }
    for (const e of state.edges) {
      const a = state.nodeById.get(e.source_id), b = state.nodeById.get(e.target_id);
      if (!a || !b) continue;
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
      const f = (d - 110) * 0.016, fx = (dx / d) * f, fy = (dy / d) * f;
      if (!a.pinned) { a.vx += fx; a.vy += fy; }
      if (!b.pinned) { b.vx -= fx; b.vy -= fy; }
    }
    for (const n of nodes) {
      if (n.pinned) continue;
      n.vx = Math.max(-16, Math.min(16, n.vx * 0.8));
      n.vy = Math.max(-16, Math.min(16, n.vy * 0.8));
      n.x += n.vx; n.y += n.vy;
    }
  }

  function draw() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    ctx.clearRect(0, 0, w, h);
    ctx.save();
    ctx.translate(w / 2 + state.cam.x, h / 2 + state.cam.y);
    ctx.scale(state.cam.z, state.cam.z);
    const hasPath = state.highlightNodes.size > 0;

    // Edges
    for (const e of state.edges) {
      const a = state.nodeById.get(e.source_id), b = state.nodeById.get(e.target_id);
      if (!a || !b) continue;
      const isSel = state.selectedEdgeId === e.edge_id || state.hoveredEdge === e;
      const isPath = state.highlightEdges.has(e.edge_id);
      ctx.save();
      ctx.beginPath();
      if (e.discovery_method === "id_pivot") {
        ctx.setLineDash([6, 4]);
        ctx.strokeStyle = isSel || isPath ? "#fbbf24" : "rgba(245, 158, 11, 0.72)";
      } else if (e.discovery_method === "nlp_inferred" || e.discovery_method === "cooccurrence") {
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = isSel || isPath ? "#c4b5fd" : "rgba(167, 139, 250, 0.65)";
      } else {
        ctx.setLineDash([]);
        ctx.strokeStyle = isSel || isPath ? "#38bdf8" : "rgba(148, 163, 184, 0.34)";
      }
      ctx.lineWidth = isPath ? 3 : (isSel ? 2.4 : 1.3);
      if (hasPath && !isPath) ctx.globalAlpha = 0.12;
      ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();

      if (e.directed && (isSel || isPath || state.cam.z > 0.65)) {
        const ang = Math.atan2(b.y - a.y, b.x - a.x);
        const ax = b.x - Math.cos(ang) * (b.radius + 5);
        const ay = b.y - Math.sin(ang) * (b.radius + 5);
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(ax - Math.cos(ang - 0.42) * 6, ay - Math.sin(ang - 0.42) * 6);
        ctx.lineTo(ax - Math.cos(ang + 0.42) * 6, ay - Math.sin(ang + 0.42) * 6);
        ctx.closePath(); ctx.fillStyle = ctx.strokeStyle; ctx.fill();
      }
      ctx.restore();
    }

    // Nodes
    for (const n of state.nodes) {
      const isSel = state.selectedNodeId === n.entity_id || state.hoveredNode === n;
      const isPath = state.highlightNodes.has(n.entity_id);
      ctx.save();
      if (hasPath && !isPath) ctx.globalAlpha = 0.18;

      if (n.is_bridge) {
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.radius + 4, 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(245, 158, 11, 0.85)";
        ctx.lineWidth = 1.8; ctx.stroke();
      }
      if (isSel || isPath) {
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.radius + 8, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(56, 189, 248, 0.2)"; ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(n.x, n.y, n.radius, 0, Math.PI * 2);
      ctx.fillStyle = n.color || COLOR_MAP[n.object_type] || "#94a3b8";
      ctx.fill();
      ctx.lineWidth = isSel ? 2.4 : 1.5;
      ctx.strokeStyle = isSel ? "#fff" : "#090d16";
      ctx.stroke();

      if (state.showLabels && (isSel || isPath || n.is_bridge || state.cam.z > 0.58 || n.degree >= 4)) {
        const label = n.display_name.length > 24 ? n.display_name.slice(0, 22) + "…" : n.display_name;
        ctx.font = `${isSel || n.is_bridge ? "600" : "500"} 11px Inter, system-ui, sans-serif`;
        ctx.textAlign = "center";
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = "rgba(9, 13, 22, 0.84)";
        ctx.beginPath();
        ctx.roundRect(n.x - tw / 2 - 5, n.y + n.radius + 5, tw + 10, 17, 5);
        ctx.fill();
        ctx.fillStyle = "#e2e8f0";
        ctx.fillText(label, n.x, n.y + n.radius + 17);
      }
      ctx.restore();
    }
    ctx.restore();
  }

  function loop() { stepPhysics(); draw(); requestAnimationFrame(loop); }

  function hitNode(wx, wy) {
    for (let i = state.nodes.length - 1; i >= 0; i--) {
      const n = state.nodes[i];
      if ((wx - n.x) ** 2 + (wy - n.y) ** 2 <= (n.radius + 6) ** 2) return n;
    }
    return null;
  }
  function hitEdge(wx, wy) {
    const tol = 7 / state.cam.z;
    for (const e of state.edges) {
      const a = state.nodeById.get(e.source_id), b = state.nodeById.get(e.target_id);
      if (!a || !b) continue;
      const dx = b.x - a.x, dy = b.y - a.y, l2 = dx * dx + dy * dy;
      if (!l2) continue;
      const t = Math.max(0, Math.min(1, ((wx - a.x) * dx + (wy - a.y) * dy) / l2));
      if (Math.hypot(wx - (a.x + t * dx), wy - (a.y + t * dy)) <= tol) return e;
    }
    return null;
  }

  let dragMode = null, dragNode = null, lastX = 0, lastY = 0, moved = false;
  canvas.addEventListener("mousedown", (e) => {
    const r = canvas.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top, w = screenToWorld(sx, sy);
    lastX = sx; lastY = sy; moved = false;
    const n = hitNode(w.x, w.y);
    if (n) { dragMode = "node"; dragNode = n; } else { dragMode = "pan"; }
  });
  canvas.addEventListener("mousemove", (e) => {
    const r = canvas.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top;
    if (dragMode === "node" && dragNode) { moved = true; const w = screenToWorld(sx, sy); dragNode.x = w.x; dragNode.y = w.y; dragNode.pinned = true; return; }
    if (dragMode === "pan") { moved = true; state.cam.x += sx - lastX; state.cam.y += sy - lastY; lastX = sx; lastY = sy; return; }
    const w = screenToWorld(sx, sy), n = hitNode(w.x, w.y), ed = n ? null : hitEdge(w.x, w.y);
    state.hoveredNode = n; state.hoveredEdge = ed;
    const tip = $("tooltip");
    if (n) {
      tip.innerHTML = `<strong>${esc(n.display_name)}</strong><br/><span style="color:var(--muted)">${esc(n.object_type)} · ${n.degree || 0} links · ${n.source_doc_count || 1} doc(s)</span>${n.is_bridge ? `<br/><span style="color:#fbbf24">Cross-File Bridge</span>` : ""}`;
      tip.style.left = `${sx + 14}px`; tip.style.top = `${sy + 14}px`; tip.classList.remove("hidden");
    } else if (ed) {
      tip.innerHTML = `<strong>${esc(ed.link_type)}</strong><br/><span style="color:var(--muted)">${esc(ed.discovery_method)} · ${Math.round(ed.confidence * 100)}%</span>`;
      tip.style.left = `${sx + 14}px`; tip.style.top = `${sy + 14}px`; tip.classList.remove("hidden");
    } else tip.classList.add("hidden");
  });
  window.addEventListener("mouseup", () => {
    if (!moved && dragMode === "node" && dragNode) inspectEntity(dragNode.entity_id, false);
    else if (!moved && dragMode === "pan" && state.hoveredEdge) inspectEdge(state.hoveredEdge.edge_id);
    dragMode = null; dragNode = null;
  });
  canvas.addEventListener("dblclick", (e) => {
    const r = canvas.getBoundingClientRect(), w = screenToWorld(e.clientX - r.left, e.clientY - r.top), n = hitNode(w.x, w.y);
    if (n) { loadGraph(n.entity_id); toast(`Focused neighborhood of "${n.display_name}"`); }
  });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    state.cam.z = Math.max(0.2, Math.min(3.5, state.cam.z * (e.deltaY < 0 ? 1.12 : 0.89)));
  }, { passive: false });

  resizeCanvas();
  loadAuthSession();
  refreshAll();
  loop();
})();
