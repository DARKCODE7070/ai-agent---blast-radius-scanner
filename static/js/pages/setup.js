// Setup flow: 1. MCP servers  2. Scenario & agents  3. Review & run

import { api, clearAnalysisCache } from "../api.js";
import { icon, html, raw, el, $, $$, toast, ago, esc, debounce, storage, pretty } from "../ui.js";

const DRAFT_KEY = "brs.formDraft";

/* =================================================================== 1. MCP servers */

const TRANSPORTS = [["http", "HTTP"], ["streamable_http", "Streamable HTTP"], ["sse", "SSE"]];

function rowsFromConfig(config) {
  return Object.entries(config?.mcpServers || {}).map(([name, s]) => {
    let authMode = "auto", authJson = "";
    if (s.auth && s.auth.type === "none" && Object.keys(s.auth).length === 1) authMode = "none";
    else if (s.auth && !(s.auth.type === "auto" && Object.keys(s.auth).length === 1)) { authMode = "custom"; authJson = JSON.stringify(s.auth, null, 2); }
    return { name, transport: s.transport || "http", url: s.url || "", authMode, authJson };
  });
}

function configFromRows(rows) {
  const servers = {};
  const problems = [];
  rows.forEach((r, i) => {
    const name = r.name.trim();
    if (!name) { problems.push({ row: i, field: "name", message: "Give the server a name." }); return; }
    if (servers[name]) problems.push({ row: i, field: "name", message: `"${name}" is used twice.` });
    const entry = { transport: r.transport, url: r.url.trim() };
    if (r.authMode === "none") entry.auth = { type: "none" };
    if (r.authMode === "custom") {
      try { entry.auth = JSON.parse(r.authJson || "{}"); }
      catch { problems.push({ row: i, field: "auth", message: "Auth settings are not valid JSON." }); }
    }
    servers[name] = entry;
  });
  return { config: { mcpServers: servers }, problems };
}

