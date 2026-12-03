// Analysis: Security graph · Attack paths · What-if · Auto-fixer
// Every number on these pages comes from the backend adapters, which call the
// team's graph_builder / attack_path code. Nothing here computes a score.

import { api, analysis } from "../api.js";
import { icon, html, raw, $, $$, toast, fmtScore, pretty, trustBadge, meter, emptyState, ago, storage } from "../ui.js";
import { GraphView, inspectorHTML } from "../graph.js";

const TIER = { low: "green", medium: "amber", high: "red", critical: "red" };

/* ---------------------------------------------------------------- shared */

async function sourceHeader(view, ctx, { eyebrow, title, lede, wide = true }) {
  const { sources } = await api.sources();
  let current = ctx.source;
  if (!sources.find(s => s.id === current && s.available)) current = sources.find(s => s.available)?.id || current;
  ctx.source = current;
  view.innerHTML = html`
    <div class="page ${wide ? "wide" : ""}">
      <header class="page-head">
        <div>
          <div class="eyebrow">${eyebrow}</div>
          <h1>${title}</h1>
          <p>${lede}</p>
          <span class="tiny faint page-source-meta" id="source-meta"></span>
        </div>
        <div class="page-source-tools">
          <div class="seg" role="tablist" aria-label="System to analyze">
            ${sources.map(s => html`<button class="${s.id === current ? "on" : ""}" data-source="${s.id}" ${raw(s.available ? "" : "disabled")} aria-pressed="${s.id === current}" aria-label="${s.label}" title="${s.hint}${s.problem ? " — " + s.problem : ""}">${s.label}</button>`)}
          </div>
        </div>
      </header>
      <div id="content"></div>
    </div>`.__raw;
  const meta = sources.find(s => s.id === current);
  if (meta) $("#source-meta", view).textContent = `${meta.file}${meta.updated ? " · " + ago(meta.updated) : ""}${meta.available && meta.schema_ok === false ? " · loose schema" : ""}`;
  $$("[data-source]", view).forEach(b => b.addEventListener("click", () => {
    if (b.dataset.source === ctx.source) return;
    ctx.source = b.dataset.source;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }));
  return { content: $("#content", view), source: current, sources };
}

async function loadAnalysis(content, source) {
  try {
    return await analysis(source);
  } catch (e) {
    content.innerHTML = emptyState("No analysis to show yet",
      e.status === 404 ? "Run the setup steps to create output_from_llm.json, or switch to the sample system above." : e.message,
      "graph", `<a class="btn primary" href="#/servers" style="margin-top:14px">Start setup</a>`).__raw;
    return null;
  }
}

function scenarioCard(sc, stats) {
  return html`
    <div class="card">
      <div class="eyebrow">System</div>
      <h2>${sc.title || sc.id || "Untitled"}</h2>
      ${sc.risk_tier ? html`<div style="margin-top:8px"><span class="badge ${TIER[sc.risk_tier] || ""}">Analyzer tier: ${sc.risk_tier}</span></div>` : ""}
      ${sc.description ? html`<p class="small muted" style="margin:12px 0 0">${sc.description}</p>` : ""}
      <hr class="divider">
      <dl class="kv">
        <dt>Agents</dt><dd>${stats.agents}</dd>
        <dt>Resources</dt><dd>${stats.resources}</dd>
        <dt>Permissions</dt><dd>${stats.edges} edges</dd>
        <dt>Parallel edges</dt><dd>${stats.parallel_groups ? `${stats.parallel_groups} node pair${stats.parallel_groups > 1 ? "s" : ""} with several tools` : "none"}</dd>
      </dl>
      <hr class="divider">
      <p class="tiny faint" style="margin:0">Click a node or edge to inspect it. Drag to move, scroll to zoom, double-click empty space to fit.</p>
    </div>`;
}

const helpers = { meter, trustBadge, html, raw };

/* ---------------------------------------------------------------- Security graph */

