// The JSON interface of the local server. Every changing request carries the
// X-Translatio header; the server refuses changes without it.

async function call(method, path, body, isForm) {
  const opts = { method, headers: { "X-Translatio": "1" } };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  }
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = r.statusText, data = null;
    try { data = await r.json(); msg = data.detail || msg; } catch (_) { /* not JSON */ }
    const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    err.status = r.status;
    err.data = data;
    throw err;
  }
  return r.json();
}

export const api = {
  get: (p) => call("GET", p),
  post: (p, b = {}) => call("POST", p, b),
  put: (p, b) => call("PUT", p, b),
  patch: (p, b) => call("PATCH", p, b),
  del: (p) => call("DELETE", p),
  form: (p, fd) => call("POST", p, fd, true),
};