export async function serversPage(view, ctx) {
  const [cfg, catalog] = await Promise.all([api.mcpConfig(), api.catalog().catch(() => ({ exists: false, servers: [] }))]);
  let rows = rowsFromConfig(cfg.config);
  if (!rows.length) rows = [{ name: "", transport: "http", url: "", authMode: "auto", authJson: "" }];
  let jsonMode = false;
  let dirty = false;
  let validation = null;
  let discovery = { state: cfg.discovery?.ok === false ? "failed" : "idle", error: cfg.discovery?.error, result: null };
  let savedExists = cfg.exists;
  let catalogStale = false;     // servers.json changed since the catalog was written

  view.innerHTML = html`
    <div class="page">
      <header class="page-head">
        <div>
          <div class="eyebrow">Step 1 of 3</div>
          <h1>MCP servers</h1>
          <p>Connect the servers whose tools your agents can call. The configuration is checked before anything is saved, and an invalid one never replaces servers.json.</p>
        </div>
      </header>

      <section class="card">
        <div class="card-head">
          <h2><span class="num">1</span>Server configuration</h2>
          <div class="seg" role="tablist" aria-label="Editor mode">
            <button class="on" data-mode="form" role="tab">Form</button>
            <button data-mode="json" role="tab">JSON</button>
          </div>
        </div>
        <div id="editor"></div>
        <div id="validation" style="margin-top:16px"></div>
        <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:18px">
          <button class="btn primary" id="save">Save configuration</button>
        </div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2><span class="num">2</span>Discover tools</h2>
          <span class="tiny faint" id="catalog-age"></span>
        </div>
        <p class="card-sub">Runs <code>workflow.py discover servers.json</code>: connects to each saved server and writes <code>tool_catalog.json</code>. If a server needs OAuth, a browser window opens so you can sign in.</p>
        <div id="discover"></div>
      </section>

      <div class="sticky-bar">
        <span class="small muted" id="continue-hint"></span>
        <button class="btn primary" id="continue">Continue to scenario ${raw(icon("arrow"))}</button>
      </div>
    </div>`.__raw;

  const editor = $("#editor", view);

  const renderEditor = () => {
    if (jsonMode) {
      const { config } = configFromRows(rows);
      editor.innerHTML = html`
        <textarea class="textarea mono" id="json" rows="12" spellcheck="false" aria-label="servers.json">${JSON.stringify(config, null, 2)}</textarea>
        <div class="tiny faint" style="margin-top:8px">Stored secrets appear as <code>__redacted__</code> and are kept unless you replace them.</div>`.__raw;
      $("#json", editor).addEventListener("input", e => {
        dirty = true;
        try { rows = rowsFromConfig(JSON.parse(e.target.value)); validateSoon(); }
        catch { validation = { ok: false, errors: [{ field: "JSON", message: "Not valid JSON yet." }] }; renderValidation(); }
      });
      return;
    }
    editor.innerHTML = html`
      <div class="rows">
        ${rows.map((r, i) => html`
          <div class="server-row" data-row="${i}">
            <label class="field"><span>Name</span><input class="input mono" data-k="name" value="${r.name}" placeholder="calendly" autocomplete="off"></label>
            <label class="field"><span>Transport</span>
              <select class="select" data-k="transport">${TRANSPORTS.map(([v, l]) => html`<option value="${v}" ${raw(v === r.transport ? "selected" : "")}>${l}</option>`)}</select></label>
            <label class="field"><span>Server URL</span><input class="input mono" data-k="url" value="${r.url}" placeholder="https://mcp.example.com/" autocomplete="off" spellcheck="false"></label>
            <div class="field"><span>&nbsp;</span><button class="btn icon danger" data-remove="${i}" title="Remove server" aria-label="Remove server" ${raw(rows.length === 1 ? "disabled" : "")}>${raw(icon("trash"))}</button></div>
            <div class="auth">
              ${raw(icon("lock", "ico"))}<span>Sign-in</span>
              <div class="seg" data-auth="${i}">
                ${[["auto", "Automatic"], ["none", "None"], ["custom", "Custom"]].map(([v, l]) => html`<button class="${r.authMode === v ? "on" : ""}" data-v="${v}">${l}</button>`)}
              </div>
              <span class="faint tiny">${r.authMode === "auto" ? "Detected from the server (OAuth if it asks for it)." : r.authMode === "none" ? "Connect without credentials." : "Advanced: an auth object for remote_client_simple.py."}</span>
              ${r.authMode === "custom" ? html`<textarea class="textarea mono" data-k="authJson" rows="4" style="grid-column:1/-1;width:100%" placeholder='{"type": "oauth", "client_id": "…", "client_secret_env": "MY_SECRET"}'>${r.authJson}</textarea>` : ""}
            </div>
            <div class="field-error" data-err="${i}" style="grid-column:1/-1"></div>
          </div>`)}
      </div>
      <button class="btn ghost" id="add" style="margin-top:12px">${raw(icon("plus"))} Add server</button>`.__raw;
    renderValidation();
  };

  const renderValidation = () => {
    const box = $("#validation", view);
    const { problems } = configFromRows(rows);
    $$("[data-err]", view).forEach(n => (n.textContent = ""));
    $$(".input.invalid", view).forEach(n => n.classList.remove("invalid"));
    for (const p of problems) {
      const err = $(`[data-err="${p.row}"]`, view);
      if (err) err.textContent = p.message;
    }
    if (validation && !validation.ok) {
      const names = Object.keys(configFromRows(rows).config.mcpServers);
      for (const e of validation.errors) {
        const m = e.field.match(/^mcpServers\.(.+?)\.(transport|url|auth)/);
        const row = m ? names.indexOf(m[1]) : -1;
        if (row >= 0 && !jsonMode) {
          const err = $(`[data-err="${row}"]`, view);
          err.textContent = (err.textContent ? err.textContent + " " : "") + `${m[2] === "url" ? "URL" : m[2]}: ${e.message}`;
          $(`[data-row="${row}"] [data-k="${m[2]}"]`, view)?.classList.add("invalid");
        }
      }
    }
    if (problems.length) {
      box.innerHTML = html`<div class="callout warn">${raw(icon("warn"))}<div>${problems.length} thing${problems.length > 1 ? "s" : ""} to fix before saving.</div></div>`.__raw;
    } else if (!validation) {
      box.innerHTML = "";
    } else if (validation.ok) {
      box.innerHTML = html`<div class="callout ok">${raw(icon("ok"))}<div><strong>Valid configuration</strong> · ${validation.servers.length} server${validation.servers.length === 1 ? "" : "s"}${dirty ? " · not saved yet" : " · saved"}</div></div>`.__raw;
    } else {
      box.innerHTML = html`<div class="callout error">${raw(icon("error"))}<div><strong>Not valid yet.</strong> servers.json stays as it is until this is fixed.
        <ul style="margin:6px 0 0;padding-left:18px">${validation.errors.slice(0, 6).map(e => html`<li><code>${e.field}</code> — ${e.message}</li>`)}</ul></div></div>`.__raw;
    }
    updateButtons();
  };

  const validateSoon = debounce(async () => {
    const { config, problems } = configFromRows(rows);
    if (problems.length) { validation = null; renderValidation(); return; }
    try { validation = await api.validateConfig(config); } catch (e) { validation = { ok: false, errors: [{ field: "config", message: e.message }] }; }
    renderValidation();
  }, 350);

  const updateButtons = () => {
    const { problems } = configFromRows(rows);
    $("#save", view).disabled = !!problems.length || (validation && !validation.ok) || !dirty;
    $("#save", view).textContent = dirty ? "Save configuration" : "Saved";
    const canDiscover = savedExists && !dirty && discovery.state !== "running";
    const runBtn = $("#run-discovery", view);
    if (runBtn) runBtn.disabled = !canDiscover;
    const ok = discovery.state === "done" || (discovery.state === "idle" && catalog.exists && !catalogStale && !dirty);
    $("#continue", view).disabled = !ok;
    $("#continue-hint", view).textContent =
      discovery.state === "failed" ? "Discovery failed. Fix the problem and run it again to continue."
      : dirty ? "Save your changes, then discover tools."
      : discovery.state === "running" ? "Discovering tools…"
      : ok ? (discovery.state === "done" ? "Tools discovered. You're ready for the next step." : "Using the existing tool catalog.")
      : catalogStale ? "Servers changed. Run discovery to refresh the catalog." : "Run discovery to continue.";
  };

  const renderDiscover = () => {
    const box = $("#discover", view);
    const age = $("#catalog-age", view);
    age.textContent = catalog.exists ? `Catalog updated ${ago(catalog.updated)}${catalogStale ? " · out of date" : ""}` : "No catalog yet";
    const list = (servers) => html`<div class="discover-result">${servers.map(s => html`
        <div class="server-summary">
          <div class="avatar">${raw(icon("server"))}</div>
          <div style="flex:1;min-width:0"><b>${s.server_id}</b><div class="tiny muted">${s.tools.length} tool${s.tools.length === 1 ? "" : "s"} · ${s.resources} resource${s.resources === 1 ? "" : "s"}</div></div>
          <details class="disclose"><summary>${raw(icon("chevron"))}Tools</summary></details>
        </div>
        <div class="chips" hidden>${s.tools.slice(0, 60).map(t => html`<span class="chip" title="${t.description || ""}">${t.name}</span>`)}</div>`)}</div>`;

    if (discovery.state === "running") {
      box.innerHTML = html`<div class="callout info"><span class="spinner" style="color:var(--accent)"></span><div><strong>Discovering tools…</strong> <span id="elapsed">0 s</span><br>Connecting to each server. If a browser window opens, finish signing in there; this can take a few minutes.</div></div>`.__raw;
      return;
    }
    let top = "";
    if (discovery.state === "failed") {
      top = html`<div class="callout error" style="margin-bottom:14px">${raw(icon("error"))}<div><strong>Discovery failed.</strong> The catalog was not updated.<br><code style="white-space:pre-wrap">${discovery.error || "Unknown error"}</code></div></div>`.__raw;
    } else if (discovery.state === "done") {
      top = html`<div class="callout ok" style="margin-bottom:14px">${raw(icon("ok"))}<div><strong>Discovery finished</strong> in ${discovery.result.seconds} s.</div></div>`.__raw;
    }
    box.innerHTML = top + html`
      <button class="btn ${savedExists && !dirty ? "primary" : ""}" id="run-discovery">${raw(icon("refresh"))} ${catalog.exists ? "Run discovery again" : "Run discovery"}</button>
      ${catalog.exists ? list(catalog.servers) : ""}`.__raw;
    $$(".server-summary details", box).forEach(d => d.addEventListener("toggle", () => { d.closest(".server-summary").nextElementSibling.hidden = !d.open; }));
    $("#run-discovery", box).addEventListener("click", runDiscovery);
    updateButtons();
  };

  const runDiscovery = async () => {
    discovery = { state: "running" };
    renderDiscover(); updateButtons();
    const t0 = Date.now();
    const timer = setInterval(() => { const e = $("#elapsed", view); if (e) e.textContent = `${Math.round((Date.now() - t0) / 1000)} s`; }, 1000);
    try {
      const result = await api.discover();
      Object.assign(catalog, await api.catalog());
      discovery = { state: "done", result };
      catalogStale = false;
      toast("Tool catalog updated");
    } catch (e) {
      discovery = { state: "failed", error: e.detail?.error || e.message };
    } finally {
      clearInterval(timer);
      renderDiscover();
      ctx.refreshStatus();
    }
  };

  view.addEventListener("input", e => {
    const row = e.target.closest("[data-row]");
    if (!row || !e.target.dataset.k) return;
    rows[+row.dataset.row][e.target.dataset.k] = e.target.value;
    dirty = true;
    validateSoon();
    updateButtons();
  });
  view.addEventListener("change", e => {
    const row = e.target.closest("[data-row]");
    if (row && e.target.dataset.k === "transport") { rows[+row.dataset.row].transport = e.target.value; dirty = true; validateSoon(); }
  });
  view.addEventListener("click", e => {
    const t = e.target.closest("button");
    if (!t) return;
    if (t.dataset.mode) {
      jsonMode = t.dataset.mode === "json";
      $$("[data-mode]", view).forEach(b => b.classList.toggle("on", b === t));
      renderEditor();
    } else if (t.id === "add") {
      rows.push({ name: "", transport: "http", url: "", authMode: "auto", authJson: "" });
      dirty = true; renderEditor(); updateButtons();
      $$(".server-row", view).at(-1)?.querySelector("input")?.focus();
    } else if (t.dataset.remove) {
      rows.splice(+t.dataset.remove, 1); dirty = true; renderEditor(); validateSoon();
    } else if (t.closest("[data-auth]")) {
      rows[+t.closest("[data-auth]").dataset.auth].authMode = t.dataset.v; dirty = true; renderEditor(); validateSoon();
    }
  });

  $("#save", view).addEventListener("click", async () => {
    const { config, problems } = configFromRows(rows);
    if (problems.length) return;
    const btn = $("#save", view);
    btn.disabled = true; btn.innerHTML = `<span class="spinner"></span> Saving`;
    try {
      const res = await api.saveConfig(config);
      dirty = false; savedExists = true;
      discovery = { state: "idle" };
      catalogStale = true;      // the old catalog no longer matches the saved servers
      validation = { ok: true, errors: [], servers: res.servers };
      toast("servers.json saved");
      renderEditor(); renderDiscover();
      ctx.refreshStatus();
    } catch (e) {
      validation = { ok: false, errors: e.detail?.errors || [{ field: "config", message: e.message }] };
      renderValidation();
      toast("Not saved: the configuration is invalid", "error");
    }
  });
  $("#continue", view).addEventListener("click", () => ctx.navigate("scenario"));

  renderEditor();
  renderDiscover();
  if (cfg.exists) validateSoon();
  updateButtons();
}

