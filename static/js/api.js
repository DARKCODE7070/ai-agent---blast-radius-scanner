// Thin fetch wrapper. Errors carry the server's structured detail.

export class ApiError extends Error {
  constructor(status, detail) {
    const msg = typeof detail === "string" ? detail
      : detail?.error || detail?.errors?.[0]?.message || `Request failed (${status})`;
    super(msg);
    this.status = status;
    this.detail = detail;
  }
}

async function request(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
  if (!res.ok) throw new ApiError(res.status, data?.detail ?? data);
  return data;
}

export const api = {
  status: () => request("GET", "/api/status"),
  mcpConfig: () => request("GET", "/api/mcp/config"),
  validateConfig: cfg => request("POST", "/api/mcp/validate", cfg),
  saveConfig: cfg => request("POST", "/api/mcp/config", cfg),
  discover: () => request("POST", "/api/mcp/discover"),
  catalog: () => request("GET", "/api/catalog"),
  form: () => request("GET", "/api/form"),
  checkForm: form => request("POST", "/api/form/check", form),
  submitForm: form => request("POST", "/api/form/submit", form),
  sources: () => request("GET", "/api/sources"),
  analysis: source => request("GET", `/api/analysis/${encodeURIComponent(source)}`),
  whatIf: (source, actions) => request("POST", `/api/whatif/${encodeURIComponent(source)}`, { actions }),
  autofixStatus: () => request("GET", "/api/autofix"),
  autofix: (source, budget, demo) => request("POST", `/api/autofix/${encodeURIComponent(source)}`, { budget, demo }),
};

// Analysis responses are pure functions of the source file; cache per page load.
const cache = new Map();
export async function analysis(source, { fresh = false } = {}) {
  if (fresh || !cache.has(source)) cache.set(source, api.analysis(source).catch(e => { cache.delete(source); throw e; }));
  return cache.get(source);
}
export function clearAnalysisCache() { cache.clear(); }
