// GraphView — a dependency-free SVG renderer for the team's MultiDiGraph.
//
// Faithful to the backend graph: one node per graph node, one curve per graph
// edge. Parallel edges (same source/target, different tool) fan out instead of
// overlapping. Layout is presentation only: a layered left-to-right placement
// (cycles are handled by reversing back-edges for layering, never by hiding them).

import { icon, esc, pretty, toast } from "./ui.js";

const NS = "http://www.w3.org/2000/svg";
const COL_W = 390;
const ROW_H = 96;
const NODE_H = 52;

let measureCtx;
function textWidth(text, font) {
  measureCtx ||= document.createElement("canvas").getContext("2d");
  measureCtx.font = font;
  return measureCtx.measureText(text).width;
}

function s(tag, attrs = {}, parent) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) node.setAttribute(k, v);
  if (parent) parent.appendChild(node);
  return node;
}

/** Layered layout: break cycles with DFS, longest-path layering, barycentre ordering. */
export function layeredLayout(nodes, edges, colW = COL_W, rowH = ROW_H, aspect = 1.4) {
  const ids = nodes.map(n => n.id);
  const succ = new Map(ids.map(id => [id, new Set()]));
  const pairs = new Set();
  for (const e of edges) if (e.source !== e.target) { succ.get(e.source)?.add(e.target); pairs.add(`${e.source}\u0000${e.target}`); }

  // 1. DFS from entry points (no incoming edges) first, then the rest; mark back edges.
  const indeg = new Map(ids.map(id => [id, 0]));
  for (const [u, vs] of succ) for (const v of vs) indeg.set(v, indeg.get(v) + 1);
  const order = [...ids].sort((a, b) => indeg.get(a) - indeg.get(b));
  const state = new Map(), back = new Set();
  const visit = u => {
    state.set(u, 1);
    for (const v of succ.get(u)) {
      if (state.get(v) === 1) back.add(`${u}\u0000${v}`);
      else if (!state.get(v)) visit(v);
    }
    state.set(u, 2);
  };
  for (const id of order) if (!state.get(id)) visit(id);

  const dagSucc = new Map(ids.map(id => [id, []]));
  const dagPred = new Map(ids.map(id => [id, []]));
  for (const key of pairs) {
    if (back.has(key)) continue;
    const [u, v] = key.split("\u0000");
    dagSucc.get(u).push(v); dagPred.get(v).push(u);
  }

  // 2. Longest-path layering in topological order.
  const layer = new Map(ids.map(id => [id, 0]));
  const inCount = new Map(ids.map(id => [id, dagPred.get(id).length]));
  const queue = ids.filter(id => inCount.get(id) === 0);
  while (queue.length) {
    const u = queue.shift();
    for (const v of dagSucc.get(u)) {
      layer.set(v, Math.max(layer.get(v), layer.get(u) + 1));
      inCount.set(v, inCount.get(v) - 1);
      if (inCount.get(v) === 0) queue.push(v);
    }
  }
  // Pull pure sources right up next to their first consumer.
  for (const id of ids) {
    if (dagPred.get(id).length === 0 && dagSucc.get(id).length) {
      layer.set(id, Math.min(...dagSucc.get(id).map(v => layer.get(v))) - 1);
    }
  }
  const minLayer = Math.min(...layer.values());
  // Isolated nodes get their own column at the end.
  const isolated = ids.filter(id => !dagPred.get(id).length && !dagSucc.get(id).length
    && ![...pairs].some(p => p.startsWith(id + "\u0000") || p.endsWith("\u0000" + id)));
  let maxLayer = Math.max(...ids.filter(i => !isolated.includes(i)).map(i => layer.get(i) - minLayer), 0);
  const cols = new Map();
  for (const id of ids) {
    const l = isolated.includes(id) ? maxLayer + 1 : layer.get(id) - minLayer;
    if (!cols.has(l)) cols.set(l, []);
    cols.get(l).push(id);
  }

  // 3. Barycentre ordering, a few sweeps each way.
  const keys = [...cols.keys()].sort((a, b) => a - b);
  const pos = new Map();
  const index = () => { for (const k of keys) cols.get(k).forEach((id, i) => pos.set(id, i - (cols.get(k).length - 1) / 2)); };
  index();
  const nbrs = (id, dir) => (dir > 0 ? dagPred.get(id) : dagSucc.get(id));
  for (let sweep = 0; sweep < 6; sweep++) {
    const dir = sweep % 2 === 0 ? 1 : -1;
    const seq = dir > 0 ? keys : [...keys].reverse();
    for (const k of seq) {
      const col = cols.get(k);
      const bary = id => {
        const ns = nbrs(id, dir).filter(n => pos.has(n));
        return ns.length ? ns.reduce((a, n) => a + pos.get(n), 0) / ns.length : pos.get(id);
      };
      col.sort((a, b) => bary(a) - bary(b) || a.localeCompare(b));
      col.forEach((id, i) => pos.set(id, i - (col.length - 1) / 2));
    }
  }

  // 4. Long chains wrap into serpentine bands so the drawing matches the
  //    container's shape (band 2 runs right-to-left, and so on).
  const maxRows = Math.max(...keys.map(k => cols.get(k).length));
  const bandH = maxRows * rowH + rowH;
  let bands = 1, bestErr = Infinity;
  for (let b = 1; b <= keys.length; b++) {
    const per = Math.ceil(keys.length / b);
    if (b > 1 && Math.ceil(keys.length / (b - 1)) === per) continue;
    const err = Math.abs(Math.log((((per - 1) * colW + 200) / (b * bandH)) / aspect));
    if (err < bestErr - 0.05) { bestErr = err; bands = b; }
  }
  const per = Math.ceil(keys.length / bands);
  const out = new Map();
  keys.forEach((k, idx) => {
    const band = Math.floor(idx / per), slot = idx % per;
    const col = band % 2 ? per - 1 - slot : slot;
    const shift = band % 2 ? colW * 0.45 : 0;   // keeps band-to-band edges off stacked nodes
    cols.get(k).forEach((id, i) => out.set(id, { x: col * colW + shift, y: band * bandH + (i - (cols.get(k).length - 1) / 2) * rowH, layer: idx }));
  });
  return out;
}