/* =================================================================== shared form draft */

function blankDraft() {
  return { scenario: { id: "", title: "", description: "", resources: [{ id: "", name: "" }], agents: [{ name: "", description: "", tools: [] }] } };
}

function normaliseLoaded(form, catalogIndex) {
  const sc = structuredClone(form.scenario || {});
  sc.resources ||= [];
  sc.agents ||= [];
  for (const a of sc.agents) {
    a.tools = (a.tools || []).map(t => {
      const fromCatalog = t.server_id ? catalogIndex.get(`${t.server_id}\u0000${t.name}`) : null;
      return {
        name: t.name, server_id: t.server_id || null, reaches: t.reaches || "",
        requires_human_approval: !!t.requires_human_approval,
        protected: !!t.protected,
        scopes: Array.isArray(t.scopes) ? t.scopes.join(", ") : t.scopes || "",
        description: fromCatalog?.description ?? t.description ?? "",
        inputSchema: fromCatalog?.inputSchema ?? t.inputSchema ?? null,
        type_hints: fromCatalog?.type_hints ?? t.type_hints ?? {},
        custom: !fromCatalog,
      };
    });
  }
  return { scenario: { id: sc.id || "", title: sc.title || "", description: sc.description || "", resources: sc.resources, agents: sc.agents } };
}

