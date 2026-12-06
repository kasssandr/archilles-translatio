// Translatio's interface: projects, stages, the review of the master, settings.
import { api } from "./api.js";
import { t, finding, setLang, getLang } from "./i18n.js";
import { h, toast, fail, modal, follow, fmt } from "./ui.js";
import { createEditor } from "./editor.js";

const STAGES = ["intake", "master", "template", "translation", "output"];
const PROVIDER_NAMES = { gemini: "Gemini", anthropic: "Anthropic", openai: "OpenAI-compatible" };
const main = document.getElementById("main");
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
const keysFor = (s) => IS_MAC ? s.replace(/(Ctrl|Strg)\+/g, "⌘").replace(/Alt\+/g, "⌥") : s;
let cleanup = null;

// ----- frame -----------------------------------------------------------------

function applyTheme(pref) {
  localStorage.setItem("translatio.theme", pref);
  const dark = pref === "dark" || (pref === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

function frame() {
  const sel = document.getElementById("ui-lang");
  sel.value = getLang();
  sel.onchange = () => { setLang(sel.value); route(); };
  document.getElementById("theme-btn").onclick = () => {
    const order = ["system", "light", "dark"];
    const cur = localStorage.getItem("translatio.theme") || "system";
    const next = order[(order.indexOf(cur) + 1) % 3];
    applyTheme(next);
    toast(`${t("s_theme")}: ${t("theme_" + next)}`);
  };
  document.getElementById("settings-link").title = t("settings");
}

function setTop(project, stage) {
  const crumb = document.getElementById("crumb"), bar = document.getElementById("stagebar");
  crumb.textContent = project ? project.title : "";
  bar.innerHTML = "";
  if (!project) return;
  for (const s of STAGES) {
    const st = project.stages[s].status;
    bar.append(h("a", { href: `#/p/${project.id}/${s}`, class: `${st} ${s === stage ? "current" : ""}`,
      title: t("status_" + st) }, h("span", { class: "dot" }), t("stage_" + s)));
  }
}

// ----- router ----------------------------------------------------------------

async function route() {
  if (cleanup) { try { await cleanup(); } catch (e) { console.error(e); } cleanup = null; }
  document.getElementById("drawer").hidden = true;
  frame();
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  main.innerHTML = "";
  try {
    if (parts[0] === "settings") return await settingsView();
    if (parts[0] === "p" && parts[1]) return await projectView(decodeURIComponent(parts[1]), parts[2]);
    return await projectsView();
  } catch (e) { fail(e); }
}
window.addEventListener("hashchange", route);
window.addEventListener("DOMContentLoaded", route);

// ----- projects --------------------------------------------------------------

async function projectsView() {
  setTop(null);
  const list = await api.get("/api/projects");
  const input = h("input", { type: "file", accept: ".pdf,application/pdf", hidden: true,
    onchange: () => input.files[0] && upload(input.files[0]) });
  const drop = h("div", { class: "dropzone" }, `${t("drop_pdf")} `,
    h("a", { href: "#", onclick: (e) => { e.preventDefault(); input.click(); } }, t("choose_file")), input);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); const f = e.dataTransfer.files[0]; if (f) upload(f); };

  const rows = list.length ? list.slice().reverse().map((p) => h("a", { class: "project-row", href: `#/p/${p.id}` },
    h("div", {}, h("div", { class: "title" }, p.title),
      h("div", { class: "small muted" }, [p.author, p.year, p.source_lang && p.target_lang ? `${p.source_lang} → ${p.target_lang}` : ""].filter(Boolean).join(" · "))),
    h("div", { class: "mini-stages", title: STAGES.map((s) => `${t("stage_" + s)}: ${t("status_" + p.stages[s].status)}`).join("\n") },
      STAGES.map((s) => h("span", { class: p.stages[s].status }))),
  )) : [h("p", { class: "empty" }, t("no_projects"))];
  main.append(h("div", { class: "page" }, h("h1", {}, t("projects")), drop, h("div", { class: "projects" }, rows)));

  async function upload(file) {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("meta", "{}");
    try { const p = await api.form("/api/projects", fd); location.hash = `#/p/${p.id}/intake`; } catch (e) { fail(e); }
  }
}

// ----- one project -----------------------------------------------------------

async function projectView(id, stage) {
  const p = await api.get(`/api/projects/${id}`);
  if (!stage) stage = STAGES.find((s) => p.stages[s].status === "open") || "intake";
  setTop(p, stage);
  if (stage === "intake") return intakeView(p);
  if (stage === "master") return masterView(p);
  main.append(h("div", { class: "placeholder" }, h("h1", {}, t("stage_" + stage)),
    h("p", {}, t("not_built")), h("p", { class: "small" }, t("not_built_body"))));
}