export class GraphView {
  constructor(host, opts = {}) {
    this.host = host;
    this.opts = { labels: true, toolbar: true, legend: true, onSelect: null, colWidth: COL_W, ...opts };
    this.k = 1; this.tx = 0; this.ty = 0;
    this.selected = null;
    this.path = null;
    this.marks = { edges: {}, nodes: {} };
    this.userMoved = false;
    this._build();
  }

  _build() {
    this.host.classList.add("graph-host");
    this.host.innerHTML = "";
    if (this.opts.toolbar) {
      const bar = document.createElement("div");
      bar.className = "graph-toolbar";
      bar.innerHTML = `
        <div class="group">
          <button data-act="out" title="Zoom out" aria-label="Zoom out">${icon("zoomOut")}</button>
          <button data-act="in" title="Zoom in" aria-label="Zoom in">${icon("zoomIn")}</button>
          <button data-act="fit" title="Fit to view (double-click canvas)" aria-label="Fit to view">${icon("fit")}</button>
          <button data-act="fullscreen" title="Show graph full screen" aria-label="Show graph full screen" aria-pressed="false">Full screen</button>
        </div>
        <div class="group"><button data-act="labels" class="${this.opts.labels ? "on" : ""}" title="Show tool names on edges" aria-pressed="${this.opts.labels}">${icon("tag")}&nbsp;Tools</button></div>`;
      bar.addEventListener("click", e => {
        const act = e.target.closest("button")?.dataset.act;
        if (act === "in") this.zoomBy(1.25);
        if (act === "out") this.zoomBy(0.8);
        if (act === "fit") this.fit();
        if (act === "fullscreen") {
          const exiting = document.fullscreenElement === this.host;
          if (exiting && typeof document.exitFullscreen !== "function") {
            toast("Full screen is not supported by this browser.", "error");
            return;
          }
          if (!exiting && typeof this.host.requestFullscreen !== "function") {
            toast("Full screen is not supported by this browser.", "error");
            return;
          }
          const toggle = exiting ? document.exitFullscreen() : this.host.requestFullscreen();
          toggle?.catch(error => toast(`Could not change graph full screen: ${error.message}`, "error"));
        }
        if (act === "labels") {
          this.opts.labels = !this.opts.labels;
          e.target.closest("button").classList.toggle("on", this.opts.labels);
          this.render();
        }
      });
      this.fullscreenButton = bar.querySelector('[data-act="fullscreen"]');
      this.host.appendChild(bar);
    }
    this._fullscreenChange = () => {
      const active = document.fullscreenElement === this.host;
      const wasActive = this.host.classList.contains("is-fullscreen");
      if (!active && !wasActive) return;
      this.host.classList.toggle("is-fullscreen", active);
      this.fullscreenButton?.setAttribute("aria-pressed", String(active));
      this.fullscreenButton.textContent = active ? "Exit full screen" : "Full screen";
      this.fullscreenButton.title = active ? "Exit graph full screen" : "Show graph full screen";
      requestAnimationFrame(() => this.fit());
    };
    if (this.fullscreenButton) document.addEventListener("fullscreenchange", this._fullscreenChange);
    this.svg = s("svg", { role: "img", "aria-label": "Security graph" });
    this.host.appendChild(this.svg);
    const defs = s("defs", {}, this.svg);
    for (const [id, color] of [["write", "var(--write)"], ["read", "var(--read)"], ["path", "var(--path)"], ["changed", "var(--green)"]]) {
      const m = s("marker", { id: `arrow-${id}-${this._uid()}`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse", markerUnits: "userSpaceOnUse" }, defs);
      m.dataset.kind = id;
      s("path", { d: "M0,1 L10,5 L0,9 z", style: `fill:${color}` }, m);
    }
    this.markerIds = Object.fromEntries([...defs.children].map(m => [m.dataset.kind, m.id]));
    this.world = s("g", {}, this.svg);
    this.edgeLayer = s("g", {}, this.world);
    this.nodeLayer = s("g", {}, this.world);
    if (this.opts.legend) {
      const lg = document.createElement("div");
      lg.className = "graph-legend";
      lg.innerHTML = `<span><i class="lg-agent"></i>Agent</span><span><i class="lg-res"></i>Resource</span>
        <span><i class="lg-line"></i>Write</span><span><i class="lg-line read"></i>Read</span><span><i class="lg-line essential"></i>Essential</span>
        <span><span class="dot untrusted"></span>Untrusted</span><span><span class="dot unknown"></span>Unknown</span><span><span class="dot verified"></span>Verified</span>
        <span style="color:var(--green)">${icon("shieldCheck", "ico")}</span><span style="margin-left:-10px">Approval</span>`;
      lg.querySelector(".ico").style.cssText = "width:13px;height:13px";
      this.host.appendChild(lg);
    }
    this._bindInput();
    this._ro = new ResizeObserver(() => { if (!this.userMoved) this.fit(); });
    this._ro.observe(this.host);
  }

  _uid() { return (this._id ||= Math.random().toString(36).slice(2, 8)); }

  setData(graph) {
    this.graph = graph;
    const box = this.host.getBoundingClientRect();
    const aspect = box.width > 50 && box.height > 50 ? box.width / box.height : 1.4;
    const layout = layeredLayout(graph.nodes, graph.edges, this.opts.colWidth, ROW_H, aspect);
    this.nodes = new Map();
    for (const n of graph.nodes) {
      const p = layout.get(n.id) || { x: 0, y: 0 };
      const label = pretty(n.id);
      const sub = n.type === "agent"
        ? `Agent${n.tool_count ? ` · ${n.tool_count} tools` : ""}`
        : `${n.sensitivity != null ? `Sensitivity ${n.sensitivity}` : "Resource"}${n.data_trust ? ` · ${n.data_trust}` : ""}`;
      const w = Math.max(textWidth(label, "500 14px system-ui"), textWidth(sub, "12px system-ui")) + 54;
      this.nodes.set(n.id, { ...n, label, sub, px: p.x, py: p.y, layer: p.layer ?? 0, w: Math.ceil(w), h: NODE_H });
    }
    this.edges = graph.edges.map(e => ({ ...e }));
    const pairSet = new Set(this.edges.map(e => `${e.source}\u0000${e.target}`));
    for (const e of this.edges) e.reverse = pairSet.has(`${e.target}\u0000${e.source}`);
    this.selected = null;
    this.userMoved = false;
    this.render();
    this.fit();
  }

  highlightPath(path) { this.path = path ? { nodes: new Set(path.nodes), edges: new Map(path.edges.map((id, i) => [id, i + 1])) } : null; this.render(); }
  setMarks(marks = {}) { this.marks = { edges: marks.edges || {}, nodes: marks.nodes || {} }; this.render(); }
  select(item) { this.selected = item; this.render(); this.opts.onSelect?.(item ? this.describe(item) : null); }

  describe(item) {
    if (item.type === "node") {
      const n = this.nodes.get(item.id);
      return { type: "node", node: n, incoming: this.edges.filter(e => e.target === n.id), outgoing: this.edges.filter(e => e.source === n.id) };
    }
    return { type: "edge", edge: this.edges.find(e => e.id === item.id) };
  }

  _geometry(e) {
    const a = this.nodes.get(e.source), b = this.nodes.get(e.target);
    if (!a || !b) return null;
    const dx = b.px - a.px, dy = b.py - a.py;
    const len = Math.hypot(dx, dy) || 1;
    const nx = -dy / len, ny = dx / len;
    let base = e.reverse ? 26 : 0;
    if (a.layer === b.layer) base += 70;                 // same layer
    else if (b.layer < a.layer) base += 60;              // edge against the flow: arc around
    const off = base + (e.parallel_index - (e.parallel_count - 1) / 2) * 34;
    const cx = (a.px + b.px) / 2 + nx * off, cy = (a.py + b.py) / 2 + ny * off;
    const clip = (node, tx, ty, gap) => {
      const vx = tx - node.px, vy = ty - node.py;
      const t = Math.min((node.w / 2 + gap) / Math.abs(vx || 1e-9), (node.h / 2 + gap) / Math.abs(vy || 1e-9));
      return [node.px + vx * t, node.py + vy * t];
    };
    const [x1, y1] = clip(a, cx, cy, 2);
    const [x2, y2] = clip(b, cx, cy, 4);
    const mx = 0.25 * x1 + 0.5 * cx + 0.25 * x2, my = 0.25 * y1 + 0.5 * cy + 0.25 * y2;
    return { d: `M${x1.toFixed(1)},${y1.toFixed(1)} Q${cx.toFixed(1)},${cy.toFixed(1)} ${x2.toFixed(1)},${y2.toFixed(1)}`, mx, my };
  }

  render() {
    if (!this.nodes) return;
    const sel = this.selected;
    const path = this.path;
    let focus = null;
    if (sel && !path) {
      focus = { nodes: new Set(), edges: new Set() };
      if (sel.type === "node") {
        focus.nodes.add(sel.id);
        for (const e of this.edges) if (e.source === sel.id || e.target === sel.id) { focus.edges.add(e.id); focus.nodes.add(e.source); focus.nodes.add(e.target); }
      } else {
        const e = this.edges.find(x => x.id === sel.id);
        if (e) { focus.edges.add(e.id); focus.nodes.add(e.source); focus.nodes.add(e.target); }
      }
    }

    this.edgeLayer.textContent = "";
    const labelLayer = s("g", {});
    for (const e of this.edges) {
      const geo = this._geometry(e);
      if (!geo) continue;
      const onPath = path?.edges.has(e.id);
      const mark = this.marks.edges[e.id];
      const dim = path ? !onPath : focus ? !focus.edges.has(e.id) : false;
      const cls = ["g-edge", e.access === "write" ? "write" : "read", e.protected && "protected", onPath && "on-path", mark && `mark-${mark}`,
        sel?.type === "edge" && sel.id === e.id && "selected", dim && "dim"].filter(Boolean).join(" ");
      const g = s("g", { class: cls, "data-edge": e.id }, this.edgeLayer);
      const kind = onPath ? "path" : mark === "removed" ? "path" : mark ? "changed" : e.access === "write" ? "write" : "read";
      s("path", { class: "line", d: geo.d, "marker-end": `url(#${this.markerIds[kind]})` }, g);
      s("path", { class: "hit", d: geo.d }, g);
      const title = s("title", {}, g);
      title.textContent = `${e.tool} (${e.access})\n${e.source} → ${e.target}${e.requires_human_approval ? "\nRequires human approval" : ""}${e.protected ? "\nEssential: cannot be removed" : ""}`;

      if (this.opts.labels || onPath) {
        const lg = s("g", { class: `label ${cls}`, transform: `translate(${geo.mx.toFixed(1)},${geo.my.toFixed(1)})` }, labelLayer);
        const text = e.tool || e.key;
        const tw = textWidth(text, "12px ui-monospace, monospace") + 12;
        const shield = e.requires_human_approval || mark === "approved";
        const essential = !!e.protected;
        const markerCount = Number(shield) + Number(essential);
        const markerWidth = markerCount * 14;
        const w = tw + markerWidth;
        s("rect", { x: -w / 2, y: -9, width: w, height: 18, rx: 9 }, lg);
        let markerOffset = 0;
        if (essential) {
          const x = -w / 2 + 10;
          s("path", { class: "essential-marker", d: `M${x},-5 L${x + 5},0 L${x},5 L${x - 5},0 Z` }, lg);
          markerOffset += 14;
        }
        if (shield) {
          const x = -w / 2 + markerOffset + 10;
          s("circle", { cx: x, cy: 0, r: 5, class: "shield" }, lg);
          s("path", { d: `M${x - 2.4},0 l1.7,1.7 l3,-3.2`, stroke: "#fff", "stroke-width": 1.4, fill: "none" }, lg);
        }
        const t = s("text", { x: markerWidth / 2, y: 3.6, "text-anchor": "middle" }, lg);
        t.textContent = text;
        lg.style.pointerEvents = "none";
      }
      if (onPath) {
        const step = path.edges.get(e.id);
        const sg = s("g", { class: "g-step", transform: `translate(${geo.mx.toFixed(1)},${(geo.my - 18).toFixed(1)})` }, labelLayer);
        s("circle", { r: 8.5 }, sg);
        const st = s("text", { y: 3.5, "text-anchor": "middle" }, sg);
        st.textContent = step;
      }
    }
    this.edgeLayer.appendChild(labelLayer);

    this.nodeLayer.textContent = "";
    for (const n of this.nodes.values()) {
      const onPath = path?.nodes.has(n.id);
      const dim = path ? !onPath : focus ? !focus.nodes.has(n.id) : false;
      const cls = ["g-node", n.type === "agent" ? "agent" : "resource", onPath && "on-path",
        sel?.type === "node" && sel.id === n.id && "selected", dim && "dim"].filter(Boolean).join(" ");
      const g = s("g", { class: cls, "data-node": n.id, transform: `translate(${n.px - n.w / 2},${n.py - n.h / 2})`, tabindex: 0, role: "button", "aria-label": `${n.type} ${n.id}` }, this.nodeLayer);
      s("rect", { width: n.w, height: n.h, rx: n.type === "agent" ? 11 : n.h / 2 }, g);
      if (n.type === "agent") {
        s("rect", { x: 11, y: 13, width: 20, height: 20, rx: 6, class: "agent-icon", style: "fill:var(--accent);stroke:none" }, g);
        s("path", { d: "M16.5 21h.01M25.5 21h.01M17.5 26h7", stroke: "#fff", "stroke-width": 1.8, "stroke-linecap": "round", fill: "none", transform: "translate(0,-1)" }, g);
      } else {
        const color = { untrusted: "var(--red)", verified: "var(--green)", unknown: "var(--amber)" }[n.data_trust] || "var(--text-3)";
        s("circle", { cx: 20, cy: n.h / 2, r: 5, style: `fill:${this.marks.nodes[n.id] === "verified" ? "var(--green)" : color};stroke:none` }, g);
      }
      const t1 = s("text", { x: 40, y: 20 }, g); t1.textContent = n.label;
      const t2 = s("text", { x: 40, y: 34, class: "sub" }, g);
      t2.textContent = this.marks.nodes[n.id] === "verified" ? n.sub.replace(/· \w+$/, "· verified (what-if)") : n.sub;
    }
    this._applyTransform();
  }

  _applyTransform() { this.world.setAttribute("transform", `translate(${this.tx},${this.ty}) scale(${this.k})`); }

  bounds() {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const n of this.nodes?.values() || []) {
      x0 = Math.min(x0, n.px - n.w / 2); x1 = Math.max(x1, n.px + n.w / 2);
      y0 = Math.min(y0, n.py - n.h / 2 - 40); y1 = Math.max(y1, n.py + n.h / 2 + 40);
    }
    return { x0, y0, x1, y1 };
  }

  fit() {
    if (!this.nodes?.size) return;
    const { width, height } = this.svg.getBoundingClientRect();
    if (!width || !height) return;
    const b = this.bounds();
    const padTop = this.opts.toolbar ? 64 : 24, padBottom = this.opts.legend ? 56 : 24, padX = 32;
    const k = Math.min((width - padX * 2) / (b.x1 - b.x0), (height - padTop - padBottom) / (b.y1 - b.y0), 1.2);
    this.k = Math.max(0.2, k);
    this.tx = (width - (b.x1 - b.x0) * this.k) / 2 - b.x0 * this.k;
    this.ty = padTop + (height - padTop - padBottom - (b.y1 - b.y0) * this.k) / 2 - b.y0 * this.k;
    this.userMoved = false;
    this._applyTransform();
  }

  zoomBy(f, cx, cy) {
    const r = this.svg.getBoundingClientRect();
    cx ??= r.width / 2; cy ??= r.height / 2;
    const k = Math.min(3, Math.max(0.2, this.k * f));
    this.tx = cx - (cx - this.tx) * (k / this.k);
    this.ty = cy - (cy - this.ty) * (k / this.k);
    this.k = k;
    this.userMoved = true;
    this._applyTransform();
  }

  _bindInput() {
    const svg = this.svg;
    svg.addEventListener("wheel", e => {
      e.preventDefault();
      const r = svg.getBoundingClientRect();
      this.zoomBy(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), e.clientX - r.left, e.clientY - r.top);
    }, { passive: false });
    svg.addEventListener("dblclick", e => { if (!e.target.closest(".g-node")) this.fit(); });

    let drag = null;
    svg.addEventListener("pointerdown", e => {
      if (e.button !== 0) return;
      const nodeEl = e.target.closest(".g-node");
      const edgeEl = e.target.closest(".g-edge");
      drag = { x: e.clientX, y: e.clientY, moved: false, node: nodeEl?.dataset.node, edge: edgeEl?.dataset.edge, tx: this.tx, ty: this.ty };
      if (drag.node) { const n = this.nodes.get(drag.node); drag.px = n.px; drag.py = n.py; }
      svg.setPointerCapture(e.pointerId);
      if (!drag.node && !drag.edge) svg.classList.add("panning");
    });
    svg.addEventListener("pointermove", e => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < 4) return;
      drag.moved = true;
      this.userMoved = true;
      if (drag.node) {
        const n = this.nodes.get(drag.node);
        n.px = drag.px + dx / this.k; n.py = drag.py + dy / this.k;
        this._raf ||= requestAnimationFrame(() => { this._raf = null; this.render(); });
      } else if (!drag.edge) {
        this.tx = drag.tx + dx; this.ty = drag.ty + dy;
        this._applyTransform();
      }
    });
    const end = e => {
      if (!drag) return;
      svg.classList.remove("panning");
      if (!drag.moved) {
        if (drag.node) this.select(this.selected?.id === drag.node ? null : { type: "node", id: drag.node });
        else if (drag.edge) this.select(this.selected?.id === drag.edge ? null : { type: "edge", id: drag.edge });
        else if (this.selected) this.select(null);
      }
      drag = null;
    };
    svg.addEventListener("pointerup", end);
    svg.addEventListener("pointercancel", end);
    svg.addEventListener("keydown", e => {
      const id = e.target.closest?.(".g-node")?.dataset.node;
      if (id && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); this.select({ type: "node", id }); }
      if (e.key === "Escape") this.select(null);
    });
  }

  destroy() {
    this._ro?.disconnect();
    document.removeEventListener("fullscreenchange", this._fullscreenChange);
  }
}