/** The exact object written to form.json. Catalog tools send only what the user chose;
 *  the backend fills description / inputSchema / type_hints from tool_catalog.json. */
export function payloadFromDraft(draft) {
  const sc = draft.scenario;
  const out = {
    id: sc.id.trim(),
    resources: sc.resources.map(r => ({ id: r.id.trim(), name: r.name.trim() })),
    agents: sc.agents.map(a => ({
      name: a.name.trim(),
      description: a.description.trim(),
      tools: a.tools.map(t => {
        const tool = {
          name: t.name,
          reaches: t.reaches,
          requires_human_approval: !!t.requires_human_approval,
          protected: !!t.protected,
        };
        if (t.custom) {
          tool.description = t.description;
          if (t.inputSchema) tool.inputSchema = t.inputSchema;
        } else tool.server_id = t.server_id;
        const scopes = String(t.scopes || "").split(",").map(x => x.trim()).filter(Boolean);
        if (scopes.length) tool.scopes = scopes;
        return tool;
      }),
    })),
  };
  if (sc.title.trim()) out.title = sc.title.trim();
  if (sc.description.trim()) out.description = sc.description.trim();
  return { scenario: out };
}

function localProblems(draft) {
  const p = [];
  const sc = draft.scenario;
  if (!sc.id.trim()) p.push("Scenario ID is required.");
  const ids = sc.resources.map(r => r.id.trim());
  if (!sc.resources.length) p.push("Add at least one resource.");
  if (ids.some(x => !x)) p.push("Every resource needs an ID.");
  if (new Set(ids).size !== ids.length) p.push("Resource IDs must be unique.");
  if (!sc.agents.length) p.push("Add at least one agent.");
  sc.agents.forEach((a, i) => {
    if (!a.name.trim()) p.push(`Agent ${i + 1} needs a name.`);
    if (!a.description.trim()) p.push(`${a.name || `Agent ${i + 1}`} needs a description.`);
    a.tools.forEach(t => { if (!t.reaches) p.push(`${a.name || "Agent"} › ${t.name}: choose what it reaches.`); });
  });
  return p;
}

async function loadDraft() {
  const catalog = await api.catalog().catch(() => ({ servers: [] }));
  const index = new Map();
  for (const s of catalog.servers) for (const t of s.tools) index.set(`${s.server_id}\u0000${t.name}`, t);
  let draft = storage.get(DRAFT_KEY);
  let origin = "draft";
  if (!draft) {
    const form = await api.form().catch(() => ({ exists: false }));
    draft = form.exists ? normaliseLoaded(form.form, index) : blankDraft();
    origin = form.exists ? "form.json" : "blank";
  }
  return { draft, catalog, index, origin };
}

/* =================================================================== 2. Scenario & agents */

const HINTS = [["readOnlyHint", "Read-only"], ["destructiveHint", "Destructive"], ["idempotentHint", "Idempotent"], ["openWorldHint", "Open world"]];