function closeStageDialog(p, stage, open = { errors: 0, questions: 0, notes: 0 }, before) {
  const idx = STAGES.indexOf(stage);
  const sel = h("select", {}, STAGES.filter((s) => s !== stage).map((s) =>
    h("option", { value: s, selected: s === STAGES[idx + 1] }, t("stage_" + s))));
  modal((close) => h("div", {},
    h("h2", {}, t("close_stage_title", { stage: t("stage_" + stage) })),
    (open.errors || open.questions || open.notes) ? h("p", {}, t("close_open_items", open), " ", h("span", { class: "muted" }, t("close_anyway"))) : null,
    h("div", { class: "form" }, h("label", {}, t("next_stage")), sel),
    h("div", { class: "actions" },
      h("button", { class: "primary", onclick: async () => {
        try {
          if (before) await before();
          await api.post(`/api/projects/${p.id}/stages/${stage}/close`, { next: sel.value });
          close(); location.hash = `#/p/${p.id}/${sel.value}`;
        } catch (e) { fail(e); }
      } }, t("close_go")),
      h("button", { onclick: close }, t("cancel")))));
}

// ----- stage 1: intake -------------------------------------------------------

async function intakeView(p) {
  const info = await api.get(`/api/projects/${p.id}/pages`).catch(() => null);
  const field = (key, hint) => {
    const inp = h("input", { value: p[key] || "", placeholder: hint || "" });
    inp.onchange = () => api.patch(`/api/projects/${p.id}`, { [key]: inp.value }).then((np) => { Object.assign(p, np); setTop(p, "intake"); }).catch(fail);
    return [h("label", {}, t(key)), inp];
  };
  const st = p.stages.intake.status;
  main.append(h("div", { class: "page" },
    h("h1", {}, t("stage_intake")),
    h("div", { class: "card" }, h("div", { class: "form" },
      h("label", {}, t("source_file")), h("div", {}, p.source.file, info ? h("span", { class: "muted" }, ` · ${info.count} ${t("pages")}`) : null),
      field("title"), field("author"), field("year"),
      field("source_lang", t("lang_hint")), field("target_lang", t("lang_hint")))),
    h("div", { class: "actions" },
      st === "done"
        ? h("button", { onclick: () => api.post(`/api/projects/${p.id}/stages/intake/open`).then(route).catch(fail) }, t("reopen_stage"))
        : h("button", { class: "primary", onclick: () => closeStageDialog(p, "intake") }, t("close_stage")))));
}

// ----- stage 2: master -------------------------------------------------------