export async function graphPage(view, ctx) {
  const { content, source } = await sourceHeader(view, ctx, {
    eyebrow: "Analyze", title: "Security graph",
    lede: "Every agent, resource and permission, exactly as graph_builder builds it. Arrows follow the data: reads point into an agent, writes point out to a resource.",
  });
  const data = await loadAnalysis(content, source);
  if (!data) return;

  content.innerHTML = html`
    <div class="graph-layout">
      <div class="card graph-card"><div id="graph"></div></div>
      <aside class="inspector" id="inspector"></aside>
    </div>`.__raw;
  const inspector = $("#inspector", content);
  const showDefault = () => (inspector.innerHTML = scenarioCard(data.scenario, data.graph.stats).__raw);
  const gv = new GraphView($("#graph", content), {
    onSelect(sel) {
      if (!sel) return showDefault();
      inspector.innerHTML = html`<div class="card">${inspectorHTML(sel, helpers)}<button class="btn sm" id="clear-sel" style="margin-top:18px">Clear selection</button></div>`.__raw;
      $("#clear-sel", inspector).addEventListener("click", () => gv.select(null));
      $$("[data-edge]", inspector).forEach(p => p.addEventListener("click", () => gv.select({ type: "edge", id: p.dataset.edge })));
    },
  });
  gv.setData(data.graph);
  showDefault();
  return () => gv.destroy();
}

/* ---------------------------------------------------------------- Attack paths */

function pathRoute(p) {
  return html`<div class="ends"><span>${pretty(p.entry)}</span>${raw(icon("arrow"))}<span>${pretty(p.target)}</span></div>
    <div class="meta">
      <span class="badge">${p.steps.length} hop${p.steps.length === 1 ? "" : "s"}</span>
      ${p.agents.length ? html`<span class="badge blue">${p.agents.length} agent${p.agents.length === 1 ? "" : "s"}</span>` : ""}
      ${p.entry_trust ? trustBadge(p.entry_trust) : ""}
      ${p.approvals ? html`<span class="badge green">${raw(icon("shieldCheck"))}${p.approvals} approval${p.approvals > 1 ? "s" : ""}</span>` : ""}
    </div>`;
}

function timeline(p) {
  let out = html`<div class="tl-node">${raw(icon(p.entry_trust === "untrusted" ? "target" : "database"))}${pretty(p.nodes[0])}</div>`.__raw;
  for (const s of p.steps) {
    out += html`<div class="tl-edge"><span class="badge ${s.access === "write" ? "blue" : ""}">${s.access}</span><span class="mono">${s.tool}</span>${s.requires_human_approval ? raw('<span class="badge green">approval</span>') : ""}</div>`.__raw;
    out += html`<div class="tl-node">${raw(icon(s.target === p.target ? "target" : (s.access === "read" ? "agent" : "database")))}${pretty(s.target)}</div>`.__raw;
  }
  return raw(`<div class="timeline">${out}</div>`);
}

