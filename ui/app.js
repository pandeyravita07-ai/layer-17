(() => {
  const $ = (id) => document.getElementById(id);
  const state = {
    token: sessionStorage.getItem("bridge_token") || "",
    agents: [],
    tasks: [],
    artifacts: [],
    events: [],
    alerts: [],
    recoveries: [],
    decisions: [],
    selectedAgentId: null,
    subTab: "liveStatus",
    previewMode: "desktop",
  };

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const toast = (msg) => {
    const t = $("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    setTimeout(() => t.classList.add("hidden"), 2500);
  };

  async function api(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
    if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    if (res.status === 401) {
      $("authModal").classList.remove("hidden");
      throw new Error("Unauthorized — enter Bridge token");
    }
    return res.json();
  }

  async function loadAll() {
    try {
      const h = await fetch("/api/v1/health").then((r) => r.json());
      $("healthDot").className = "dot " + (h.ok ? "ok" : "err");
      $("healthLabel").textContent = h.ok ? `Bridge v${h.version} • ${h.orchestrator?.adapter || "stub"}` : "Offline";
    } catch {
      $("healthDot").className = "dot err";
      $("healthLabel").textContent = "Offline";
      return;
    }
    if (!state.token) {
      $("authModal").classList.remove("hidden");
      return;
    }
    try {
      const [ag, tk, ar, ev, al, rc, dc] = await Promise.all([
        api("/api/v1/agents"),
        api("/api/v1/tasks"),
        api("/api/v1/artifacts"),
        api("/api/v1/timeline"),
        api("/api/v1/alerts"),
        api("/api/v1/recoveries"),
        api("/api/v1/decisions"),
      ]);
      state.agents = ag.agents || [];
      state.tasks = tk.tasks || [];
      state.artifacts = ar.artifacts || [];
      state.events = ev.events || [];
      state.alerts = al.alerts || [];
      state.recoveries = rc.recoveries || [];
      state.decisions = dc.decisions || [];
      renderAll();
    } catch (err) {
      toast(err.message);
    }
  }

  function renderAll() {
    const running = state.tasks.filter((t) => t.status === "running").length;
    const failed = state.tasks.filter((t) => t.status === "failed").length;
    const openAlerts = state.alerts.filter((a) => !a.acked).length;
    $("kpiGrid").innerHTML = `
      <div class="kpi"><div class="val">${state.agents.length}</div><div class="lbl">Agents</div></div>
      <div class="kpi"><div class="val">${running}</div><div class="lbl">Running Tasks</div></div>
      <div class="kpi"><div class="val">${failed}</div><div class="lbl">Failed</div></div>
      <div class="kpi"><div class="val">${openAlerts}</div><div class="lbl">Open Alerts</div></div>
    `;
    $("agentCountBadge").textContent = state.agents.length;
    $("agentsTotalBadge").textContent = state.agents.length;

    const agentHtml = state.agents.length
      ? state.agents.map((a) => `
        <div class="item" data-agent="${esc(a.id)}">
          <div class="item-top">
            <strong>${esc(a.name)}</strong>
            <span class="pill ${esc(a.status)}">${esc(a.status)}</span>
          </div>
          <div class="muted">${esc(a.model || "model unavailable")} • ${esc(a.provider || "provider unavailable")}</div>
          <div class="row"><button class="btn sm open-ws" data-id="${esc(a.id)}">Open Workspace</button></div>
        </div>`).join("")
      : `<div class="muted">No agents registered yet.</div>`;
    $("dashboardAgents").innerHTML = agentHtml;
    $("agentsList").innerHTML = agentHtml;
    document.querySelectorAll(".open-ws").forEach((b) =>
      b.addEventListener("click", () => openWorkspace(b.dataset.id))
    );

    renderTimeline(state.events);
    renderHistory();
    renderAlerts();
    renderWorkspace();
  }

  function openWorkspace(id) {
    state.selectedAgentId = id;
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === "Agents"));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === "viewAgents"));
    $("agentWorkspace").classList.remove("hidden");
    renderWorkspace();
  }

  function renderWorkspace() {
    if (!state.selectedAgentId) return;
    const ag = state.agents.find((a) => a.id === state.selectedAgentId);
    if (!ag) return;
    $("wsTitle").textContent = ag.name;
    const tasks = state.tasks.filter((t) => t.agent_id === ag.id);
    const arts = state.artifacts.filter((a) => a.agent_id === ag.id);
    const evs = state.events.filter((e) => e.agent_id === ag.id);

    if (state.subTab === "liveStatus") {
      $("wsBody").innerHTML = `
        <div class="item">
          <div class="item-top"><span>Status</span><span class="pill ${esc(ag.status)}">${esc(ag.status)}</span></div>
          <div class="muted">Model: ${esc(ag.model || "unavailable")} | Provider: ${esc(ag.provider || "unavailable")}</div>
          <div class="muted">Progress: ${ag.progress ?? "unavailable"}</div>
          <div class="muted">Heartbeat: ${esc(ag.last_heartbeat || "unavailable")}</div>
        </div>
        <h3>Tasks (${tasks.length})</h3>
        <div class="list">${tasks.map((t) => `
          <div class="item">
            <div class="item-top"><strong>${esc(t.title)}</strong><span class="pill ${esc(t.status)}">${esc(t.status)}</span></div>
            <div class="muted">Priority: ${esc(t.priority || "normal")}</div>
            <div class="row">
              <button class="btn sm ctrl" data-tid="${esc(t.id)}" data-act="start">Start</button>
              <button class="btn sm ctrl" data-tid="${esc(t.id)}" data-act="pause">Pause</button>
              <button class="btn sm ctrl" data-tid="${esc(t.id)}" data-act="resume">Resume</button>
              <button class="btn sm ctrl" data-tid="${esc(t.id)}" data-act="retry">Retry</button>
              <button class="btn sm ctrl" data-tid="${esc(t.id)}" data-act="cancel">Cancel</button>
            </div>
          </div>`).join("") || `<div class="muted">No tasks assigned.</div>`}</div>`;
      document.querySelectorAll(".ctrl").forEach((btn) =>
        btn.addEventListener("click", async () => {
          const res = await api(`/api/v1/tasks/${btn.dataset.tid}/control`, {
            method: "POST",
            body: JSON.stringify({ action: btn.dataset.act }),
          });
          toast(res.ok ? `Task ${btn.dataset.act} OK` : res.error);
          loadAll();
        })
      );
    } else if (state.subTab === "liveWork") {
      const firstVerified = arts.find((a) => a.verified);
      $("wsBody").innerHTML = `
        <div class="row">
          <button class="btn sm" id="pvDesk">Desktop Preview</button>
          <button class="btn sm" id="pvMob">Mobile Preview</button>
        </div>
        ${firstVerified
          ? `<iframe class="preview-frame ${state.previewMode === "mobile" ? "mobile" : ""}" sandbox="" src="/preview/${encodeURIComponent(firstVerified.id)}"></iframe>`
          : `<div class="muted">No verified previewable artifact yet.</div>`}
        <h3>Activity Feed</h3>
        <div class="list">${evs.slice(0, 20).map((e) => `<div class="item"><strong>${esc(e.type)}</strong><div class="muted">${esc(e.timestamp)}</div></div>`).join("") || `<div class="muted">No events recorded.</div>`}</div>`;
      if ($("pvDesk")) $("pvDesk").onclick = () => { state.previewMode = "desktop"; renderWorkspace(); };
      if ($("pvMob")) $("pvMob").onclick = () => { state.previewMode = "mobile"; renderWorkspace(); };
    } else {
      $("wsBody").innerHTML = arts.length
        ? arts.map((a) => `
          <div class="item">
            <div class="item-top"><strong>${esc(a.id)}</strong><span class="pill ${a.verified ? "completed" : "warning"}">${a.verified ? "verified" : "missing"}</span></div>
            <div class="muted">${esc(a.path)} • v${esc(a.version)} • SHA256: ${esc((a.sha256 || "n/a").slice(0, 12))}</div>
            ${a.verified ? `<div class="row"><a class="btn sm" target="_blank" href="/preview/${encodeURIComponent(a.id)}">Open Preview</a></div>` : ""}
          </div>`).join("")
        : `<div class="muted">No final deliverables registered.</div>`;
    }
  }

  function renderTimeline(events) {
    $("timelineList").innerHTML = events.length
      ? events.map((e) => `<div class="item"><div class="item-top"><strong>${esc(e.type)}</strong><span class="muted">#${e.seq}</span></div><div class="muted">${esc(e.agent_id || "-")} • ${esc(e.timestamp)}</div></div>`).join("")
      : `<div class="muted">No timeline events yet.</div>`;
  }

  function renderHistory() {
    const q = ($("historySearch").value || "").toLowerCase();
    const filtered = state.tasks.filter((t) => !q || String(t.title).toLowerCase().includes(q));
    $("historyList").innerHTML = filtered.length
      ? filtered.map((t) => `<div class="item"><div class="item-top"><strong>${esc(t.title)}</strong><span class="pill ${esc(t.status)}">${esc(t.status)}</span></div><div class="muted">${esc(t.agent_id || "-")} • ${esc(t.created_at)}</div></div>`).join("")
      : `<div class="muted">No tasks found.</div>`;
    $("decisionsList").innerHTML = state.decisions.length
      ? state.decisions.map((d) => `<div class="item"><strong>${esc(d.summary)}</strong><div class="muted">${esc(d.rationale || "")}</div></div>`).join("")
      : `<div class="muted">No decision summaries recorded.</div>`;
  }

  function renderAlerts() {
    $("alertsList").innerHTML = state.alerts.length
      ? state.alerts.map((a) => `
        <div class="item">
          <div class="item-top"><strong>${esc(a.title)}</strong><span class="pill ${esc(a.severity)}">${esc(a.severity)}</span></div>
          <div class="muted">${esc(a.message)}</div>
          ${a.acked ? `<span class="muted">Acknowledged</span>` : `<button class="btn sm ack-alert" data-id="${a.id}">Acknowledge</button>`}
        </div>`).join("")
      : `<div class="muted">No alerts.</div>`;
    document.querySelectorAll(".ack-alert").forEach((b) =>
      b.addEventListener("click", async () => {
        await api("/api/v1/alerts/ack", { method: "POST", body: JSON.stringify({ id: Number(b.dataset.id) }) });
        loadAll();
      })
    );
    $("recoveriesList").innerHTML = state.recoveries.length
      ? state.recoveries.map((r) => `<div class="item"><div class="item-top"><strong>${esc(r.category)}</strong><span class="pill">${esc(r.status)}</span></div><div class="muted">${esc(r.action)} • attempt ${r.attempt_number}</div></div>`).join("")
      : `<div class="muted">No recovery attempts logged.</div>`;
  }

  // Event bindings
  document.querySelectorAll(".nav-btn").forEach((b) =>
    b.addEventListener("click", () => {
      document.querySelectorAll(".nav-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view${b.dataset.view}`));
    })
  );
  document.querySelectorAll(".subtab").forEach((b) =>
    b.addEventListener("click", () => {
      document.querySelectorAll(".subtab").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.subTab = b.dataset.sub;
      renderWorkspace();
    })
  );
  $("wsCloseBtn").onclick = () => $("agentWorkspace").classList.add("hidden");
  $("themeBtn").onclick = () => {
    const html = document.documentElement;
    html.dataset.theme = html.dataset.theme === "dark" ? "light" : "dark";
  };
  $("refreshBtn").onclick = loadAll;
  $("authBtn").onclick = () => $("authModal").classList.remove("hidden");
  $("closeAuthBtn").onclick = () => $("authModal").classList.add("hidden");
  $("saveTokenBtn").onclick = () => {
    state.token = $("tokenInput").value.trim();
    sessionStorage.setItem("bridge_token", state.token);
    $("authModal").classList.add("hidden");
    loadAll();
  };
  $("scanStuckBtn").onclick = async () => {
    const res = await api("/api/v1/stuck");
    const list = res.stuck_agents || [];
    $("stuckList").innerHTML = list.length
      ? list.map((s) => `<div class="item"><strong>${esc(s.name)}</strong><div class="muted">${esc(s.suspected_cause)} — ${esc(s.suggestion)}</div></div>`).join("")
      : `<div class="muted">All running agents healthy.</div>`;
  };
  $("tlFilterBtn").onclick = async () => {
    const params = new URLSearchParams();
    if ($("tlAgentFilter").value.trim()) params.set("agent_id", $("tlAgentFilter").value.trim());
    if ($("tlTypeFilter").value.trim()) params.set("type", $("tlTypeFilter").value.trim());
    const res = await api(`/api/v1/timeline?${params.toString()}`);
    renderTimeline(res.events || []);
  };
  $("historySearch").oninput = renderHistory;

  loadAll();
})();