async function masterView(p) {
  const pid = p.id;
  const [data, info] = await Promise.all([api.get(`/api/projects/${pid}/text/master`), api.get(`/api/projects/${pid}/pages`)]);
  if (data.external) toast(t("held", { n: data.external }) + ` (${t("v_external")})`);

  const pagesBox = h("div", { class: "pages" });
  const counts = h("span", { class: "stat" });
  const zoomInput = h("input", { class: "zoom-input", type: "number", min: 25, max: 400, step: 5, title: t("zoom_value"), "aria-label": t("zoom_value") });
  const coupleBox = h("input", { type: "checkbox", checked: true });
  const pagesHead = h("div", { class: "pane-head" },
    h("button", { class: "icon", title: t("pdf_hide"), "aria-label": t("pdf_hide"), onclick: () => setPdf(false) }, "⟨"),
    h("span", { class: "title", title: p.source.file }, p.source.file),
    counts, h("span", { class: "small", id: "page-ind" }),
    h("label", { class: "small muted", title: t("couple_title") }, coupleBox, " ", t("couple")),
    h("span", { class: "zoom" },
      h("button", { class: "icon", title: t("zoom_out"), "aria-label": t("zoom_out"), onclick: () => zoomBy(-1) }, "−"),
      zoomInput, h("span", { class: "small muted" }, "%"),
      h("button", { class: "icon", title: t("zoom_in"), "aria-label": t("zoom_in"), onclick: () => zoomBy(1) }, "+"),
      h("button", { class: "ghost small", title: t("zoom_fit_title"), onclick: () => setZoom(fitZoom()) }, t("zoom_fit"))));
  const left = h("section", { class: "pane left" }, pagesHead, pagesBox);
  const splitter = h("div", { class: "splitter", title: t("splitter"), role: "separator", "aria-orientation": "vertical" });
  const edWrap = h("div", { class: "editor-wrap" });
  const status = h("span", { class: "small muted status", title: keysFor(t("edit_hint")) });
  const showPdfBtn = h("button", { class: "show-pdf", title: t("pdf_show"), onclick: () => setPdf(true) }, "⟩ PDF");
  const showSideBtn = h("button", { class: "show-side", title: t("side_show"), onclick: () => setSide(true) }, t("side_short") + " ⟨");
  const headBtns = h("div", { class: "pane-head" }, showPdfBtn);
  const middle = h("section", { class: "pane middle" }, headBtns, edWrap);
  const tabsBar = h("div", { class: "tabs" });
  const sideBody = h("div", { class: "side-body" });
  const side = h("section", { class: "pane side" }, tabsBar, sideBody);
  const grid = h("div", { class: "review" }, left, splitter, middle, side);
  main.append(grid);

  // the layout: the PDF can be hidden, the divider dragged, the side panel folded
  const pref = (k, d) => { const v = localStorage.getItem("translatio." + k); return v === null ? d : JSON.parse(v); };
  const keep = (k, v) => localStorage.setItem("translatio." + k, JSON.stringify(v));
  let resync = () => {};   // set once the editor stands
  function setPdf(on) { grid.classList.toggle("pdf-hidden", !on); keep("pdf", on); if (on) requestAnimationFrame(() => { sizePages(); resync(); }); }
  function setSide(on) { grid.classList.toggle("side-hidden", !on); keep("side", on); }
  function setLeftWidth(frac) {
    frac = Math.min(0.75, Math.max(0.15, frac));
    grid.style.setProperty("--left-w", `${(frac * 100).toFixed(2)}%`);
    return frac;
  }
  setLeftWidth(pref("leftWidth", 0.44));
  splitter.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    splitter.setPointerCapture(ev.pointerId);
    grid.classList.add("dragging");
    const box = grid.getBoundingClientRect();
    const move = (e) => setLeftWidth((e.clientX - box.left) / box.width);
    const up = (e) => {
      splitter.releasePointerCapture(ev.pointerId);
      splitter.removeEventListener("pointermove", move); splitter.removeEventListener("pointerup", up);
      grid.classList.remove("dragging");
      keep("leftWidth", setLeftWidth((e.clientX - box.left) / box.width));
      resync();
    };
    splitter.addEventListener("pointermove", move); splitter.addEventListener("pointerup", up);
  });
  splitter.addEventListener("dblclick", () => { keep("leftWidth", setLeftWidth(0.44)); });

  // pages on the left, zoomable
  const figs = [];
  const labelOf = (pos) => info.labels[String(pos)];
  // Zoom as in a PDF reader: 100 % = the page at its printed size. It does not
  // follow the pane, so the divider can be drawn in to cut the white margins.
  const PT = 96 / 72;
  const fitZoom = () => { const z = (pagesBox.clientWidth - 52) / (Math.max(...info.sizes.map((sz) => sz[0])) * PT); return z > 0.25 ? z : 1; };
  let zoom = pref("zoomAbs", null) ?? Math.round(fitZoom() * 20) / 20;
  let relX = 0.5;   // the horizontal point kept in the middle of the pane
  function sizePages() {
    figs.forEach((f, i) => { const [pw, ph] = info.sizes[i]; const w = Math.round(pw * PT * zoom); f.style.width = `${w}px`; f.style.height = `${Math.round(w * ph / pw)}px`; });
    if (document.activeElement !== zoomInput) zoomInput.value = Math.round(zoom * 100);
    // Sharper images where a page is now drawn larger than it was rendered.
    for (const f of figs) {
      const img = f.firstChild;
      if (img.src && need(f) > +img.dataset.w) load(img, f);
    }
  }
  const need = (f) => Math.min(2400, Math.ceil(f.clientWidth * devicePixelRatio / 200) * 200);
  function load(img, f) { const w = need(f); img.dataset.w = w; img.src = `/api/projects/${pid}/pages/${img.dataset.pos}.png?w=${w}`; }
  function centre() { pagesBox.scrollLeft = relX * pagesBox.scrollWidth - pagesBox.clientWidth / 2; }
  function setZoom(z) {
    if (!isFinite(z)) return;
    const rel = (pagesBox.scrollTop + pagesBox.clientHeight * 0.3) / Math.max(1, pagesBox.scrollHeight);
    zoom = Math.min(4, Math.max(0.25, Math.round(z * 100) / 100)); keep("zoomAbs", zoom);
    sizePages();
    pagesBox.scrollTop = rel * pagesBox.scrollHeight - pagesBox.clientHeight * 0.3;
    centre();
  }
  const zoomBy = (dir) => setZoom((Math.round(zoom * 20) + dir) / 20);   // steps of 5 %
  zoomInput.addEventListener("change", () => setZoom(parseFloat(zoomInput.value) / 100));
  zoomInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { setZoom(parseFloat(zoomInput.value) / 100); zoomInput.blur(); } });
  pagesBox.addEventListener("scroll", () => {
    if (pagesBox.scrollWidth > pagesBox.clientWidth) relX = (pagesBox.scrollLeft + pagesBox.clientWidth / 2) / pagesBox.scrollWidth;
  }, { passive: true });
  pagesBox.addEventListener("wheel", (e) => { if (e.ctrlKey || e.metaKey) { e.preventDefault(); zoomBy(e.deltaY < 0 ? 1 : -1); } }, { passive: false });
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) {
      const img = e.target.querySelector("img");
      if (!img.src) load(img, e.target);
    }
  }, { root: pagesBox, rootMargin: "800px 0px" });
  for (let i = 1; i <= info.count; i++) {
    const f = h("figure", { "data-pos": i }, h("img", { alt: `page ${i}`, "data-pos": i, loading: "lazy" }),
      h("figcaption", {}, labelOf(i) ?? `(${i})`));
    figs.push(f); pagesBox.append(f); io.observe(f);
  }
  const marker = h("div", { class: "marker" });
  pagesBox.append(marker);
  setPdf(pref("pdf", true)); setSide(pref("side", true));
  sizePages();
  centre();
  const ro = new ResizeObserver(() => centre()); ro.observe(pagesBox);

  // no master yet: the first Scriptor run
  if (!data.versions.length) {
    edWrap.append(h("div", { class: "placeholder" }, h("p", {}, t("first_run")),
      h("button", { class: "primary", onclick: runScriptor }, t("run_scriptor"))));
    grid.classList.add("no-side");
    cleanup = () => { io.disconnect(); ro.disconnect(); };
    return;
  }

  // the editor
  let sha = data.sha, findings = data.findings, notes = data.notes, versions = data.versions;
  let layout = [], dirty = false, saving = null, saveTimer = null, layoutTimer = null;
  const ed = createEditor(edWrap, {
    doc: data.text,
    onChange: () => { dirty = true; status.textContent = t("unsaved"); clearTimeout(saveTimer); saveTimer = setTimeout(save, 1200); },
    onBubble: (id) => { const n = notes.find((x) => x.id === id); showTab(n ? "notes" : "findings", id); },
    onScroll: () => syncFrom("editor"),
    onNote: () => addNote(),
  });
  status.textContent = t("edit_hint_short");

  function pageLabelAt(text, pos) {
    const re = /\[p\. ([^\]\n]+)\]/g; let m, lab = null;
    while ((m = re.exec(text)) && m.index <= pos) lab = m[1];
    return lab;
  }
  function items() {
    const its = findings.map((f) => ({ id: f.id, from: f.start, to: Math.min(f.end, ed.view.state.doc.length), kind: f.level,
      text: finding(f), label: f.level === "error" ? "!" : "i" }));
    for (const n of notes) if (n.span && n.status === "open")
      its.push({ id: n.id, from: n.span[0], to: n.span[1], kind: n.kind, text: n.text + (n.answer ? ` — ${n.answer}` : ""), label: t(n.kind === "question" ? "question_from" : "note_title", { who: n.source || "" }) });
    return its;
  }
  function refreshCounts(c) { counts.textContent = c && c.pages != null ? t("counts", c) : ""; }
  refreshCounts(data.counts);
  ed.setItems(items());

  async function save() {
    if (!dirty) return;
    if (saving) { await saving; if (!dirty) return; }
    const text = ed.text();
    dirty = false; status.textContent = t("saving");
    saving = api.put(`/api/projects/${pid}/text/master`, { text, sha }).then((r) => {
      sha = r.sha;
      if (ed.text() === text) { findings = r.findings; notes = r.notes; ed.setItems(items()); renderTab(); refreshCounts(r.counts); }
      status.textContent = dirty ? t("unsaved") : t("all_saved");
      clearTimeout(layoutTimer); layoutTimer = setTimeout(loadLayout, 2500);
    }).catch(async (e) => {
      if (e.status === 409) { toast(e.message, true); await reload(); } else { dirty = true; fail(e); }
    }).finally(() => { saving = null; });
    await saving;
  }
  async function flush() { clearTimeout(saveTimer); await save(); if (saving) await saving; }
  async function reload() {
    const d = await api.get(`/api/projects/${pid}/text/master`);
    sha = d.sha; findings = d.findings; notes = d.notes; versions = d.versions;
    if (d.text !== ed.text()) ed.setDoc(d.text);
    dirty = false; status.textContent = t("all_saved");
    ed.setItems(items()); renderTab(); refreshCounts(d.counts); loadLayout();
    if (d.external) toast(t("held", { n: d.external }) + ` (${t("v_external")})`);
  }
  const onFocus = () => { if (!dirty && !saving) reload().catch(fail); };
  window.addEventListener("focus", onFocus);

  // coupled scrolling
  async function loadLayout() { try { layout = await api.get(`/api/projects/${pid}/layout`); } catch (e) { layout = []; } }
  loadLayout();
  let lockUntil = 0, lockBy = "";
  const leftY = (par) => { const f = figs[par.pos - 1]; return f ? f.offsetTop + par.y * f.offsetHeight : 0; };
  const edH = (off) => ed.view.lineBlockAt(Math.min(off, ed.view.state.doc.length)).top;
  function parIndex(pred) { let lo = 0, hi = layout.length - 1, k = -1; while (lo <= hi) { const m = (lo + hi) >> 1; if (pred(layout[m])) { k = m; lo = m + 1; } else hi = m - 1; } return k; }
  function syncFrom(src) {
    if (!layout.length || grid.classList.contains("pdf-hidden")) return;
    const now = performance.now();
    if (now < lockUntil && lockBy !== src) return;
    const sv = ed.view.scrollDOM, rE = sv.clientHeight * 0.3, rL = pagesBox.clientHeight * 0.3;
    if (src === "editor") {
      const hRef = sv.getBoundingClientRect().top + rE - ed.view.documentTop;
      const pos = ed.view.lineBlockAtHeight(hRef).from;
      const k = Math.max(0, parIndex((x) => x.offset <= pos)), a = layout[k], b = layout[k + 1];
      const e0 = edH(a.offset), e1 = b ? edH(b.offset) : e0 + 60;
      const fr = Math.min(1, Math.max(0, (hRef - e0) / Math.max(1, e1 - e0)));
      const l0 = leftY(a), l1 = b ? leftY(b) : l0 + 40, y = l0 + fr * (l1 - l0);
      marker.style.top = `${y - 4}px`;
      document.getElementById("page-ind").textContent = labelOf(a.pos) ? t("page_short", { page: labelOf(a.pos) }) : "";
      if (!coupleBox.checked) return;
      lockBy = "editor"; lockUntil = now + 150;
      pagesBox.scrollTop = y - rL;
    } else {
      const yRef = pagesBox.scrollTop + rL;
      const k = Math.max(0, parIndex((x) => leftY(x) <= yRef)), a = layout[k], b = layout[k + 1];
      const l0 = leftY(a), l1 = b ? leftY(b) : l0 + 40;
      const fr = Math.min(1, Math.max(0, (yRef - l0) / Math.max(1, l1 - l0)));
      marker.style.top = `${l0 + fr * (l1 - l0) - 4}px`;
      if (!coupleBox.checked) return;
      const e0 = edH(a.offset), e1 = b ? edH(b.offset) : e0 + 60, hT = e0 + fr * (e1 - e0);
      lockBy = "pages"; lockUntil = now + 150;
      sv.scrollTop += (ed.view.documentTop + hT) - (sv.getBoundingClientRect().top + rE);
    }
  }
  pagesBox.addEventListener("scroll", () => syncFrom("pages"), { passive: true });
  resync = () => syncFrom("editor");

  // buttons
  headBtns.append(
    h("button", { onclick: addNote, title: keysFor(t("note_key")) }, t("note_add")),
    h("button", { onclick: correctionDialog }, t("correction")),
    h("button", { onclick: holdVersion, title: t("hold_version") }, t("hold_version")),
    h("span", { class: "spacer" }), status,
    h("button", { class: "primary", onclick: closeMaster }, t("close_short")),
    showSideBtn);

  async function holdVersion() {
    try {
      await flush();
      const r = await api.post(`/api/projects/${pid}/text/master/commit`, { label: "" });
      versions = r.versions; renderTab();
      toast(r.version ? t("held", { n: r.version }) : t("nothing_to_hold"));
    } catch (e) { fail(e); }
  }

  async function addNote() {
    const sel = ed.selection(), text = ed.text();
    let { from, to } = sel;
    if (to <= from) { const m = /\S+$/.exec(text.slice(Math.max(0, from - 40), from)); const n = /^\S+/.exec(text.slice(from)); from -= m ? m[0].length : 0; to += n ? n[0].length : 0; }
    const quote = text.slice(from, to);
    const ta = h("textarea", { placeholder: t("note_text") });
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); saveBtn.click(); } });
    let saveBtn;
    modal((close) => h("div", {}, h("h2", {}, t("note_title")),
      h("p", { class: "muted" }, t("note_on", { quote: quote.slice(0, 120) })), ta,
      h("div", { class: "actions" }, saveBtn = h("button", { class: "primary", title: keysFor("Ctrl+Enter"), onclick: async () => {
        if (!ta.value.trim()) return;
        try {
          await flush();
          const cur = ed.text(); let s = from, e = to;
          if (cur.slice(s, e) !== quote) { const i = cur.indexOf(quote); if (i >= 0) { s = i; e = i + quote.length; } }
          await api.post(`/api/projects/${pid}/notes`, { stage: "master", text: ta.value.trim(), start: s, end: e });
          close(); await reload(); showTab("notes");
        } catch (err) { fail(err); }
      } }, t("save")), h("button", { onclick: close }, t("cancel")))));
    setTimeout(() => ta.focus(), 0);
  }

  async function correctionDialog() {
    await flush();
    const text = ed.text();
    const hRef = ed.view.scrollDOM.getBoundingClientRect().top + ed.view.scrollDOM.clientHeight * 0.3 - ed.view.documentTop;
    const here = pageLabelAt(text, ed.view.lineBlockAtHeight(hRef).from);
    const choice = async (body) => {
      try {
        const est = await api.post(`/api/projects/${pid}/correction/estimate`, body);
        return est;
      } catch (e) { fail(e); return null; }
    };
    modal((close) => {
      const box = h("div", {});
      const opts = [
        here && { scope: "pages", pages: [here], label: t("corr_page", { page: here }) },
        { scope: "findings", label: t("corr_findings") },
        { scope: "all", label: t("corr_all") },
      ].filter(Boolean);
      const out = h("div", {});
      box.append(h("h2", {}, t("estimate_title")),
        h("div", { class: "actions" }, opts.map((o) => h("button", { onclick: async () => {
          const est = await choice(o);
          if (!est) return;
          out.innerHTML = "";
          out.append(h("p", {}, t("estimate_body", { pages: est.pages, model: est.model, provider: est.provider, tin: fmt(est.tokens_in), tout: fmt(est.tokens_out) })),
            h("p", { class: "muted" }, est.cost_usd != null ? t("estimate_cost", { cost: est.cost_usd }) : t("estimate_nocost")),
            h("p", { class: "small muted" }, t("estimate_note")),
            h("div", { class: "actions" }, h("button", { class: "primary", disabled: !est.pages, onclick: async () => {
              close();
              try {
                const job = await api.post(`/api/projects/${pid}/correction`, o);
                const end = await follow(job, t("job_correction"));
                if (end.status === "done" && end.result && end.result.proposal) proposalView(end.result.proposal);
              } catch (e) { fail(e); }
            } }, t("start")), h("button", { onclick: close }, t("cancel"))));
        } }, o.label))), out);
      return box;
    });
  }

  async function proposalView(propId) {
    await flush();
    const pr = await api.get(`/api/projects/${pid}/proposals/${propId}`);
    const base = ed.text();
    const checks = new Map();
    modal((close) => {
      const list = h("div", { class: "hunks" });
      for (const hk of pr.hunks) {
        const cb = h("input", { type: "checkbox", checked: true });
        checks.set(hk.id, cb);
        const before = base.slice(Math.max(0, hk.a[0] - 50), hk.a[0]), after = base.slice(hk.a[1], hk.a[1] + 50);
        list.append(h("label", { class: "hunk" }, cb, h("div", {},
          h("div", { class: "where" }, t("page_short", { page: pageLabelAt(base, hk.a[0]) ?? "–" })),
          h("div", { class: "ctx" }, h("span", { class: "muted" }, "…" + before), hk.old ? h("del", {}, hk.old) : null,
            hk.new ? h("ins", {}, hk.new) : null, h("span", { class: "muted" }, after + "…")))));
      }
      const failed = pr.failures.length ? t("proposal_failed", { n: pr.failures.length }) : "";
      const settle = async (ids) => {
        try {
          const r = await api.post(`/api/projects/${pid}/proposals/${propId}/apply`, { accept: ids });
          close(); await reload();
          toast(r.version ? t("applied", { n: r.accepted, of: r.of, v: r.version }) : t("nothing_to_hold"));
          if (pr.questions.length) showTab("notes");
        } catch (e) { fail(e); }
      };
      return h("div", {},
        h("h2", {}, t("proposal_title")),
        pr.stale ? h("p", { class: "muted" }, t("stale")) : h("p", { class: "muted" }, t("proposal_info", { n: pr.hunks.length, pages: pr.pages.length, failed })),
        pr.failures.length ? h("ul", { class: "small muted" }, pr.failures.map((f) => h("li", {}, `${t("page_short", { page: f.page })}: ${f.reason}`))) : null,
        h("div", { class: "actions" }, h("button", { class: "ghost", onclick: () => checks.forEach((c) => (c.checked = true)) }, t("select_all")),
          h("button", { class: "ghost", onclick: () => checks.forEach((c) => (c.checked = false)) }, t("select_none"))),
        list.childNodes.length ? list : h("p", { class: "empty" }, t("no_changes")),
        h("div", { class: "actions" },
          h("button", { class: "primary", disabled: pr.stale, onclick: () => settle([...checks].filter(([, c]) => c.checked).map(([id]) => id)) }, t("accept_selected")),
          h("button", { onclick: async () => { await api.post(`/api/projects/${pid}/proposals/${propId}/discard`).catch(fail); close(); } }, t("discard")),
          h("button", { class: "ghost", onclick: close }, t("close"))));
    });
  }

  async function compareView(n) {
    await flush();
    const d = await api.get(`/api/projects/${pid}/text/master/diff?a=${n}&b=working`);
    const old = (await api.get(`/api/projects/${pid}/text/master/versions/${n}`)).text;
    modal((close) => h("div", {},
      h("h2", {}, t("compare_title", { a: String(n).padStart(3, "0"), b: t("working") })),
      d.hunks.length ? h("div", { class: "hunks" }, d.hunks.map((hk) => h("div", { class: "hunk" }, h("span", {}), h("div", {},
        h("div", { class: "where" }, t("page_short", { page: pageLabelAt(old, hk.a[0]) ?? "–" })),
        h("div", { class: "ctx" }, h("span", { class: "muted" }, "…" + old.slice(Math.max(0, hk.a[0] - 40), hk.a[0])),
          hk.old ? h("del", {}, hk.old) : null, hk.new ? h("ins", {}, hk.new) : null,
          h("span", { class: "muted" }, old.slice(hk.a[1], hk.a[1] + 40) + "…")))))) : h("p", { class: "empty" }, t("no_changes")),
      h("div", { class: "actions" },
        h("button", { onclick: async () => { try { await api.post(`/api/projects/${pid}/text/master/versions/${n}/restore`); close(); await reload(); } catch (e) { fail(e); } } }, `${t("restore")} v${String(n).padStart(3, "0")}`),
        h("button", { class: "ghost", onclick: close }, t("close")))));
  }

  async function closeMaster() {
    await flush();
    const open = { errors: findings.filter((f) => f.level === "error").length,
      questions: notes.filter((n) => n.kind === "question" && n.status === "open").length,
      notes: notes.filter((n) => n.kind === "note" && n.status === "open").length };
    closeStageDialog(p, "master", open, flush);
  }

  async function runScriptor() {
    const go = async () => {
      try {
        await flush();
        const job = await api.post(`/api/projects/${pid}/scriptor`);
        const end = await follow(job, t("job_scriptor"));
        if (end.status === "done") {
          await route();
          if (end.result && end.result.held) toast(t("rerun_held", { n: end.result.held }));
        }
      } catch (e) { fail(e); }
    };
    if (!data.versions.length) return go();
    modal((close) => h("div", {}, h("h2", {}, t("run_scriptor_again")),
      h("p", {}, t("rerun_body")),
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: () => { close(); go(); } }, t("start")),
        h("button", { onclick: close }, t("cancel")))));
  }

  // side panel
  let tab = "findings";
  function showTab(name, focusId) { tab = name; renderTab(focusId); }
  function renderTab(focusId) {
    tabsBar.innerHTML = "";
    const openNotes = notes.filter((n) => n.status === "open").length;
    for (const [k, label, count] of [["findings", t("tab_findings"), findings.length], ["notes", t("tab_notes"), openNotes], ["versions", t("tab_versions"), versions.length]])
      tabsBar.append(h("button", { class: tab === k ? "on" : "", onclick: () => showTab(k) }, label, h("span", { class: "badge" }, count)));
    tabsBar.append(h("button", { class: "fold", title: t("side_hide"), "aria-label": t("side_hide"), onclick: () => setSide(false) }, "⟩"));
    sideBody.innerHTML = "";
    const text = ed.text();
    if (tab === "findings") {
      if (!findings.length) sideBody.append(h("p", { class: "empty" }, t("no_findings")));
      for (const f of findings) sideBody.append(h("div", { class: `item ${f.level}`, id: `i-${f.id}`, onclick: () => ed.reveal(f.start, f.end) },
        h("div", { class: "where" }, t("page_short", { page: pageLabelAt(text, f.start) ?? t("line") })), finding(f)));
    } else if (tab === "notes") {
      if (!notes.length) sideBody.append(h("p", { class: "empty" }, t("no_notes")));
      for (const n of notes) {
        const ans = n.kind === "question" ? h("input", { placeholder: t("answer"), value: n.answer || "", onclick: (e) => e.stopPropagation(),
          onchange: (e) => api.patch(`/api/projects/${pid}/notes/${n.id}`, { answer: e.target.value }).then(reload).catch(fail) }) : null;
        sideBody.append(h("div", { class: `item ${n.kind} ${n.status !== "open" ? "closed" : ""}`, id: `i-${n.id}`,
          onclick: () => n.span && ed.reveal(n.span[0], n.span[1]) },
          h("div", { class: "where" }, n.span ? t("page_short", { page: pageLabelAt(text, n.span[0]) ?? t("line") }) : t("orphaned"),
            n.kind === "question" ? ` · ${t("question_from", { who: n.source || "" })}` : "", n.anchor.quote ? ` · „${n.anchor.quote.slice(0, 40)}“` : ""),
          n.text, ans,
          h("div", { class: "row" },
            h("button", { onclick: (e) => { e.stopPropagation(); api.patch(`/api/projects/${pid}/notes/${n.id}`, { status: n.status === "open" ? "done" : "open" }).then(reload).catch(fail); } }, n.status === "open" ? t("done") : t("reopen")),
            h("button", { class: "ghost", onclick: (e) => { e.stopPropagation(); api.del(`/api/projects/${pid}/notes/${n.id}`).then(reload).catch(fail); } }, t("delete")))));
      }
    } else {
      api.get(`/api/projects/${pid}`).then((pp) => {
        for (const pr of pp.proposals) sideBody.prepend(h("div", { class: "item question", onclick: () => proposalView(pr.id) },
          h("div", { class: "where" }, pr.created.slice(0, 16).replace("T", " ")), `${t("open_proposal")} · ${pr.model}`));
      }).catch(() => {});
      for (const v of versions.slice().reverse()) sideBody.append(h("div", { class: "item" },
        h("div", { class: "where" }, `${v.created.slice(0, 16).replace("T", " ")} · ${t("v_" + v.author)}${v.model ? ` · ${v.model}` : ""}`),
        h("strong", {}, `v${String(v.n).padStart(3, "0")}`), " ", v.label,
        h("div", { class: "row" }, h("button", { onclick: () => compareView(v.n) }, t("compare")))));
      sideBody.append(h("div", { class: "row", style: "margin-top:12px" }, h("button", { onclick: runScriptor }, t("run_scriptor_again"))));
    }
    if (focusId) { const el = document.getElementById(`i-${focusId}`); if (el) { el.scrollIntoView({ block: "center" }); el.classList.add("n-flash"); } }
  }
  renderTab();
  if (p.stages.master.status === "todo") api.post(`/api/projects/${pid}/stages/master/open`).catch(() => {});

  cleanup = async () => {
    window.removeEventListener("focus", onFocus); io.disconnect(); ro.disconnect();
    await flush();
  };
}

