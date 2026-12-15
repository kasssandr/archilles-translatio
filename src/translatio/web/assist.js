// Claude's help: a panel beside every stage, a conversation with Claude Code
// running on this machine. What Claude changes in a stage's text comes back
// as a proposal; a conversation can be taken on in a terminal and back.
import { api } from "./api.js";
import { t } from "./i18n.js";
import { h, toast, fail } from "./ui.js";

const panel = document.getElementById("assist");
let hooks = null;         // from the view with a text: flush, reload, selection, openProposal
let project = null, stage = null, sid = null, state = null, live = null, es = null;

export async function assistInfo() {
  return api.get("/api/assist").catch(() => ({ available: false }));
}

// The view of a stage tells the panel how to reach its editor.
export function setAssistHooks(x) { hooks = x; }

export function assistOpen() { return !panel.hidden; }

export function toggleAssist(p, s) {
  if (!panel.hidden && project && project.id === p.id && stage === s) { closePanel(); return; }
  showAssist(p, s);
}

function closePanel() {
  panel.hidden = true;
  document.body.classList.remove("assist-on");
  localStorage.setItem("translatio.assist", "0");
}

// Called on every route: the open panel follows the project and the stage.
export async function assistFollow(p, s) {
  if (!p) { if (!panel.hidden) closePanel(); project = null; return; }
  if (panel.hidden && localStorage.getItem("translatio.assist") !== "1") return;
  if (project && project.id === p.id && stage === s && !panel.hidden) return;
  await showAssist(p, s);
}

async function showAssist(p, s) {
  const changed = !project || project.id !== p.id || stage !== s;
  project = p; stage = s;
  if (changed) { sid = null; live = null; }
  panel.hidden = false;
  document.body.classList.add("assist-on");
  localStorage.setItem("translatio.assist", "1");
  await refresh(changed);
}

async function refresh(pickLatest) {
  try {
    state = await api.get(`/api/projects/${project.id}/assist?stage=${stage}`);
  } catch (e) { fail(e); return; }
  if (state.job && !es) {
    // a turn still running, from before the page was loaded
    const sess = state.job.log.find((ev) => ev.message === "assist_session");
    if (sess) sid = sess.session;
    live = { started: state.job.started, items: [] };
    follow(state.job);
  } else if (pickLatest && !sid && state.sessions.length) {
    sid = state.sessions[0].id;
  }
  await render();
}

function tidy(text) {
  // Claude's answer as plain text with its code and emphasis made visible
  const esc = text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return esc.replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
}

function bubble(m) {
  if (m.role === "tool") return h("div", { class: "a-tool" }, "· ", m.text);
  return h("div", { class: `a-msg a-${m.role}`, html: tidy(m.text) });
}