export async function scenarioPage(view, ctx) {
  let { draft, catalog, index, origin } = await loadDraft();
  const open = new Set();          // expanded tool rows "a:t"
  const save = () => storage.set(DRAFT_KEY, draft);

  view.innerHTML = html`
    <div class="page">
      <header class="page-head">
        <div>
          <div class="eyebrow">Step 2 of 3</div>
          <h1>Scenario &amp; agents</h1>
          <p>Describe the system: the data that exists, the agents that run, and what each tool can reach. Your draft is kept in this browser as you type.</p>
        </div>
        <div style="display:flex;gap:8px">
          <button class="btn sm" id="load-form" title="Replace the draft with the saved form.json">${raw(icon("doc"))} Load form.json</button>
          <button class="btn sm" id="reset" title="Start an empty scenario">New</button>
        </div>
      </header>
      <div id="origin"></div>
      <div id="body"></div>
      <div class="sticky-bar">
        <span class="small muted" id="counts"></span>
        <button class="btn primary" id="next">Review &amp; run ${raw(icon("arrow"))}</button>
      </div>
    </div>`.__raw;

  const body = $("#body", view);

  const renderOrigin = () => {
    const o = $("#origin", view);
    o.innerHTML = !catalog.servers.length
      ? html`<div class="callout warn" style="margin-bottom:16px">${raw(icon("warn"))}<div><strong>No tool catalog yet.</strong> You can still add custom tools, but <a href="#/servers">run discovery</a> to pick tools from your MCP servers.</div></div>`.__raw
      : origin === "form.json" ? html`<div class="callout info" style="margin-bottom:16px">${raw(icon("info"))}<div>Loaded from the saved <code>form.json</code>.</div></div>`.__raw : "";
  };

  const resourceOptions = (selected) => html`<option value="" ${raw(selected ? "" : "selected")} disabled>Reaches…</option>${draft.scenario.resources.filter(r => r.id.trim()).map(r => html`<option value="${r.id}" ${raw(r.id === selected ? "selected" : "")}>${r.id}</option>`)}`;

  const toolRow = (t, ai, ti) => {
    const key = `${ai}:${ti}`;
    const hints = t.type_hints || {};
    const missingReach = t.reaches && !draft.scenario.resources.some(r => r.id === t.reaches);
    return html`
      <div class="tool-item" data-tool="${key}">
        <div class="tool-main">
          <div class="tool-name">
            <button class="btn icon" data-expand="${key}" aria-label="Show details" aria-expanded="${open.has(key)}" style="width:26px;height:26px;background:transparent">${raw(icon(open.has(key) ? "chevronDown" : "chevron"))}</button>
            <b title="${t.name}">${t.name}</b>
            ${t.custom ? raw('<span class="badge outline">custom</span>') : html`<span class="badge">${t.server_id}</span>`}
            ${hints.destructiveHint ? raw('<span class="badge red">destructive</span>') : hints.readOnlyHint ? raw('<span class="badge">read-only</span>') : ""}
            ${t.protected ? raw('<span class="badge amber">essential</span>') : ""}
          </div>
          <select class="select ${!t.reaches || missingReach ? "invalid" : ""}" data-f="reaches" aria-label="Resource this tool reaches">${resourceOptions(t.reaches)}</select>
          <input class="input" data-f="scopes" value="${t.scopes}" placeholder="Scopes, comma separated" aria-label="Scopes">
          <label class="switch" title="A person must approve each call"><input type="checkbox" data-f="requires_human_approval" ${raw(t.requires_human_approval ? "checked" : "")}><i></i>Approval</label>
          <label class="switch" title="This permission must be preserved; What-if will not remove it"><input type="checkbox" data-f="protected" ${raw(t.protected ? "checked" : "")}><i></i>Essential (keep)</label>
          <button class="btn icon danger" data-remove-tool="${key}" aria-label="Remove tool">${raw(icon("x"))}</button>
        </div>
        ${open.has(key) ? html`
          <div class="tool-detail">
            ${t.custom
              ? html`<label class="field" style="margin-top:10px"><span>Description</span><textarea class="textarea" data-f="description" rows="2" placeholder="What does this tool do?">${t.description}</textarea></label>`
              : html`<div class="desc">${t.description || "No description from the server."}</div>`}
            <div><div class="tiny faint" style="margin-bottom:6px">Type hints ${t.custom ? "" : "(from the MCP server)"}</div>
              <div class="hints">${HINTS.map(([k, l]) => html`<span class="hint ${hints[k] ? "on" : ""} ${k === "destructiveHint" ? "destructive" : ""}">${l}${hints[k] == null ? " ?" : ""}</span>`)}</div></div>
            <details class="disclose"><summary>${raw(icon("chevron"))}Input schema</summary><pre class="code" style="margin-top:8px">${JSON.stringify(t.inputSchema || { type: "object" }, null, 2)}</pre></details>
          </div>` : ""}
      </div>`;
  };

  const render = () => {
    const sc = draft.scenario;
    body.innerHTML = html`
      <section class="card">
        <div class="card-head"><h2><span class="num">1</span>Scenario</h2></div>
        <div class="grid cols-2">
          <label class="field"><span>Scenario ID</span><input class="input mono" data-s="id" value="${sc.id}" placeholder="nimbuscart_v2" autocomplete="off"></label>
          <label class="field"><span>Title <span class="faint">(optional)</span></span><input class="input" data-s="title" value="${sc.title}" placeholder="NimbusCart"></label>
        </div>
        <label class="field" style="margin-top:12px"><span>Description <span class="faint">(optional)</span></span><textarea class="textarea" data-s="description" rows="2" placeholder="What the system does and how the agents work together.">${sc.description}</textarea></label>
      </section>

      <section class="card">
        <div class="card-head"><h2><span class="num">2</span>Resources</h2><span class="tiny faint">${sc.resources.length} defined</span></div>
        <p class="card-sub">Anything a tool reads or writes: inboxes, databases, channels, queues. Sensitivity and trust are inferred later by the analyzer.</p>
        <div class="rows">
          ${sc.resources.map((r, i) => html`
            <div class="resource-row" data-res="${i}">
              <input class="input mono" data-r="id" value="${r.id}" placeholder="orders_db" aria-label="Resource ID" autocomplete="off">
              <input class="input" data-r="name" value="${r.name}" placeholder="Order records" aria-label="Resource name">
              <button class="btn icon danger" data-remove-res="${i}" aria-label="Remove resource">${raw(icon("trash"))}</button>
            </div>`)}
        </div>
        <button class="btn ghost" id="add-res" style="margin-top:10px">${raw(icon("plus"))} Add resource</button>
      </section>

      <section class="card">
        <div class="card-head"><h2><span class="num">3</span>Agents</h2><span class="tiny faint">${sc.agents.length} agent${sc.agents.length === 1 ? "" : "s"}</span></div>
        <div class="callout info" style="margin:-4px 0 18px">${raw(icon("info"))}<div>You only enter what the analyzer can't know: <strong>where</strong> each tool reaches, its scopes, whether a human approves it, and whether the permission is essential. Essential permissions are preserved by What-if changes. Access direction, sensitivity, trust and irreversibility are inferred by <code>agent.py</code>.</div></div>
        ${sc.agents.map((a, ai) => html`
          <div class="agent-card" data-agent="${ai}">
            <div class="agent-head">
              <label class="field"><span>Agent name</span><input class="input mono" data-a="name" value="${a.name}" placeholder="support_agent" autocomplete="off"></label>
              <label class="field"><span>What it does</span><input class="input" data-a="description" value="${a.description}" placeholder="Answers customers and drafts alerts."></label>
              <div class="field"><span>&nbsp;</span><button class="btn icon danger" data-remove-agent="${ai}" aria-label="Remove agent">${raw(icon("trash"))}</button></div>
            </div>
            <div class="tool-list">${a.tools.map((t, ti) => toolRow(t, ai, ti))}</div>
            <div class="add-tool"><button class="btn sm" data-add-tool="${ai}">${raw(icon("plus"))} Add tool</button></div>
          </div>`)}
        <button class="btn ghost" id="add-agent" style="margin-top:12px">${raw(icon("plus"))} Add agent</button>
      </section>`.__raw;
    updateCounts();
  };

  const updateCounts = () => {
    const sc = draft.scenario;
    const tools = sc.agents.reduce((n, a) => n + a.tools.length, 0);
    const problems = localProblems(draft);
    $("#counts", view).innerHTML = html`${sc.resources.length} resources · ${sc.agents.length} agents · ${tools} tools ${problems.length ? html`· <span style="color:var(--amber)">${problems.length} to fix</span>` : html`· <span style="color:var(--green)">looks complete</span>`}`.__raw;
  };

  // ---------- tool picker (searchable, grouped by server_id)
  let picker = null;
  const closePicker = () => { picker?.remove(); picker = null; document.removeEventListener("pointerdown", outside, true); };
  const outside = e => { if (picker && !picker.contains(e.target) && !e.target.closest("[data-add-tool]")) closePicker(); };
  const openPicker = (anchor, ai) => {
    closePicker();
    picker = el(html`<div class="picker" role="dialog" aria-label="Choose a tool">
      <div class="picker-search">${raw(icon("search"))}<input placeholder="Search ${catalog.servers.reduce((n, s) => n + s.tools.length, 0)} tools by name or description" aria-label="Search tools"></div>
      <div class="picker-list" role="listbox"></div>
      <div class="picker-foot"><button class="btn sm ghost" data-custom>${raw(icon("plus"))} Custom tool (not in the catalog)</button></div></div>`);
    anchor.appendChild(picker);
    const input = $("input", picker), list = $(".picker-list", picker);
    let items = [], active = 0;
    const draw = () => {
      const q = input.value.trim().toLowerCase();
      items = [];
      let markup = "";
      for (const s of catalog.servers) {
        const hits = s.tools.filter(t => !q || t.name.toLowerCase().includes(q) || (t.title || "").toLowerCase().includes(q) || (t.description || "").toLowerCase().includes(q));
        if (!hits.length) continue;
        markup += html`<div class="picker-group"><span>${s.server_id}</span><span>${hits.length}</span></div>`.__raw;
        for (const t of hits) {
          const i = items.push({ server_id: s.server_id, tool: t }) - 1;
          const h = t.type_hints || {};
          markup += html`<div class="picker-item" role="option" data-i="${i}"><span class="n">${t.name}</span>
            <span>${h.destructiveHint ? raw('<span class="badge red">destructive</span>') : h.readOnlyHint ? raw('<span class="badge">read-only</span>') : ""}</span>
            <span class="d">${(t.description || "").split("\n")[0]}</span></div>`.__raw;
        }
      }
      list.innerHTML = markup || html`<div class="empty small" style="padding:24px">No tools match “${input.value}”.</div>`.__raw;
      active = Math.min(active, Math.max(0, items.length - 1));
      highlight();
    };
    const highlight = () => $$(".picker-item", list).forEach(n => { const on = +n.dataset.i === active; n.classList.toggle("active", on); if (on) n.scrollIntoView({ block: "nearest" }); });
    const choose = i => {
      const it = items[i];
      if (!it) return;
      const resources = draft.scenario.resources.filter(r => r.id.trim());
      draft.scenario.agents[ai].tools.push({
        name: it.tool.name, server_id: it.server_id, reaches: resources.length === 1 ? resources[0].id : "",
        requires_human_approval: false, protected: false, scopes: "",
        description: it.tool.description || "", inputSchema: it.tool.inputSchema, type_hints: it.tool.type_hints || {}, custom: false,
      });
      open.add(`${ai}:${draft.scenario.agents[ai].tools.length - 1}`);
      save(); closePicker(); render();
    };
    input.addEventListener("input", () => { active = 0; draw(); });
    input.addEventListener("keydown", e => {
      if (e.key === "ArrowDown") { e.preventDefault(); active = Math.min(items.length - 1, active + 1); highlight(); }
      if (e.key === "ArrowUp") { e.preventDefault(); active = Math.max(0, active - 1); highlight(); }
      if (e.key === "Enter") { e.preventDefault(); choose(active); }
      if (e.key === "Escape") closePicker();
    });
    list.addEventListener("click", e => { const it = e.target.closest(".picker-item"); if (it) choose(+it.dataset.i); });
    $("[data-custom]", picker).addEventListener("click", () => {
      const name = input.value.trim() || "custom.tool";
      draft.scenario.agents[ai].tools.push({ name, server_id: null, reaches: "", requires_human_approval: false, protected: false, scopes: "", description: "", inputSchema: { type: "object" }, type_hints: {}, custom: true });
      open.add(`${ai}:${draft.scenario.agents[ai].tools.length - 1}`);
      save(); closePicker(); render();
    });
    draw();
    input.focus();
    setTimeout(() => document.addEventListener("pointerdown", outside, true));
  };

  // ---------- events
  view.addEventListener("input", e => {
    const t = e.target;
    const sc = draft.scenario;
    if (t.dataset.s) sc[t.dataset.s] = t.value;
    else if (t.dataset.r) {
      const i = +t.closest("[data-res]").dataset.res;
      const prev = sc.resources[i].id;
      sc.resources[i][t.dataset.r] = t.value;
      if (t.dataset.r === "id") for (const a of sc.agents) for (const tool of a.tools) if (tool.reaches === prev && prev) tool.reaches = t.value;
    } else if (t.dataset.a) sc.agents[+t.closest("[data-agent]").dataset.agent][t.dataset.a] = t.value;
    else if (t.dataset.f && t.type !== "checkbox" && t.tagName !== "SELECT") {
      const [ai, ti] = t.closest("[data-tool]").dataset.tool.split(":").map(Number);
      sc.agents[ai].tools[ti][t.dataset.f] = t.value;
    } else return;
    save(); updateCounts();
  });
  view.addEventListener("change", e => {
    const t = e.target;
    if (t.dataset.f === "reaches" || t.dataset.f === "requires_human_approval" || t.dataset.f === "protected") {
      const [ai, ti] = t.closest("[data-tool]").dataset.tool.split(":").map(Number);
      draft.scenario.agents[ai].tools[ti][t.dataset.f] = t.type === "checkbox" ? t.checked : t.value;
      t.classList.remove("invalid");
      save(); updateCounts();
    } else if (t.dataset.r === "id") render();    // refresh "reaches" dropdowns
  });
  view.addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b) return;
    const sc = draft.scenario;
    if (b.id === "add-res") { sc.resources.push({ id: "", name: "" }); save(); render(); $$("[data-res]", view).at(-1).querySelector("input").focus(); }
    else if (b.dataset.removeRes) { sc.resources.splice(+b.dataset.removeRes, 1); save(); render(); }
    else if (b.id === "add-agent") { sc.agents.push({ name: "", description: "", tools: [] }); save(); render(); $$("[data-agent]", view).at(-1).querySelector("input").focus(); }
    else if (b.dataset.removeAgent) { sc.agents.splice(+b.dataset.removeAgent, 1); open.clear(); save(); render(); }
    else if (b.dataset.addTool) openPicker(b.closest(".add-tool"), +b.dataset.addTool);
    else if (b.dataset.removeTool) { const [ai, ti] = b.dataset.removeTool.split(":").map(Number); sc.agents[ai].tools.splice(ti, 1); open.clear(); save(); render(); }
    else if (b.dataset.expand) { open.has(b.dataset.expand) ? open.delete(b.dataset.expand) : open.add(b.dataset.expand); render(); }
  });
  $("#load-form", view).addEventListener("click", async () => {
    const form = await api.form();
    if (!form.exists) return toast("There is no form.json yet", "info");
    draft = normaliseLoaded(form.form, index); origin = "form.json"; open.clear(); save(); renderOrigin(); render();
    toast("Loaded form.json");
  });
  $("#reset", view).addEventListener("click", () => {
    if (!confirm("Start an empty scenario? Your current draft in this browser will be cleared.")) return;
    draft = blankDraft(); origin = "blank"; open.clear(); save(); renderOrigin(); render();
  });
  $("#next", view).addEventListener("click", () => { save(); ctx.navigate("review"); });

  renderOrigin();
  render();
  return closePicker;
}

