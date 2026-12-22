/* NEXUS Investigation Workspace — Zero-CDN Interactive Force Graph & Evidence Inspector */
(() => {
  const ONT = window.NEXUS_ONTOLOGY || { object_types: [], link_types: [] };
  const COLOR_MAP = {};
  ONT.object_types.forEach((t) => { COLOR_MAP[t.name] = t.color; });

  const state = {
    nodes: [],
    edges: [],
    nodeById: new Map(),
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

  // DOM helpers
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
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtLocator(loc) {
    if (!loc || typeof loc !== "object") return "";
    return Object.entries(loc).map(([k, v]) => `${k}: ${v}`).join(" · ");
  }

  async function api(url, opts) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try { const j = await res.json(); msg = j.error || msg; } catch {}
      throw new Error(msg);
    }
    return res.json();
  }

  // --- Tabs ---
  document.querySelectorAll("[data-side-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-side-tab]").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".side-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $("side-" + btn.dataset.sideTab).classList.add("active");
    });
  });

  document.querySelectorAll("[data-main-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-main-tab]").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".main-view").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $("view-" + btn.dataset.mainTab).classList.add("active");
      $("canvasTools").style.visibility = btn.dataset.mainTab === "graph" ? "visible" : "hidden";
      if (btn.dataset.mainTab === "graph") resizeCanvas();
      else renderTable();
    });
  });

  // --- Data loading ---
  async function refreshAll() {
    await Promise.all([loadStats(), loadDocuments(), loadGraph()]);
  }

  async function loadStats() {
    const s = await api("/api/stats");
    state.stats = s;
    $("kpiDocs").textContent = s.documents_indexed;
    $("kpiEntities").textContent = s.entities;
    $("kpiEdges").textContent = s.edges;
    $("kpiBridges").textContent = s.cross_file_bridges;
    const cov = s.provenance_coverage || {};
    const pct = Math.min(cov.entity_coverage_pct ?? 100, cov.edge_coverage_pct ?? 100);
    $("kpiProv").textContent = `${pct.toFixed(0)}%`;
    renderTypeFilters(s.entities_by_type || {});
    renderTopHubs(s.top_hubs || []);
  }

  async function loadDocuments() {
    const data = await api("/api/documents");
    const docs = data.documents || [];
    const sel = $("docFilter");
    const prev = sel.value;
    sel.innerHTML = `<option value="">All Documents</option>` + docs
      .filter((d) => d.status === "indexed")
      .map((d) => `<option value="${esc(d.doc_id)}">${esc(d.filename)} (${d.entity_count} ent)</option>`)
      .join("");
    sel.value = prev;

    const list = $("docList");
    if (!docs.length) {
      list.innerHTML = `<div class="muted-sm" style="padding:8px;">No files ingested yet.</div>`;
      return;
    }
    list.innerHTML = docs.map((d) => `
      <div class="card-item" data-doc-id="${esc(d.doc_id)}">
        <div class="card-title">
          <span class="status-pill status-${esc(d.status)}">${esc(d.status)}</span>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(d.filename)}</span>
        </div>
        <div class="card-meta">${esc(d.extension || "file")} · ${(d.size_bytes / 1024).toFixed(1)} KB · ${d.chunk_count} chunks · ${d.entity_count} ent · ${d.edge_count} links</div>
        ${d.error_detail ? `<div class="card-snip" style="color:#fb7185;">DLQ: ${esc(d.error_detail.message)}</div>` : ""}
      </div>
    `).join("");
    list.querySelectorAll("[data-doc-id]").forEach((el) => {
      el.addEventListener("click", () => {
        const id = el.dataset.docId;
        state.docId = id;
        $("docFilter").value = id;
        loadGraph();
      });
    });
  }

  async function loadGraph(centerOverride) {
    if (centerOverride !== undefined) state.centerId = centerOverride;
    const params = new URLSearchParams();
    if (state.centerId) { params.set("center_id", state.centerId); params.set("hops", "2"); }
    if (state.activeTypes.size && state.activeTypes.size < ONT.object_types.length) {
      params.set("types", Array.from(state.activeTypes).join(","));
    }
    if (state.minConf > 0) params.set("min_conf", String(state.minConf));
    if (state.docId) params.set("doc_id", state.docId);
    params.set("limit", "250");

    const data = await api("/api/graph?" + params.toString());
    const prevPos = new Map(state.nodes.map((n) => [n.entity_id, { x: n.x, y: n.y, vx: n.vx, vy: n.vy, pinned: n.pinned }]));

    const W = Math.max(canvas.clientWidth, 600);
    const H = Math.max(canvas.clientHeight, 400);
    state.nodes = (data.nodes || []).map((n, i) => {
      const old = prevPos.get(n.entity_id);
      const angle = (2 * Math.PI * i) / Math.max(data.nodes.length, 1);
      const radius = Math.min(W, H) * (0.18 + (i % 5) * 0.055);
      return {
        ...n,
        x: old ? old.x : Math.cos(angle) * radius,
        y: old ? old.y : Math.sin(angle) * radius,
        vx: old ? old.vx : 0,
        vy: old ? old.vy : 0,
        pinned: old ? old.pinned : false,
        radius: Math.min(20, 8 + Math.sqrt(n.degree || 0) * 2.2),
      };
    });
    state.nodeById = new Map(state.nodes.map((n) => [n.entity_id, n]));
    state.edges = (data.edges || []).filter((e) => state.nodeById.has(e.source_id) && state.nodeById.has(e.target_id));

    $("emptyState").classList.toggle("hidden", state.nodes.length > 0 || (state.stats && state.stats.entities > 0));
    $("graphStatus").textContent = `${state.nodes.length} nodes · ${state.edges.length} edges` + (data.truncated ? " (capped)" : "");
    renderTable();
    if (!prevPos.size && state.nodes.length) fitView();
  }

  function renderTypeFilters(counts) {
    const el = $("typeFilters");
    el.innerHTML = ONT.object_types.map((t) => {
      const active = state.activeTypes.has(t.name) ? "active" : "";
      const c = counts[t.name] || 0;
      return `
        <div class="type-chip ${active}" data-type="${esc(t.name)}">
          <span class="dot" style="background:${t.color}"></span>
          <span>${esc(t.label)}</span>
          <span class="chip-count">${c}</span>
        </div>
      `;
    }).join("");
    el.querySelectorAll("[data-type]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const t = chip.dataset.type;
        if (state.activeTypes.has(t)) state.activeTypes.delete(t);
        else state.activeTypes.add(t);
        if (state.activeTypes.size === 0) ONT.object_types.forEach((o) => state.activeTypes.add(o.name));
        chip.classList.toggle("active");
        renderTypeFilters(state.stats?.entities_by_type || {});
        loadGraph();
      });
    });
  }

  function renderTopHubs(hubs) {
    const el = $("topHubs");
    if (!hubs.length) { el.innerHTML = `<div class="muted-sm">No hubs yet.</div>`; return; }
    el.innerHTML = hubs.map((h) => `
      <div class="hub-row" data-eid="${esc(h.entity_id)}">
        <span class="hub-name">
          <span class="dot" style="background:${COLOR_MAP[h.object_type] || "#94a3b8"}"></span>
          <span>${esc(h.display_name)}</span>
        </span>
        <span class="hub-deg">${h.degree} links · ${h.source_doc_count} doc</span>
      </div>
    `).join("");
    el.querySelectorAll("[data-eid]").forEach((r) => {
      r.addEventListener("click", () => inspectEntity(r.dataset.eid, true));
    });
  }

  function renderTable() {
    const tbody = $("objectTableBody");
    const sorted = [...state.nodes].sort((a, b) => (b.degree || 0) - (a.degree || 0));
    tbody.innerHTML = sorted.map((n) => {
      const props = Object.entries(n.properties || {})
        .filter(([k]) => !["source_column", "sha256", "doc_id"].includes(k))
        .slice(0, 3)
        .map(([k, v]) => `${k}=${v}`).join(", ");
      return `
        <tr data-eid="${esc(n.entity_id)}">
          <td><strong>${esc(n.display_name)}</strong>${n.is_bridge ? ` <span class="badge-bridge">BRIDGE</span>` : ""}</td>
          <td><span class="badge-type" style="background:${n.color || "#94a3b8"}">${esc(n.object_type)}</span></td>
          <td style="font-family:var(--mono)">${n.degree || 0}</td>
          <td style="font-family:var(--mono)">${n.source_doc_count || 1}</td>
          <td>${(n.markings || []).map((m) => `<span class="badge-mark">${esc(m)}</span>`).join(" ")}</td>
          <td class="muted-sm">${esc(props)}</td>
        </tr>
      `;
    }).join("");
    tbody.querySelectorAll("[data-eid]").forEach((tr) => {
      tr.addEventListener("click", () => inspectEntity(tr.dataset.eid, false));
    });
  }

  // --- Inspector ---
  async function inspectEntity(entityId, focusNode = false) {
    state.selectedNodeId = entityId;
    state.selectedEdgeId = null;
    $("inspectorKind").textContent = "ENTITY";
    const data = await api(`/api/entities/${encodeURIComponent(entityId)}`);
    const ent = data.entity;
    const prov = data.provenance || [];
    const nbrs = data.neighborhood?.nodes || [];
    const nbrEdges = data.neighborhood?.edges || [];

    const propRows = Object.entries(ent.properties || {})
      .map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</td></tr>`)
      .join("");

    const provHtml = prov.map((p) => `
      <div class="prov-card">
        <div class="prov-head">
          <span>${esc(p.filename)}</span>
          <span>${Math.round(p.confidence * 100)}%</span>
        </div>
        <div class="prov-loc">${esc(fmtLocator(p.locator))}</div>
        <div class="prov-snip">${esc(p.raw_snippet)}</div>
        <div class="prov-foot">
          <span>${esc(p.extractor_version)}</span>
          <span>sha256: ${esc((p.sha256 || "").slice(0, 10))}…</span>
        </div>
      </div>
    `).join("") || `<div class="muted-sm">No provenance recorded.</div>`;

    const nbrHtml = nbrEdges.slice(0, 20).map((e) => {
      const otherId = e.source_id === entityId ? e.target_id : e.source_id;
      const other = nbrs.find((n) => n.entity_id === otherId);
      if (!other) return "";
      return `
        <div class="nbr-row" data-edge-id="${esc(e.edge_id)}">
          <span>
            <span class="dot" style="display:inline-block;margin-right:5px;background:${COLOR_MAP[other.object_type] || "#94a3b8"}"></span>
            <strong>${esc(other.display_name)}</strong>
          </span>
          <span class="muted-sm">${esc(e.link_type)}</span>
        </div>
      `;
    }).join("");

    $("inspectorBody").innerHTML = `
      <div class="ins-badges">
        <span class="badge-type" style="background:${ent.color}">${esc(ent.object_type)}</span>
        ${(ent.markings || []).map((m) => `<span class="badge-mark">${esc(m)}</span>`).join("")}
        ${new Set(prov.map((p) => p.doc_id)).size >= 2 ? `<span class="badge-bridge">MULTI-FILE BRIDGE</span>` : ""}
      </div>
      <div class="ins-title">${esc(ent.display_name)}</div>
      <div class="ins-key">${esc(ent.canonical_key)}</div>
      <div class="ins-actions">
        <button class="btn btn-primary btn-sm" id="btnExpandEnt">Expand 2-Hops</button>
        <button class="btn btn-secondary btn-sm" id="btnSetA">Set Path A</button>
        <button class="btn btn-secondary btn-sm" id="btnSetB">Set Path B</button>
      </div>
      <div class="section-head"><span>PROPERTIES</span></div>
      <table class="kv-table">${propRows || `<tr><td colspan="2" class="muted-sm">No extra properties</td></tr>`}</table>
      <div class="section-head"><span>CONNECTED LINKS (${nbrEdges.length})</span></div>
      <div style="margin-bottom:12px;">${nbrHtml || `<div class="muted-sm">No links yet.</div>`}</div>
      <div class="section-head"><span>SOURCE PROVENANCE (${prov.length})</span></div>
      ${provHtml}
    `;

    $("btnExpandEnt").addEventListener("click", () => loadGraph(entityId));
    $("btnSetA").addEventListener("click", () => {
      state.pathFrom = ent;
      $("pathFromLabel").textContent = ent.display_name;
      toast(`Path A set to "${ent.display_name}"`);
    });
    $("btnSetB").addEventListener("click", () => {
      state.pathTo = ent;
      $("pathToLabel").textContent = ent.display_name;
      toast(`Path B set to "${ent.display_name}"`);
    });
    $("inspectorBody").querySelectorAll("[data-edge-id]").forEach((el) => {
      el.addEventListener("click", () => inspectEdge(el.dataset.edgeId));
    });

    if (focusNode && state.nodeById.has(entityId)) {
      const n = state.nodeById.get(entityId);
      state.cam.x = -n.x * state.cam.z;
      state.cam.y = -n.y * state.cam.z;
    }
  }

  async function inspectEdge(edgeId) {
    state.selectedEdgeId = edgeId;
    state.selectedNodeId = null;
    $("inspectorKind").textContent = "RELATIONSHIP";
    const data = await api(`/api/edges/${encodeURIComponent(edgeId)}/provenance`);
    const e = data.edge;
    const src = data.source || {};
    const tgt = data.target || {};
    const prov = data.provenance || [];

    const propRows = Object.entries(e.properties || {})
      .map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");

    const provHtml = prov.map((p) => `
      <div class="prov-card">
        <div class="prov-head">
          <span>${esc(p.filename)}</span>
          <span>${Math.round(p.confidence * 100)}%</span>
        </div>
        <div class="prov-loc">${esc(fmtLocator(p.locator))}</div>
        <div class="prov-snip">${esc(p.raw_snippet)}</div>
        <div class="prov-foot">
          <span>${esc(p.extractor_version)}</span>
          <span>${esc(p.subject_kind)}</span>
        </div>
      </div>
    `).join("");

    $("inspectorBody").innerHTML = `
      <div class="ins-badges">
        <span class="badge-type" style="background:#38bdf8">${esc(e.link_type)}</span>
        <span class="badge-mark">${esc(e.discovery_method)}</span>
        ${(e.markings || []).map((m) => `<span class="badge-mark">${esc(m)}</span>`).join("")}
      </div>
      <div class="ins-title" style="font-size:14px;">
        <a href="#" id="edgeSrcLink" style="color:${COLOR_MAP[src.object_type] || "#38bdf8"}">${esc(src.display_name || e.source_id)}</a>
        <span style="color:var(--muted)"> → </span>
        <a href="#" id="edgeTgtLink" style="color:${COLOR_MAP[tgt.object_type] || "#38bdf8"}">${esc(tgt.display_name || e.target_id)}</a>
      </div>
      <div class="field-label">Confidence: <strong>${Math.round(e.confidence * 100)}%</strong> · Evidence count: <strong>${e.evidence_count}</strong></div>
      <div class="conf-bar"><div class="conf-fill" style="width:${Math.round(e.confidence * 100)}%"></div></div>
      ${propRows ? `<div class="section-head"><span>EDGE PROPERTIES</span></div><table class="kv-table">${propRows}</table>` : ""}
      <div class="section-head"><span>VERBATIM EVIDENCE (${prov.length})</span></div>
      ${provHtml}
    `;

    $("edgeSrcLink").addEventListener("click", (ev) => { ev.preventDefault(); inspectEntity(e.source_id, true); });
    $("edgeTgtLink").addEventListener("click", (ev) => { ev.preventDefault(); inspectEntity(e.target_id, true); });
  }

  // --- Upload & Actions ---
  async function uploadFiles(fileList) {
    if (!fileList || !fileList.length) return;
    const fd = new FormData();
    for (const f of fileList) fd.append("files", f);
    fd.append("markings", $("markingSelect").value);
    toast(`Ingesting ${fileList.length} file(s)…`);
    try {
      const res = await api("/api/upload", { method: "POST", body: fd });
      const idx = res.results.filter((r) => r.status === "indexed").length;
      const dup = res.results.filter((r) => r.status === "duplicate").length;
      const fail = res.results.filter((r) => r.status === "failed").length;
      toast(`Done: ${idx} indexed, ${dup} duplicate, ${fail} DLQ failed · ${res.cross_links_updated} cross-links`);
      await refreshAll();
    } catch (err) {
      toast(`Upload error: ${err.message}`, 4500);
    }
  }

  $("quickFileInput").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });
  $("panelFileInput").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });

  const dz = $("dropZone");
  ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("drag"); }));
  dz.addEventListener("drop", (e) => uploadFiles(e.dataTransfer.files));

  async function loadGolden() {
    toast("Loading multi-format Golden Investigation Pack…");
    try {
      const res = await api("/api/load-golden", { method: "POST" });
      toast(`Golden Pack ready: ${res.stats.entities} entities · ${res.stats.edges} links · ${res.stats.cross_file_bridges} cross-file bridges`);
      state.centerId = null;
      await refreshAll();
      fitView();
    } catch (err) {
      toast(`Failed: ${err.message}`, 4500);
    }
  }
  $("btnLoadGolden").addEventListener("click", loadGolden);
  $("btnEmptyGolden").addEventListener("click", loadGolden);

  $("btnReset").addEventListener("click", async () => {
    if (!confirm("Clear all ingested documents, entities, and links from this workspace?")) return;
    await api("/api/reset", { method: "POST" });
    state.centerId = null;
    state.selectedNodeId = null;
    state.selectedEdgeId = null;
    state.highlightNodes.clear();
    state.highlightEdges.clear();
    $("inspectorBody").innerHTML = `<div class="inspector-placeholder">Workspace cleared. Upload files or load the Golden Pack.</div>`;
    await refreshAll();
    toast("Workspace cleared.");
  });

  // Filters & Shortest Path
  $("btnAllTypes").addEventListener("click", () => {
    ONT.object_types.forEach((t) => state.activeTypes.add(t.name));
    renderTypeFilters(state.stats?.entities_by_type || {});
    loadGraph();
  });
  $("confSlider").addEventListener("input", (e) => {
    state.minConf = parseFloat(e.target.value);
    $("confVal").textContent = state.minConf.toFixed(2);
    loadGraph();
  });
  $("docFilter").addEventListener("change", (e) => { state.docId = e.target.value; loadGraph(); });

  $("btnFindPath").addEventListener("click", async () => {
    if (!state.pathFrom || !state.pathTo) {
      toast("Select Path A and Path B from any node inspector first.");
      return;
    }
    const res = await api(`/api/shortest-path?source=${encodeURIComponent(state.pathFrom.entity_id)}&target=${encodeURIComponent(state.pathTo.entity_id)}`);
    state.highlightNodes = new Set(res.node_ids || []);
    state.highlightEdges = new Set(res.edge_ids || []);
    if (res.found) $("pathResult").textContent = `Connected in ${res.hops} hop(s)!`;
    else $("pathResult").textContent = "No path found within 6 hops.";
  });
  $("btnClearPath").addEventListener("click", () => {
    state.pathFrom = null; state.pathTo = null;
    state.highlightNodes.clear(); state.highlightEdges.clear();
    $("pathFromLabel").textContent = "Click node → Set A";
    $("pathToLabel").textContent = "Click node → Set B";
    $("pathResult").textContent = "";
  });

  // Search
  async function runSearch() {
    const q = $("searchInput").value.trim();
    const res = await api(`/api/search?q=${encodeURIComponent(q)}&limit=50`);
    $("searchMeta").textContent = `${res.entities.length} entity hits · ${res.chunks.length} text snippet hits`;
    const el = $("searchResults");
    const entHtml = res.entities.map((ent) => `
      <div class="card-item" data-eid="${esc(ent.entity_id)}">
        <div class="card-title">
          <span class="dot" style="background:${COLOR_MAP[ent.object_type] || "#94a3b8"}"></span>
          <span>${esc(ent.display_name)}</span>
        </div>
        <div class="card-meta">${esc(ent.object_type)} · ${ent.degree || 0} links · ${ent.source_doc_count || 1} doc(s)</div>
      </div>
    `).join("");
    const chunkHtml = res.chunks.map((ch) => `
      <div class="card-item">
        <div class="card-title"><span class="status-pill status-indexed">TEXT</span>${esc(ch.filename)}</div>
        <div class="card-meta">${esc(fmtLocator(ch.locator))}</div>
        <div class="card-snip">${esc(ch.snippet)}</div>
      </div>
    `).join("");
    el.innerHTML = entHtml + chunkHtml || `<div class="muted-sm" style="padding:8px;">No matches.</div>`;
    el.querySelectorAll("[data-eid]").forEach((c) => {
      c.addEventListener("click", () => inspectEntity(c.dataset.eid, true));
    });
  }
  $("btnSearch").addEventListener("click", runSearch);
  $("searchInput").addEventListener("keydown", (e) => { if (e.key === "Enter") runSearch(); });

  // Canvas Tools
  $("btnFullGraph").addEventListener("click", () => { state.centerId = null; loadGraph(null); });
  $("btnFitView").addEventListener("click", fitView);
  $("btnToggleLabels").addEventListener("click", (e) => { state.showLabels = !state.showLabels; e.target.classList.toggle("active", state.showLabels); });
  $("btnTogglePhysics").addEventListener("click", (e) => { state.physics = !state.physics; e.target.classList.toggle("active", state.physics); });

  // --- Interactive Force-Directed Canvas ---
  function resizeCanvas() {
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, rect.width * dpr);
    canvas.height = Math.max(1, rect.height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  window.addEventListener("resize", resizeCanvas);

  function screenToWorld(sx, sy) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    return {
      x: (sx - w / 2 - state.cam.x) / state.cam.z,
      y: (sy - h / 2 - state.cam.y) / state.cam.z,
    };
  }

  function fitView() {
    if (!state.nodes.length) return;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of state.nodes) {
      minX = Math.min(minX, n.x); maxX = Math.max(maxX, n.x);
      minY = Math.min(minY, n.y); maxY = Math.max(maxY, n.y);
    }
    const spanX = Math.max(120, maxX - minX + 100);
    const spanY = Math.max(120, maxY - minY + 100);
    const z = Math.min(1.6, Math.max(0.25, Math.min(canvas.clientWidth / spanX, canvas.clientHeight / spanY)));
    state.cam.z = z;
    state.cam.x = -((minX + maxX) / 2) * z;
    state.cam.y = -((minY + maxY) / 2) * z;
  }

  function stepPhysics() {
    if (!state.physics || state.nodes.length < 2) return;
    const nodes = state.nodes;
    const nLen = nodes.length;
    const repulse = 3800;
    const springK = 0.018;
    const restLen = 92;
    const damping = 0.82;

    for (let i = 0; i < nLen; i++) {
      const a = nodes[i];
      if (a.pinned) continue;
      // Gentle center gravity
      a.vx -= a.x * 0.0028;
      a.vy -= a.y * 0.0028;
      for (let j = i + 1; j < nLen; j++) {
        const b = nodes[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let d2 = dx * dx + dy * dy + 1;
        if (d2 > 220000) continue;
        const f = repulse / d2;
        const d = Math.sqrt(d2);
        const fx = (dx / d) * f;
        const fy = (dy / d) * f;
        if (!a.pinned) { a.vx += fx; a.vy += fy; }
        if (!b.pinned) { b.vx -= fx; b.vy -= fy; }
      }
    }

    for (const e of state.edges) {
      const a = state.nodeById.get(e.source_id);
      const b = state.nodeById.get(e.target_id);
      if (!a || !b) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.sqrt(dx * dx + dy * dy) || 1;
      const force = (dist - restLen) * springK;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      if (!a.pinned) { a.vx += fx; a.vy += fy; }
      if (!b.pinned) { b.vx -= fx; b.vy -= fy; }
    }

    for (const n of nodes) {
      if (n.pinned) continue;
      n.vx = Math.max(-18, Math.min(18, n.vx * damping));
      n.vy = Math.max(-18, Math.min(18, n.vy * damping));
      n.x += n.vx;
      n.y += n.vy;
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
      const a = state.nodeById.get(e.source_id);
      const b = state.nodeById.get(e.target_id);
      if (!a || !b) continue;

      const isSel = state.selectedEdgeId === e.edge_id || state.hoveredEdge === e;
      const isPath = state.highlightEdges.has(e.edge_id);
      ctx.save();
      ctx.beginPath();
      if (e.discovery_method === "id_pivot") {
        ctx.setLineDash([6, 4]);
        ctx.strokeStyle = isSel || isPath ? "#fbbf24" : "rgba(245, 158, 11, 0.72)";
      } else if (e.discovery_method === "mention") {
        ctx.setLineDash([2, 4]);
        ctx.strokeStyle = isSel || isPath ? "#38bdf8" : "rgba(56, 189, 248, 0.48)";
      } else {
        ctx.setLineDash([]);
        ctx.strokeStyle = isSel || isPath ? "#38bdf8" : "rgba(148, 163, 184, 0.36)";
      }
      ctx.lineWidth = isPath ? 3.2 : (isSel ? 2.6 : 1.3);
      if (hasPath && !isPath) ctx.globalAlpha = 0.14;
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();

      // Tiny arrow head for directed links
      if (e.directed && (isSel || isPath || state.cam.z > 0.6)) {
        const ang = Math.atan2(b.y - a.y, b.x - a.x);
        const ax = b.x - Math.cos(ang) * (b.radius + 4);
        const ay = b.y - Math.sin(ang) * (b.radius + 4);
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(ax - Math.cos(ang - 0.45) * 6, ay - Math.sin(ang - 0.45) * 6);
        ctx.lineTo(ax - Math.cos(ang + 0.45) * 6, ay - Math.sin(ang + 0.45) * 6);
        ctx.closePath();
        ctx.fillStyle = ctx.strokeStyle;
        ctx.fill();
      }
      ctx.restore();
    }

    // Nodes
    for (const n of state.nodes) {
      const isSel = state.selectedNodeId === n.entity_id || state.hoveredNode === n;
      const isPath = state.highlightNodes.has(n.entity_id);
      ctx.save();
      if (hasPath && !isPath) ctx.globalAlpha = 0.2;

      // Multi-file bridge ring
      if (n.is_bridge) {
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.radius + 4.5, 0, Math.PI * 2);
        ctx.strokeStyle = "#f59e0b";
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      // Selection / shortest-path glow
      if (isSel || isPath) {
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.radius + 7, 0, Math.PI * 2);
        ctx.fillStyle = isPath ? "rgba(56, 189, 248, 0.28)" : "rgba(56, 189, 248, 0.22)";
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(n.x, n.y, n.radius, 0, Math.PI * 2);
      ctx.fillStyle = n.color || COLOR_MAP[n.object_type] || "#94a3b8";
      ctx.fill();
      ctx.lineWidth = isSel ? 2.5 : 1.2;
      ctx.strokeStyle = isSel ? "#ffffff" : "#0b111d";
      ctx.stroke();

      if (state.showLabels && (state.cam.z > 0.48 || isSel || isPath || n.is_bridge)) {
        ctx.font = `${isSel || n.is_bridge ? "600" : "500"} 11px system-ui, sans-serif`;
        ctx.textAlign = "center";
        const label = n.display_name.length > 26 ? n.display_name.slice(0, 24) + "…" : n.display_name;
        ctx.fillStyle = "rgba(7, 11, 20, 0.8)";
        const tw = ctx.measureText(label).width;
        ctx.fillRect(n.x - tw / 2 - 3, n.y + n.radius + 4, tw + 6, 14);
        ctx.fillStyle = "#e2e8f0";
        ctx.fillText(label, n.x, n.y + n.radius + 15);
      }
      ctx.restore();
    }
    ctx.restore();
  }

  function loop() {
    stepPhysics();
    draw();
    requestAnimationFrame(loop);
  }

  function hitNode(wx, wy) {
    for (let i = state.nodes.length - 1; i >= 0; i--) {
      const n = state.nodes[i];
      const dx = wx - n.x, dy = wy - n.y;
      if (dx * dx + dy * dy <= (n.radius + 5) * (n.radius + 5)) return n;
    }
    return null;
  }

  function hitEdge(wx, wy) {
    const tol = 6 / state.cam.z;
    for (const e of state.edges) {
      const a = state.nodeById.get(e.source_id);
      const b = state.nodeById.get(e.target_id);
      if (!a || !b) continue;
      const dx = b.x - a.x, dy = b.y - a.y;
      const l2 = dx * dx + dy * dy;
      if (!l2) continue;
      let t = ((wx - a.x) * dx + (wy - a.y) * dy) / l2;
      t = Math.max(0, Math.min(1, t));
      const px = a.x + t * dx, py = a.y + t * dy;
      if (Math.hypot(wx - px, wy - py) <= tol) return e;
    }
    return null;
  }

  let dragMode = null, dragNode = null, lastX = 0, lastY = 0, moved = false;

  canvas.addEventListener("mousedown", (e) => {
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left, sy = e.clientY - rect.top;
    const w = screenToWorld(sx, sy);
    lastX = sx; lastY = sy; moved = false;
    const n = hitNode(w.x, w.y);
    if (n) { dragMode = "node"; dragNode = n; }
    else { dragMode = "pan"; }
  });

  canvas.addEventListener("mousemove", (e) => {
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left, sy = e.clientY - rect.top;
    if (dragMode === "node" && dragNode) {
      moved = true;
      const w = screenToWorld(sx, sy);
      dragNode.x = w.x; dragNode.y = w.y; dragNode.pinned = true;
      return;
    }
    if (dragMode === "pan") {
      moved = true;
      state.cam.x += sx - lastX;
      state.cam.y += sy - lastY;
      lastX = sx; lastY = sy;
      return;
    }
    const w = screenToWorld(sx, sy);
    const n = hitNode(w.x, w.y);
    const ed = n ? null : hitEdge(w.x, w.y);
    state.hoveredNode = n;
    state.hoveredEdge = ed;
    const tip = $("tooltip");
    if (n) {
      tip.innerHTML = `<strong>${esc(n.display_name)}</strong><br/><span style="color:var(--muted)">${esc(n.object_type)} · ${n.degree || 0} links · ${n.source_doc_count || 1} doc(s)</span>${n.is_bridge ? `<br/><span style="color:#fbbf24">★ Cross-File Bridge</span>` : ""}`;
      tip.style.left = `${sx + 14}px`; tip.style.top = `${sy + 14}px`;
      tip.classList.remove("hidden");
    } else if (ed) {
      tip.innerHTML = `<strong>${esc(ed.link_type)}</strong><br/><span style="color:var(--muted)">${esc(ed.discovery_method)} · ${Math.round(ed.confidence * 100)}% · ${ed.evidence_count} ev</span>`;
      tip.style.left = `${sx + 14}px`; tip.style.top = `${sy + 14}px`;
      tip.classList.remove("hidden");
    } else {
      tip.classList.add("hidden");
    }
  });

  window.addEventListener("mouseup", () => {
    if (!moved && dragMode === "node" && dragNode) {
      inspectEntity(dragNode.entity_id, false);
    } else if (!moved && dragMode === "pan" && state.hoveredEdge) {
      inspectEdge(state.hoveredEdge.edge_id);
    }
    dragMode = null; dragNode = null;
  });

  canvas.addEventListener("dblclick", (e) => {
    const rect = canvas.getBoundingClientRect();
    const w = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    const n = hitNode(w.x, w.y);
    if (n) { loadGraph(n.entity_id); toast(`Focused 2-hop neighborhood of "${n.display_name}"`); }
  });

  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.12 : 0.89;
    state.cam.z = Math.max(0.18, Math.min(3.5, state.cam.z * factor));
  }, { passive: false });

  // Boot
  resizeCanvas();
  refreshAll();
  loop();
})();
