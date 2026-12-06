// Small helpers: elements, toast, modal, the job drawer.
import { t } from "./i18n.js";
import { api } from "./api.js";

export function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k === "html") e.innerHTML = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : String(k));
  return e;
}

let toastTimer;
export function toast(msg, isError) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " err" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), isError ? 6000 : 2600);
}

export function fail(e) { console.error(e); toast(`${t("error")}: ${e.message || e}`, true); }

export function modal(build) {
  const back = document.getElementById("modal"), body = document.getElementById("modal-body");
  body.innerHTML = "";
  const close = () => { back.hidden = true; body.innerHTML = ""; document.removeEventListener("keydown", esc); };
  const esc = (ev) => { if (ev.key === "Escape") close(); };
  document.addEventListener("keydown", esc);
  back.onclick = (ev) => { if (ev.target === back) close(); };
  body.append(build(close));
  back.hidden = false;
  const first = body.querySelector("textarea, input, button.primary");
  if (first) first.focus();
  return close;
}

// Follow a job in the drawer; resolves with the job when it ends.
export function follow(job, title) {
  const drawer = document.getElementById("drawer"), log = document.getElementById("drawer-log");
  document.getElementById("drawer-title").textContent = `${title} · ${t("job_running")}`;
  const cancel = document.getElementById("drawer-cancel");
  cancel.textContent = t("stop"); cancel.hidden = false;
  cancel.onclick = () => api.post(`/api/jobs/${job.id}/cancel`).catch(fail);
  document.getElementById("drawer-close").onclick = () => (drawer.hidden = true);
  log.textContent = ""; drawer.hidden = false;
  return new Promise((resolve) => {
    const es = new EventSource(`/api/jobs/${job.id}/events`);
    es.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      const line = ev.line ?? ([ev.message, ev.page, ev.of ? `(${ev.n}/${ev.of})` : ev.n, ev.first ? `¶ ${ev.first}–${ev.last}` : null]
        .filter((x) => x != null).join(" ") + (ev.reason ? ": " + ev.reason : ""));
      log.textContent += line + "\n";
      log.scrollTop = log.scrollHeight;
    };
    es.addEventListener("end", (m) => {
      es.close();
      const j = JSON.parse(m.data);
      document.getElementById("drawer-title").textContent = `${title} · ${t("job_" + j.status)}`;
      cancel.hidden = true;
      if (j.error) log.textContent += "\n" + j.error + "\n";
      if (j.status === "done") setTimeout(() => (drawer.hidden = true), 2500);
      resolve(j);
    });
    es.onerror = () => { /* the browser retries; the end event closes */ };
  });
}

export function fmt(n) { return new Intl.NumberFormat().format(n); }