async function render() {
  panel.innerHTML = "";
  const close = h("button", { class: "icon", title: t("close"), "aria-label": t("close"), onclick: closePanel }, "×");
  if (!state.available) {
    panel.append(h("header", {}, h("strong", {}, t("assist_title")), h("span", { class: "spacer" }), close),
      h("div", { class: "a-body" }, h("p", { class: "muted" }, t("assist_none"))));
    return;
  }
  const running = !!es;
  const sel = h("select", { disabled: running, onchange: () => { sid = sel.value || null; live = null; render(); } },
    h("option", { value: "" }, t("assist_new")),
    state.sessions.map((s) => h("option", { value: s.id, selected: s.id === sid },
      `${s.updated.slice(5, 16).replace("T", " ")} · ${s.title}`)));
  const termBtn = sid ? h("button", { class: "small", disabled: running, title: t("assist_terminal_title"), onclick: toTerminal }, t("assist_terminal")) : null;
  panel.append(h("header", {}, h("strong", {}, `${t("assist_title")} · ${t("stage_" + stage)}`), h("span", { class: "spacer" }), close),
    h("div", { class: "a-sessions" }, sel, termBtn));

  const body = h("div", { class: "a-body" });
  panel.append(body);
  if (sid) {
    let msgs = [];
    try { msgs = (await api.get(`/api/projects/${project.id}/assist/sessions/${sid}`)).messages; } catch (e) { fail(e); }
    // the turn running now shows as it comes; its words from the record only
    // where the page was loaded while it ran
    if (live) {
      const hasUser = live.items.some((m) => m.role === "user");
      msgs = msgs.filter((m) => !m.at || new Date(m.at) < new Date(live.started) || (m.role === "user" && !hasUser));
    }
    for (const m of msgs) body.append(bubble(m));
  } else if (!live) {
    body.append(h("p", { class: "muted small" }, t("assist_empty")));
  }
  if (live) {
    for (const m of live.items) body.append(bubble(m));
    if (running) body.append(h("div", { class: "a-working muted small" }, t("assist_working")));
  }

  // what came back: Claude's open proposals, a draft changed in the terminal
  const back = h("div", { class: "a-back" });
  for (const pr of state.proposals) {
    let n = "?", stale = false;
    try { const r = await api.get(`/api/projects/${project.id}/proposals/${pr.id}`); n = r.hunks.length; stale = r.stale; } catch (_) { /* shown without a count */ }
    back.append(h("div", { class: "a-proposal" },
      h("span", {}, stale ? t("assist_proposal_stale") : t(n === 1 ? "assist_proposal_1" : "assist_proposal", { n })),
      h("span", { class: "spacer" }),
      !stale && hooks && hooks.openProposal ? h("button", { class: "small", onclick: () => hooks.openProposal(pr.id) }, t("assist_review")) : null,
      !stale ? h("button", { class: "small primary", onclick: () => acceptAll(pr.id) }, t("accept_all")) : null,
      h("button", { class: "small ghost", onclick: () => discard(pr.id) }, t("discard"))));
  }
  if (state.draft && state.draft.changed && !running) {
    back.append(h("div", { class: "a-proposal" },
      h("span", {}, t(state.draft.stale ? "assist_draft_stale" : "assist_draft_changed")), h("span", { class: "spacer" }),
      state.draft.stale ? null : h("button", { class: "small primary", onclick: fetchDraft }, t("assist_fetch"))));
  }
  if (back.childNodes.length) panel.append(back);

  // the person's words, and the selection in the editor with them
  const ta = h("textarea", { rows: 4, placeholder: t("assist_placeholder"), disabled: running });
  const s = hooks && hooks.selection ? hooks.selection() : null;
  const withSel = h("input", { type: "checkbox", checked: !!s });
  const go = h("button", { class: "primary", disabled: running, title: "Ctrl+Enter", onclick: () => send(ta.value, withSel.checked ? s : null) }, t("assist_send"));
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); go.click(); } });
  panel.append(h("div", { class: "a-input" }, ta,
    s ? h("label", { class: "check small" }, withSel, " ", t("assist_selection", { n: s.quote.length, page: s.page || "–" })) : null,
    h("div", { class: "actions" },
      running ? h("button", { onclick: stop }, t("stop")) : null, go)));
  body.scrollTop = body.scrollHeight;
  if (!running) ta.focus();
}

async function send(text, selection) {
  if (!text.trim()) return;
  try {
    if (hooks && hooks.flush) await hooks.flush();
    const job = await api.post(`/api/projects/${project.id}/assist`, { stage, session: sid, message: text, selection });
    live = { started: job.started, items: [{ role: "user", text }] };
    follow(job);
    render();
  } catch (e) { fail(e); }
}

