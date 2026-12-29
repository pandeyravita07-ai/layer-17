(() => {
  const $ = (id) => document.getElementById(id);
  const isNativeWebView = () =>
    location.protocol === "capacitor:" ||
    (location.hostname === "localhost" && !location.port);

  const nativeWebView = isNativeWebView();
  const savedBridgeUrl = localStorage.getItem("bridge_base_url") || "";
  const bridgeDefaultUrl = nativeWebView ? "http://localhost:8787" : "";
  const initialBridgeUrl = nativeWebView && savedBridgeUrl === "http://127.0.0.1:8787"
    ? bridgeDefaultUrl
    : (savedBridgeUrl || bridgeDefaultUrl);

  const state = {
    baseUrl: initialBridgeUrl,
    token: sessionStorage.getItem("bridge_token") || "",
    connected: false,
    orchestratorConnected: false,
    authOk: false,
    loading: false,
    health: null,
    lastError: "",
    agents: [],
    tasks: [],
    artifacts: [],
    events: [],
    alerts: [],
    recoveries: [],
    decisions: [],
    providers: [],
    models: [],
    rules: { auto_fallback: true },
    switches: [],
    products: [],
    selectedAgentId: null,
    previewProductId: "",
    previewMode: "desktop",
    pendingConfirm: null,
  };

  // Show the actual active URL in Settings; a placeholder is not a saved value.
  $("cfgBaseUrl").value = state.baseUrl;

  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function urlFor(path) {
    const base = (state.baseUrl || "").replace(/\/+$/, "");
    return base ? `${base}${path}` : path;
  }

  function toast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 2800);
  }

  function showConfirm(title, text, onOk) {
    $("confirmTitle").textContent = title;
    $("confirmText").textContent = text;
    state.pendingConfirm = onOk;
    $("confirmModal").classList.remove("hidden");
  }

  function setConnBanner(show, title, text, isErr = false) {
    const b = $("connBanner");
    if (!show) { b.classList.add("hidden"); return; }
    b.classList.remove("hidden");
    b.classList.toggle("error", isErr);
    $("bannerTitle").textContent = title;
    $("bannerText").textContent = text;
  }

  async function api(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
    if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
    let res;
    try {
      res = await fetch(urlFor(path), Object.assign({}, opts, { headers }));
    } catch (err) {
      throw new Error(`Network error: ${err.message || "Bridge request failed"}`);
    }
    let data;
    try {
      data = await res.json();
    } catch {
      data = { ok: false, error: `invalid_server_response_http_${res.status}` };
    }
    if (!res.ok || data?.ok === false) {
      const rawMessage = data?.error || data?.message || `http_${res.status}`;
      const error = new Error(String(rawMessage).replaceAll("_", " "));
      error.status = res.status;
      throw error;
    }
    return data;
  }

  function goView(name) {
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view${name}`));
    document.querySelectorAll(".nav-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === name);
    });
    $("moreSheet").classList.add("hidden");
    $("moreNavBtn").classList.remove("active");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function loadAll() {
    if (state.loading) return;
    state.loading = true;
    $("refreshBtn").disabled = true;
    try {
      let h;
      try {
        const response = await fetch(urlFor("/api/v1/health"));
        if (!response.ok) throw new Error(`health_http_${response.status}`);
        h = await response.json();
        if (!h.ok) throw new Error(h.error || "bridge_health_check_failed");
      } catch (err) {
        state.connected = false;
        state.orchestratorConnected = false;
        state.authOk = false;
        state.health = null;
        state.lastError = `Cannot reach Bridge at ${urlFor("/api/v1/health")} (${err.message})`;
        $("healthDot").className = "status-dot err";
        $("healthLabel").textContent = "Bridge offline";
        $("adapterChip").textContent = "Adapter: unavailable";
        setConnBanner(true, "Bridge disconnected", state.lastError, true);
        renderDiagnostics();
        return;
      }

      state.connected = true;
      state.orchestratorConnected = !!h.orchestrator?.connected;
      state.health = h;
      state.lastError = "";
      const adapter = h.orchestrator?.adapter || "unknown";
      $("adapterChip").textContent = `${adapter} · ${state.orchestratorConnected ? "backend live" : "backend offline"}`;

      if (!state.token) {
        state.authOk = false;
        $("healthDot").className = "status-dot";
        $("healthLabel").textContent = "Bridge online · token needed";
        setConnBanner(true, "Bridge is online — authentication needed", "Enter the local Bridge session token in Settings to load company data.", false);
        renderDiagnostics();
        return;
      }

      try {
        const [ag, tk, ar, ev, al, rc, dc, pv, md, rl, sw, pr] = await Promise.all([
          api("/api/v1/agents"), api("/api/v1/tasks"), api("/api/v1/artifacts"),
          api("/api/v1/timeline"), api("/api/v1/alerts"), api("/api/v1/recoveries"),
          api("/api/v1/decisions"), api("/api/v1/providers"), api("/api/v1/models"),
          api("/api/v1/routing/rules"), api("/api/v1/routing/switches"), api("/api/v1/products"),
        ]);
        state.authOk = true;
        state.agents = ag.agents || [];
        state.tasks = tk.tasks || [];
        state.artifacts = ar.artifacts || [];
        state.events = ev.events || [];
        state.alerts = al.alerts || [];
        state.recoveries = rc.recoveries || [];
        state.decisions = dc.decisions || [];
        state.providers = pv.providers || [];
        state.models = md.models || [];
        state.rules = rl.rules || { auto_fallback: true };
        state.switches = sw.switches || [];
        state.products = pr.products || [];

        if (state.orchestratorConnected) {
          $("healthDot").className = "status-dot ok";
          $("healthLabel").textContent = `Orchestrator live · v${state.health.version}`;
          setConnBanner(false);
        } else {
          $("healthDot").className = "status-dot";
          $("healthLabel").textContent = "Bridge online · backend offline";
          setConnBanner(true, "Bridge is online — Orchestrator is not connected", "Local Bridge records are available, but live company agents and real task execution are not connected yet.", false);
        }
        renderAll();
      } catch (err) {
        state.authOk = false;
        state.lastError = err.message;
        $("healthDot").className = "status-dot err";
        $("healthLabel").textContent = err.status === 401 ? "Authentication failed" : "Data load failed";
        setConnBanner(true, err.status === 401 ? "Authentication failed" : "Could not load Bridge data", err.message, true);
        renderDiagnostics();
      }
    } finally {
      state.loading = false;
      $("refreshBtn").disabled = false;
    }
  }

  function renderAll() {
    renderDashboard();
    renderAgents();
    renderWorkspace();
    renderStudio();
    renderModels();
    renderProducts();
    renderActivity();
    renderAlerts();
    renderDiagnostics();
  }

  function renderDashboard() {
    const running = state.tasks.filter((t) => t.status === "running").length;
    const openAlerts = state.alerts.filter((t) => !t.acked).length;
    $("kpiGrid").innerHTML = [
      { value: state.agents.length, label: "Agents" },
      { value: running, label: "Running tasks" },
      { value: state.tasks.length, label: "All tasks" },
      { value: openAlerts, label: "Open alerts" },
    ].map((k) => `<div class="kpi"><div class="val">${k.value}</div><div class="lbl">${k.label}</div></div>`).join("");
    $("dashboardAgents").innerHTML = state.agents.length
      ? state.agents.slice(0, 4).map((a) => `<div class="item"><div class="item-top"><strong>${esc(a.name)}</strong><span class="pill ${esc(a.status)}">${esc(a.status)}</span></div><div class="muted">${esc(a.model || "Model not assigned")} · ${esc(a.provider || "Provider unavailable")}</div></div>`).join("")
      : `<div class="empty-state">No agents are registered yet. When the Orchestrator Bridge is connected, your live agents will appear here.</div>`;
    const open = state.alerts.filter((a) => !a.acked);
    $("dashboardAlerts").innerHTML = open.length
      ? open.slice(0, 3).map((a) => `<div class="item"><div class="item-top"><strong>${esc(a.title)}</strong><span class="pill ${esc(a.severity)}">${esc(a.severity)}</span></div><div class="muted">${esc(a.message)}</div></div>`).join("")
      : `<div class="empty-state">You're clear. No open alerts right now.</div>`;
  }

  function renderAgents() {
    $("agentsTotalBadge").textContent = state.agents.length;
    $("agentsList").innerHTML = state.agents.length
      ? state.agents.map((a) => `
        <div class="item">
          <div class="item-top">
            <strong>${esc(a.name)}</strong>
            <span class="pill ${esc(a.status)}">${esc(a.status)}</span>
          </div>
          <div class="muted">ID: ${esc(a.id)} • Model: ${esc(a.model || "unavailable")}</div>
          <div class="btn-group">
            <button class="btn sm primary open-ws" data-id="${esc(a.id)}">Open Workspace</button>
          </div>
        </div>`).join("")
      : `<div class="empty-state">No agents registered yet. Once your Business Orchestrator registers agents, they will appear here automatically.</div>`;
    document.querySelectorAll(".open-ws").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.selectedAgentId = btn.dataset.id;
        $("agentWorkspace").classList.remove("hidden");
        renderWorkspace();
      })
    );
  }

  function renderWorkspace() {
    if (!state.selectedAgentId) return;
    const ag = state.agents.find((a) => a.id === state.selectedAgentId);
    if (!ag) return;
    $("wsTitle").textContent = ag.name;
    $("wsSubtitle").textContent = `${ag.id} • ${ag.status}`;
    const tasks = state.tasks.filter((t) => t.agent_id === ag.id);
    const arts = state.artifacts.filter((a) => a.agent_id === ag.id);
    const evs = state.events.filter((e) => e.agent_id === ag.id);
    const verified = arts.find((a) => a.verified);

    $("wsBody").innerHTML = `
      <div class="ws-block">
        <div class="ws-block-title">Live Status</div>
        <div class="kv-list">
          <div class="kv"><span>Status</span><span class="pill ${esc(ag.status)}">${esc(ag.status)}</span></div>
          <div class="kv"><span>Model</span><span>${esc(ag.model || "unavailable")}</span></div>
          <div class="kv"><span>Provider</span><span>${esc(ag.provider || "unavailable")}</span></div>
          <div class="kv"><span>Heartbeat</span><span>${esc(ag.last_heartbeat || "unavailable")}</span></div>
        </div>
        ${ag.progress != null ? `<div class="progress-bar" style="margin-top:8px"><div class="progress-fill" style="width:${Math.min(100, Math.max(0, Number(ag.progress)))}%"></div></div>` : ""}
        <div class="list" style="margin-top:10px">
          ${tasks.length ? tasks.map((t) => {
            const actionsByStatus = {
              queued: ["start", "cancel"],
              running: ["pause", "cancel"],
              paused: ["resume", "cancel"],
              failed: ["retry", "cancel"],
            };
            const actions = actionsByStatus[String(t.status || "").toLowerCase()] || [];
            const labels = { start: "Start", pause: "Pause", resume: "Resume", retry: "Retry", cancel: "Cancel" };
            return `
              <div class="item">
                <div class="item-top"><strong>${esc(t.title)}</strong><span class="pill ${esc(t.status)}">${esc(t.status)}</span></div>
                <div class="muted">Priority: ${esc(t.priority || "normal")} • Model: ${esc(t.model || "auto")}</div>
                <div class="btn-group">
                  ${actions.map((action) => `<button class="btn sm ${action === "cancel" ? "danger" : ""} ctrl-btn" data-tid="${esc(t.id)}" data-act="${action}">${labels[action]}</button>`).join("")}
                </div>
                ${`This only changes the Bridge task record. Live worker start, pause, retry and cancel are not wired to the Orchestrator yet.`}
              </div>`;
          }).join("") : `<div class="empty-state">No tasks assigned to this agent.</div>`}
        </div>
      </div>

      <div class="ws-block">
        <div class="ws-block-title">Latest Artifact Preview</div>
        ${verified
          ? `<iframe class="preview-frame" sandbox="allow-scripts" title="Sandboxed artifact preview" referrerpolicy="no-referrer" src="${esc(urlFor(`/preview/${encodeURIComponent(verified.id)}/`))}"></iframe>`
          : `<div class="empty-state">No verified live preview artifact for this agent yet.</div>`}
        <div class="list" style="margin-top:8px">
          ${evs.length ? evs.slice(0, 10).map((e) => `<div class="item"><strong>${esc(e.type)}</strong><div class="muted">${esc(e.timestamp)}</div></div>`).join("") : `<div class="empty-state">No execution events yet.</div>`}
        </div>
      </div>

      <div class="ws-block">
        <div class="ws-block-title">Final Result</div>
        <div class="list">
          ${arts.length ? arts.map((a) => `
            <div class="item">
              <div class="item-top"><strong>${esc(a.id)}</strong><span class="pill ${a.verified ? "verified" : "warning"}">${a.verified ? "verified" : "missing"}</span></div>
              <div class="muted">${esc(a.path)} • v${esc(a.version)}</div>
              ${a.verified ? `<div class="btn-group">
                <a class="btn sm" target="_blank" rel="noopener" href="${esc(urlFor(`/preview/${encodeURIComponent(a.id)}`))}">Preview</a>
                <a class="btn sm" target="_blank" rel="noopener" href="${esc(urlFor(`/api/v1/artifacts/${encodeURIComponent(a.id)}/download`))}">Download</a>
              </div>` : ""}
            </div>`).join("") : `<div class="empty-state">No deliverables registered yet.</div>`}
        </div>
      </div>
    `;

    document.querySelectorAll(".ctrl-btn").forEach((btn) =>
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          await api(`/api/v1/tasks/${encodeURIComponent(btn.dataset.tid)}/control`, {
            method: "POST",
            body: JSON.stringify({ action: btn.dataset.act }),
          });
          toast(`Bridge task record updated: ${btn.dataset.act}`);
          await loadAll();
        } catch (err) {
          toast(err.message);
          btn.disabled = false;
        }
      })
    );
  }

  function renderStudio() {
    const sel = $("studioPreviewSelect");
    const opts = [`<option value="">Select a product to preview…</option>`].concat(
      state.products.map((p) => `<option value="${esc(p.id)}" ${p.id === state.previewProductId ? "selected" : ""}>${esc(p.name)} (v${esc(p.current_version)})</option>`)
    );
    sel.innerHTML = opts.join("");
    renderStudioFrame();
  }

  function renderStudioFrame() {
    const wrap = $("studioPreviewWrap");
    const status = $("studioPreviewStatus");
    if (!state.previewProductId) {
      status.textContent = "Choose a project to see its preview here.";
      wrap.innerHTML = `<div class="studio-preview-empty"><span class="preview-empty-icon">▣</span><strong>Your preview will appear here</strong><p>Paste HTML or upload a project, then tap Import project.</p></div>`;
      return;
    }
    const product = state.products.find((p) => p.id === state.previewProductId);
    if (!product) {
      status.textContent = "Project not found in the Product Library. Refresh and try again.";
      wrap.innerHTML = `<div class="empty-state">This project is no longer available.</div>`;
      return;
    }
    const version = product.current_version || "1.0.0";
    const src = urlFor(`/studio/preview/${encodeURIComponent(state.previewProductId)}/${encodeURIComponent(version)}/?v=${Date.now()}`);
    status.textContent = `Previewing ${product.name} · v${version}`;
    wrap.innerHTML = `<div class="studio-frame-loading" id="studioFrameLoading">Loading preview…</div><iframe class="preview-frame ${state.previewMode === "mobile" ? "mobile" : ""}" title="Project preview" referrerpolicy="no-referrer" sandbox="allow-scripts" src="${esc(src)}"></iframe>`;
    const frame = wrap.querySelector("iframe");
    frame.addEventListener("load", () => {
      const loading = $("studioFrameLoading");
      if (loading) loading.remove();
      status.textContent = `Preview loaded · ${product.name}`;
    }, { once: true });
    frame.addEventListener("error", () => {
      const loading = $("studioFrameLoading");
      if (loading) loading.textContent = "Preview failed to load. Check the Bridge connection and try Reload.";
      status.textContent = "Preview failed to load.";
    }, { once: true });
  }

  function setStudioSource(mode) {
    const paste = mode === "paste";
    $("studioPastePane").classList.toggle("hidden", !paste);
    $("studioFilePane").classList.toggle("hidden", paste);
    $("studioPasteTab").classList.toggle("active", paste);
    $("studioFileTab").classList.toggle("active", !paste);
    $("studioPasteTab").setAttribute("aria-pressed", String(paste));
    $("studioFileTab").setAttribute("aria-pressed", String(!paste));
  }

  $("studioPasteTab").onclick = () => setStudioSource("paste");
  $("studioFileTab").onclick = () => setStudioSource("file");
  $("impFile").addEventListener("change", () => {
    const file = $("impFile").files[0];
    $("studioFileInfo").textContent = file
      ? `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} MB`
      : "No file selected yet.";
  });

    function renderModels() {
    const def = state.models.find((m) => m.is_default);
    $("defaultModelChip").textContent = `Default: ${def ? def.id : "none"}`;
    $("ruleAutoFallback").checked = !!state.rules.auto_fallback;

    $("providersList").innerHTML = state.providers.length
      ? state.providers.map((p) => `
        <div class="item">
          <div class="item-top"><strong>${esc(p.name)}</strong><span class="pill ${esc(p.enabled ? p.status : "paused")}">${esc(p.enabled ? p.status : "disabled")}</span></div>
          <div class="muted">ID: ${esc(p.id)} • Auth: ${esc(p.auth_status)} • Quota: ${Object.keys(p.quota || {}).length ? esc(JSON.stringify(p.quota)) : "unavailable"}</div>
          <div class="btn-group">
            <button class="btn sm prov-toggle" data-id="${esc(p.id)}" data-en="${p.enabled ? "0" : "1"}">${p.enabled ? "Disable" : "Enable"}</button>
          </div>
        </div>`).join("")
      : `<div class="empty-state">No providers configured.</div>`;

    document.querySelectorAll(".prov-toggle").forEach((b) =>
      b.addEventListener("click", async () => {
        await api(`/api/v1/providers/${b.dataset.id}/toggle`, { method: "POST", body: JSON.stringify({ enabled: b.dataset.en === "1" }) });
        toast("Provider updated");
        loadAll();
      })
    );

    $("modelsList").innerHTML = state.models.length
      ? state.models.map((m) => `
        <div class="item">
          <div class="item-top"><strong>${esc(m.name)}</strong><span class="pill ${m.is_default ? "verified" : ""}">${m.is_default ? "default" : (m.enabled ? "enabled" : "disabled")}</span></div>
          <div class="muted">${esc(m.provider_id)} • ${esc((m.capabilities || []).join(", "))} • ${m.is_paid ? "Paid" : "Free"}</div>
          <div class="btn-group">
            ${m.is_default ? "" : `<button class="btn sm primary mod-def" data-id="${esc(m.id)}">Set Default</button>`}
            <button class="btn sm mod-toggle" data-id="${esc(m.id)}" data-en="${m.enabled ? "0" : "1"}">${m.enabled ? "Disable" : "Enable"}</button>
          </div>
        </div>`).join("")
      : `<div class="empty-state">No models registered.</div>`;

    document.querySelectorAll(".mod-def").forEach((b) =>
      b.addEventListener("click", async () => {
        await api(`/api/v1/models/${encodeURIComponent(b.dataset.id)}/default`, { method: "POST", body: "{}" });
        toast(`Default model set to ${b.dataset.id}`);
        loadAll();
      })
    );
    document.querySelectorAll(".mod-toggle").forEach((b) =>
      b.addEventListener("click", async () => {
        await api(`/api/v1/models/${encodeURIComponent(b.dataset.id)}/toggle`, { method: "POST", body: JSON.stringify({ enabled: b.dataset.en === "1" }) });
        toast("Model updated");
        loadAll();
      })
    );

    $("modProvider").innerHTML = state.providers.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
    $("switchesList").innerHTML = state.switches.length
      ? state.switches.map((s) => `<div class="item"><strong>${esc(s.from_model || "none")} → ${esc(s.to_model)}</strong><div class="muted">${esc(s.reason)} • ${esc(s.timestamp)}</div></div>`).join("")
      : `<div class="empty-state">No fallback switches recorded.</div>`;
  }

  function renderProducts() {
    const cat = $("prodCatFilter").value;
    const list = cat ? state.products.filter((p) => p.category === cat) : state.products;
    $("productsList").innerHTML = list.length
      ? list.map((p) => `
        <div class="item">
          <div class="item-top"><strong>${esc(p.name)}</strong><span class="pill">${esc(p.category)} • v${esc(p.current_version)}</span></div>
          <div class="muted">QA: ${esc(p.qa_status)} • Approval: ${esc(p.approval_status)}</div>
          <div class="btn-group">
            <button class="btn sm primary prod-prev" data-id="${esc(p.id)}">Open Preview</button>
            <a class="btn sm" target="_blank" rel="noopener" href="${esc(urlFor(`/api/v1/products/${encodeURIComponent(p.id)}/download`))}">Download</a>
            <button class="btn sm danger prod-arch" data-id="${esc(p.id)}">Archive</button>
          </div>
        </div>`).join("")
      : `<div class="empty-state">No products found in this category.</div>`;
    document.querySelectorAll(".prod-prev").forEach((b) =>
      b.addEventListener("click", () => {
        state.previewProductId = b.dataset.id;
        goView("Studio");
        renderStudio();
      })
    );
    document.querySelectorAll(".prod-arch").forEach((b) =>
      b.addEventListener("click", () =>
        showConfirm("Archive Product", "Archive this product from the active library? Version history is preserved.", async () => {
          await api(`/api/v1/products/${encodeURIComponent(b.dataset.id)}/archive`, { method: "POST", body: JSON.stringify({ archived: true }) });
          toast("Product archived");
          loadAll();
        })
      )
    );
  }

  function renderActivity() {
    renderTimeline(state.events);
    renderHistory();
  }

  function renderTimeline(events) {
    $("timelineList").innerHTML = events.length
      ? events.map((e) => `<div class="item"><div class="item-top"><strong>${esc(e.type)}</strong><span class="muted">#${e.seq}</span></div><div class="muted">${esc(e.agent_id || "system")} • ${esc(e.timestamp)}</div></div>`).join("")
      : `<div class="empty-state">No events recorded.</div>`;
  }

  function renderHistory() {
    const q = ($("historySearch").value || "").toLowerCase();
    const list = state.tasks.filter((t) => !q || `${t.title} ${t.status}`.toLowerCase().includes(q));
    $("historyList").innerHTML = list.length
      ? list.map((t) => `<div class="item"><div class="item-top"><strong>${esc(t.title)}</strong><span class="pill ${esc(t.status)}">${esc(t.status)}</span></div><div class="muted">${esc(t.agent_id || "-")} • ${esc(t.created_at)}</div></div>`).join("")
      : `<div class="empty-state">No matching tasks found.</div>`;
    $("decisionsList").innerHTML = state.decisions.length
      ? state.decisions.map((d) => `<div class="item"><strong>${esc(d.summary)}</strong><div class="muted">${esc(d.rationale || "")}</div></div>`).join("")
      : `<div class="empty-state">No decision summaries recorded.</div>`;
  }

  function renderAlerts() {
    $("alertsList").innerHTML = state.alerts.length
      ? state.alerts.map((a) => `
        <div class="item">
          <div class="item-top"><strong>${esc(a.title)}</strong><span class="pill ${esc(a.severity)}">${esc(a.severity)}</span></div>
          <div class="muted">${esc(a.message)}</div>
          ${a.acked ? `<span class="muted">Acknowledged</span>` : `<button class="btn sm ack-alert" data-id="${a.id}">Acknowledge</button>`}
        </div>`).join("")
      : `<div class="empty-state">No alerts.</div>`;
    document.querySelectorAll(".ack-alert").forEach((b) =>
      b.addEventListener("click", async () => {
        await api("/api/v1/alerts/ack", { method: "POST", body: JSON.stringify({ id: Number(b.dataset.id) }) });
        toast("Alert acknowledged");
        loadAll();
      })
    );
    $("recoveriesList").innerHTML = state.recoveries.length
      ? state.recoveries.map((r) => `<div class="item"><div class="item-top"><strong>${esc(r.category)}</strong><span class="pill">${esc(r.status)}</span></div><div class="muted">${esc(r.action)} • attempt ${r.attempt_number}</div></div>`).join("")
      : `<div class="empty-state">No recovery attempts logged.</div>`;
  }

  function renderDiagnostics() {
    $("diagStatus").innerHTML = `
      <div class="kv"><span>Bridge URL</span><span>${esc(urlFor("/api/v1/health"))}</span></div>
      <div class="kv"><span>Bridge reachable</span><span class="pill ${state.connected ? "ok" : "err"}">${state.connected ? "yes" : "no"}</span></div>
      <div class="kv"><span>Orchestrator backend</span><span class="pill ${state.orchestratorConnected ? "ok" : "warning"}">${state.orchestratorConnected ? "connected" : "not connected"}</span></div>
      <div class="kv"><span>Authenticated</span><span class="pill ${state.authOk ? "ok" : "warning"}">${state.authOk ? "yes" : "no"}</span></div>
      <div class="kv"><span>Adapter</span><span>${esc(state.health?.orchestrator?.adapter || "unavailable")}</span></div>
      <div class="kv"><span>Adapter detail</span><span class="muted">${esc(state.health?.orchestrator?.detail || "none")}</span></div>
      <div class="kv"><span>Last Error</span><span class="muted">${esc(state.lastError || "none")}</span></div>
    `;
  }

  function appendConsoleLog(label, text) {
    const log = $("consoleOutput");
    const div = document.createElement("div");
    div.className = "log-entry";
    div.textContent = `[${new Date().toLocaleTimeString()}] ${label}\n${text}`;
    log.prepend(div);
  }

  async function runConsoleCommand(raw) {
    const cmd = raw.trim().toLowerCase();
    if (!cmd) return;

    const guardedActions = [
      { pattern: /\bdeploy\b/, action: "deploy" },
      { pattern: /\bpublish\b/, action: "publish" },
      { pattern: /\bpayment\b/, action: "payment" },
      { pattern: /\bdelete\b/, action: "delete_data" },
      { pattern: /\bsend\s+message\b/, action: "send_message" },
    ];
    const guarded = guardedActions.find((item) => item.pattern.test(cmd));
    if (guarded) {
      showConfirm(
        "Backend approval required",
        "The Bridge intentionally blocks this external or destructive action until a separate backend approval mechanism is configured. Confirming here does not bypass that security gate.",
        async () => appendConsoleLog(raw, `Blocked safely: ${guarded.action} requires backend approval.`)
      );
      return;
    }

    try {
      if (cmd.includes("health")) {
        const response = await fetch(urlFor("/api/v1/health"));
        if (!response.ok) throw new Error(`health_http_${response.status}`);
        const h = await response.json();
        appendConsoleLog(raw, JSON.stringify({
          bridge: h.ok ? "online" : "offline",
          orchestrator: h.orchestrator?.connected ? "connected" : "not connected",
          adapter: h.orchestrator?.adapter || "unknown",
          detail: h.orchestrator?.detail || null,
        }, null, 2));
      } else if (cmd.includes("list agent")) {
        appendConsoleLog(raw, state.agents.length
          ? state.agents.map((a) => `${a.name} (${a.status})`).join("\n")
          : "No agents registered in Bridge storage.");
      } else if (cmd.includes("failed task")) {
        const failed = state.tasks.filter((t) => t.status === "failed");
        appendConsoleLog(raw, failed.length
          ? failed.map((t) => `${t.id}: ${t.title}`).join("\n")
          : "No failed tasks.");
      } else if (cmd === "ping" || cmd === "ping bridge") {
        const result = await api("/api/v1/commands", {
          method: "POST",
          body: JSON.stringify({ command: "ping" }),
        });
        appendConsoleLog(raw, JSON.stringify(result, null, 2));
      } else if (cmd.includes("pause")) {
        const running = state.tasks.filter((t) => t.status === "running");
        for (const task of running) {
          await api(`/api/v1/tasks/${encodeURIComponent(task.id)}/control`, {
            method: "POST",
            body: JSON.stringify({ action: "pause" }),
          });
        }
        appendConsoleLog(raw, `Updated ${running.length} Bridge task record(s) to paused. This does not stop live workers.`);
        await loadAll();
      } else if (cmd.includes("resume")) {
        const paused = state.tasks.filter((t) => t.status === "paused");
        for (const task of paused) {
          await api(`/api/v1/tasks/${encodeURIComponent(task.id)}/control`, {
            method: "POST",
            body: JSON.stringify({ action: "resume" }),
          });
        }
        appendConsoleLog(raw, `Updated ${paused.length} Bridge task record(s) to running. This does not resume live workers.`);
        await loadAll();
      } else {
        const match = cmd.match(/^(start|pause|resume|retry|cancel)\s+task\s+([a-z0-9._:-]+)$/i);
        if (!match) {
          appendConsoleLog(raw, "Supported: health, list agents, failed tasks, pause running, resume paused, ping, or start/pause/resume/retry/cancel task <ID>.");
          return;
        }
        const action = match[1].toLowerCase();
        const taskId = match[2];
        await api(`/api/v1/tasks/${encodeURIComponent(taskId)}/control`, {
          method: "POST",
          body: JSON.stringify({ action }),
        });
        appendConsoleLog(raw, `Bridge task record updated: ${taskId} → ${action}. Live worker execution is not wired yet.`);
        await loadAll();
      }
    } catch (err) {
      appendConsoleLog(raw, `Action failed: ${err.message}`);
      toast(err.message);
    }
  }

  // Bind navigation & actions
  document.querySelectorAll(".nav-btn[data-view]").forEach((b) => b.addEventListener("click", () => goView(b.dataset.view)));
  document.querySelectorAll(".home-action[data-view]").forEach((b) => b.addEventListener("click", () => goView(b.dataset.view)));
  document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => goView(b.dataset.go)));
  document.querySelectorAll(".sheet-item[data-view]").forEach((b) => b.addEventListener("click", () => goView(b.dataset.view)));
  $("moreNavBtn").onclick = () => {
    $("moreSheet").classList.remove("hidden");
    $("moreNavBtn").classList.add("active");
  };
  const closeMoreSheet = () => {
    $("moreSheet").classList.add("hidden");
    $("moreNavBtn").classList.remove("active");
  };
  $("closeSheetBtn").onclick = closeMoreSheet;
  $("moreSheet").addEventListener("click", (event) => {
    if (event.target === $("moreSheet")) closeMoreSheet();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeMoreSheet();
  });
  $("openSettingsTopBtn").onclick = () => goView("Settings");
  $("bannerActionBtn").onclick = () => goView("Settings");
  $("wsCloseBtn").onclick = () => $("agentWorkspace").classList.add("hidden");
  $("themeBtn").onclick = () => {
    const html = document.documentElement;
    html.dataset.theme = html.dataset.theme === "dark" ? "light" : "dark";
    localStorage.setItem("ui_theme", html.dataset.theme);
  };
  document.documentElement.dataset.theme = localStorage.getItem("ui_theme") || document.documentElement.dataset.theme || "dark";
  $("refreshBtn").onclick = loadAll;
  $("confirmCancelBtn").onclick = () => { state.pendingConfirm = null; $("confirmModal").classList.add("hidden"); };
  $("confirmOkBtn").onclick = async () => {
    const fn = state.pendingConfirm;
    state.pendingConfirm = null;
    $("confirmModal").classList.add("hidden");
    if (fn) await fn();
  };

  $("scanStuckBtn").onclick = async () => {
    try {
      const r = await api("/api/v1/stuck");
      const list = r.stuck_agents || [];
      $("stuckList").innerHTML = list.length
        ? list.map((s) => `<div class="item"><strong>${esc(s.name)}</strong><div class="muted">${esc(s.suspected_cause)} — ${esc(s.suggestion)}</div></div>`).join("")
        : `<div class="empty-state">All running agents have healthy heartbeats.</div>`;
    } catch (err) { toast(err.message); }
  };

  $("studioImportForm").onsubmit = async (e) => {
    e.preventDefault();
    const btn = $("impSubmitBtn");
    const file = $("impFile").files[0];
    const markup = $("impHtml").value.trim();
    const fileMode = !$("studioFilePane").classList.contains("hidden");
    btn.disabled = true;
    btn.textContent = "Importing…";
    $("studioImportStatus").textContent = "Preparing your project…";
    try {
      if (fileMode && !file) throw new Error("Choose an HTML or ZIP file first.");
      if (!fileMode && !markup) throw new Error("Paste your HTML code first.");
      if (file && file.size > 20 * 1024 * 1024) throw new Error("File is larger than 20 MB. Please choose a smaller project.");
      const payload = {
        name: $("impName").value.trim(),
        category: $("impCategory").value,
        version: $("impVersion").value.trim() || "1.0.0",
      };
      if (!payload.name) throw new Error("Enter a project name.");
      if (fileMode) {
        const lower = file.name.toLowerCase();
        const isZip = lower.endsWith(".zip");
        if (!isZip && !lower.endsWith(".html") && !lower.endsWith(".htm")) {
          throw new Error("Only .html, .htm and .zip files are supported.");
        }
        payload.kind = isZip ? "zip" : "html";
        payload.filename = file.name;
        const bytes = new Uint8Array(await file.arrayBuffer());
        let binary = "";
        for (let offset = 0; offset < bytes.length; offset += 0x8000) {
          binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
        }
        payload.content_base64 = btoa(binary);
      } else {
        if (!window.Layer17StudioValidation.isHtmlDocument(markup)) {
          throw new Error("This does not look like HTML. Paste a full HTML document starting with <!doctype html> or <html>.");
        }
        payload.kind = "html";
        payload.filename = "index.html";
        payload.content = markup;
      }
      $("studioImportStatus").textContent = "Uploading and saving project…";
      const r = await api("/api/v1/studio/import", { method: "POST", body: JSON.stringify(payload) });
      if (!r || r.ok === false || !r.product?.id) throw new Error(r?.error || "Import failed. Check the Bridge connection and try again.");
      state.previewProductId = r.product.id;
      state.products = [r.product, ...state.products.filter((product) => product.id !== r.product.id)];
      renderStudio();
      $("studioImportStatus").textContent = "Saved. Opening preview…";
      toast("Project imported successfully");
      await loadAll();
      $("studioPreviewSelect").value = state.previewProductId;
      renderStudioFrame();
      $("studioPreviewWrap").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) {
      $("studioImportStatus").textContent = "Import failed: " + err.message;
      toast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Import project & open preview";
    }
  };

  $("studioPreviewSelect").onchange = (e) => { state.previewProductId = e.target.value; renderStudioFrame(); };
  $("pvDesktopBtn").onclick = () => { state.previewMode = "desktop"; $("pvDesktopBtn").classList.add("active"); $("pvMobileBtn").classList.remove("active"); renderStudioFrame(); };
  $("pvMobileBtn").onclick = () => { state.previewMode = "mobile"; $("pvMobileBtn").classList.add("active"); $("pvDesktopBtn").classList.remove("active"); renderStudioFrame(); };
  $("pvReloadBtn").onclick = renderStudioFrame;

  $("saveRulesBtn").onclick = async () => {
    await api("/api/v1/routing/rules", { method: "POST", body: JSON.stringify({ auto_fallback: $("ruleAutoFallback").checked }) });
    toast("Routing rules saved");
    await loadAll();
  };
  $("testRouteBtn").onclick = async () => {
    const r = await api("/api/v1/routing/select", { method: "POST", body: JSON.stringify({ task_type: $("routeProfileSelect").value }) });
    $("routeResult").textContent = r.selected
      ? `Route preview: ${r.selected.id} via ${r.selected.provider_id} · ${r.reason}. Registry selection only; no inference request is sent.`
      : `No eligible model: ${r.reason}`;
  };
  $("addProviderForm").onsubmit = async (e) => {
    e.preventDefault();
    await api("/api/v1/providers", { method: "POST", body: JSON.stringify({ id: $("provId").value.trim(), name: $("provName").value.trim(), status: "configured" }) });
    toast("Provider saved");
    $("addProviderForm").reset();
    loadAll();
  };
  $("addModelForm").onsubmit = async (e) => {
    e.preventDefault();
    const caps = $("modCaps").value.split(",").map((s) => s.trim()).filter(Boolean);
    await api("/api/v1/models", { method: "POST", body: JSON.stringify({ id: $("modId").value.trim(), provider_id: $("modProvider").value, name: $("modId").value.trim(), capabilities: caps, is_paid: $("modPaid").checked }) });
    toast("Model registered");
    $("addModelForm").reset();
    loadAll();
  };

  $("prodCatFilter").onchange = renderProducts;
  $("consoleForm").onsubmit = (e) => { e.preventDefault(); runConsoleCommand($("consoleInput").value); $("consoleInput").value = ""; };
  document.querySelectorAll(".chip-btn[data-cmd]").forEach((b) => b.addEventListener("click", () => runConsoleCommand(b.dataset.cmd)));

  $("tlFilterBtn").onclick = async () => {
    const params = new URLSearchParams();
    if ($("tlAgentFilter").value.trim()) params.set("agent_id", $("tlAgentFilter").value.trim());
    if ($("tlTypeFilter").value.trim()) params.set("type", $("tlTypeFilter").value.trim());
    const r = await api(`/api/v1/timeline?${params.toString()}`);
    renderTimeline(r.events || []);
  };
  $("historySearch").oninput = renderHistory;

  $("diagForm").onsubmit = async (e) => {
    e.preventDefault();
    const r = await api("/api/v1/recoveries/diagnose", { method: "POST", body: JSON.stringify({ error_message: $("diagError").value.trim() }) });
    $("diagResult").textContent = `${r.plan.category} → ${r.plan.action} (retry: ${r.plan.should_retry})`;
    loadAll();
  };

  $("settingsForm").onsubmit = (e) => {
    e.preventDefault();
    state.baseUrl = $("cfgBaseUrl").value.trim();
    localStorage.setItem("bridge_base_url", state.baseUrl);
    const tok = $("cfgToken").value.trim();
    if (tok) {
      state.token = tok;
      sessionStorage.setItem("bridge_token", tok);
      $("cfgToken").value = "";
    }
    toast("Reconnecting…");
    loadAll();
  };
  $("disconnectBtn").onclick = () => {
    state.token = "";
    sessionStorage.removeItem("bridge_token");
    toast("Session token cleared");
    loadAll();
  };

  window.addEventListener("unhandledrejection", (event) => {
    toast(event.reason?.message || "Action failed. Check the connection and try again.");
  });
  window.setInterval(() => {
    if (document.visibilityState === "visible" && !state.loading) loadAll();
  }, 15000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !state.loading) loadAll();
  });
  loadAll();
})();