// ----- settings --------------------------------------------------------------

async function settingsView() {
  setTop(null);
  const s = await api.get("/api/settings");
  const root = h("input", { value: s.root, style: "width:100%" });
  const theme = h("select", {}, ["system", "light", "dark"].map((v) => h("option", { value: v, selected: (localStorage.getItem("translatio.theme") || "system") === v }, t("theme_" + v))));
  const keys = {}, bases = {};
  const provRows = ["gemini", "anthropic", "openai"].flatMap((pv) => {
    keys[pv] = h("input", { type: "password", placeholder: s.providers[pv].has_key ? t("key_set") : "", autocomplete: "off", style: "width:100%" });
    const rows = [h("label", {}, `${PROVIDER_NAMES[pv]} · ${t("api_key")}`), keys[pv]];
    if (pv === "openai") {
      bases[pv] = h("input", { value: s.providers[pv].base_url || "", style: "width:100%" });
      rows.push(h("label", {}, t("base_url")), h("div", {}, bases[pv], h("div", { class: "small muted" }, t("openai_hint"))));
    }
    return rows;
  });
  const taskInputs = {};
  const taskRows = ["correction", "translation", "questions"].flatMap((tk) => {
    const prov = h("select", {}, ["gemini", "anthropic", "openai"].map((v) => h("option", { value: v, selected: s.tasks[tk].provider === v }, PROVIDER_NAMES[v])));
    const model = h("input", { value: s.tasks[tk].model });
    taskInputs[tk] = { prov, model };
    return [h("label", {}, t("task_" + tk)), h("div", { style: "display:flex;gap:8px" }, prov, model)];
  });
  const prices = h("textarea", { rows: 4, style: "width:100%;font-family:var(--mono)", placeholder: "gemini-3.8-flash 0.30 2.50" },
    Object.entries(s.prices || {}).map(([m, [i, o]]) => `${m} ${i} ${o}`).join("\n"));
  main.append(h("div", { class: "page" }, h("h1", {}, t("settings")),
    h("h2", {}, t("s_projects")), h("div", { class: "card" }, root),
    h("h2", {}, t("s_interface")), h("div", { class: "card form" }, h("label", {}, t("s_theme")), theme),
    h("h2", {}, t("s_providers")), h("div", { class: "card form" }, provRows),
    h("h2", {}, t("s_tasks")), h("div", { class: "card form" }, taskRows),
    h("h2", {}, t("s_prices")), h("div", { class: "card" }, prices, h("div", { class: "small muted" }, t("prices_hint"))),
    h("div", { class: "actions" }, h("button", { class: "primary", onclick: async () => {
      const providers = {};
      for (const pv of Object.keys(keys)) { providers[pv] = {}; if (keys[pv].value) providers[pv].api_key = keys[pv].value; if (bases[pv]) providers[pv].base_url = bases[pv].value; }
      const tasks = {};
      for (const [tk, { prov, model }] of Object.entries(taskInputs)) tasks[tk] = { provider: prov.value, model: model.value.trim() };
      const pr = {};
      for (const line of prices.value.split("\n")) { const [m, i, o] = line.trim().split(/\s+/); if (m && !isNaN(+i) && !isNaN(+o)) pr[m] = [+i, +o]; }
      try {
        await api.put("/api/settings", { root: root.value.trim(), providers, tasks, prices: pr });
        applyTheme(theme.value);
        toast(t("saved")); route();
      } catch (e) { fail(e); }
    } }, t("save")))));
}