export async function pathsPage(view, ctx) {
  const { content, source } = await sourceHeader(view, ctx, {
    eyebrow: "Analyze", title: "Attack paths",
    lede: "Every route an attacker could take from one resource to another through your agents, ranked by the team's attack_path_scorer.",
  });
  const data = await loadAnalysis(content, source);
  if (!data) return;
  const { paths, overview } = data;
  if (!paths.length) {
    content.innerHTML = emptyState("No attack paths", "attack_path_finder found no route between any two resources in this system.", "shieldCheck").__raw;
    return;
  }
  const worst = overview.worst || 1;
  let selected = storage.get(`brs.path.${source}`, "p1");
  if (!paths.find(p => p.id === selected)) selected = "p1";
  let query = "";
  let showAll = false;

  // Score distribution, highest first (bars are relative to the worst path).
  const bins = paths.filter(p => p.score != null).map(p => p.score);

  content.innerHTML = html`
    <div class="grid cols-4">
      <div class="tile hero"><div class="label">Worst path score</div><div class="value">${fmtScore(overview.worst)}</div><div class="note">from attack_path_scorer</div></div>
      <div class="tile"><div class="label">Attack paths</div><div class="value">${overview.count}</div><div class="note">median score ${fmtScore(overview.median)}</div></div>
      <div class="tile"><div class="label">Entry points</div><div class="value">${overview.entries} <small>${overview.untrusted_entries} untrusted</small></div><div class="note">resources where paths start</div></div>
      <div class="tile"><div class="label">Most targeted</div><div class="value" style="font-size:20px;margin-top:10px">${pretty(overview.top_targets[0]?.id)}</div><div class="note">${overview.top_targets[0]?.paths} paths end here</div></div>
    </div>
    <div class="card" style="margin-top:16px;padding:18px 22px">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px"><h3>Score distribution</h3><span class="tiny faint">each bar is one path, highest first</span></div>
      <div class="dist">${bins.map((v, i) => html`<i class="${i === 0 ? "top" : ""}" style="height:${Math.max(4, (v / worst) * 100)}%" title="#${i + 1}: ${fmtScore(v)}"></i>`)}</div>
    </div>
    <div class="section-gap"></div>
    <div class="paths-layout">
      <div>
        <div class="toolbar-row">
          <label class="search"><span class="sr">${raw(icon("search"))}</span><input class="input" id="q" placeholder="Filter by agent, resource or tool" aria-label="Filter paths"></label>
          <span class="tiny faint" id="shown"></span>
        </div>
        <div class="path-list" id="list"></div>
        <div style="text-align:center;margin-top:12px"><button class="btn sm" id="more" hidden></button></div>
      </div>
      <div class="inspector">
        <div class="card graph-card">
          <div class="pane-head" style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid var(--line)">
            <h3 id="sel-title">Path</h3><span class="badge red" id="sel-score"></span>
          </div>
          <div id="mini"></div>
        </div>
        <p class="tiny faint" style="margin:10px 4px 0">Score = impact × likelihood, as defined in attack_path.py. Bars are relative to the worst path.</p>
      </div>
    </div>`.__raw;

  const gv = new GraphView($("#mini", content), { legend: false, labels: false, colWidth: 250 });
  $("#mini", content).classList.add("mini");
  gv.setData(data.graph);

  const filtered = () => {
    const q = query.toLowerCase();
    return paths.filter(p => !q || p.nodes.some(n => n.toLowerCase().includes(q)) || p.steps.some(s => (s.tool || "").toLowerCase().includes(q)));
  };
  const drawList = () => {
    const list = filtered();
    const visible = showAll ? list : list.slice(0, 12);
    $("#shown", content).textContent = `${list.length} of ${paths.length} paths`;
    $("#list", content).innerHTML = visible.map(p => html`
      <article class="path-card ${p.id === selected ? "active" : ""}" data-id="${p.id}">
        <div class="path-top" role="button" tabindex="0" aria-expanded="${p.id === selected}">
          <div class="rank">#${p.rank}</div>
          <div class="path-route">${pathRoute(p)}</div>
          <div class="score"><b>${fmtScore(p.score)}</b><div class="bar"><i style="width:${p.score == null ? 0 : (p.score / worst) * 100}%"></i></div></div>
        </div>
        ${p.id === selected ? html`<div class="path-steps">${timeline(p)}</div>` : ""}
      </article>`.__raw).join("") || emptyState("Nothing matches", "Try another agent, resource or tool name.", "search").__raw;
    const more = $("#more", content);
    more.hidden = list.length <= 12;
    more.textContent = showAll ? "Show top 12" : `Show all ${list.length}`;
  };
  const selectPath = id => {
    selected = id;
    storage.set(`brs.path.${source}`, id);
    const p = paths.find(x => x.id === id);
    $("#sel-title", content).textContent = `#${p.rank}  ${pretty(p.entry)} → ${pretty(p.target)}`;
    $("#sel-score", content).textContent = `score ${fmtScore(p.score)}`;
    gv.highlightPath(p);
    drawList();
  };

  $("#q", content).addEventListener("input", e => { query = e.target.value; drawList(); });
  $("#more", content).addEventListener("click", () => { showAll = !showAll; drawList(); });
  const pick = e => { const card = e.target.closest(".path-top"); if (card) selectPath(card.closest(".path-card").dataset.id); };
  $("#list", content).addEventListener("click", pick);
  $("#list", content).addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(e); } });
  selectPath(selected);
  return () => gv.destroy();
}

/* ---------------------------------------------------------------- What-if */

const ACTION_META = {
  approve_edge: { label: "Require approval", icon: "shieldCheck", color: "var(--green)", needs: "edge" },
  remove_edge: { label: "Remove permission", icon: "scissors", color: "var(--red)", needs: "edge" },
  verify_resource: { label: "Verify resource", icon: "badgeCheck", color: "var(--accent)", needs: "resource" },
};