function follow(job) {
  if (es) es.close();
  es = new EventSource(`/api/jobs/${job.id}/events`);
  let first = true;
  const add = (m) => {
    live.items.push(m);
    const body = panel.querySelector(".a-body"), wait = panel.querySelector(".a-working");
    if (body) { const b = bubble(m); if (wait) wait.before(b); else body.append(b); body.scrollTop = body.scrollHeight; }
  };
  es.onmessage = (msg) => {
    const ev = JSON.parse(msg.data);
    if (ev.message === "assist_session") {
      if (sid !== ev.session) { sid = ev.session; if (first) { first = false; refreshSessions(); } }
    } else if (ev.message === "assist_text") add({ role: "claude", text: ev.text });
    else if (ev.message === "assist_tool") add({ role: "tool", text: ev.line });
  };
  es.addEventListener("end", async (msg) => {
    es.close(); es = null;
    const j = JSON.parse(msg.data);
    if (j.status === "failed") toast(`${t("assist_error")}: ${j.error}`, true);
    else if (j.status === "cancelled") toast(t("assist_stopped"));
    else if (j.result) {
      if (j.result.error) toast(t("assist_error"), true);
      if (j.result.budget_reached) toast(t("assist_budget_reached", { n: j.result.budget_reached }), true);
      if (j.result.draft_error) toast(j.result.draft_error, true);
    }
    // the record of the conversation is Claude Code's own; where it cannot be
    // read, what came live stays
    let fromRecord = [];
    try { fromRecord = (await api.get(`/api/projects/${project.id}/assist/sessions/${sid}`)).messages; } catch (_) { /* keep live */ }
    if (fromRecord.length) live = null;
    if (hooks && hooks.reload) { try { await hooks.reload(); } catch (e) { fail(e); } }
    await refresh(false);
    if (j.result && j.result.proposal && hooks && hooks.openProposal) toast(t(j.result.changes === 1 ? "assist_proposal_1" : "assist_proposal", { n: j.result.changes }));
  });
}

async function refreshSessions() {
  try { state = await api.get(`/api/projects/${project.id}/assist?stage=${stage}`); } catch (_) { return; }
  const sel = panel.querySelector(".a-sessions select");
  if (sel && !sel.querySelector(`option[value="${sid}"]`)) {
    const s = state.sessions.find((x) => x.id === sid);
    if (s) sel.append(h("option", { value: s.id, selected: true }, `${s.updated.slice(5, 16).replace("T", " ")} · ${s.title}`));
  }
}

async function stop() {
  const j = state && state.job;
  try {
    const st = await api.get(`/api/projects/${project.id}/assist?stage=${stage}`);
    const job = st.job || j;
    if (job) await api.post(`/api/jobs/${job.id}/cancel`);
  } catch (e) { fail(e); }
}

async function toTerminal() {
  try {
    if (hooks && hooks.flush) await hooks.flush();
    const r = await api.post(`/api/projects/${project.id}/assist/sessions/${sid}/terminal`);
    const box = h("div", { class: "a-note small" }, r.opened ? t("assist_terminal_opened") : t("assist_terminal_manual"),
      h("pre", {}, r.command));
    panel.querySelector(".a-body").append(box);
    box.scrollIntoView({ block: "end" });
  } catch (e) { fail(e); }
}

async function fetchDraft() {
  try {
    const r = await api.post(`/api/projects/${project.id}/assist/collect`, { stage });
    if (!r.proposal) toast(t("nothing_to_hold"));
    await refresh(false);
    if (r.proposal && hooks && hooks.openProposal) hooks.openProposal(r.proposal);
  } catch (e) { fail(e); }
}

async function acceptAll(id) {
  try {
    if (hooks && hooks.flush) await hooks.flush();
    const r = await api.post(`/api/projects/${project.id}/proposals/${id}/apply`, { accept: null });
    toast(r.version ? t("applied", { n: r.accepted, of: r.of, v: r.version }) : t("nothing_to_hold"));
    if (hooks && hooks.reload) await hooks.reload();
    await refresh(false);
  } catch (e) { fail(e); }
}

async function discard(id) {
  try { await api.post(`/api/projects/${project.id}/proposals/${id}/discard`); await refresh(false); } catch (e) { fail(e); }
}

// After a proposal was settled in its own view.
export function assistChanged() { if (!panel.hidden && project) refresh(false); }