/** Inspector markup for a selection (shared by the graph and what-if pages). */
export function inspectorHTML(sel, { meter, trustBadge, html, raw }) {
  if (!sel) return null;
  if (sel.type === "edge") {
    const e = sel.edge;
    return html`
      <div class="eyebrow">${e.access === "write" ? "Write permission" : "Read permission"}</div>
      <h2 class="mono" style="font-size:15px">${e.tool}</h2>
      <hr class="divider">
      <dl class="kv">
        <dt>From</dt><dd>${pretty(e.source)}</dd>
        <dt>To</dt><dd>${pretty(e.target)}</dd>
        <dt>Access</dt><dd><span class="badge ${e.access === "write" ? "blue" : ""}">${e.access}</span></dd>
        <dt>Irreversibility</dt><dd>${raw(meter(e.irreversibility).__raw)} <span class="faint tiny">${e.irreversibility ?? "—"}/5</span></dd>
        <dt>Human approval</dt><dd>${e.requires_human_approval ? raw('<span class="badge green">Required</span>') : raw('<span class="badge">Not required</span>')}</dd>
        <dt>Essential</dt><dd>${e.protected ? raw('<span class="badge amber">Cannot be removed</span>') : raw('<span class="badge">No</span>')}</dd>
        <dt>Edge key</dt><dd class="mono tiny">${e.key}</dd>
      </dl>
      ${e.parallel_count > 1 ? html`<div class="callout info" style="margin-top:16px">${raw(icon("info"))}<div>One of <strong>${e.parallel_count}</strong> parallel edges between these two nodes. Each tool keeps its own edge.</div></div>` : ""}`;
  }
  const n = sel.node;
  const pill = (e, other) => html`<div class="edge-pill" data-edge="${e.id}"><span class="badge ${e.protected ? "amber" : e.access === "write" ? "blue" : ""}">${e.protected ? "essential" : e.access}</span><span class="mono" title="${e.tool}">${e.tool} <span class="faint">${other === "to" ? "→ " + e.target : "← " + e.source}</span></span></div>`;
  return html`
    <div class="eyebrow">${n.type === "agent" ? "Agent" : "Resource"}</div>
    <h2>${pretty(n.id)}</h2>
    ${n.name ? html`<p class="small muted" style="margin:6px 0 0">${n.name}</p>` : ""}
    ${n.description ? html`<p class="small muted" style="margin:6px 0 0">${n.description}</p>` : ""}
    <hr class="divider">
    <dl class="kv">
      <dt>ID</dt><dd class="mono tiny">${n.id}</dd>
      ${n.type !== "agent" ? html`<dt>Sensitivity</dt><dd>${raw(meter(n.sensitivity).__raw)} <span class="faint tiny">${n.sensitivity ?? "—"}/5</span></dd><dt>Data trust</dt><dd>${trustBadge(n.data_trust)}</dd>` : ""}
      <dt>Edges</dt><dd>${sel.incoming.length} in · ${sel.outgoing.length} out</dd>
    </dl>
    ${sel.incoming.length ? html`<div class="small" style="margin-top:16px;font-weight:600">Incoming</div><div class="edge-list">${sel.incoming.map(e => pill(e, "from"))}</div>` : ""}
    ${sel.outgoing.length ? html`<div class="small" style="margin-top:16px;font-weight:600">Outgoing</div><div class="edge-list">${sel.outgoing.map(e => pill(e, "to"))}</div>` : ""}`;
}

export { esc };