function compareTable(before, after) {
  const rows = Math.min(6, Math.max(before.paths.length, after.paths.length));
  let out = "";
  for (let i = 0; i < rows; i++) {
    const b = before.paths[i], a = after.paths[i];
    out += html`<tr>
      <td class="faint">#${i + 1}</td>
      <td>${b ? `${pretty(b.entry)} → ${pretty(b.target)}` : "—"}</td><td class="num">${b ? fmtScore(b.score) : ""}</td>
      <td>${a ? `${pretty(a.entry)} → ${pretty(a.target)}` : "—"}</td><td class="num">${a ? fmtScore(a.score) : ""}</td></tr>`.__raw;
  }
  return raw(`<table class="cmp-table"><thead><tr><th></th><th>Before</th><th style="text-align:right">Score</th><th>After</th><th style="text-align:right">Score</th></tr></thead><tbody>${out}</tbody></table>`);
}

function deltaBlock(d) {
  const pct = d.change_pct;
  return html`<div class="delta">
    <span class="big">${fmtScore(d.worst_before)}</span><span class="arrow">→</span><span class="big" style="color:${(d.worst_after ?? 0) < (d.worst_before ?? 0) ? "var(--green)" : "inherit"}">${fmtScore(d.worst_after)}</span>
    ${pct != null ? html`<span class="${pct < 0 ? "down" : pct > 0 ? "up" : ""}">${pct > 0 ? "+" : ""}${pct}%</span>` : ""}
  </div>
  <div class="small muted" style="margin-top:8px">Worst path score · ${d.paths_before} → ${d.paths_after} paths${d.paths_eliminated ? ` · ${d.paths_eliminated} eliminated` : ""}</div>`;
}

function marksFor(actions) {
  const before = { edges: {}, nodes: {} }, after = { edges: {}, nodes: {} };
  for (const a of actions) {
    const id = a.edge ? a.edge.join("|") : null;
    if (a.type === "approve_edge") after.edges[id] = "approved";
    if (a.type === "remove_edge") before.edges[id] = "removed";
    if (a.type === "verify_resource") after.nodes[a.resource] = "verified";
  }
  return { before, after };
}

function comparePanes(container, cmp, actions, { labels = false } = {}) {
  container.innerHTML = html`
    <div class="compare">
      <div class="card graph-card"><div class="pane-head"><h3>Before</h3><span class="tiny faint">original · worst path in red</span></div><div data-pane="before"></div></div>
      <div class="card graph-card"><div class="pane-head"><h3>After</h3><span class="tiny faint">modified copy · worst path in red</span></div><div data-pane="after"></div></div>
    </div>`.__raw;
  const marks = marksFor(actions);
  const views = [];
  for (const side of ["before", "after"]) {
    const host = $(`[data-pane="${side}"]`, container);
    host.classList.add("compact");
    const gv = new GraphView(host, { legend: false, labels, colWidth: 240 });
    gv.setData(cmp[side].graph);
    gv.setMarks(marks[side]);
    if (cmp[side].paths[0]) gv.highlightPath(cmp[side].paths[0]);
    views.push(gv);
  }
  return () => views.forEach(v => v.destroy());
}

