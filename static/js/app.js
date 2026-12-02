// App shell: hash router, sidebar progress, shared context for pages.

import { api } from "./api.js";
import { icon, html, raw, $, $$, storage } from "./ui.js";
import { serversPage, scenarioPage, reviewPage } from "./pages/setup.js";
import { graphPage, pathsPage, whatIfPage, autoFixPage } from "./pages/analysis.js";

const routes = {
  servers: serversPage,
  scenario: scenarioPage,
  review: reviewPage,
  graph: graphPage,
  paths: pathsPage,
  whatif: whatIfPage,
  autofix: autoFixPage,
};

const view = document.getElementById("view");
let cleanup = null;
let status = {};

export const ctx = {
  get status() { return status; },
  refreshStatus,
  navigate(name) { location.hash = `#/${name}`; },
  get source() { return storage.get("brs.source", "latest"); },
  set source(v) { storage.set("brs.source", v); },
};

for (const a of $$("#nav-analyze a")) a.insertAdjacentHTML("afterbegin", icon(a.dataset.icon));

async function refreshStatus() {
  try { status = await api.status(); } catch { status = {}; }
  const dot = (step, state) => {
    const d = $(`.step-dot[data-step="${step}"]`);
    d.classList.toggle("done", state === "done");
    d.classList.toggle("fail", state === "fail");
    d.innerHTML = state === "done" ? icon("check", "") : state === "fail" ? "!" : d.closest("a").dataset.route === "servers" ? "1" : step === "scenario" ? "2" : "3";
    d.querySelector("svg")?.setAttribute("style", "width:12px;height:12px");
  };
  dot("servers", status.discovery?.ok === false ? "fail" : status.catalog ? "done" : "");
  dot("scenario", status.form ? "done" : "");
  dot("review", status.output ? "done" : "");

  const foot = $("#sidebar-status");
  foot.innerHTML = html`
    <div class="status-row"><span class="led ${status.busy ? "busy" : "ok"}"></span>${status.busy ? "Workflow running…" : "Ready"}</div>
    <div class="status-row" title="GOOGLE_API_KEY / GEMINI_API_KEY is read by agent.py. The value is never sent to the browser.">
      <span class="led ${status.analyzer_key_configured ? "ok" : "warn"}"></span>Analyzer key ${status.analyzer_key_configured ? "configured" : "missing"}</div>
    <div class="status-row"><span class="led ${status.auto_fixer_available ? "ok" : ""}"></span>Auto-fixer ${status.auto_fixer_available ? "connected" : "not added yet"}</div>
    <div class="faint" style="margin-top:4px">Local only · 127.0.0.1</div>`.__raw;
  return status;
}

async function route() {
  const name = location.hash.replace(/^#\/?/, "") || (status.output ? "graph" : "servers");
  const page = routes[name] || routes.servers;
  for (const a of $$(".nav a")) a.classList.toggle("active", a.dataset.route === name);
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  view.innerHTML = "";
  view.scrollTop = 0;
  window.scrollTo(0, 0);
  try {
    cleanup = (await page(view, ctx)) || null;
  } catch (error) {
    view.innerHTML = html`<div class="page"><div class="callout error">${raw(icon("error"))}<div><strong>This page could not load.</strong><br>${error.message}</div></div></div>`.__raw;
  }
}

window.addEventListener("hashchange", route);
refreshStatus().then(route);
setInterval(refreshStatus, 15000);
