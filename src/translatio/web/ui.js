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
export function toast(msg, isError, ms) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " err" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), ms || (isError ? 6000 : 2600));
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

// The bar over the job's log. A job that knows its whole (the translation:
// paragraphs done, left open, in all) sends "progress" events; one that only
// counts its steps ("page 3 of 12") is shown by those.
const STEP_UNITS = { page: "pages", chunk: "parts" };

function duration(s) {
  if (s < 90) return t("dur_minute");
  const m = Math.round(s / 60);
  return m < 60 ? t("dur_min", { m }) : t("dur_h", { h: Math.floor(m / 60), m: m % 60 });
}

function progressBar() {
  const box = document.getElementById("drawer-progress");
  const el = (c) => box.querySelector(c);
  let first = null, exact = false, last = null;
  box.hidden = true;
  function set(done, failed, total, unit) {
    if (!total) return;
    last = { done, failed, total, unit };
    box.hidden = false;
    const now = Date.now();
    first ??= { at: now, done };
    const pd = Math.min(100, (100 * done) / total), pf = Math.min(100 - pd, (100 * failed) / total);
    el(".progress-done").style.width = `${pd}%`;
    el(".progress-failed").style.width = `${pf}%`;
    el(".progress-track").setAttribute("aria-valuenow", String(Math.round(pd)));
    el(".progress-percent").textContent = `${Math.floor(pd)} %`;
    el(".progress-text").textContent = t("progress_of", { done: fmt(done), total: fmt(total), unit: t("unit_" + unit) })
      + (failed ? " · " + t("progress_open", { n: fmt(failed) }) : "");
    // the time left, from the pace of this job: what was done before it is no measure
    const rest = total - done - failed, gained = done - first.done, secs = (now - first.at) / 1000;
    el(".progress-eta").textContent = rest > 0 && gained > 0 && secs > 10
      ? t("progress_eta", { time: duration((rest * secs) / gained) }) : "";
  }
  return {
    event(ev) {
      if (ev.total != null) { exact = true; set(ev.done, ev.failed || 0, ev.total, ev.unit || "steps"); }
      else if (!exact && ev.of && ev.n != null && STEP_UNITS[ev.message]) set(ev.n - 1, 0, ev.of, STEP_UNITS[ev.message]);
    },
    finish(status) {
      if (!last) return;
      if (status === "done" && !exact) set(last.total, 0, last.total, last.unit);
      el(".progress-eta").textContent = "";
    },
  };
}

// A line of the log in words; an event without words of its own as it comes.
function logLine(ev) {
  if (ev.line != null) return ev.line;
  const key = `ev_${ev.message}`, words = t(key, ev);
  if (words !== key) return words;
  return [ev.message, ev.page, ev.of ? `(${ev.n}/${ev.of})` : ev.n, ev.first ? `¶ ${ev.first}–${ev.last}` : null]
    .filter((x) => x != null).join(" ") + (ev.reason ? ": " + ev.reason : "");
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
  const bar = progressBar();
  return new Promise((resolve) => {
    const es = new EventSource(`/api/jobs/${job.id}/events`);
    es.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      bar.event(ev);
      if (ev.message === "progress") return;
      log.textContent += logLine(ev) + "\n";
      log.scrollTop = log.scrollHeight;
    };
    es.addEventListener("end", (m) => {
      es.close();
      const j = JSON.parse(m.data);
      document.getElementById("drawer-title").textContent = `${title} · ${t("job_" + j.status)}`;
      cancel.hidden = true;
      bar.finish(j.status);
      if (j.error) log.textContent += "\n" + j.error + "\n";
      if (j.status === "done") setTimeout(() => (drawer.hidden = true), 2500);
      resolve(j);
    });
    es.onerror = () => { /* the browser retries; the end event closes */ };
  });
}

export function fmt(n) { return new Intl.NumberFormat().format(n); }