export async function whatIfPage(view, ctx) {
  const { content, source } = await sourceHeader(view, ctx, {
    eyebrow: "Analyze", title: "What-if analysis",
    lede: "Try a fix before you make it. Changes run through the team's attack_path_modifier on a copy. The original system is never modified.",
  });
  const data = await loadAnalysis(content, source);
  if (!data) return;

  const key = `brs.whatif.${source}`;
  let actions = storage.get(key, []);
  let kind = "approve_edge";
  let disposeCompare = null;
  const edges = data.graph.edges;
  const resources = data.graph.nodes.filter(n => n.type !== "agent");

  content.innerHTML = html`
    <div class="whatif-layout">
      <aside>
        <div class="card">
          <h2 style="font-size:19px">Changes</h2>
          <p class="small muted" style="margin:6px 0 16px">Pick a change, choose what it applies to, then add it. Results update instantly.</p>
          <div class="seg" id="kind" style="width:100%;display:flex">
            ${Object.entries(ACTION_META).map(([k, m]) => html`<button data-kind="${k}" class="${k === kind ? "on" : ""}" style="flex:1">${m.label.split(" ")[0]}</button>`)}
          </div>
          <label class="field" style="margin-top:14px"><span id="target-label">Permission</span><select class="select" id="target"></select></label>
          <button class="btn primary" id="add" style="width:100%;margin-top:12px">${raw(icon("plus"))} Add change</button>
          <div class="change-list" id="changes"></div>
          <button class="btn sm ghost" id="clear" style="margin-top:10px" hidden>Clear all</button>
        </div>
        <div class="callout info" style="margin-top:16px">${raw(icon("info"))}<div class="small"><strong>Tip:</strong> the edges on the current worst path are listed first.</div></div>
      </aside>
      <div>
        <div class="card" id="delta"></div>
        <div class="section-gap"></div>
        <div id="panes"></div>
      </div>
    </div>`.__raw;
  content.insertAdjacentHTML("beforeend", `<div class="section-gap"></div><div class="card" id="table"></div>`);

  const worstEdges = new Set(data.paths[0]?.edges || []);
  const fillTargets = () => {
    const sel = $("#target", content);
    const meta = ACTION_META[kind];
    $("#target-label", content).textContent = meta.needs === "edge" ? "Permission (edge)" : "Resource";
    if (meta.needs === "edge") {
      const used = new Set(actions.filter(a => a.type === kind).map(a => a.edge.join("|")));
      const removed = new Set(actions.filter(a => a.type === "remove_edge").map(a => a.edge.join("|")));
      const candidates = edges.filter(e =>
        !used.has(e.id)
        && !removed.has(e.id)
        && !(kind === "approve_edge" && e.requires_human_approval)
        && !(kind === "remove_edge" && e.protected)
      );
      candidates.sort((a, b) => (worstEdges.has(b.id) - worstEdges.has(a.id)));
      sel.innerHTML = candidates.map(e => html`<option value="${e.id}">${worstEdges.has(e.id) ? "● " : ""}${e.tool} · ${e.source} → ${e.target}</option>`.__raw).join("");
    } else {
      const used = new Set(actions.filter(a => a.type === "verify_resource").map(a => a.resource));
      sel.innerHTML = resources.filter(r => r.data_trust !== "verified" && !used.has(r.id))
        .map(r => html`<option value="${r.id}">${r.id} · ${r.data_trust || "no label"}</option>`.__raw).join("");
    }
    $("#add", content).disabled = !sel.options.length;
  };

  const drawChanges = () => {
    $("#changes", content).innerHTML = actions.map((a, i) => {
      const m = ACTION_META[a.type];
      return html`<div class="change"><span style="color:${m.color}">${raw(icon(m.icon))}</span>
        <div class="t"><div>${m.label}</div><div title="${a.edge ? a.edge.join(" › ") : a.resource}">${a.edge ? `${a.edge[2]} · ${a.edge[0]} → ${a.edge[1]}` : a.resource}</div></div>
        <button class="btn icon" data-del="${i}" aria-label="Remove change" style="width:26px;height:26px;background:transparent">${raw(icon("x"))}</button></div>`.__raw;
    }).join("") || `<div class="tiny faint" style="text-align:center;padding:10px">No changes yet: the comparison shows the system as it is.</div>`;
    $("#clear", content).hidden = !actions.length;
  };

  const run = async () => {
    storage.set(key, actions);
    drawChanges(); fillTargets();
    $("#delta", content).innerHTML = `<div class="small muted" style="display:flex;gap:10px;align-items:center"><span class="spinner"></span>Running the modifier…</div>`;
    try {
      const cmp = await api.whatIf(source, actions);
      $("#delta", content).innerHTML = html`<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap">
        <div>${deltaBlock(cmp.delta)}</div>
        <span class="badge ${actions.length ? "blue" : ""}">${actions.length} change${actions.length === 1 ? "" : "s"} applied to a copy</span></div>`.__raw;
      disposeCompare?.();
      disposeCompare = comparePanes($("#panes", content), cmp, actions);
      $("#table", content).innerHTML = html`<h3 style="margin-bottom:10px">Top paths, side by side</h3>${compareTable(cmp.before, cmp.after)}`.__raw;
    } catch (e) {
      $("#delta", content).innerHTML = html`<div class="callout error">${raw(icon("error"))}<div><strong>The modifier rejected this change.</strong><br>${e.message}</div></div>`.__raw;
      actions.pop();
      storage.set(key, actions);
      drawChanges(); fillTargets();
    }
  };

  $("#kind", content).addEventListener("click", e => {
    const b = e.target.closest("[data-kind]");
    if (!b) return;
    kind = b.dataset.kind;
    $$("[data-kind]", content).forEach(x => x.classList.toggle("on", x === b));
    fillTargets();
  });
  $("#add", content).addEventListener("click", () => {
    const v = $("#target", content).value;
    if (!v) return;
    actions.push(ACTION_META[kind].needs === "edge" ? { type: kind, edge: v.split("|") } : { type: kind, resource: v });
    run();
  });
  $("#changes", content).addEventListener("click", e => {
    const b = e.target.closest("[data-del]");
    if (b) { actions.splice(+b.dataset.del, 1); run(); }
  });
  $("#clear", content).addEventListener("click", () => { actions = []; run(); });

  fillTargets();
  await run();
  return () => disposeCompare?.();
}