/* =================================================================== 3. Review & run */

export async function reviewPage(view, ctx) {
  const { draft } = await loadDraft();
  const payload = payloadFromDraft(draft);
  const local = localProblems(draft);
  const status = await ctx.refreshStatus();
  const check = local.length ? null : await api.checkForm(payload).catch(e => ({ ok: false, errors: [{ field: "form", message: e.message }] }));
  const ready = !local.length && check?.ok;
  const sc = payload.scenario;

  view.innerHTML = html`
    <div class="page">
      <header class="page-head">
        <div>
          <div class="eyebrow">Step 3 of 3</div>
          <h1>Review &amp; run</h1>
          <p>One last look. Running saves <code>form.json</code> and calls <code>workflow.py submit form.json</code>, which hydrates the tools and asks the analyzer to label every resource and permission.</p>
        </div>
      </header>

      <div class="grid cols-4">
        <div class="tile"><div class="label">Resources</div><div class="value">${sc.resources.length}</div></div>
        <div class="tile"><div class="label">Agents</div><div class="value">${sc.agents.length}</div></div>
        <div class="tile"><div class="label">Tools</div><div class="value">${sc.agents.reduce((n, a) => n + a.tools.length, 0)}</div></div>
        <div class="tile"><div class="label">Pre-flight check</div><div class="value" style="font-size:22px;margin-top:10px;color:${ready ? "var(--green)" : "var(--amber)"}">${ready ? "Ready" : "Needs work"}</div></div>
      </div>
      <div class="section-gap"></div>

      ${!ready ? html`<div class="callout warn">${raw(icon("warn"))}<div><strong>Fix these on the <a href="#/scenario">scenario page</a> first:</strong>
        <ul style="margin:6px 0 0;padding-left:18px">${(local.length ? local : check.errors.map(e => `${e.field}: ${e.message}`)).slice(0, 8).map(m => html`<li>${m}</li>`)}</ul></div></div>` :
        html`<div class="callout ok">${raw(icon("ok"))}<div><strong>The backend accepted this form.</strong> Every selected tool was found in the catalog or has its own description, and every “reaches” points at a known resource.</div></div>`}
      ${!status.analyzer_key_configured ? html`<div class="callout warn" style="margin-top:12px">${raw(icon("lock"))}<div><strong>No analyzer key found.</strong> Set <code>GOOGLE_API_KEY</code> or <code>GEMINI_API_KEY</code> in your environment or the project's <code>.env</code> file, then restart the app. The key never leaves your computer and is not shown here.</div></div>` : ""}

      <div class="section-gap"></div>
      <section class="card">
        <div class="card-head"><h2>${sc.title || sc.id || "Untitled scenario"}</h2><span class="badge mono">${sc.id || "no id"}</span></div>
        ${sc.description ? html`<p class="card-sub" style="margin-top:-8px">${sc.description}</p>` : ""}
        ${sc.agents.map(a => html`
          <div class="outline-agent">
            <div style="display:flex;gap:10px;align-items:center"><div class="avatar">${raw(icon("agent"))}</div><div><b class="mono" style="font-size:14px">${a.name || "unnamed agent"}</b><div class="tiny muted">${a.description}</div></div></div>
            ${a.tools.map(t => html`<div class="outline-tool"><span class="mono">${t.name}</span><span class="arrow">→</span><span class="mono muted">${t.reaches || "?"}</span>
              <span>${t.requires_human_approval ? raw('<span class="badge green">approval</span>') : ""} ${t.protected ? raw('<span class="badge amber">essential</span>') : ""} ${t.server_id ? html`<span class="badge">${t.server_id}</span>` : raw('<span class="badge outline">custom</span>')}</span></div>`)}
            ${!a.tools.length ? raw('<div class="outline-tool faint">No tools</div>') : ""}
          </div>`)}
        <details class="disclose" style="margin-top:12px"><summary>${raw(icon("chevron"))}Show the form.json that will be saved</summary><pre class="code" style="margin-top:8px;max-height:360px">${JSON.stringify(payload, null, 2)}</pre></details>
      </section>

      <section class="card" id="run-card">
        <div class="card-head"><h2>Run analysis</h2></div>
        <div id="run"></div>
      </section>
    </div>`.__raw;

  const box = $("#run", view);
  const steps = ["Validate the form", "Save form.json", "Run workflow.py submit (agent.py)", "Check output_from_llm.json"];
  const drawSteps = (states, extra = "") => {
    box.innerHTML = html`<div class="progress-steps">${steps.map((s, i) => html`
      <div class="pstep ${states[i] || ""}"><span class="mark">${states[i] === "done" ? raw(icon("check")) : states[i] === "fail" ? raw(icon("x")) : states[i] === "run" ? raw('<span class="spinner" style="width:12px;height:12px"></span>') : ""}</span>${s}</div>`)}</div>${raw(extra)}`.__raw;
  };
  const idle = () => {
    box.innerHTML = html`<p class="muted small" style="margin:0 0 16px">The analyzer usually takes 10–60 seconds. Other workflow actions wait until it finishes.</p>
      <button class="btn primary lg" id="go" ${raw(ready ? "" : "disabled")}>${raw(icon("play"))} Run analysis</button>`.__raw;
    $("#go", box)?.addEventListener("click", run);
  };
  const run = async () => {
    const t0 = Date.now();
    drawSteps(["done", "run", "run", ""], `<p class="small muted" id="elapsed" style="margin:16px 0 0">Working… 0 s</p>`);
    const timer = setInterval(() => { const e = $("#elapsed", box); if (e) e.textContent = `Working… ${Math.round((Date.now() - t0) / 1000)} s`; }, 1000);
    try {
      const res = await api.submitForm(payload);
      clearInterval(timer);
      clearAnalysisCache();
      ctx.source = "latest";
      drawSteps(["done", "done", "done", "done"], html`
        <div class="callout ok" style="margin-top:18px">${raw(icon("ok"))}<div><strong>Analysis complete</strong> in ${res.seconds} s · ${res.scenario.title}
          <span class="badge ${{ low: "green", medium: "amber", high: "red", critical: "red" }[res.scenario.risk_tier] || ""}" style="margin-left:6px">analyzer tier: ${res.scenario.risk_tier}</span></div></div>
        <div style="display:flex;gap:10px;margin-top:16px"><a class="btn primary" href="#/graph">Open security graph ${raw(icon("arrow"))}</a><a class="btn" href="#/paths">See attack paths</a></div>`.__raw);
      toast("output_from_llm.json updated");
    } catch (e) {
      clearInterval(timer);
      const d = e.detail || {};
      const states = d.stage === "validation" ? ["fail"] : d.stage === "output" ? ["done", "done", "done", "fail"] : ["done", "done", "fail"];
      const errs = d.errors ? d.errors.map(x => `${x.field}: ${x.message}`).join("\n") : d.error || e.message;
      drawSteps(states, html`<div class="callout error" style="margin-top:18px">${raw(icon("error"))}<div><strong>The analysis did not finish.</strong> ${d.stage === "output" ? "The analyzer's output does not match the expected schema." : "output_from_llm.json was not updated by this run."}<br><code style="white-space:pre-wrap">${errs}</code></div></div>
        <button class="btn" id="retry" style="margin-top:14px">${raw(icon("refresh"))} Try again</button>`.__raw);
      $("#retry", box).addEventListener("click", run);
    } finally {
      ctx.refreshStatus();
    }
  };
  idle();
}