/* ---------------------------------------------------------------- Auto-fixer */

export async function autoFixPage(view, ctx) {
  const { content, source } = await sourceHeader(view, ctx, {
    eyebrow: "Analyze", title: "Auto-fixer",
    lede: "Give it a budget and it selects high-gain fixes to reduce the system's combined attack-path risk. Costs are defined by the backend.",
  });
  const data = await loadAnalysis(content, source);
  if (!data) return;
  const st = await api.autofixStatus();
  let demo = !st.available && storage.get("brs.autofix.demo", false);
  let budget = storage.get("brs.autofix.budget", 6);
  let dispose = null;

  content.innerHTML = html`
    <div id="avail"></div>
    <div class="whatif-layout">
      <aside>
        <div class="card">
          <h2 style="font-size:19px">Budget</h2>
          <div style="display:flex;align-items:baseline;gap:8px;margin:14px 0 6px"><span class="budget-value" id="bv">${budget}</span><span class="muted small">cost units</span></div>
          <input type="range" min="0" max="20" step="1" value="${budget}" id="budget" aria-label="Budget">
          <hr class="divider">
          <h3 style="margin-bottom:10px">Cost of each fix</h3>
          <div class="cost-table">
            ${Object.entries(st.costs).map(([k, v]) => html`<div class="cost-row"><span>${st.labels[k]}</span><b>${v}</b></div>`)}
          </div>
          <button class="btn primary" id="run" style="width:100%;margin-top:18px">${raw(icon("wand"))} Find fixes</button>
        </div>
        <div id="alternatives"></div>
      </aside>
      <div id="result"></div>
    </div>`.__raw;

  const drawAvailability = () => {
    $("#avail", content).innerHTML = st.available ? "" : html`
      <div class="callout ${demo ? "demo" : "info"}" style="margin-bottom:16px">${raw(icon(demo ? "warn" : "info"))}
        <div style="flex:1"><strong>${demo ? "Demo data — not a real analysis." : "The auto-fixer algorithm hasn't been added to the project yet."}</strong><br>
          ${demo ? "The fix sequence below is hand-written sample data used to design this screen. The before/after scores are calculated by the real modifier and scorer for those sample fixes."
                 : raw("When the attack-path team adds <code>auto_fixer.py</code> with <code>auto_fix(graph, budget, costs)</code>, this page uses it automatically. You can preview the screen with clearly labelled demo data until then.")}</div>
        <label class="switch" style="flex:none"><input type="checkbox" id="demo" ${raw(demo ? "checked" : "")}><i></i>Demo data</label>
      </div>`.__raw;
    $("#demo", content)?.addEventListener("change", e => { demo = e.target.checked; storage.set("brs.autofix.demo", demo); drawAvailability(); drawIdle(); });
    $("#run", content).disabled = !st.available && !demo;
  };

  const drawIdle = () => {
    dispose?.(); dispose = null;
    $("#alternatives", content).innerHTML = "";
    $("#result", content).innerHTML = (st.available || demo)
      ? emptyState("Set a budget and find fixes", "The plan, its cost and a before/after graph appear here.", "wand").__raw
      : emptyState("Waiting for the algorithm", "Turn on demo data above to preview how results will look.", "wand").__raw;
  };

  const ribbon = r => (r.demo ? `<span class="demo-ribbon">DEMO DATA</span>` : `<span class="badge green">${raw(icon("check")).__raw}${r.provider === "engine" ? "from attack_path.py" : "from auto_fixer.py"}</span>`);

  const run = async () => {
    const box = $("#result", content);
    const alternativesBox = $("#alternatives", content);
    alternativesBox.innerHTML = "";
    box.innerHTML = `<div class="card small muted" style="display:flex;gap:10px;align-items:center"><span class="spinner"></span>Searching for fixes…</div>`;
    try {
      const r = await api.autofix(source, budget, demo);
      if (!r.available) { box.innerHTML = emptyState("No plan available", r.message || "", "info").__raw; return; }
      const res = r.result, cmp = r.comparison;
      const groups = {};
      for (const a of res.alternatives || []) (groups[a.category] ||= []).push(a);
      const target = s => (s.edge ? `${s.edge[2]} · ${s.edge[0]} → ${s.edge[1]}` : s.resource);
      alternativesBox.innerHTML = Object.keys(groups).length ? html`<div class="card autofix-alternatives">
        <div class="card-head"><h2>Alternatives considered</h2>${raw(ribbon(r))}</div>
        <div class="autofix-alternative-list">
          ${Object.entries(groups).map(([cat, list]) => html`<div class="alt-group"><div class="small" style="font-weight:600;margin-bottom:6px">${st.labels[cat] || cat} <span class="faint">· cost ${st.costs[cat]}</span></div>
            ${list.map(a => html`<div class="change" style="grid-template-columns:auto 1fr"><span style="color:${ACTION_META[a.type]?.color}">${raw(icon(ACTION_META[a.type]?.icon || "info"))}</span><div class="t"><div>${a.reason || ACTION_META[a.type]?.label}</div><div>${target(a)}</div></div></div>`)}</div>`)}</div>
      </div>`.__raw : "";
      box.innerHTML = html`
        <div class="grid cols-3">
          <div class="tile"><div class="label">Budget used</div><div class="value">${res.total_cost ?? "—"}<small> / ${r.budget}</small></div></div>
          <div class="tile"><div class="label">Worst score</div><div class="value">${fmtScore(cmp.delta.worst_before)} <small>→</small> <span style="color:var(--green)">${fmtScore(cmp.delta.worst_after)}</span></div><div class="note">recomputed by the real scorer</div></div>
          <div class="tile"><div class="label">Fixes chosen</div><div class="value">${(res.steps || []).length}</div><div class="note">${cmp.delta.change_pct != null ? `${cmp.delta.change_pct}% change in worst score` : ""}</div></div>
        </div>
        <div class="section-gap"></div>
        <div class="card">
          <div class="card-head"><h2>Fix sequence</h2>${raw(ribbon(r))}</div>
          ${(res.steps || []).length ? html`<div class="fix-steps">${res.steps.map((s, i) => html`
            <div class="fix-step"><span class="n">${i + 1}</span>
              <div><b>${ACTION_META[s.type]?.label || s.type}</b> <span class="badge" style="margin-left:6px">${st.labels[s.category] || s.category}</span>
                <div class="target">${target(s)}</div>${s.reason ? html`<div class="small muted" style="margin-top:4px">${s.reason}</div>` : ""}</div>
              <div style="text-align:right"><div class="small"><b>${s.cost}</b> <span class="faint">cost</span></div>${s.worst_after != null ? html`<div class="tiny faint">worst after: ${fmtScore(s.worst_after)}</div>` : ""}</div>
            </div>`)}</div>` : html`<p class="muted small">No fix fits in a budget of ${r.budget}. Try raising it.</p>`}
        </div>
        <div class="section-gap"></div>
        <div id="ba"></div>
        ${r.demo ? html`<p class="tiny faint" style="margin-top:12px">Source of the plan: demo_data/auto_fixer_demo.json (sample data). Graphs and scores: attack_path.py engine.</p>` : ""}`.__raw;
      dispose?.();
      const actions = (res.steps || []).map(s => ({ type: s.type, edge: s.edge, resource: s.resource }));
      dispose = comparePanes($("#ba", box), cmp, actions);
    } catch (e) {
      box.innerHTML = html`<div class="callout error">${raw(icon("error"))}<div>${e.message}</div></div>`.__raw;
    }
  };

  $("#budget", content).addEventListener("input", e => { budget = +e.target.value; $("#bv", content).textContent = budget; storage.set("brs.autofix.budget", budget); });
  $("#run", content).addEventListener("click", run);
  drawAvailability();
  drawIdle();
  return () => dispose?.();
}
