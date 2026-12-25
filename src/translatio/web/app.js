// Translatio's interface: projects, stages, the review of the master, settings.
import { api } from "./api.js";
import { t, finding, setLang, getLang } from "./i18n.js";
import { h, toast, fail, modal, follow, fmt } from "./ui.js";
import { createEditor } from "./editor.js";
import { agentWords, assistFollow, assistChanged, assistInfo, isAgent, setAssistHooks, toggleAssist } from "./assist.js";

// The change from text a to text b as one replaced stretch, its offsets in
// characters as the server counts them (code points, not UTF-16 units).
const isHigh = (c) => c >= 0xd800 && c <= 0xdbff, isLow = (c) => c >= 0xdc00 && c <= 0xdfff;
function points(s, i) { let n = i; for (let k = 0; k < i; k++) if (isLow(s.charCodeAt(k))) n--; return n; }
export function changeOf(a, b) {
  const n = Math.min(a.length, b.length);
  let i = 0;
  while (i < n && a.charCodeAt(i) === b.charCodeAt(i)) i++;
  if (i > 0 && isHigh(a.charCodeAt(i - 1))) i--;
  let j = 0;
  while (j < n - i && a.charCodeAt(a.length - 1 - j) === b.charCodeAt(b.length - 1 - j)) j++;
  if (j > 0 && isLow(a.charCodeAt(a.length - j))) j--;
  return { start: points(a, i), end: points(a, a.length - j), insert: b.slice(i, b.length - j) };
}
// The text's hash as the server makes it (SHA-256 of its UTF-8); null where the
// browser offers no hashing (a page not served from this computer).
function hashOf(text) {
  if (!(window.crypto && crypto.subtle)) return Promise.resolve(null);
  return crypto.subtle.digest("SHA-256", new TextEncoder().encode(text))
    .then((b) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, "0")).join(""), () => null);
}
// Deleting cannot be undone: ask first, naming what goes.
function askDelete(question, what, then) {
  modal((close) => h("div", {}, h("p", {}, question), what ? h("p", { class: "muted" }, `„${what.slice(0, 120)}“`) : null,
    h("div", { class: "actions" },
      h("button", { class: "primary", onclick: () => { close(); then(); } }, t("delete")),
      h("button", { onclick: close }, t("cancel")))));
}

const STAGES = ["intake", "master", "preparation", "translation", "production"];
const PROVIDER_NAMES = { gemini: "Gemini", anthropic: "Anthropic", openai: "OpenAI-compatible", deepl: "DeepL" };
const KINDS = ["person", "place", "people", "god", "work", "term", "other"];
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
  const noteBtn = document.getElementById("note-btn"), assistBtn = document.getElementById("assist-btn");
  noteBtn.hidden = !project; assistBtn.hidden = !project;
  assistFollow(project, stage);
  if (!project) return;
  assistBtn.textContent = t("assist_button", agentWords());
  assistBtn.title = t("assist_button_title", agentWords());
  assistBtn.onclick = () => { toggleAssist(project, stage); assistBtn.classList.toggle("on", !document.getElementById("assist").hidden); };
  assistBtn.classList.toggle("on", !document.getElementById("assist").hidden);
  noteBtn.textContent = "✎ " + t("work_note");
  noteBtn.classList.toggle("filled", !!project.work_note);
  noteBtn.title = project.work_note || t("work_note_hint");
  noteBtn.onclick = () => workNoteDialog(project, stage);
  for (const s of STAGES) {
    const st = shownStatus(project, s);
    const up = s === "master" && project.upstream > 0;
    bar.append(h("a", { href: `#/p/${project.id}/${s}`, class: `${st} ${s === stage ? "current" : ""}`,
      title: t("status_" + st) }, h("span", { class: "dot" }), t("stage_" + s),
      up ? h("span", { class: "up-badge", title: t("up_badge", { n: project.upstream }),
        onclick: (e) => { e.preventDefault(); e.stopPropagation(); location.hash = `#/p/${project.id}/master/upstream`; } },
        String(project.upstream)) : null));
  }
}

// The work note: the state of the work, for coming back to it after months.
// It stands in no edition.
function workNoteDialog(p, stage) {
  const area = h("textarea", { rows: 10, style: "min-height:12em" });
  area.value = p.work_note || "";
  modal((close) => h("div", {},
    h("h2", {}, t("work_note")),
    h("p", { class: "small muted" }, t("work_note_hint"),
      p.work_note_changed ? ` ${t("work_note_changed", { date: new Date(p.work_note_changed).toLocaleDateString() })}` : ""),
    area,
    h("div", { class: "actions" },
      h("button", { class: "primary", onclick: async () => {
        try {
          Object.assign(p, await api.patch(`/api/projects/${p.id}`, { work_note: area.value }));
          setTop(p, stage); close();
        } catch (e) { fail(e); }
      } }, t("save")),
      h("button", { onclick: close }, t("cancel")))));
  area.focus();
}

// A project that does not translate has no part for the translation stage.
function shownStatus(p, s) {
  return s === "translation" && p.translates === false && p.stages[s].status === "todo" ? "skipped" : p.stages[s].status;
}

// ----- router ----------------------------------------------------------------

async function route() {
  if (cleanup) { try { await cleanup(); } catch (e) { console.error(e); } cleanup = null; }
  document.getElementById("drawer").hidden = true;
  setAssistHooks({ reload: route });       // a view with a text sets its own
  frame();
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  main.innerHTML = "";
  try {
    if (parts[0] === "settings") return await settingsView();
    if (parts[0] === "p" && parts[1]) return await projectView(decodeURIComponent(parts[1]), parts[2], parts[3]);
    return await projectsView();
  } catch (e) { fail(e); }
}
window.addEventListener("hashchange", route);
// the agent's name goes on the button of every stage: known before the first view
window.addEventListener("DOMContentLoaded", async () => { await assistInfo(); route(); });

// After an update the page is new at once, the server only after a restart.
// A server older than this check does not answer "stale" at all.
window.addEventListener("DOMContentLoaded", async () => {
  try {
    const info = await api.get("/api/info");
    if (info.stale !== false) document.body.prepend(h("div", { class: "stale-banner", role: "alert" }, t("server_stale")));
  } catch (_) { /* the routes report their own errors */ }
});

// ----- projects --------------------------------------------------------------

// The orders of the project list; the first is the default.
const PROJECT_SORTS = ["changed", "title", "author", "created"];

// Lower case without diacritics, so that "ancetres" finds "Ancêtres".
const folded = (s) => (s || "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

// The first author's surname: "Surname, First" as written, else the last word
// (as production names its files).
function surname(author) {
  const first = (author || "").trim().split(/\s*(?:&|;| and | und |\/)\s*/)[0];
  if (first.includes(",")) return first.split(",")[0].trim();
  const words = first.split(/\s+/).filter(Boolean);
  return words.length ? words[words.length - 1] : "";
}

function sortProjects(list, by) {
  const coll = new Intl.Collator(getLang(), { sensitivity: "base", numeric: true });
  const byTitle = (a, b) => coll.compare(a.title || "", b.title || "");
  // Times carry their offset (summer and winter time differ), so compare instants.
  const when = (s) => Date.parse(s || "") || 0;
  const newest = (k) => (a, b) => (when(b[k]) - when(a[k])) || byTitle(a, b);
  const cmp = {
    changed: newest("changed"),
    created: newest("created"),
    title: byTitle,
    // Projects without an author come last.
    author: (a, b) => (!surname(a.author) - !surname(b.author)) || coll.compare(surname(a.author), surname(b.author))
      || coll.compare(a.author || "", b.author || "") || byTitle(a, b),
  }[by];
  return list.slice().sort(cmp);
}

async function projectsView() {
  setTop(null);
  const [list, settings] = await Promise.all([api.get("/api/projects"), api.get("/api/settings").catch(() => ({}))]);
  const input = h("input", { type: "file", multiple: true, accept: ".pdf,.epub,.docx,.md,.markdown,.txt,.azw3,.azw,.mobi,.json", hidden: true,
    onchange: () => input.files.length && upload([...input.files]) });
  const drop = h("div", { class: "dropzone" }, `${t("drop_pdf")} `,
    h("a", { href: "#", onclick: (e) => { e.preventDefault(); input.click(); } }, t("choose_file")), input);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files.length) upload([...e.dataTransfer.files]); };

  const row = (p) => h("a", { class: "project-row", href: `#/p/${p.id}` },
    h("div", {}, h("div", { class: "title" }, p.title),
      h("div", { class: "small muted" }, [p.author, p.year, p.source_lang && p.target_lang ? `${p.source_lang} → ${p.target_lang}` : p.source_lang].filter(Boolean).join(" · ")),
      p.work_note ? h("div", { class: "small work-note", title: p.work_note }, "✎ ", p.work_note.split("\n")[0]) : null),
    h("div", { class: "mini-stages", title: STAGES.map((s) => `${t("stage_" + s)}: ${t("status_" + shownStatus(p, s))}`).join("\n") },
      STAGES.map((s) => h("span", { class: shownStatus(p, s) }))),
  );

  // The list is sorted as the person chose (kept across visits) and filtered
  // by what is typed into the search field, on title and author.
  const box = h("div", { class: "projects" });
  let sortBy = localStorage.getItem("translatio.project_sort");
  if (!PROJECT_SORTS.includes(sortBy)) sortBy = PROJECT_SORTS[0];
  const sortSel = h("select", { "aria-label": t("sort_by"), onchange: () => {
    sortBy = sortSel.value; localStorage.setItem("translatio.project_sort", sortBy); show(); } },
    PROJECT_SORTS.map((k) => h("option", { value: k, selected: k === sortBy }, t("sort_" + k))));
  const search = h("input", { type: "search", class: "project-search", placeholder: t("search_projects"),
    "aria-label": t("search_projects"), oninput: () => show() });
  function show() {
    const words = folded(search.value).split(/\s+/).filter(Boolean);
    const hits = list.filter((p) => { const hay = folded(`${p.title} ${p.author}`); return words.every((w) => hay.includes(w)); });
    box.replaceChildren(...(hits.length ? sortProjects(hits, sortBy).map(row)
      : [h("p", { class: "empty" }, t(list.length ? "no_match" : "no_projects"))]));
  }
  show();
  const tools = list.length ? h("div", { class: "project-tools" }, search,
    h("label", { class: "small muted" }, t("sort_by"), " ", sortSel)) : null;
  main.append(h("div", { class: "page" }, h("h1", {}, t("projects")), drop,
    settings.calibre_library ? fromCalibre() : null, tools, box));

  // A project from a title of the Calibre library, by its id: the id is
  // looked up first, so the person sees which title and file it will be
  // before pressing the button.
  function fromCalibre() {
    const id = h("input", { type: "number", min: 1, class: "calibre-id", placeholder: t("calibre_id"), "aria-label": t("calibre_id"),
      onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); look(); } }, onchange: () => look() });
    const found = h("span", { class: "small muted" });
    const fmt = h("select", { hidden: true, "aria-label": t("calibre_format") });
    const make = h("button", { class: "primary", disabled: true, onclick: () => create() }, t("calibre_create"));
    let looked = null;
    async function look() {
      const n = id.value.trim();
      if (n === looked) return;
      looked = n; make.disabled = true; fmt.hidden = true; found.textContent = "";
      if (!n) return;
      try {
        const b = await api.get(`/api/calibre/${encodeURIComponent(n)}`);
        if (n !== looked) return;
        found.textContent = [b.title, b.authors].filter(Boolean).join(" · ");
        fmt.replaceChildren(...b.formats.map((f) => h("option", { value: f }, f)));
        const pref = ["MD", "MARKDOWN", "PDF", "EPUB", "DOCX", "TXT", "AZW3", "AZW", "MOBI"].find((f) => b.formats.includes(f));
        if (pref) fmt.value = pref;
        fmt.hidden = !b.formats.length;
        make.disabled = !pref;
        if (!pref) found.textContent += ` — ${t("calibre_no_format")}`;
      } catch (e) { if (n === looked) found.textContent = e.message; }
    }
    async function create() {
      make.disabled = true;
      try {
        const p = await api.post("/api/projects/calibre", { id: Number(looked), format: fmt.value || null });
        location.hash = `#/p/${p.id}/intake`;
      } catch (e) { make.disabled = false; fail(e); }
    }
    return h("div", { class: "calibre-intake" }, h("span", { class: "muted" }, t("calibre_from")), id, fmt, make, found);
  }

  // Several files are a bundle: its text, its pagination sidecar and the PDF
  // with its pages. The text is the file that is neither; a PDF alone is the original.
  async function upload(files) {
    const low = (f) => f.name.toLowerCase();
    const text = files.find((f) => !low(f).endsWith(".json") && !low(f).endsWith(".pdf"))
      || files.find((f) => low(f).endsWith(".pdf"));
    if (!text) return toast(t("drop_pdf"), true);
    const fd = new FormData();
    fd.append("file", text);
    for (const f of files) if (f !== text) fd.append("extras", f);
    fd.append("meta", "{}");
    try { const p = await api.form("/api/projects", fd); location.hash = `#/p/${p.id}/intake`; } catch (e) { fail(e); }
  }
}

// ----- one project -----------------------------------------------------------

async function projectView(id, stage, sub) {
  const p = await api.get(`/api/projects/${id}`);
  if (!stage) stage = STAGES.find((s) => p.stages[s].status === "open") || "intake";
  setTop(p, stage);
  if (stage === "intake") return intakeView(p);
  if (stage === "master" || stage === "preparation" || stage === "translation") return reviewView(p, stage, sub);
  return productionView(p);
}

function closeStageDialog(p, stage, open = { errors: 0, questions: 0, notes: 0 }, before) {
  const idx = STAGES.indexOf(stage);
  const sel = h("select", {}, STAGES.filter((s) => s !== stage).map((s) =>
    h("option", { value: s, selected: s === ((p.next && p.next[stage]) || STAGES[idx + 1]) }, t("stage_" + s))));
  modal((close) => h("div", {},
    h("h2", {}, t("close_stage_title", { stage: t("stage_" + stage) })),
    (open.errors || open.questions || open.notes) ? h("p", {}, t("close_open_items", open), " ", h("span", { class: "muted" }, t("close_anyway"))) : null,
    stage !== "master" && p.upstream > 0 ? h("p", {}, t("up_close", { n: p.upstream }), " ",
      h("a", { href: `#/p/${p.id}/master/upstream`, onclick: () => close() }, t("up_review"))) : null,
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
    inp.onchange = () => api.patch(`/api/projects/${p.id}`, { [key]: inp.value }).then((np) => { Object.assign(p, np); if (key.endsWith("_lang")) route(); else setTop(p, "intake"); }).catch(fail);
    return [h("label", {}, t(key)), inp];
  };
  const st = p.stages.intake.status;
  const cal = await api.get(`/api/projects/${p.id}/calibre`).catch(() => null);
  main.append(h("div", { class: "page" },
    h("h1", {}, t("stage_intake")),
    h("div", { class: "card" }, h("div", { class: "form" },
      h("label", {}, t("original_file")), h("div", {}, p.original.file, info && info.count ? h("span", { class: "muted" }, ` · ${info.count} ${t("pages")}`) : null),
      cal && cal.configured ? calibreRow(p, cal) : null,
      field("title"), field("author"), field("year"), field("published_in", t("published_in_hint")),
      field("source_lang", t("lang_hint")), field("target_lang", t("target_lang_hint")),
      ...(p.original.file.toLowerCase().endsWith(".pdf") ? [] : [
        ...attachRow(p, "pages_pdf", ".pdf", p.pages_pdf),
        ...attachRow(p, "pagination", ".json", p.pagination ? t("pagination_have") : null)]))),
    p.translates ? null : h("p", { class: "muted" }, t("no_translation")),
    h("div", { class: "actions" },
      st === "done"
        ? h("button", { onclick: () => api.post(`/api/projects/${p.id}/stages/intake/open`).then(route).catch(fail) }, t("reopen_stage"))
        : h("button", { class: "primary", onclick: () => closeStageDialog(p, "intake") }, t("close_stage")))));
}

// A file of the bundle given after its text: the PDF with the pages or the
// pagination sidecar.
function attachRow(p, key, accept, have) {
  const input = h("input", { type: "file", accept, hidden: true, onchange: async () => {
    if (!input.files[0]) return;
    const fd = new FormData();
    fd.append("file", input.files[0]);
    try { await api.form(`/api/projects/${p.id}/attach`, fd); route(); } catch (e) { fail(e); }
  } });
  return [h("label", {}, t(key)), h("div", {}, have || h("span", { class: "muted" }, t("attach_none")), " ",
    h("button", { class: "small", onclick: () => input.click() }, t("attach")), input,
    h("div", { class: "small muted" }, t(key + "_hint")))];
}

// The Calibre title of the source: found by file name at the upload, chosen
// here when several fit, typed in when none does.
function calibreRow(p, cal) {
  const choose = (id) => api.put(`/api/projects/${p.id}/calibre`, { id }).then(route).catch(fail);
  const label = (b) => `#${b.id} · ${b.title}${b.authors ? " — " + b.authors : ""}`;
  let body;
  if (cal.id != null) {
    body = h("div", {}, cal.book ? label(cal.book) : `#${cal.id}`, " ",
      h("button", { class: "small", onclick: () => choose(null) }, t("calibre_forget")));
  } else if (cal.candidates.length) {
    const sel = h("select", { onchange: () => sel.value && choose(+sel.value) },
      h("option", { value: "" }, t("calibre_pick")),
      cal.candidates.map((b) => h("option", { value: b.id }, label(b))));
    body = h("div", {}, sel, h("div", { class: "small muted" }, t("calibre_choose")));
  } else {
    const inp = h("input", { type: "number", min: 1, placeholder: t("calibre_id"), style: "width:9em" });
    inp.onchange = () => inp.value && choose(+inp.value);
    body = h("div", {}, inp, h("div", { class: "small muted" }, t("calibre_none")));
  }
  return [h("label", {}, t("calibre")), body];
}

// ----- stage 5: production ---------------------------------------------------

// The order on its three axes (docs/GLOSSARY.md), the files it makes, and
// the files made. Every change to the order is saved at once.
async function productionView(p) {
  const lang = getLang();
  const url = `/api/projects/${p.id}/production`;
  let state = await api.get(`${url}?lang=${lang}`);
  let failed = [];
  const page = h("div", { class: "page production" });
  main.append(page);

  const save = async (change) => {
    try { state = await api.put(`${url}/order?lang=${lang}`, change); render(); } catch (e) { fail(e); }
  };
  const checks = (key, values, labelOf, disabled = () => false, hintOf = null) =>
    h("div", { class: "checks" }, values.map((v) => {
      const box = h("input", { type: "checkbox", checked: state.order[key].includes(v), disabled: disabled(v) });
      box.onchange = () => save({ [key]: box.checked ? [...state.order[key], v] : state.order[key].filter((x) => x !== v) });
      return h("label", { class: "check" + (disabled(v) ? " muted" : "") }, box, labelOf(v),
        hintOf ? h("span", { class: "small muted" }, " · ", hintOf(v)) : null);
    }));
  const choice = (key, values, labelOf) => {
    const sel = h("select", {}, values.map((v) => h("option", { value: v, selected: state.order[key] === v }, labelOf(v))));
    sel.onchange = () => save({ [key]: sel.value });
    return sel;
  };
  const size = (n) => n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} kB`;

  function render() {
    page.innerHTML = "";
    const st = p.stages.production.status;
    page.append(h("h1", {}, t("stage_production")));
    if (!state.ready) {
      page.append(h("p", { class: "empty" }, t(state.translates === false ? "out_none_master" : "out_none")));
      return;
    }
    const o = state.order;
    const paged = (v) => v !== "reflow" && !state.has_pages;
    const textOf = (s) => t("text_of_" + s);
    const title = h("input", { value: o.title || "", style: "width:100%" });
    title.onchange = () => save({ title: title.value });
    const note = h("textarea", { rows: 4, style: "width:100%", placeholder: t("out_colophon_note_example") });
    note.value = o.colophon_note || "";
    note.onchange = () => save({ colophon_note: note.value });
    page.append(
      h("h2", {}, t("out_order")),
      h("div", { class: "card form" },
        state.translates ? null : [h("label", {}, t("out_text")), h("div", {}, t("out_text_from", { stage: textOf(state.stage), v: state.version }))],
        h("label", {}, t(state.translates ? "out_title" : "out_title_own")), h("div", {}, title, h("div", { class: "small muted" }, t("out_title_hint"))),
        h("label", {}, t("out_colophon_note")), h("div", {}, note, h("div", { class: "small muted" }, t("out_colophon_note_hint"))),
        h("label", {}, t("out_text")), h("div", {},
          checks("texts", ["reading", "study"], (v) => t("text_" + v)),
          h("div", { class: "small muted" }, state.enrichments ? t("out_enrichments", { n: state.enrichments }) : t("out_no_enrichments"))),
        h("label", {}, t("out_setting")), h("div", {},
          checks("settings", ["page_for_page", "reflow", "tablet", "parallel"], (v) => t("set_" + v), paged, (v) => t("set_" + v + "_hint")),
          state.has_pages ? null : h("div", { class: "small muted" }, t("out_needs_pdf"))),
        o.settings.includes("reflow") || o.files.includes("idml") ? [h("label", {}, t("out_marks")), h("div", {}, choice("marks", ["margin", "inline"], (v) => t("marks_" + v)))] : null,
        o.settings.includes("reflow") || o.files.includes("idml") ? [h("label", {}, t("out_paper")), h("div", {}, choice("paper", ["octavo", "a5", "a4", "letter"], (v) => t("paper_" + v)))] : null,
        h("label", {}, t("out_design")), h("div", {},
          choice("design", ["auto", "ornamented", "plain"], (v) => v === "auto"
            ? t("design_auto", { kind: t(state.essay ? "kind_essay" : "kind_book"), design: t("design_" + state.design) })
            : t("design_" + v)),
          h("div", { class: "small muted" }, t("design_hint"))),
        h("label", {}, t("out_font")), h("div", {},
          choice("font", ["auto", "garamond", "libertinus", "noto", "gentium"], (v) => v === "auto"
            ? t("font_auto", { font: t(state.design === "plain" ? "font_noto" : "font_garamond") }) : t("font_" + v))),
        o.settings.includes("parallel") && state.has_pages ? [h("label", {}, t("out_overrun")), h("div", {}, choice("overrun", ["extra", "extended"], (v) => t("overrun_" + v)))] : null,
        h("label", {}, t("out_files")), checks("files", ["md", "pdf", "epub", "docx", "idml"], (v) => t("file_" + v))),
      h("h2", {}, t("out_plan")),
      h("div", { class: "card" },
        state.plan.length
          ? h("ul", { class: "files" }, state.plan.map((it) => h("li", {}, it.name)))
          : h("p", { class: "muted" }, t("out_plan_none")),
        h("div", { class: "small muted" }, t("out_folder"), " ", h("code", {}, state.folder)),
        h("div", { class: "actions" },
          h("button", { class: "primary", disabled: !state.plan.length, onclick: make }, t("out_make")),
          h("button", { onclick: () => api.post(`${url}/reveal`).catch(fail) }, t("out_open_folder")))));
    if (failed.length) {
      page.append(h("div", { class: "card error-card" }, h("p", {}, t("out_failed", { n: failed.length })),
        h("ul", { class: "files" }, failed.map((f) => h("li", {}, f.name, h("pre", { class: "small" }, f.error))))));
    }
    if (state.made.length) {
      page.append(h("h2", {}, t("out_made")), h("div", { class: "card" }, h("ul", { class: "files" },
        state.made.slice().reverse().map((m) => h("li", {},
          m.exists ? h("a", { href: `${url}/file?name=${encodeURIComponent(m.name)}`, target: "_blank" }, m.name) : h("span", { class: "muted" }, m.name),
          h("span", { class: "small muted" }, " · ", new Date(m.made).toLocaleString(), " · ", size(m.bytes), " · ", t("out_from", { stage: textOf(m.stage), v: m.version }),
            m.exists ? "" : ` · ${t("out_missing")}`),
          m.current ? null : h("span", { class: "small warn" }, " · ", t("out_outdated", { stage: textOf(state.stage), v: state.version })))))));
    }
    page.append(h("div", { class: "actions" }, st === "done"
      ? h("button", { onclick: () => api.post(`/api/projects/${p.id}/stages/production/open`).then(route).catch(fail) }, t("reopen_stage"))
      : h("button", { onclick: () => api.post(`/api/projects/${p.id}/stages/production/close`, { next: null }).then(route).catch(fail) }, t("close_production"))));
  }

  async function make() {
    try {
      const job = await api.post(`${url}/run`, { lang });
      const done = await follow(job, t("job_production"));
      failed = (done.result && done.result.failed) || [];
      state = await api.get(`${url}?lang=${lang}`);
      render();
    } catch (e) { fail(e); }
  }

  render();
}

// ----- stages 2 and 3: master and source text --------------------------------

async function reviewView(p, stage, sub) {
  const pid = p.id;
  // What stands beside a translation comes with its text: the view is built in
  // one go, and nothing in it moves or is still missing once the text is there.
  const [data, info, beside] = await Promise.all([api.get(`/api/projects/${pid}/text/${stage}`), api.get(`/api/projects/${pid}/pages`),
    stage === "translation" ? Promise.all([api.get(`/api/projects/${pid}/translation/paragraphs`), api.get(`/api/projects/${pid}/translation/status`)])
      .catch((error) => ({ error })) : null]);
  if (data.external) toast(t("held", { n: data.external }) + ` (${t("v_external")})`);

  const pagesBox = h("div", { class: "pages" });
  const counts = h("span", { class: "stat" });
  const zoomInput = h("input", { class: "zoom-input", type: "number", min: 25, max: 400, step: 5, title: t("zoom_value"), "aria-label": t("zoom_value") });
  const coupleBox = h("input", { type: "checkbox", checked: true });
  const pagesHead = h("div", { class: "pane-head" },
    h("button", { class: "icon", title: t("pdf_hide"), "aria-label": t("pdf_hide"), onclick: () => setPdf(false) }, "⟨"),
    h("span", { class: "title", title: p.original.file }, p.original.file),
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
  const upHint = h("div", { class: "parallel-hint up-hint", hidden: true });
  const middle = h("section", { class: "pane middle" }, headBtns, upHint, edWrap);
  const tabsBar = h("div", { class: "tabs" });
  const sideBody = h("div", { class: "side-body" });
  const side = h("section", { class: "pane side" }, tabsBar, sideBody);
  // stage 4: the comparison version, a held version beside the working copy
  const cmpSplitter = h("div", { class: "cmp-splitter", title: t("cmp_splitter"), role: "separator", "aria-orientation": "vertical" });
  const cmpHead = h("div", { class: "pane-head" });
  const cmpHint = h("div", { class: "parallel-hint cmp-hint", hidden: true });
  const cmpBox = h("div", { class: "cmp-box" });
  const cmp = h("section", { class: "pane cmp" }, cmpHead, cmpHint, cmpBox);
  const cmpTexts = new Map(), cmpKey = `compare.${pid}`;
  const vName = (n) => `v${String(n).padStart(3, "0")}`;
  const cmpSel = h("select", { class: "cmp-select", title: t("cmp_choose"), "aria-label": t("cmp_choose"), onchange: () => cmpLoad(+cmpSel.value) });
  const cmpBtn = h("button", { class: "cmp-btn", title: t("cmp_show_title"), onclick: () => setCmp(!cmpOn) }, t("cmp_show"));
  cmpHead.append(h("span", { class: "cmp-label" }, t("cmp_title")), cmpSel,
    h("button", { class: "icon", title: t("cmp_hide"), "aria-label": t("cmp_hide"), onclick: () => setCmp(false) }, "×"));
  const grid = h("div", { class: "review" }, left, splitter, middle, cmpSplitter, cmp, side);
  main.append(grid);

  // the layout: the PDF can be hidden, the divider dragged, the side panel folded
  const pref = (k, d) => { const v = localStorage.getItem("translatio." + k); return v === null ? d : JSON.parse(v); };
  const keep = (k, v) => localStorage.setItem("translatio." + k, JSON.stringify(v));
  let resync = () => {};   // set once the editor stands
  let cmpOn = false;       // the comparison version shown: the side panel folds for it, without that being kept
  function setPdf(on) { grid.classList.toggle("pdf-hidden", !on); keep("pdf", on); if (on) requestAnimationFrame(() => { sizePages(); resync(); }); }
  function setSide(on, store = !cmpOn) { grid.classList.toggle("side-hidden", !on); if (store) keep("side", on); }
  // with the comparison version there are three columns, and the left one keeps its own width
  const leftKey = () => (cmpOn ? "leftWidth3" : "leftWidth");
  const leftDefault = () => (cmpOn ? 0.3 : 0.44);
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
      keep(leftKey(), setLeftWidth((e.clientX - box.left) / box.width));
      resync();
    };
    splitter.addEventListener("pointermove", move); splitter.addEventListener("pointerup", up);
  });
  splitter.addEventListener("dblclick", () => { keep(leftKey(), setLeftWidth(leftDefault())); });
  function setCmpWidth(frac) {
    frac = Math.min(0.6, Math.max(0.15, frac));
    grid.style.setProperty("--cmp-w", `${(frac * 100).toFixed(2)}%`);
    return frac;
  }
  setCmpWidth(pref("cmpWidth", 0.3));
  cmpSplitter.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    cmpSplitter.setPointerCapture(ev.pointerId);
    grid.classList.add("dragging");
    const box = grid.getBoundingClientRect(), right = cmp.getBoundingClientRect().right;
    const at = (e) => (right - e.clientX) / box.width;
    const move = (e) => setCmpWidth(at(e));
    const up = (e) => {
      cmpSplitter.releasePointerCapture(ev.pointerId);
      cmpSplitter.removeEventListener("pointermove", move); cmpSplitter.removeEventListener("pointerup", up);
      grid.classList.remove("dragging");
      keep("cmpWidth", setCmpWidth(at(e)));
      resync(); cmpFollow();
    };
    cmpSplitter.addEventListener("pointermove", move); cmpSplitter.addEventListener("pointerup", up);
  });
  cmpSplitter.addEventListener("dblclick", () => { keep("cmpWidth", setCmpWidth(0.3)); });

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
  const noPages = !info.count;            // EPUB, DOCX, text: no page images
  const readSource = noPages;             // the first round reads the file instead of running Scriptor
  if (noPages) grid.classList.add("no-pages");
  setPdf(pref("pdf", true)); setSide(pref("side", true));
  sizePages();
  centre();
  const ro = new ResizeObserver(() => centre()); ro.observe(pagesBox);

  // no text yet: the first Scriptor run, or the source text made from the master
  if (!data.versions.length) {
    edWrap.append(stage === "master"
      ? h("div", { class: "placeholder" }, h("p", {}, t(readSource ? "first_read" : "first_run", { file: p.original.file })),
          h("button", { class: "primary", onclick: runScriptor }, t(readSource ? "read_source" : "run_scriptor")))
      : stage === "preparation"
      ? h("div", { class: "placeholder" }, h("p", {}, t("first_source")),
          h("p", { class: "small" }, t("first_source_body")),
          h("button", { class: "primary", onclick: makeSource }, t("make_source")))
      : await translationStart());
    grid.classList.add("no-side");
    cleanup = () => { io.disconnect(); ro.disconnect(); };
    return;
  }

  // the editor
  let sha = data.sha, findings = data.findings, notes = data.notes, versions = data.versions, bookmarks = data.bookmarks || [];
  let layout = [], dirty = false, saving = null, saveTimer = null, layoutTimer = null;
  // the text the server holds (its hash is sha), and the text of a save under way with its hash
  let savedText = data.text, sendingText = null, sendingSha = null;
  const ed = createEditor(edWrap, {
    doc: data.text, say: t,
    onChange: () => {
      dirty = true; status.textContent = t("unsaved"); clearTimeout(saveTimer); saveTimer = setTimeout(save, 1200);
      if (parallel || cmpOn) { clearTimeout(spanTimer); spanTimer = setTimeout(refreshSpans, 400); }
    },
    onBubble: (id) => {
      if (grid.classList.contains("side-hidden")) setSide(true);   // a folded panel opens to show what was clicked
      showTab(notes.some((x) => x.id === id) ? "notes" : bookmarks.some((x) => x.id === id) ? "bookmarks" : "findings", id);
    },
    onScroll: () => { syncFrom("editor"); cmpFollow(); lastSoon(); },
    onSelect: () => lastSoon(),
    onNote: () => addNote(),
    onBookmark: () => addBookmark(),
  });

  // Where one stopped: the top of the view and the cursor, kept in the project
  // two seconds after the last move and when the view or the tab is left.
  // Offsets count in the saved text; while a change waits, the position waits too.
  let lastTimer = null, lastSent = null;
  function lastNow(leaving = false) {
    clearTimeout(lastTimer);
    if (!leaving && (dirty || saving)) { lastTimer = setTimeout(lastNow, 2000); return; }
    const body = { pos: ed.topPos(), cursor: ed.selection().from };
    const key = `${body.pos}:${body.cursor}`;
    if (key === lastSent) return;
    lastSent = key;
    const url = `/api/projects/${pid}/text/${stage}/last`;
    // a closing tab only lets a request go that was asked to outlive it
    if (leaving) fetch(url, { method: "PUT", keepalive: true, body: JSON.stringify(body),
      headers: { "X-Translatio": "1", "Content-Type": "application/json" } }).catch(() => {});
    else api.put(url, body).catch(() => { lastSent = null; });
  }
  const lastSoon = () => { clearTimeout(lastTimer); lastTimer = setTimeout(lastNow, 2000); };
  const onHide = () => { if (document.visibilityState === "hidden") { saveLeaving(); lastNow(true); } };
  const onPageHide = () => { saveLeaving(); lastNow(true); };
  document.addEventListener("visibilitychange", onHide);
  window.addEventListener("pagehide", onPageHide);
  status.textContent = t("edit_hint_short");

  // The type of the text: size, leading, the gap between paragraphs and the
  // measure, so that paragraphs run about as high as in the original. Kept per
  // book, since every book is set differently.
  const TYPE0 = { fs: 15, lh: 1.6, gap: 1, indent: 0, w: null, spell: false };
  const typeKey = `type.${pid}`;
  let type = { ...TYPE0, ...pref(typeKey, {}) };
  const edge = h("div", { class: "text-edge", title: t("type_edge"), role: "separator", "aria-orientation": "vertical" });
  edWrap.append(edge);
  function placeEdge() {
    const c = ed.view.contentDOM.getBoundingClientRect(), w = edWrap.getBoundingClientRect();
    edge.style.left = `${Math.round(c.right - w.left)}px`;
  }
  function applyType(store = true) {
    grid.style.setProperty("--ed-fs", `${type.fs}px`);
    grid.style.setProperty("--ed-lh", String(type.lh));
    grid.style.setProperty("--ed-gap", String(type.gap));
    grid.style.setProperty("--ed-indent", `${type.indent}em`);
    grid.style.setProperty("--ed-w", type.w ? `${type.w}px` : "46em");
    if (store) keep(typeKey, type);
    ed.setSpell(type.spell, stage === "translation" ? p.target_lang : p.source_lang);
    ed.view.requestMeasure();
    requestAnimationFrame(placeEdge);
    if (typeBox) syncTypeBox();
  }
  edge.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    edge.setPointerCapture(ev.pointerId);
    grid.classList.add("dragging");
    const left0 = ed.view.contentDOM.getBoundingClientRect().left;
    const move = (e) => { type.w = Math.max(240, Math.round(e.clientX - left0)); applyType(false); };
    const up = (e) => {
      edge.releasePointerCapture(ev.pointerId);
      edge.removeEventListener("pointermove", move); edge.removeEventListener("pointerup", up);
      grid.classList.remove("dragging");
      move(e); applyType(); resync();
    };
    edge.addEventListener("pointermove", move); edge.addEventListener("pointerup", up);
  });
  edge.addEventListener("dblclick", () => { type.w = null; applyType(); resync(); });
  const edRo = new ResizeObserver(() => placeEdge());
  edRo.observe(edWrap);

  let typeBox = null;
  const typeIn = {};
  const num = (k, min, max, step) => (typeIn[k] = h("input", { type: "number", min, max, step,
    oninput: (e) => {
      const v = parseFloat(e.target.value);
      if (!isFinite(v) || v < min || v > max) return;
      type[k] = v;
      // no gap and no indent would run the paragraphs together: the usual indent of a book
      if (k === "gap" && v === 0 && !type.indent) type.indent = 1;
      applyType();
    } }));
  const typeW = h("span", { class: "muted" });
  const spellBox = h("input", { type: "checkbox", onchange: () => { type.spell = spellBox.checked; applyType(); } });
  function syncTypeBox() {
    for (const k of ["fs", "lh", "gap", "indent"]) if (document.activeElement !== typeIn[k]) typeIn[k].value = type[k];
    typeW.textContent = type.w ? `${type.w} px` : t("type_w_auto");
    spellBox.checked = !!type.spell;
  }
  typeBox = h("div", { class: "type-box", hidden: true },
    h("label", {}, t("type_fs")), num("fs", 10, 28, 0.5),
    h("label", {}, t("type_lh")), num("lh", 1, 2.6, 0.05),
    h("label", {}, t("type_gap")), num("gap", 0, 1, 0.05),
    h("label", {}, t("type_indent")), num("indent", 0, 4, 0.25),
    h("label", {}, t("type_w")), typeW,
    h("div", { class: "small muted hint" }, t("type_w_hint")),
    h("label", { class: "check spell", title: t("type_spell_hint") }, spellBox, " ", t("type_spell")),
    h("div", { class: "small muted hint" }, t("type_spell_hint")),
    h("div", { class: "actions" }, h("button", { class: "small", onclick: () => { type = { ...TYPE0 }; applyType(); resync(); } }, t("type_reset"))));
  const typeBtn = h("button", { class: "type-btn", title: t("type_title"), "aria-label": t("type_title"),
    onclick: (e) => { e.stopPropagation(); typeBox.hidden = !typeBox.hidden; } }, "Aa");
  const typeWrap = h("span", { class: "type-wrap" }, typeBtn, typeBox);
  // the notes below the paragraphs that refer to them, their definitions dimmed
  const notesBtn = h("button", { class: "notes-btn", title: t("notes_inline_title"), "aria-pressed": "false",
    onclick: () => setNotesInline(!notesBtn.classList.contains("on")) }, t("notes_inline"));
  function setNotesInline(on) {
    notesBtn.classList.toggle("on", on); notesBtn.setAttribute("aria-pressed", String(on));
    ed.setNotesInline(on); keep("notesInline", on);
  }
  if (pref("notesInline", false)) setNotesInline(true);
  typeBox.addEventListener("click", (e) => e.stopPropagation());
  const closeType = () => { typeBox.hidden = true; };
  document.addEventListener("click", closeType);
  applyType(false);

  function pageLabelAt(text, pos) {
    const re = /\[p\. ([^\]\n]+)\]/g; let m, lab = null;
    while ((m = re.exec(text)) && m.index <= pos) lab = m[1];
    return lab;
  }
  function items() {
    const its = findings.map((f) => ({ id: f.id, from: f.start, to: Math.min(f.end, ed.view.state.doc.length), kind: f.level,
      text: finding(f), label: f.level === "error" ? "!" : "i" }));
    for (const n of notes) if (n.span && n.status === "open")
      its.push({ id: n.id, from: n.span[0], to: n.span[1], kind: n.kind, text: n.text + (n.answer ? ` — ${n.answer}` : ""), label: t(n.kind === "question" ? "question_from" : "note_title", { who: n.author || "" }) });
    for (const b of bookmarks)
      its.push({ id: b.id, from: b.pos, to: b.pos, kind: "bookmark", text: b.label || b.anchor.quote || "", label: t("bookmark") });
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
    sending(text);
    saving = settled(text, api.put(`/api/projects/${pid}/text/${stage}`, { text, sha }));
    await saving;
  }
  function sending(text) {
    sendingText = text; sendingSha = null;
    hashOf(text).then((x) => { if (sendingText === text) sendingSha = x; });
  }
  function settled(text, req) {
    const p = req.then((r) => {
      sha = r.sha; savedText = text;
      if (ed.text() === text) { findings = r.findings; notes = r.notes; bookmarks = r.bookmarks || bookmarks; ed.setItems(items()); renderTab(); refreshCounts(r.counts); }
      status.textContent = dirty ? t("unsaved") : t("all_saved");
      clearTimeout(layoutTimer); layoutTimer = setTimeout(loadLayout, 2500);
    }).catch(async (e) => {
      // Refused because the text changed meanwhile: the server held what was typed as a version.
      if (e.status === 409) {
        const n = e.data && e.data.rescued;
        toast(n ? t("conflict_held", { n }) : t("conflict_reloaded"), true, 15000);
        if (saving === p) saving = null;      // over: what is typed from here on is another save's
        await reload();
      } else { dirty = true; fail(e); }
    }).finally(() => { if (saving === p) { saving = null; sendingText = null; } });
    return p;
  }
  // A tab being closed lets only a request go that was asked to outlive it, and
  // such a request carries at most 64 KB: what goes is the change since the
  // text the server holds (or a save under way brings), not the whole text.
  // Where the page lives on (only hidden) and the change does not fit, the
  // whole text follows as an ordinary save.
  function saveLeaving() {
    clearTimeout(saveTimer);
    if (!dirty) return;
    const base = saving ? { text: sendingText, sha: sendingSha } : { text: savedText, sha };
    if (base.text == null || !base.sha) { save(); return; }
    const text = ed.text();
    const body = JSON.stringify({ sha: base.sha, ...changeOf(base.text, text) });
    if (body.length > 60000) { save(); return; }
    dirty = false; status.textContent = t("saving");
    const change = () => fetch(`/api/projects/${pid}/text/${stage}/change`, { method: "PUT", keepalive: true, body,
      headers: { "X-Translatio": "1", "Content-Type": "application/json" } }).then((r) => (r.ok ? r.json() : Promise.reject(r)))
      .catch(() => api.put(`/api/projects/${pid}/text/${stage}`, { text, sha: base.sha }));
    const before = saving;
    sending(text);
    saving = settled(text, before ? before.then(change, change) : change());
  }
  async function flush() { clearTimeout(saveTimer); await save(); if (saving) await saving; }
  // Takes in what the server holds. What was typed and is not saved yet stays,
  // and its save follows: the server's text replaces it only if it is another
  // than the one typed into, and then the refused save holds it as a version.
  async function reload() {
    let d, held;
    do { held = sha; d = await api.get(`/api/projects/${pid}/text/${stage}`); } while (sha !== held);   // saved meanwhile: ask again
    const ahead = (dirty || saving) && (d.sha === sha || (saving && d.text === sendingText));
    if (dirty && !saving && !ahead) return save();
    sha = d.sha; savedText = d.text;
    findings = d.findings; notes = d.notes; versions = d.versions; bookmarks = d.bookmarks || [];
    cmpOptions();
    if (!ahead) {
      if (d.text !== ed.text()) ed.setDoc(d.text);
      dirty = false; status.textContent = t("all_saved");
    }
    if (d.text === ed.text()) ed.setItems(items());      // else the places are another text's; the save brings them
    renderTab(); refreshCounts(d.counts); loadLayout();
    if (d.external) toast(t("held", { n: d.external }) + ` (${t("v_external")})`);
  }
  // A page mark set by hand -- a blank page, the flaps -- taken into the
  // pagination: the setting then counts it as a page, the page view finds it.
  async function adoptLabel(label) {
    try {
      await flush();
      const r = await api.post(`/api/projects/${pid}/pagination`, { label });
      toast(t("adopted_label", { label, pos: r.pos }));
      await reload();
    } catch (e) { fail(e); }
  }
  const onFocus = () => { if (!dirty && !saving) reload().catch(fail); };
  window.addEventListener("focus", onFocus);

  // coupled scrolling: against the page images (by the paragraphs' place on
  // the page) or, in stage 4, against the source text paragraph by paragraph
  async function loadLayout() { try { layout = await api.get(`/api/projects/${pid}/layout?stage=${stage}`); } catch (e) { layout = []; } }
  const firstLayout = loadLayout();
  // back to where one stopped last time; the pages follow once their layout is known
  if (data.last) {
    requestAnimationFrame(() => {
      ed.goTo(data.last.pos, data.last.cursor ?? data.last.pos);
      lastSent = `${ed.topPos()}:${ed.selection().from}`;
      firstLayout.then(() => requestAnimationFrame(() => resync()));
    });
  }
  let parallelOn = false, parallelLayout = [], curPar = null;
  let lockUntil = 0, lockBy = "";
  // the working copy's paragraphs of text, and those of the comparison version
  let ownSp = [], cmpPars = [], cmpEls = [], cmpN = null, cmpPairs = [], cmpOf = [], cmpCurEl = null;
  let cmpLockUntil = 0, cmpLockBy = "";
  const lay = () => (parallelOn ? parallelLayout : layout);
  const leftBox = () => (parallelOn ? parallelBox : pagesBox);
  const leftY = (par) => { if (par.el) return par.el.offsetTop; const f = figs[par.pos - 1]; return f ? f.offsetTop + par.y * f.offsetHeight : 0; };
  const edH = (off) => ed.view.lineBlockAt(Math.min(off, ed.view.state.doc.length)).top;
  function parIndex(L, pred) { let lo = 0, hi = L.length - 1, k = -1; while (lo <= hi) { const m = (lo + hi) >> 1; if (pred(L[m])) { k = m; lo = m + 1; } else hi = m - 1; } return k; }
  function showAt(a, y) {
    if (parallelOn) {
      if (curPar !== a.el) { if (curPar) curPar.classList.remove("cur"); curPar = a.el; curPar.classList.add("cur"); }
      document.getElementById("page-ind").textContent = a.page ? t("page_short", { page: a.page }) : "";
    } else {
      marker.style.top = `${y - 4}px`;
      document.getElementById("page-ind").textContent = labelOf(a.pos) ? t("page_short", { page: labelOf(a.pos) }) : "";
    }
  }
  function syncFrom(src) {
    const L = lay(), box = leftBox();
    if (!L.length || grid.classList.contains("pdf-hidden")) return;
    const now = performance.now();
    if (now < lockUntil && lockBy !== src) return;
    const sv = ed.view.scrollDOM, rE = sv.clientHeight * 0.3, rL = box.clientHeight * 0.3;
    if (src === "editor") {
      const hRef = sv.getBoundingClientRect().top + rE - ed.view.documentTop;
      const pos = ed.view.lineBlockAtHeight(hRef).from;
      const k = Math.max(0, parIndex(L, (x) => x.offset <= pos)), a = L[k], b = L[k + 1];
      const e0 = edH(a.offset), e1 = b ? edH(b.offset) : e0 + 60;
      const fr = Math.min(1, Math.max(0, (hRef - e0) / Math.max(1, e1 - e0)));
      const l0 = leftY(a), l1 = b ? leftY(b) : l0 + 40, y = l0 + fr * (l1 - l0);
      showAt(a, y);
      if (!coupleBox.checked) return;
      lockBy = "editor"; lockUntil = now + 150;
      box.scrollTop = y - rL;
    } else {
      const yRef = box.scrollTop + rL;
      const k = Math.max(0, parIndex(L, (x) => leftY(x) <= yRef)), a = L[k], b = L[k + 1];
      const l0 = leftY(a), l1 = b ? leftY(b) : l0 + 40;
      const fr = Math.min(1, Math.max(0, (yRef - l0) / Math.max(1, l1 - l0)));
      showAt(a, l0 + fr * (l1 - l0));
      if (!coupleBox.checked) return;
      const e0 = edH(a.offset), e1 = b ? edH(b.offset) : e0 + 60, hT = e0 + fr * (e1 - e0);
      lockBy = "pages"; lockUntil = now + 150;
      sv.scrollTop += (ed.view.documentTop + hT) - (sv.getBoundingClientRect().top + rE);
    }
  }
  pagesBox.addEventListener("scroll", () => syncFrom("pages"), { passive: true });
  resync = () => syncFrom("editor");

  // stage 4: the parallel view, the source text beside the translation, and what can
  // be done to one paragraph: copy it out, paste a version in, translate anew
  const parallelBox = h("div", { class: "parallel", hidden: true });
  const parallelHint = h("div", { class: "parallel-hint", hidden: true });
  let parallel = null, parallelEls = [], spans = [], spanTimer = null, parAligned = false, parCount = null;
  if (stage === "translation") {
    left.append(parallelHint, parallelBox);
    parallelBox.addEventListener("scroll", () => syncFrom("pages"), { passive: true });
    const segBtns = {};
    const seg = h("span", { class: "seg" },
      segBtns.text = h("button", { title: t("parallel_source_title"), onclick: () => setLeftMode("text") }, t("parallel_source")),
      segBtns.pdf = h("button", { title: t("parallel_pdf_title"), onclick: () => setLeftMode("pdf") }, "PDF"));
    pagesHead.insertBefore(seg, pagesHead.children[1]);
    if (noPages) seg.hidden = true;
    var setLeftMode = (m) => {
      parallelOn = m === "text" && !!parallel; keep("leftMode", m);
      left.classList.toggle("text-mode", parallelOn);
      pagesBox.hidden = parallelOn; parallelBox.hidden = !parallelOn;
      segBtns.text.classList.toggle("on", parallelOn); segBtns.pdf.classList.toggle("on", !parallelOn);
      requestAnimationFrame(() => { if (!parallelOn) sizePages(); resync(); });
    };
    try {
      if (beside.error) throw beside.error;
      const [ps, st] = beside;
      parallel = ps;
      parallelEls = parallel.paragraphs.map((x, i) => {
        const acts = x.marks_only ? null : h("span", { class: "parallel-acts" },
          h("button", { class: "icon edit", title: t("parallel_edit"), "aria-label": t("parallel_edit"), onclick: (e) => { e.stopPropagation(); editSource(i); } }, "✎"),
          h("button", { class: "icon", title: t("parallel_copy"), "aria-label": t("parallel_copy"), onclick: (e) => { e.stopPropagation(); copyPar(i); } }, "⧉"),
          h("button", { class: "icon", title: t("parallel_paste"), "aria-label": t("parallel_paste"), onclick: (e) => { e.stopPropagation(); pasteDialog(i); } }, "⇲"),
          h("button", { class: "icon", title: t("parallel_redo"), "aria-label": t("parallel_redo"), onclick: (e) => { e.stopPropagation(); redoDialog(i); } }, "↻"));
        const el = h("div", { class: `parallel-par ${x.marks_only ? "marks-only" : ""} ${x.status === "failed" ? "failed" : ""}`, "data-i": i,
          onclick: () => { const sp = spans[i]; if (sp && parAligned && !parallelEls[i].classList.contains("editing")) ed.reveal(sp.from, sp.to); },
          ondblclick: (e) => { if (!x.marks_only && !e.target.closest("textarea, button")) editSource(i); } },
          h("div", { class: "parallel-text", html: mdHtml(x.src) }), acts);
        parallelBox.append(el);
        return el;
      });
      if (st.run && st.run.outdated) parallelHint.append(h("div", {}, t("parallel_outdated", { n: st.run.changed })),
        h("button", { class: "small", onclick: translateDialog }, t("parallel_outdated_go")));
      refreshSpans();
      setLeftMode(noPages ? "text" : pref("leftMode", "text"));
      if (noPages) grid.classList.remove("no-pages");   // the parallel view takes the left pane
    } catch (e) { fail(e); }
  }
  function refreshSpans() {
    const text = ed.text();
    // Only paragraphs of text are paired. A line that is nothing but marks
    // (a page mark set by hand, a region) may be added, moved or dropped on
    // either side without putting the paragraphs out of step.
    ownSp = parSpans(text).filter((sp) => !MARKS_ONLY.test(text.slice(sp.from, sp.to)));
    cmpMark(text);
    if (!parallel) return;
    const own = ownSp;
    const wanted = parallel.paragraphs.map((x, i) => i).filter((i) => !MARKS_ONLY.test(parallel.paragraphs[i].src));
    parCount = { now: own.length, source: wanted.length };
    parAligned = own.length === wanted.length;
    spans = [];
    wanted.forEach((i, k) => { if (k < own.length) spans[i] = own[k]; });
    parallelBox.classList.toggle("locked", !parAligned);
    parallelHint.querySelector(".count")?.remove();
    if (!parAligned) parallelHint.prepend(h("div", { class: "count" }, t("parallel_count", parCount), " ",
      h("button", { class: "small", onclick: structDialog }, t("struct_check"))));
    parallelHint.hidden = !parallelHint.childNodes.length;
    parallelLayout = [];
    parallelEls.forEach((el, i) => { if (spans[i]) parallelLayout.push({ offset: spans[i].from, el, page: pageLabelAt(text, spans[i].from) }); });
  }
  const parOk = () => { refreshSpans(); if (!parAligned) { toast(t("parallel_count", parCount), true); return false; } return true; };
  function putPar(i, text) {
    if (!parOk()) return;
    const sp = spans[i];
    ed.replace(sp.from, sp.to, text.trim());
    refreshSpans();
    ed.reveal(sp.from, sp.from + text.trim().length);
    toast(t("parallel_applied", { n: i + 1 }));
  }
  // Verses, a note of several paragraphs: joined or split in the translation by
  // line breaks, and the same taken into the source text, so that the two pair
  // again and the master is offered the change.
  async function structDialog() {
    let r;
    try { await flush(); r = await api.get(`/api/projects/${pid}/translation/structure`); } catch (e) { return fail(e); }
    if (!r.changes.length && !r.unclear.length) return toast(t("struct_none"));
    const checks = new Map();
    const side = (title, texts) => h("div", {}, h("div", { class: "small muted" }, title),
      ...texts.map((x) => h("div", { class: "parallel-src small" }, x)));
    modal((close) => {
      const list = h("div", { class: "hunks" });
      for (const c of r.changes) {
        const cb = h("input", { type: "checkbox", checked: true });
        checks.set(c.id, cb);
        list.append(h("label", { class: "hunk" }, cb, h("div", {},
          h("div", { class: "where" }, t(c.kind === "join" ? "struct_join" : "struct_split", { at: c.at, n: c.kind === "join" ? c.src.length : c.tr.length })),
          h("div", { class: "struct-cmp" }, side(t("parallel_source"), c.src), side(t("stage_translation"), c.tr)))));
      }
      const go = (n) => { close(); const el = parallelEls[n - 1]; if (el) el.scrollIntoView({ block: "center" }); };
      const settle = async (ids) => {
        try {
          const out = await api.post(`/api/projects/${pid}/translation/structure`, { sig: r.sig, accept: ids });
          close();
          if (out.version) { toast(t("struct_taken", { n: out.joined + out.split })); route(); }
        } catch (e) { fail(e); }
      };
      return h("div", { class: "wide-modal" }, h("h2", {}, t("struct_title")),
        h("p", { class: "muted small" }, t("struct_info", { source: r.source, translation: r.translation })),
        r.changes.length ? list : null,
        r.unclear.length ? h("div", { class: "struct-unclear small" }, h("span", {}, t("struct_unclear")),
          ...r.unclear.map((n) => h("button", { class: "ghost small", onclick: () => go(n) }, String(n)))) : null,
        h("div", { class: "actions" },
          r.changes.length ? h("button", { class: "primary", onclick: () => settle([...checks].filter(([, c]) => c.checked).map(([id]) => id)) }, t("accept_selected")) : null,
          h("button", { class: "ghost", onclick: close }, t("close"))));
    });
  }

  // A slip of the source text, seen while translating, corrected where it is
  // seen: into the source text, and from there offered for the master.
  function editSource(i) {
    const el = parallelEls[i];
    if (el.classList.contains("editing")) return;
    const body = el.querySelector(".parallel-text");
    const ta = h("textarea", { class: "parallel-edit", spellcheck: "false" });
    ta.value = parallel.paragraphs[i].src;
    const fit = () => { ta.style.height = "auto"; ta.style.height = ta.scrollHeight + 2 + "px"; };
    const done = () => { el.classList.remove("editing"); body.innerHTML = mdHtml(parallel.paragraphs[i].src); };
    const save = async () => {
      if (/\n[ \t]*\n/.test(ta.value.trim())) return toast(t("parallel_src_blank"), true);
      try {
        const r = await api.post(`/api/projects/${pid}/translation/paragraphs/${i}/source`, { text: ta.value });
        parallel.paragraphs[i] = { ...parallel.paragraphs[i], src: r.src, plain: r.plain };
        done();
        if (r.version) toast(t("parallel_src_saved", { n: i + 1 }));
        if (r.upstream !== p.upstream) { p.upstream = r.upstream; setTop(p, stage); }
      } catch (e) { fail(e); }
    };
    ta.addEventListener("input", fit);
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); done(); }
      else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
    });
    ta.addEventListener("click", (e) => e.stopPropagation());
    el.classList.add("editing");
    body.innerHTML = "";
    body.append(ta, h("div", { class: "parallel-edit-row" },
      h("button", { class: "primary small", onclick: (e) => { e.stopPropagation(); save(); } }, t("save")),
      h("button", { class: "ghost small", onclick: (e) => { e.stopPropagation(); done(); } }, t("cancel")),
      h("span", { class: "small muted" }, t("parallel_src_hint"))));
    requestAnimationFrame(() => { fit(); ta.focus(); });
  }
  async function copyPar(i) {
    const txt = parallel.paragraphs[i].plain;
    try { await navigator.clipboard.writeText(txt); }
    catch (_) { const ta = h("textarea", {}, txt); document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
    toast(t("parallel_copied", { n: i + 1 }));
  }
  function issueList(found) {
    return found && found.length ? h("ul", { class: "small issues" }, found.map((f) => h("li", {}, finding(f)))) : null;
  }
  function pasteDialog(i) {
    if (!parOk()) return;
    const ta = h("textarea", { rows: 7, placeholder: t("paste_here") });
    const info = h("div", { class: "small" });
    let checked = null;
    const setMarks = async () => {
      const r = await api.post(`/api/projects/${pid}/translation/paragraphs/${i}/paste`, { text: ta.value });
      ta.value = r.text; checked = r.text;
      info.innerHTML = "";
      info.append(r.placed ? h("div", { class: "muted" }, t("paste_placed", { n: r.placed })) : null, issueList(r.issues));
    };
    modal((close) => h("div", { class: "wide-modal" }, h("h2", {}, t("paste_title", { n: i + 1 })),
      h("p", { class: "muted small" }, t("paste_body")),
      h("div", { class: "parallel-src small" }, parallel.paragraphs[i].plain),
      ta, info,
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: async () => {
          try { if (!ta.value.trim()) return; if (ta.value !== checked) await setMarks(); putPar(i, ta.value); close(); } catch (e) { fail(e); }
        } }, t("take")),
        h("button", { onclick: () => setMarks().catch(fail) }, t("paste_marks")),
        navigator.clipboard && navigator.clipboard.readText ? h("button", { class: "ghost", onclick: async () => {
          try { ta.value = await navigator.clipboard.readText(); } catch (e) { fail(e); } } }, t("paste_from_clip")) : null,
        h("button", { class: "ghost", onclick: close }, t("cancel")))));
  }
  async function redoDialog(i) {
    if (!parOk()) return;
    let s;
    try { s = await api.get("/api/settings"); } catch (e) { return fail(e); }
    const current = ed.text().slice(spans[i].from, spans[i].to);
    const note = h("textarea", { rows: 2, placeholder: t("redo_note") });
    const prov = h("select", {}, ["gemini", "anthropic", "openai", "deepl"].map((v) =>
      h("option", { value: v, selected: s.tasks.translation.provider === v }, PROVIDER_NAMES[v] + (s.providers[v].has_key || v === "openai" ? "" : ` (${t("no_key")})`))));
    const model = h("input", { value: s.tasks.translation.model });
    const deeplHint = h("p", { class: "small muted" }, t("redo_deepl"));
    // DeepL takes no remark and has no models to choose from
    const fit = () => { const d = prov.value === "deepl"; note.hidden = d; model.hidden = d; deeplHint.hidden = !d; };
    const est = h("p", { class: "small muted" });
    const result = h("div", {});
    const body = () => ({ note: note.value, current, provider: prov.value, model: model.value.trim() });
    let estTimer = null;
    const estimate = () => { clearTimeout(estTimer); estTimer = setTimeout(async () => {
      try { const e = await api.post(`/api/projects/${pid}/translation/paragraphs/${i}/estimate`, body());
        est.textContent = e.provider === "deepl" ? t("redo_est_deepl", { chars: fmt(e.chars) })
          : t("redo_est", { model: e.model, provider: PROVIDER_NAMES[e.provider] || e.provider, tin: fmt(e.tokens_in), tout: fmt(e.tokens_out) })
            + (e.cost_usd != null ? " " + t("estimate_cost", { cost: e.cost_usd }) : "");
      } catch (e) { est.textContent = e.message; } }, 250); };
    note.addEventListener("input", estimate); prov.addEventListener("change", () => { fit(); estimate(); }); model.addEventListener("input", estimate);
    fit(); estimate();
    let goBtn;
    const go = async () => {
      goBtn.disabled = true; goBtn.textContent = t("redo_running");
      try {
        const r = await api.post(`/api/projects/${pid}/translation/paragraphs/${i}/translate`, body());
        const out = h("textarea", { rows: 7 }); out.value = r.text;
        result.innerHTML = "";
        result.append(h("div", { class: "redo-cmp" },
          h("div", {}, h("div", { class: "small muted" }, t("parallel_now")), h("div", { class: "parallel-src small" }, current)),
          h("div", {}, h("div", { class: "small muted" }, `${t("parallel_new")} · ${r.model}`), out)),
          r.placed ? h("p", { class: "small muted" }, t("paste_placed", { n: r.placed })) : null,
          issueList(r.issues),
          h("div", { class: "actions" }, h("button", { class: "primary", onclick: () => { putPar(i, out.value); closeIt(); } }, t("take"))));
      } catch (e) { fail(e); }
      goBtn.disabled = false; goBtn.textContent = result.childNodes.length ? t("redo_again") : t("redo_go");
    };
    let closeIt;
    modal((close) => { closeIt = close; return h("div", { class: "wide-modal" }, h("h2", {}, t("redo_title", { n: i + 1 })),
      h("div", { class: "parallel-src small" }, parallel.paragraphs[i].plain),
      note, h("div", { class: "row redo-model" }, prov, model), deeplHint, est,
      h("div", { class: "actions" }, goBtn = h("button", { class: "primary", onclick: go }, t("redo_go")),
        h("button", { class: "ghost", onclick: close }, t("close"))),
      result); });
  }

  // stage 4: the comparison version, a held version beside the working copy,
  // for reading. Its paragraphs are paired with the working copy's by the
  // marks they share (pairParagraphs); a paired one scrolls along, and where
  // the pair is firm and differs, it can be taken over.
  function cmpOptions() {
    if (stage !== "translation") return;
    cmpSel.innerHTML = "";
    for (const v of versions.slice().reverse()) cmpSel.append(h("option", { value: v.n, selected: v.n === cmpN },
      [vName(v.n), v.created.slice(0, 16).replace("T", " "), t("v_" + v.author) + (v.model ? ` (${v.model})` : ""), v.label].filter(Boolean).join(" · ")));
  }
  async function cmpLoad(n) {
    if (!versions.some((v) => v.n === n)) n = versions.length ? versions[versions.length - 1].n : null;
    if (n == null) return;
    cmpN = n; cmpSel.value = String(n); keep(cmpKey, { on: cmpOn, n });
    let text = cmpTexts.get(n);
    if (text == null) {
      try { text = (await api.get(`/api/projects/${pid}/text/${stage}/versions/${n}`)).text; } catch (e) { return fail(e); }
      cmpTexts.set(n, text);     // a held version never changes
      if (cmpN !== n) return;    // another one was chosen meanwhile
    }
    cmpBox.innerHTML = ""; cmpPars = []; cmpEls = []; cmpCurEl = null;
    for (const sp of parSpans(text)) {
      const src = text.slice(sp.from, sp.to);
      if (MARKS_ONLY.test(src)) { cmpBox.append(h("div", { class: "cmp-par marks-only", html: mdHtml(src) })); continue; }
      const k = cmpPars.length;
      cmpPars.push(src);
      const el = h("div", { class: "cmp-par", onclick: () => { const j = cmpOf[k]; if (j >= 0) ed.reveal(ownSp[j].from, ownSp[j].to); } },
        h("div", { class: "parallel-text", html: mdHtml(src) }),
        h("span", { class: "cmp-acts" }, h("button", { class: "icon", title: t("cmp_take"), "aria-label": t("cmp_take"),
          onclick: (e) => { e.stopPropagation(); takeCmp(k); } }, "⇐")));
      cmpEls.push(el); cmpBox.append(el);
    }
    refreshSpans();
    requestAnimationFrame(() => cmpFollow(true));
  }
  // the pairs, and which paragraphs read as in the working copy
  function cmpMark(text) {
    if (!cmpOn) return;
    const own = ownSp.map((sp) => text.slice(sp.from, sp.to));
    cmpPairs = pairParagraphs(cmpPars, own);
    cmpOf = cmpPars.map(() => -1);
    const firm = cmpPars.map(() => false);
    for (const [k, j, f] of cmpPairs) { cmpOf[k] = j; firm[k] = f; }
    let same = 0;
    cmpEls.forEach((el, k) => {
      const j = cmpOf[k], s = j >= 0 && own[j] === cmpPars[k];
      el.classList.toggle("same", s);
      el.classList.toggle("unpaired", j < 0);
      el.classList.toggle("loose", j >= 0 && !firm[k]);
      const why = s ? t("cmp_same") : j < 0 ? t("cmp_no_partner") : !firm[k] ? t("cmp_loose") : null;
      if (why) { el.title = why; } else el.removeAttribute("title");
      if (s) same++;
    });
    cmpBox.classList.toggle("locked", !cmpPairs.length);
    const n = cmpPars.length - cmpPairs.length, m = own.length - cmpPairs.length;
    const [kind, msg] = cmpPars.length && !cmpPairs.length ? ["none", t("cmp_none")]
      : n || m ? ["unpaired", t("cmp_unpaired", { n, m })]
      : same === cmpEls.length ? ["identical", t("cmp_identical")] : [null, null];
    // Once read, the hint can be closed; it stays away for this version and
    // these numbers, and comes back when they change.
    const sig = `${cmpN}|${kind}|${n}|${m}`, hintKey = `compareHint.${pid}`;
    cmpHint.innerHTML = "";
    if (kind && pref(hintKey, null) !== sig) cmpHint.append(h("div", { class: "cmp-hint-row" }, h("span", {}, msg),
      h("button", { class: "icon", title: t("cmp_hint_close"), "aria-label": t("cmp_hint_close"),
        onclick: () => { keep(hintKey, sig); cmpHint.innerHTML = ""; cmpHint.hidden = true; } }, "×")));
    cmpHint.hidden = !cmpHint.childNodes.length;
  }
  function takeCmp(k) {
    refreshSpans();
    const pair = cmpPairs.find((p) => p[0] === k);
    if (!pair || !pair[2]) { toast(t(pair ? "cmp_loose" : "cmp_no_partner"), true); return; }
    const sp = ownSp[pair[1]], txt = cmpPars[k];
    ed.replace(sp.from, sp.to, txt);
    refreshSpans();
    ed.reveal(sp.from, sp.from + txt.length);
    toast(t("cmp_taken", { n: pair[1] + 1, v: vName(cmpN) }));
  }
  function cmpCur(k) {
    const el = cmpEls[k] || null;
    if (el === cmpCurEl) return;
    if (cmpCurEl) cmpCurEl.classList.remove("cur");
    cmpCurEl = el;
    if (el) el.classList.add("cur");
  }
  // coupled scrolling, from pair to pair; across unpaired paragraphs it runs evenly
  function cmpFollow(force = false) {
    if (!cmpOn || !cmpPairs.length) return;
    const now = performance.now();
    if (!force && now < cmpLockUntil && cmpLockBy === "cmp") return;
    const sv = ed.view.scrollDOM, rE = sv.clientHeight * 0.3;
    const hRef = sv.getBoundingClientRect().top + rE - ed.view.documentTop;
    const pos = ed.view.lineBlockAtHeight(hRef).from;
    const P = cmpPairs, q = Math.max(0, parIndex(P, (p) => ownSp[p[1]].from <= pos)), a = P[q], b = P[q + 1];
    const e0 = edH(ownSp[a[1]].from), e1 = b ? edH(ownSp[b[1]].from) : e0 + 60;
    const fr = Math.min(1, Math.max(0, (hRef - e0) / Math.max(1, e1 - e0)));
    const j = Math.max(0, parIndex(ownSp, (x) => x.from <= pos));
    cmpCur(a[1] === j ? a[0] : -1);
    if (!coupleBox.checked) return;
    const c0 = cmpEls[a[0]].offsetTop, c1 = b ? cmpEls[b[0]].offsetTop : c0 + 40;
    cmpLockBy = "editor"; cmpLockUntil = now + 150;
    cmpBox.scrollTop = c0 + fr * (c1 - c0) - cmpBox.clientHeight * 0.3;
  }
  cmpBox.addEventListener("scroll", () => {
    if (!cmpOn || !cmpPairs.length) return;
    const now = performance.now();
    if (now < cmpLockUntil && cmpLockBy !== "cmp") return;
    const yRef = cmpBox.scrollTop + cmpBox.clientHeight * 0.3;
    const P = cmpPairs, q = Math.max(0, parIndex(P, (p) => cmpEls[p[0]].offsetTop <= yRef)), a = P[q], b = P[q + 1];
    const c0 = cmpEls[a[0]].offsetTop, c1 = b ? cmpEls[b[0]].offsetTop : c0 + 40;
    const fr = Math.min(1, Math.max(0, (yRef - c0) / Math.max(1, c1 - c0)));
    cmpCur(Math.max(0, parIndex(cmpEls, (el) => el.offsetTop <= yRef)));
    if (!coupleBox.checked) return;
    const e0 = edH(ownSp[a[1]].from), e1 = b ? edH(ownSp[b[1]].from) : e0 + 60, hT = e0 + fr * (e1 - e0);
    cmpLockBy = "cmp"; cmpLockUntil = now + 150;
    const sv = ed.view.scrollDOM;
    sv.scrollTop += (ed.view.documentTop + hT) - (sv.getBoundingClientRect().top + sv.clientHeight * 0.3);
  }, { passive: true });
  function setCmp(on) {
    if (on && !versions.length) return;
    cmpOn = on;
    grid.classList.toggle("cmp-on", on);
    cmpBtn.classList.toggle("on", on);
    setSide(on ? false : pref("side", true), false);
    setLeftWidth(pref(leftKey(), leftDefault()));
    keep(cmpKey, { on, n: cmpN });
    if (on) {
      cmpOptions();
      if (!cmpEls.length) cmpLoad(cmpN);
      else { refreshSpans(); requestAnimationFrame(() => cmpFollow(true)); }
    }
    requestAnimationFrame(() => { if (!parallelOn && !grid.classList.contains("pdf-hidden")) sizePages(); resync(); });
  }
  if (stage === "translation") {
    const c = pref(cmpKey, {});
    cmpN = c.n ?? null;
    if (c.on) setCmp(true);
  }

  // buttons
  headBtns.append(...[
    h("button", { onclick: addNote, title: keysFor(t("note_key")) }, t("note_add")),
    h("button", { class: "bookmark-btn", onclick: () => addBookmark(), title: keysFor(t("bookmark_key")), "aria-label": t("bookmark_add") }, "⚑"),
    stage === "master" && !noPages ? h("button", { onclick: correctionDialog }, t("correction")) : null,
    h("button", { onclick: holdVersion, title: t("hold_version") }, t("hold_version")),
    typeWrap, notesBtn,
    stage === "translation" ? cmpBtn : null,
    h("span", { class: "spacer" }), status,
    h("button", { class: "primary", onclick: closeThisStage }, t("close_short")),
    showSideBtn].filter(Boolean));   // append() would write a null out as the word

  async function holdVersion() {
    try {
      await flush();
      const r = await api.post(`/api/projects/${pid}/text/${stage}/commit`, { label: "" });
      versions = r.versions; renderTab(); cmpOptions();
      toast(r.version ? t("held", { n: r.version }) : t("nothing_to_hold"));
    } catch (e) { fail(e); }
  }

  async function addBookmark() {
    try {
      await flush();
      const b = await api.post(`/api/projects/${pid}/bookmarks`, { stage, pos: ed.selection().from });
      await reload(); showTab("bookmarks", b.id);
      toast(t("bookmark_set"));
    } catch (e) { fail(e); }
  }

  async function addNote() {
    const sel = ed.selection(), text = ed.text();
    let { from, to } = sel;
    if (to <= from) { const m = /\S+$/.exec(text.slice(Math.max(0, from - 40), from)); const n = /^\S+/.exec(text.slice(from)); from -= m ? m[0].length : 0; to += n ? n[0].length : 0; }
    const quote = text.slice(from, to);
    noteDialog(quote, "", (value) => {
      const cur = ed.text(); let s = from, e = to;
      if (cur.slice(s, e) !== quote) { const i = cur.indexOf(quote); if (i >= 0) { s = i; e = i + quote.length; } }
      return api.post(`/api/projects/${pid}/notes`, { stage, text: value, start: s, end: e });
    });
  }
  // An earlier note taken up again: its words change, its place stays.
  const editNote = (n) => noteDialog(n.anchor.quote || "", n.text, (value) => api.patch(`/api/projects/${pid}/notes/${n.id}`, { text: value }));

  function noteDialog(quote, value, store) {
    const ta = h("textarea", { placeholder: t("note_text") }, value);
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); saveBtn.click(); } });
    let saveBtn;
    modal((close) => h("div", {}, h("h2", {}, t("note_title")),
      quote ? h("p", { class: "muted" }, t("note_on", { quote: quote.slice(0, 120) })) : null, ta,
      h("div", { class: "actions" }, saveBtn = h("button", { class: "primary", title: keysFor("Ctrl+Enter"), onclick: async () => {
        if (!ta.value.trim()) return;
        try {
          await flush();
          const note = await store(ta.value.trim());
          close(); await reload(); showTab("notes", note.id);
        } catch (err) { fail(err); }
      } }, t("save")), h("button", { onclick: close }, t("cancel")))));
    ta.setSelectionRange(value.length, value.length);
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
    // An agent's work behind a changed text: shown against the text it started
    // from, to be carried over by hand; nothing of it is applied.
    const held = pr.stale && isAgent(pr.author);
    const up = pr.kind === "upstream";
    const base = held && pr.base_text != null ? pr.base_text : ed.text();
    const checks = new Map();
    const copy = (s) => navigator.clipboard.writeText(s).then(() => toast(t("copied")), fail);
    modal((close) => {
      const list = h("div", { class: "hunks" });
      for (const hk of pr.hunks) {
        const cb = held ? h("button", { class: "small ghost", title: t("copy_change"), "aria-label": t("copy_change"), onclick: () => copy(hk.new || "") }, "⧉")
          : h("input", { type: "checkbox", checked: true });
        if (!held) checks.set(hk.id, cb);
        const before = base.slice(Math.max(0, hk.a[0] - 50), hk.a[0]), after = base.slice(hk.a[1], hk.a[1] + 50);
        list.append(h(held ? "div" : "label", { class: "hunk" }, cb, h("div", {},
          h("div", { class: "where" }, t("page_short", { page: pageLabelAt(base, hk.a[0]) ?? "–" })),
          h("div", { class: "ctx" }, h("span", { class: "muted" }, "…" + before), hk.old ? h("del", {}, hk.old) : null,
            hk.new ? h("ins", {}, hk.new) : null, h("span", { class: "muted" }, after + "…")))));
      }
      const failed = pr.failures.length ? t("proposal_failed", { n: pr.failures.length }) : "";
      const settle = async (ids) => {
        try {
          await flush();
          const r = await api.post(`/api/projects/${pid}/proposals/${propId}/apply`, { accept: ids });
          close(); await reload();
          if (up) await upRefresh();
          toast(r.version ? t("applied", { n: r.accepted, of: r.of, v: r.version })
            : up ? t("up_kept", { n: r.of }) : t("nothing_to_hold"));
          if (pr.questions.length) showTab("notes");
          assistChanged();
        } catch (e) { fail(e); }
      };
      const byAgent = isAgent(pr.author), A = agentWords(pr.author);
      const discard = up ? null : h("button", { onclick: async () => { await api.post(`/api/projects/${pid}/proposals/${propId}/discard`).catch(fail); close(); assistChanged(); } }, t("discard"));
      if (held) return h("div", {},
        h("h2", {}, t("proposal_agent", A)),
        h("p", { class: "muted" }, t(pr.base_text != null ? "held_stale" : "held_stale_whole", A)),
        list.childNodes.length ? list : null,
        h("div", { class: "actions" },
          h("button", { onclick: () => copy(pr.text) }, t("copy_agent_text", A)),
          discard, h("button", { class: "ghost", onclick: close }, t("close"))));
      return h("div", {},
        h("h2", {}, up ? t("up_title") : t(byAgent ? "proposal_agent" : "proposal_title", A)),
        pr.stale ? h("p", { class: "muted" }, t(byAgent ? "stale_any" : "stale"))
          : up ? h("p", { class: "muted" }, t("up_info", { n: pr.hunks.length }))
          : h("p", { class: "muted" }, byAgent ? t(pr.hunks.length === 1 ? "proposal_agent_info_1" : "proposal_agent_info", { n: pr.hunks.length }) : t("proposal_info", { n: pr.hunks.length, pages: pr.pages.length, failed })),
        pr.failures.length ? h("ul", { class: "small muted" }, pr.failures.map((f) => h("li", {}, `${t("page_short", { page: f.page })}: ${f.reason}`))) : null,
        h("div", { class: "actions" }, h("button", { class: "ghost", onclick: () => checks.forEach((c) => (c.checked = true)) }, t("select_all")),
          h("button", { class: "ghost", onclick: () => checks.forEach((c) => (c.checked = false)) }, t("select_none"))),
        list.childNodes.length ? list : h("p", { class: "empty" }, t("no_changes")),
        h("div", { class: "actions" },
          h("button", { class: "primary", disabled: pr.stale, onclick: () => settle([...checks].filter(([, c]) => c.checked).map(([id]) => id)) }, t("accept_selected")),
          h("button", { disabled: pr.stale || !pr.hunks.length, onclick: () => settle(null) }, t("accept_all")),
          discard,
          h("button", { class: "ghost", onclick: close }, t("close"))));
    });
  }

  // Corrections made in the source text that belong in the master too:
  // offered here, the ones left out kept in the source text only.
  function upShow(n) {
    upHint.innerHTML = "";
    upHint.hidden = !(stage === "master" && n > 0);
    if (!upHint.hidden) upHint.append(h("span", {}, t("up_hint", { n })),
      h("button", { onclick: upReview }, t("up_review")));
  }
  async function upRefresh() {
    const pp = await api.get(`/api/projects/${pid}`);
    p.upstream = pp.upstream; setTop(p, stage); upShow(pp.upstream);
  }
  async function upReview() {
    try {
      await flush();
      const r = await api.post(`/api/projects/${pid}/upstream`);
      if (r.proposal) return proposalView(r.proposal);
      toast(t("up_none")); await upRefresh();
    } catch (e) { fail(e); }
  }

  async function compareView(n) {
    await flush();
    const d = await api.get(`/api/projects/${pid}/text/${stage}/diff?a=${n}&b=working`);
    const old = (await api.get(`/api/projects/${pid}/text/${stage}/versions/${n}`)).text;
    modal((close) => h("div", {},
      h("h2", {}, t("compare_title", { a: String(n).padStart(3, "0"), b: t("working") })),
      d.hunks.length ? h("div", { class: "hunks" }, d.hunks.map((hk) => h("div", { class: "hunk" }, h("span", {}), h("div", {},
        h("div", { class: "where" }, t("page_short", { page: pageLabelAt(old, hk.a[0]) ?? "–" })),
        h("div", { class: "ctx" }, h("span", { class: "muted" }, "…" + old.slice(Math.max(0, hk.a[0] - 40), hk.a[0])),
          hk.old ? h("del", {}, hk.old) : null, hk.new ? h("ins", {}, hk.new) : null,
          h("span", { class: "muted" }, old.slice(hk.a[1], hk.a[1] + 40) + "…")))))) : h("p", { class: "empty" }, t("no_changes")),
      h("div", { class: "actions" },
        h("button", { onclick: async () => { try { await api.post(`/api/projects/${pid}/text/${stage}/versions/${n}/restore`); close(); await reload(); } catch (e) { fail(e); } } }, `${t("restore")} v${String(n).padStart(3, "0")}`),
        h("button", { class: "ghost", onclick: close }, t("close")))));
  }

  async function closeThisStage() {
    if (plan) await flushPlan();
    await flush();
    const open = { errors: findings.filter((f) => f.level === "error").length,
      questions: notes.filter((n) => n.kind === "question" && n.status === "open").length,
      notes: notes.filter((n) => n.kind === "note" && n.status === "open").length };
    const go = () => closeStageDialog(p, stage, open, flush);
    // stage 3: first offer what the project decided to a glossary
    if (stage === "preparation" && plan && plan.names.some((n) => n.keep !== false)) return adoptDialog(go);
    go();
  }

  // stage 4: start, continue or finish a translation run
  async function translationStart() {
    const st = await api.get(`/api/projects/${pid}/translation/status`);
    const box = h("div", { class: "placeholder" });
    if (!st.ready) { box.append(h("p", {}, t("tr_no_source"))); return box; }
    const r = st.run;
    if (!r) box.append(h("p", {}, t("tr_first", { v: String(st.preparation).padStart(3, "0") })), h("p", { class: "small" }, t("tr_first_body")));
    else {
      box.append(h("p", {}, t("tr_progress", { done: r.done, total: r.total })));
      if (r.failed) box.append(h("p", { class: "small" }, t("tr_failed", { n: r.failed })));
      if (r.outdated) box.append(h("p", { class: "small" }, t("tr_outdated")));
      if (r.stopped) box.append(h("p", { class: "small" }, t("tr_stopped", { at: r.stopped.at.slice(11, 16), reason: r.stopped.reason || "" })));
    }
    box.append(h("div", { class: "row" },
      h("button", { class: "primary", onclick: translateDialog }, r && !r.outdated ? t("tr_continue") : t("tr_start")),
      r && r.done < r.total && !r.outdated ? h("button", { onclick: () => assemble(true) }, t("tr_fill")) : null,
      h("button", { onclick: archillatorDialog }, t("arch_button")),
      h("button", { class: "ghost", onclick: showBriefing }, t("briefing_show"))));
    return box;
  }

  // the way through the Archillator: the source text and its briefing out,
  // the translation back in, checked as a run of stage 4 is
  async function archillatorDialog() {
    let st;
    try { st = await api.get(`/api/projects/${pid}/translation/status`); } catch (e) { return fail(e); }
    if (!st.ready) return toast(t("tr_no_source"), true);
    const url = `/api/projects/${pid}/preparation/export?file=`;
    modal((close) => h("div", { class: "archillator" }, h("h2", {}, t("arch_title")),
      h("p", {}, t("arch_body")),
      h("p", {}, t("arch_step1", { v: String(st.preparation).padStart(3, "0") })),
      h("p", { class: "row" }, h("a", { href: url + "source_text", download: true }, `↓ ${t("arch_source")}`),
        h("a", { href: url + "briefing", download: true }, `↓ ${t("arch_briefing")}`)),
      h("p", {}, t("arch_step2")),
      h("p", {}, h("a", { href: "https://archilles.org/archillator/", target: "_blank", rel: "noopener" }, `${t("arch_open")} ↗`)),
      h("p", {}, t("arch_step3")),
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: () => { close(); importArchillator(); } }, t("arch_load")),
        h("button", { onclick: close }, t("close")))));
  }

  function importArchillator() {
    const input = h("input", { type: "file", accept: ".md,.txt,text/markdown", style: "display:none" });
    input.addEventListener("change", async () => {
      const f = input.files[0];
      input.remove();
      if (!f) return;
      try {
        if (data.versions.length) await flush();
        const r = await api.post(`/api/projects/${pid}/translation/import`, { name: f.name, text: await f.text() });
        toast(t("arch_loaded", { v: r.version, n: r.issues }));
        await route();
      } catch (e) { fail(e); }
    });
    document.body.append(input);
    input.click();
  }

  async function showBriefing() {
    try {
      const b = await api.get(`/api/projects/${pid}/preparation/briefing`);
      modal((close) => h("div", {}, h("h2", {}, t("briefing")), h("pre", { class: "briefing" }, b.text),
        h("div", { class: "actions" }, h("button", { onclick: close }, t("close")))));
    } catch (e) { fail(e); }
  }

  async function assemble(fill) {
    try { await api.post(`/api/projects/${pid}/translation/assemble`, { fill_with_source: fill }); await route(); } catch (e) { fail(e); }
  }

  async function translateDialog() {
    let est;
    try { est = await api.post(`/api/projects/${pid}/translation/estimate`); } catch (e) { return fail(e); }
    modal((close) => h("div", {}, h("h2", {}, t("tr_title")),
      h("p", {}, t("tr_body", { pars: est.paragraphs, batches: est.batches, model: est.model, provider: est.provider,
        tin: fmt(est.tokens_in), tout: fmt(est.tokens_out) })),
      est.original ? h("p", { class: "muted" }, t("tr_original", { n: est.original })) : null,
      h("p", { class: "muted" }, est.cost_usd != null ? t("estimate_cost", { cost: est.cost_usd }) : t("estimate_nocost")),
      h("p", { class: "small muted" }, t("tr_keeps")),
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: async () => {
          close();
          try {
            if (data.versions.length) await flush();
            const job = await api.post(`/api/projects/${pid}/translation/run`);
            const end = await follow(job, t("job_translation"));
            if (end.status === "done") {
              if (end.result.stopped === "quota") toast(t("tr_quota", { reason: end.result.reason || "" }), true);
              else if (end.result.left) toast(t("tr_left", { n: end.result.left }), true);
              else toast(t("tr_done", { v: end.result.version }));
            }
            await route();
          } catch (e) { fail(e); }
        } }, t("start")),
        h("button", { onclick: close }, t("cancel")))));
  }

  async function makeSource() {
    try { await api.post(`/api/projects/${pid}/preparation/prepare`); await route(); } catch (e) { fail(e); }
  }

  async function runScriptor() {
    const go = async () => {
      try {
        if (data.versions.length) await flush();   // no editor yet before the first run
        const job = await api.post(`/api/projects/${pid}/scriptor`);
        const end = await follow(job, t("job_scriptor"));
        if (end.status === "done") {
          await route();
          if (end.result && end.result.held) toast(t("rerun_held", { n: end.result.held }));
        }
      } catch (e) { fail(e); }
    };
    if (!data.versions.length) return go();
    modal((close) => h("div", {}, h("h2", {}, t(readSource ? "read_again" : "run_scriptor_again")),
      h("p", {}, t("rerun_body")),
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: () => { close(); go(); } }, t("start")),
        h("button", { onclick: close }, t("cancel")))));
  }

  // stage 3: the decisions on third-language passages and names
  let plan = null;
  if (stage === "preparation") { try { plan = await api.get(`/api/projects/${pid}/preparation/plan`); } catch (e) { fail(e); } }
  let glossList = [];
  async function loadGlossaries() {
    try { glossList = await api.get(`/api/glossaries?tgt=${encodeURIComponent(p.target_lang || "")}`); } catch (e) { glossList = []; }
  }
  if (stage === "preparation") await loadGlossaries();
  let planTimer = null;
  function savePlan() {
    clearTimeout(planTimer);
    planTimer = setTimeout(() => api.put(`/api/projects/${pid}/preparation/plan`, plan).catch(fail), 400);
  }
  async function flushPlan() { if (planTimer) { clearTimeout(planTimer); planTimer = null; await api.put(`/api/projects/${pid}/preparation/plan`, plan); } }
  const langName = (code) => { try { return new Intl.DisplayNames([getLang()], { type: "language" }).of(code) || code; } catch (_) { return code; } };
  const langDefault = (lang) => (lang in plan.third.langs ? plan.third.langs[lang] : plan.third.all);
  const wanted = (ps) => (ps.override != null ? ps.override : langDefault(ps.lang));

  async function scanDialog() {
    await flush();
    let est;
    try { est = await api.post(`/api/projects/${pid}/preparation/scan/estimate`); } catch (e) { return fail(e); }
    modal((close) => h("div", {}, h("h2", {}, t("scan_title")),
      h("p", {}, t("scan_body", { chunks: est.chunks, model: est.model, provider: est.provider, tin: fmt(est.tokens_in), tout: fmt(est.tokens_out) })),
      h("p", { class: "muted" }, est.cost_usd != null ? t("estimate_cost", { cost: est.cost_usd }) : t("estimate_nocost")),
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: async () => {
          close();
          try {
            const job = await api.post(`/api/projects/${pid}/preparation/scan`);
            const end = await follow(job, t("job_scan"));
            plan = await api.get(`/api/projects/${pid}/preparation/plan`);
            if (end.status === "done") {
              const fails = end.result.failures || [];
              const q = fails.find((f) => f.reason === "quota");
              if (q) toast(`${t("scan_quota")} (${q.detail || ""})`, true);
              else if (fails.length) toast(t("scan_failed", { n: fails.length }), true);
              else toast(t("scan_done", end.result));
            }
            showTab("prep");
          } catch (e) { fail(e); }
        } }, t("start")),
        h("button", { onclick: close }, t("cancel")))));
  }

  async function applyPlan() {
    try {
      await flush(); await flushPlan();
      const r = await api.post(`/api/projects/${pid}/preparation/apply`);
      await reload();
      toast(r.version ? t("applied_plan", { n: r.applied, v: r.version }) : t("nothing_to_hold"));
      if (r.missing) toast(t("applied_missing", { n: r.missing }), true);
    } catch (e) { fail(e); }
  }

  // glossaries: decisions on names beyond the project
  function newGlossaryDialog(then) {
    const name = h("input", { placeholder: t("gl_new_name"), style: "width:100%" });
    modal((close) => h("div", {}, h("h2", {}, t("gl_new")), name,
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: async () => {
          if (!name.value.trim()) return name.focus();
          try {
            const g = await api.post("/api/glossaries", { name: name.value.trim(), tgt: p.target_lang || "" });
            close(); await loadGlossaries(); then(g);
          } catch (e) { fail(e); }
        } }, t("save")),
        h("button", { onclick: close }, t("cancel")))));
    setTimeout(() => name.focus(), 0);
  }

  async function chooseGlossaries(ids) {
    try {
      await flushPlan();
      const r = await api.put(`/api/projects/${pid}/preparation/glossaries`, { ids });
      plan = { ...plan, ...r.plan, glossaries: ids };
      if (r.seeded) toast(t("gl_seeded", { n: r.seeded }));
      renderTab();
    } catch (e) { fail(e); }
  }

  async function seedAgain() {
    try {
      await flushPlan();
      const r = await api.post(`/api/projects/${pid}/preparation/glossaries/seed`);
      plan = { ...plan, ...r.plan };
      toast(t("gl_seeded", { n: r.seeded }));
      renderTab();
    } catch (e) { fail(e); }
  }

  // What the project decided, offered to a glossary. A changed form is not
  // ticked: the glossary holds earlier decisions, the project may be the exception.
  async function adoptDialog(then) {
    await flushPlan();
    let gid = (plan.glossaries || []).find((g) => glossList.some((x) => x.id === g)) || (glossList[0] && glossList[0].id) || "";
    const list = h("div", { class: "adopt-list" });
    const newName = h("input", { placeholder: t("gl_new_name"), style: "width:100%" });
    const sel = h("select", {}, glossList.map((g) => h("option", { value: g.id, selected: g.id === gid }, g.name)),
      h("option", { value: "", selected: !gid }, t("gl_new")));
    const boxes = new Map();
    async function fill() {
      list.innerHTML = ""; boxes.clear();
      newName.hidden = !!gid;
      let items;
      if (gid) { try { items = (await api.get(`/api/projects/${pid}/preparation/glossaries/${gid}/harvest`)).items; } catch (e) { return fail(e); } }
      else items = plan.names.filter((n) => n.keep !== false && n.form).map((n) => ({ name: n.id, action: "new", form: n.form, variants: n.variants }));
      if (!items.length) { list.append(h("p", { class: "muted" }, t("gl_nothing"))); return; }
      for (const it of items) {
        const cb = h("input", { type: "checkbox", checked: it.action !== "change" });
        boxes.set(it.name, cb);
        const what = it.action === "change" ? t("gl_act_change", { old: it.old_form }) : t("gl_act_" + it.action);
        list.append(h("label", { class: "check adopt-item" }, cb, " ", h("strong", {}, it.form), " ",
          h("span", { class: "small muted" }, `${it.variants.join(" / ")} · ${what}`)));
      }
    }
    sel.onchange = () => { gid = sel.value; fill(); };
    modal((close) => h("div", { class: "adopt" }, h("h2", {}, t("gl_adopt_title")), h("p", { class: "small" }, t("gl_adopt_body")),
      h("div", { class: "form" }, h("label", {}, t("gl_target")), sel), newName, list,
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: async () => {
          const names = [...boxes].filter(([, cb]) => cb.checked).map(([id]) => id);
          try {
            if (names.length) {
              let target = gid;
              if (!target) {
                if (!newName.value.trim()) return newName.focus();
                target = (await api.post("/api/glossaries", { name: newName.value.trim(), tgt: p.target_lang || "" })).id;
              }
              const r = await api.post(`/api/projects/${pid}/preparation/glossaries/${target}/adopt`, { names });
              toast(t("gl_adopted", r));
              plan = await api.get(`/api/projects/${pid}/preparation/plan`);
              await loadGlossaries();
            }
            close(); renderTab();
            if (then) then();
          } catch (e) { fail(e); }
        } }, t("gl_adopt_go")),
        h("button", { onclick: () => { close(); if (then) then(); } }, then ? t("gl_skip") : t("cancel")))));
    fill();
  }

  function renderGlossaries(box) {
    box.append(h("h3", {}, t("glossaries")));
    const ids = plan.glossaries || [];
    if (!glossList.length) box.append(h("p", { class: "small muted" }, t("gl_none")));
    for (const g of glossList) {
      const cb = h("input", { type: "checkbox", checked: ids.includes(g.id),
        onchange: () => chooseGlossaries(cb.checked ? [...ids, g.id] : ids.filter((x) => x !== g.id)) });
      box.append(h("label", { class: "check" }, cb, " ", g.name, " ", h("span", { class: "small muted" }, t("gl_entries", { n: g.entries }))));
    }
    box.append(h("div", { class: "row gl-buttons" },
      h("button", { class: "ghost small", onclick: () => newGlossaryDialog((g) => chooseGlossaries([...ids, g.id])) }, t("gl_new")),
      ids.length ? h("button", { class: "ghost small", onclick: seedAgain }, t("gl_seed")) : null,
      plan.names.length ? h("button", { class: "ghost small", onclick: () => adoptDialog(null) }, t("gl_adopt")) : null));
    if (ids.length) box.append(h("p", { class: "small muted" }, t("gl_hint")));
  }

  function renderPrep() {
    const box = h("div", { class: "prep" });
    if (!plan) return box;
    if (plan.master_moved) box.append(h("div", { class: "item hint" }, t("master_moved"), " ",
      h("button", { onclick: remakeSource }, t("remake_source"))));
    box.append(h("div", { class: "row" }, h("button", { onclick: scanDialog }, t("scan"))),
      plan.scanned ? h("div", { class: "small muted" }, t("scanned", { at: plan.scanned.at.slice(0, 16).replace("T", " "), model: plan.scanned.model })) : h("div", { class: "small muted" }, t("scan_hint")));

    // third languages: all, per language, per passage
    box.append(h("h3", {}, t("third_langs")));
    const allBox = h("input", { type: "checkbox", checked: !!plan.third.all, onchange: () => {
      plan.third.all = allBox.checked; plan.third.langs = {}; savePlan(); renderTab(); } });
    box.append(h("label", { class: "check" }, allBox, " ", t("third_all")));
    const langs = [...new Set(plan.passages.map((x) => x.lang))];
    for (const lg of langs) {
      const n = plan.passages.filter((x) => x.lang === lg).length;
      const cb = h("input", { type: "checkbox", checked: !!langDefault(lg), onchange: () => {
        plan.third.langs[lg] = cb.checked; savePlan(); renderTab(); } });
      box.append(h("label", { class: "check indent" }, cb, " ", `${langName(lg)} (${n})`));
    }
    if (!plan.passages.length) box.append(h("p", { class: "small muted" }, t("no_passages")));
    for (const ps of plan.passages) {
      const cb = h("input", { type: "checkbox", checked: !!wanted(ps), onchange: () => {
        ps.override = cb.checked === !!langDefault(ps.lang) ? null : cb.checked; savePlan(); renderTab(); } });
      const ta = h("textarea", { rows: 2, value: ps.translation, oninput: () => { ps.translation = ta.value; savePlan(); } });
      ta.value = ps.translation;
      box.append(h("div", { class: `item passage ${wanted(ps) ? "" : "off"}`, id: `i-${ps.id}` },
        h("div", { class: "where" }, cb, " ", langName(ps.lang), ps.override != null ? ` · ${t("exception")}` : "",
          h("span", { class: "spacer" }),
          h("button", { class: "ghost small", title: t("delete"), onclick: () => { plan.passages = plan.passages.filter((x) => x !== ps); savePlan(); renderTab(); } }, "×")),
        h("div", { class: "quote", onclick: () => { const i = ed.text().indexOf(ps.quote); if (i >= 0) ed.reveal(i, i + ps.quote.length); } }, ps.quote),
        h("div", { class: "small muted" }, `[${plan.label}: …]`), ta));
    }

    renderGlossaries(box);

    // names
    box.append(h("h3", {}, t("names")));
    if (!plan.names.length) box.append(h("p", { class: "small muted" }, t("no_names")));
    const reveal = (txt) => { const i = ed.text().indexOf(txt); if (i >= 0) ed.reveal(i, i + txt.length); };
    for (const nm of plan.names) {
      const keep = h("input", { type: "checkbox", checked: nm.keep !== false, onchange: () => { nm.keep = keep.checked; savePlan(); } });
      const form = h("input", { value: nm.form, title: nm.kind || "", oninput: () => { nm.form = form.value; nm.edited = true; savePlan(); } });
      box.append(h("div", { class: `name-group ${nm.keep === false ? "off" : ""}` },
        h("div", { class: "name-head" }, keep, form, nm.glossary ? h("span", { class: "gl-mark", title: t("gl_from") }, "◆") : null),
        h("div", { class: "variants" }, nm.variants.map((v) =>
          h("span", { class: "variant", title: t("show_in_text"), onclick: () => reveal(v) }, v)))));
    }
    const newName = h("input", { placeholder: t("name_in_text") }), newForm = h("input", { placeholder: t("name_form") });
    const newKind = h("select", { title: t("gl_kind") }, KINDS.map((k) => h("option", { value: k }, t("kind_" + k))));
    box.append(h("div", { class: "name-row" }, h("span", {}), newName, h("span", { class: "muted" }, "→"), newForm,
      h("button", { class: "small", onclick: () => {
        const v = newName.value.trim(), f = newForm.value.trim();
        if (!v || !f) return;
        const same = plan.names.find((n) => n.form.trim().toLowerCase() === f.toLowerCase());
        if (same) { if (!same.variants.includes(v)) same.variants.push(v); }
        else plan.names.push({ id: Math.random().toString(16).slice(2, 10), variants: [v], form: f, kind: newKind.value, keep: true, edited: true });
        savePlan(); renderTab(); } }, "+"), newKind));

    // briefing
    box.append(h("h3", {}, t("briefing")));
    const extra = h("textarea", { rows: 3, placeholder: t("briefing_extra"), oninput: () => { plan.extra = extra.value; savePlan(); } });
    extra.value = plan.extra || "";
    box.append(extra, h("div", { class: "row" }, h("button", { class: "ghost", onclick: async () => {
      await flushPlan();
      const b = await api.get(`/api/projects/${pid}/preparation/briefing`);
      modal((close) => h("div", {}, h("h2", {}, t("briefing")), h("pre", { class: "briefing" }, b.text),
        h("div", { class: "actions" }, h("button", { onclick: close }, t("close")))));
    } }, t("briefing_show")), h("button", { class: "ghost", onclick: async () => { await flushPlan(); archillatorDialog(); } }, t("arch_button"))));

    box.append(h("div", { class: "apply-bar" }, h("button", { class: "primary", onclick: applyPlan }, t("apply_plan"))));
    return box;
  }

  function remakeSource() {
    modal((close) => h("div", {}, h("h2", {}, t("remake_source")), h("p", {}, t("remake_body")),
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: async () => { close(); await flush(); await makeSource(); } }, t("start")),
        h("button", { onclick: close }, t("cancel")))));
  }

  // side panel
  let tab = stage === "preparation" ? "prep" : "findings";
  function showTab(name, focusId) { tab = name; renderTab(focusId); }
  function renderTab(focusId) {
    tabsBar.innerHTML = "";
    const openNotes = notes.filter((n) => n.status === "open").length;
    const tabList = [["findings", t("tab_findings"), findings.length], ["notes", t("tab_notes"), openNotes],
      ["bookmarks", t("tab_bookmarks"), bookmarks.length], ["versions", t("tab_versions"), versions.length]];
    if (stage === "preparation") tabList.unshift(["prep", t("tab_passages"), plan ? plan.passages.length : 0]);
    for (const [k, label, count] of tabList)
      tabsBar.append(h("button", { class: tab === k ? "on" : "", onclick: () => showTab(k) }, label, h("span", { class: "badge" }, count)));
    tabsBar.append(h("button", { class: "fold", title: t("side_hide"), "aria-label": t("side_hide"), onclick: () => setSide(false) }, "⟩"));
    sideBody.innerHTML = "";
    const text = ed.text();
    if (tab === "prep") {
      sideBody.append(renderPrep());
    } else if (tab === "findings") {
      if (!findings.length) sideBody.append(h("p", { class: "empty" }, t("no_findings")));
      for (const f of findings) sideBody.append(h("div", { class: `item ${f.level}`, id: `i-${f.id}`, onclick: () => ed.reveal(f.start, f.end) },
        h("div", { class: "where" }, t("page_short", { page: pageLabelAt(text, f.start) ?? t("line") })), finding(f),
        f.code === "page_unknown" ? h("div", { class: "row" }, h("button", { onclick: (e) => { e.stopPropagation(); adoptLabel(f.params.label); } }, t("adopt_label"))) : null));
    } else if (tab === "notes") {
      if (!notes.length) sideBody.append(h("p", { class: "empty" }, t("no_notes")));
      for (const n of notes) {
        const ans = n.kind === "question" ? h("input", { placeholder: t("answer"), value: n.answer || "", onclick: (e) => e.stopPropagation(),
          onchange: (e) => api.patch(`/api/projects/${pid}/notes/${n.id}`, { answer: e.target.value }).then(reload).catch(fail) }) : null;
        sideBody.append(h("div", { class: `item ${n.kind} ${n.status !== "open" ? "closed" : ""}`, id: `i-${n.id}`,
          onclick: () => n.span && ed.reveal(n.span[0], n.span[1]) },
          h("div", { class: "where" }, n.span ? t("page_short", { page: pageLabelAt(text, n.span[0]) ?? t("line") }) : t("orphaned"),
            n.kind === "question" ? ` · ${t("question_from", { who: n.author || "" })}` : "", n.anchor.quote ? ` · „${n.anchor.quote.slice(0, 40)}“` : ""),
          h("span", { class: "words" }, n.text), ans,
          h("div", { class: "row" },
            // a question is another's: it is answered, not rewritten
            n.kind === "note" ? h("button", { onclick: (e) => { e.stopPropagation(); editNote(n); } }, t("edit")) : null,
            h("button", { onclick: (e) => { e.stopPropagation(); api.patch(`/api/projects/${pid}/notes/${n.id}`, { status: n.status === "open" ? "done" : "open" }).then(reload).catch(fail); } }, n.status === "open" ? t("done") : t("reopen")),
            h("button", { class: "ghost", onclick: (e) => { e.stopPropagation(); askDelete(t("note_delete_q"), n.text, () => api.del(`/api/projects/${pid}/notes/${n.id}`).then(reload).catch(fail)); } }, t("delete")))));
      }
    } else if (tab === "bookmarks") {
      sideBody.append(h("div", { class: "row" }, h("button", { onclick: () => addBookmark(), title: keysFor(t("bookmark_key")) }, "⚑ " + t("bookmark_add"))));
      if (!bookmarks.length) sideBody.append(h("p", { class: "empty" }, keysFor(t("no_bookmarks"))));
      for (const b of bookmarks) {
        const label = h("input", { class: "bm-label", placeholder: t("bookmark_label"), value: b.label || "",
          onclick: (e) => e.stopPropagation(), onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); },
          onchange: (e) => api.patch(`/api/projects/${pid}/bookmarks/${b.id}`, { label: e.target.value })
            .then((r) => { b.label = r.label; ed.setItems(items()); }).catch(fail) });
        sideBody.append(h("div", { class: `item bookmark${b.found ? "" : " lost"}`, id: `i-${b.id}`, onclick: () => ed.reveal(b.pos) },
          h("div", { class: "where" }, t("page_short", { page: pageLabelAt(text, b.pos) ?? t("line") }),
            b.found ? "" : ` · ${t("bookmark_moved")}`, b.anchor.quote ? ` · „${b.anchor.quote.slice(0, 40)}“` : ""),
          label,
          h("div", { class: "row" },
            h("button", { class: "ghost", onclick: (e) => { e.stopPropagation(); askDelete(t("bookmark_delete_q"), b.label || b.anchor.quote || "", () => api.del(`/api/projects/${pid}/bookmarks/${b.id}`).then(reload).catch(fail)); } }, t("delete")))));
      }
    } else {
      api.get(`/api/projects/${pid}`).then((pp) => {
        for (const pr of pp.proposals.filter((x) => (x.stage || "master") === stage)) sideBody.prepend(h("div", { class: "item question", onclick: () => proposalView(pr.id) },
          h("div", { class: "where" }, pr.created.slice(0, 16).replace("T", " ")), `${t("open_proposal")} · ${isAgent(pr.author) ? agentWords(pr.author).agent : pr.model}`));
      }).catch(() => {});
      for (const v of versions.slice().reverse()) sideBody.append(h("div", { class: "item" },
        h("div", { class: "where" }, `${v.created.slice(0, 16).replace("T", " ")} · ${t("v_" + v.author)}${v.model ? ` · ${v.model}` : ""}`),
        h("strong", {}, `v${String(v.n).padStart(3, "0")}`), " ", v.label,
        h("div", { class: "row" }, h("button", { onclick: () => compareView(v.n) }, t("compare")))));
      sideBody.append(h("div", { class: "row", style: "margin-top:12px" }, stage === "master"
        ? h("button", { onclick: runScriptor }, t(readSource ? "read_again" : "run_scriptor_again"))
        : stage === "preparation" ? h("button", { onclick: remakeSource }, t("remake_source"))
        : [h("button", { onclick: translateDialog }, t("tr_again")), h("button", { onclick: archillatorDialog }, t("arch_button"))]));
    }
    if (focusId) { const el = document.getElementById(`i-${focusId}`); if (el) { el.scrollIntoView({ block: "center" }); el.classList.add("n-flash"); } }
  }
  renderTab();
  if (p.stages[stage].status === "todo") api.post(`/api/projects/${pid}/stages/${stage}/open`).catch(() => {});
  upShow(p.upstream || 0);
  if (stage === "master" && sub === "upstream") {
    history.replaceState(null, "", `#/p/${pid}/master`);
    upReview();
  }

  // Claude's help reaches the editor: its text saved first, the selection
  // sent along, the text reloaded after a turn, a proposal shown here
  setAssistHooks({
    flush, reload,
    selection: () => {
      const { from, to } = ed.selection();
      if (to <= from) return null;
      const text = ed.text();
      return { from, to, quote: text.slice(from, to), page: pageLabelAt(text, from) };
    },
    openProposal: (id) => proposalView(id),
  });
  assistChanged();

  cleanup = async () => {
    window.removeEventListener("focus", onFocus); io.disconnect(); ro.disconnect(); edRo.disconnect();
    document.removeEventListener("click", closeType);
    document.removeEventListener("visibilitychange", onHide); window.removeEventListener("pagehide", onPageHide);
    await flush();
    lastNow(true);
  };
}

// ----- the parallel view's helpers ---------------------------------------------

// The paragraphs of a text as the server splits them: after the front matter,
// blocks between blank lines.
// A paragraph that is nothing but marks: note references, page marks, regions
// (translate.MARKER_ONLY on the server).
const MARKS_ONLY = /^\s*(?:(?:\[\^\d+\]|\[p\. [^\]\n]+\](?:\{#[^}\n]*\})?|\[region: [^\]\n]+\])\s*)+$/;

function parSpans(text) {
  const fm = /^---\n[\s\S]*?\n---\n/.exec(text);
  let pos = fm ? fm[0].length : 0;
  const out = [], re = /\n{2,}/g;
  re.lastIndex = pos;
  for (;;) {
    const m = re.exec(text), end = m ? m.index : text.length;
    let a = pos, b = end;
    while (a < b && text[a] === "\n") a++;
    while (b > a && text[b - 1] === "\n") b--;
    if (text.slice(a, b).trim()) out.push({ from: a, to: b });
    if (!m) break;
    pos = m.index + m[0].length;
  }
  return out;
}

// The marks a paragraph shares with every translation of it: the note it
// defines, the notes it refers to, the pages it runs over.
function anchorsOf(par) {
  const out = [], def = /^\s*\[\^(\d+)\]:/.exec(par);
  if (def) out.push("d" + def[1]);
  const re = /\[\^(\d+)\]|\[p\. ([^\]\n]+)\]/g;
  re.lastIndex = def ? def[0].length : 0;
  for (let m; (m = re.exec(par));) out.push(m[1] ? "r" + m[1] : "p" + m[2]);
  return out;
}

// The paragraphs of two texts paired: [i, j, firm] in order. A mark found once
// in each text pins its two paragraphs together, as long as the pins keep their
// order. Between two pins the paragraphs pair one by one where both sides have
// as many; where not (a paragraph split or joined) only identical ones pair,
// from either end, and the rest stays unpaired. A pair beside an unpaired
// paragraph is not firm: it may hold only part of the other side.
function pairParagraphs(a, b) {
  const index = (texts) => {
    const at = new Map(), twice = new Set();
    texts.forEach((t, i) => { for (const k of new Set(anchorsOf(t))) { if (at.has(k)) twice.add(k); else at.set(k, i); } });
    for (const k of twice) at.delete(k);
    return at;
  };
  const A = index(a), B = index(b), toB = new Map(), toA = new Map();
  for (const [key, i] of A) {
    const j = B.get(key);
    if (j === undefined) continue;
    toB.set(i, toB.has(i) && toB.get(i) !== j ? -1 : j);    // marks pointing to two paragraphs: a split or a join
    toA.set(j, toA.has(j) && toA.get(j) !== i ? -1 : i);
  }
  const pins = risingRun([...toB].filter(([i, j]) => j >= 0 && toA.get(j) === i).sort((x, y) => x[0] - y[0]));
  const pairs = [];
  let pi = -1, pj = -1;
  for (const [i, j] of [...pins, [a.length, b.length]]) {
    const ga = i - pi - 1, gb = j - pj - 1;
    if (ga === gb) for (let s = 1; s <= ga; s++) pairs.push([pi + s, pj + s]);
    else {
      let s = 0, e = 0;
      while (s < ga && s < gb && a[pi + 1 + s] === b[pj + 1 + s]) { pairs.push([pi + 1 + s, pj + 1 + s]); s++; }
      while (e < ga - s && e < gb - s && a[i - 1 - e] === b[j - 1 - e]) e++;
      for (let x = e; x >= 1; x--) pairs.push([i - x, j - x]);
    }
    if (i < a.length) pairs.push([i, j]);
    pi = i; pj = j;
  }
  const inA = new Set(pairs.map((p) => p[0])), inB = new Set(pairs.map((p) => p[1]));
  const loose = (set, n, k) => (k > 0 && !set.has(k - 1)) || (k < n - 1 && !set.has(k + 1));
  return pairs.map(([i, j]) => [i, j, !loose(inA, a.length, i) && !loose(inB, b.length, j)]);
}

// Of pins in the order of their first member, the longest run whose second
// members rise as well (patience sorting).
function risingRun(pins) {
  const tails = [], prev = [];
  pins.forEach(([, j], n) => {
    let lo = 0, hi = tails.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (pins[tails[m]][1] < j) lo = m + 1; else hi = m; }
    prev[n] = lo ? tails[lo - 1] : -1;
    tails[lo] = n;
  });
  const out = [];
  for (let n = tails.length ? tails[tails.length - 1] : -1; n >= 0; n = prev[n]) out.push(pins[n]);
  return out.reverse();
}

// A paragraph of the source text made legible, its marks kept visible.
function mdHtml(src) {
  let s = src.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  s = s.replace(/&lt;dnt&gt;([\s\S]*?)&lt;\/dnt&gt;/g, '<span class="s-dnt">$1</span>')
    .replace(/^\s*\[\^(\d+)\]:/, '<span class="s-defnum">$1</span>')
    .replace(/\[\^(\d+)\]/g, '<sup class="s-ref">$1</sup>')
    .replace(/\[p\. ([^\]\n]+)\](\{#[^}\n]*\})?/g, '<span class="s-page">p. $1</span>')
    .replace(/\[region: ([^\]\n]+)\]/g, '<span class="s-page">$1</span>')
    .replace(/\*\*(?=\S)([^\n]+?)\*\*/g, "<b>$1</b>")
    .replace(/(?<![\\*])\*(?![\s*])([^*\n]+?)\*(?!\*)/g, "<i>$1</i>");
  const hm = /^(#{1,6}) /.exec(s);
  if (hm) s = `<span class="s-h s-h${Math.min(hm[1].length, 3)}">${s.slice(hm[0].length)}</span>`;
  // a paragraph indented by four blanks or a tab goes on the note before it (Pandoc)
  if (/^(?: {4}|\t)/.test(s)) s = `<span class="s-defnum">↳</span>${s.trimStart()}`;
  // a backslash at the end of a line breaks it (verse, a note's next paragraph)
  return s.replace(/(?<!\\)\\\n/g, "\n").replace(/\n/g, "<br>");
}

// ----- settings --------------------------------------------------------------

// ----- glossaries in the settings ---------------------------------------------

function readCsv(then) {
  const input = h("input", { type: "file", accept: ".csv,.tsv,.txt,text/csv", style: "display:none" });
  input.addEventListener("change", async () => {
    const f = input.files[0];
    input.remove();
    if (f) then(f.name.replace(/\.[^.]+$/, ""), await f.text());
  });
  document.body.append(input);
  input.click();
}

async function glossaryCard() {
  const card = h("div", { class: "card glossaries" });
  async function render() {
    card.innerHTML = "";
    let list = [];
    try { list = await api.get("/api/glossaries"); } catch (e) { fail(e); }
    card.append(h("div", { class: "small muted" }, t("s_glossaries_hint")));
    for (const g of list) {
      const url = `/api/glossaries/${g.id}/export?format=`;
      card.append(h("div", { class: "gl-row" },
        h("div", {}, h("strong", {}, g.name), " ", h("span", { class: "small muted" }, [g.tgt, t("gl_entries", { n: g.entries })].filter(Boolean).join(" · "))),
        h("div", { class: "row" },
          h("button", { class: "small", onclick: () => editGlossary(g.id, render) }, t("gl_edit")),
          h("button", { class: "small ghost", onclick: () => readCsv(async (_n, text) => {
            try { toast(t("gl_imported", await api.post(`/api/glossaries/${g.id}/import`, { csv: text }))); render(); } catch (e) { fail(e); }
          }) }, t("gl_import_into")),
          h("a", { href: url + "csv", download: true, class: "small" }, `↓ ${t("gl_export")}`),
          h("a", { href: url + "deepl", download: true, class: "small" }, `↓ ${t("gl_export_deepl")}`),
          h("button", { class: "small ghost", title: t("delete"), onclick: () => modal((close) => h("div", {},
            h("p", {}, t("gl_delete_q", { name: g.name })),
            h("div", { class: "actions" },
              h("button", { class: "primary", onclick: async () => { close(); try { await api.del(`/api/glossaries/${g.id}`); render(); } catch (e) { fail(e); } } }, t("delete")),
              h("button", { onclick: close }, t("cancel"))))) }, "×"))));
    }
    card.append(h("div", { class: "row" }, h("button", { class: "small", onclick: () => readCsv((name, text) => {
      const nm = h("input", { value: name, style: "width:100%" }), lg = h("input", { placeholder: "de", style: "width:6em" });
      modal((close) => h("div", {}, h("h2", {}, t("gl_import")), h("div", { class: "form" }, h("label", {}, t("gl_target")), nm, h("label", {}, t("gl_lang")), lg),
        h("div", { class: "actions" },
          h("button", { class: "primary", onclick: async () => {
            try { await api.post("/api/glossaries", { name: nm.value.trim() || name, tgt: lg.value.trim(), csv: text }); close(); render(); } catch (e) { fail(e); }
          } }, t("save")),
          h("button", { onclick: close }, t("cancel")))));
    }) }, t("gl_import"))));
  }
  await render();
  return card;
}

async function editGlossary(gid, after) {
  let g;
  try { g = await api.get(`/api/glossaries/${gid}`); } catch (e) { return fail(e); }
  const name = h("input", { value: g.name, style: "width:100%" });
  const rows = h("div", { class: "gl-entries" });
  const entries = g.entries.map((e) => ({ ...e }));
  function row(e) {
    const form = h("input", { value: e.form, placeholder: t("gl_form"), oninput: () => { e.form = form.value; } });
    const vars = h("input", { value: e.variants.join(" | "), placeholder: t("gl_variants"),
      oninput: () => { e.variants = vars.value.split("|").map((v) => v.trim()).filter(Boolean); } });
    const kind = h("select", { onchange: () => { e.kind = kind.value; } },
      h("option", { value: "" }, "–"), KINDS.map((k) => h("option", { value: k, selected: e.kind === k }, t("kind_" + k))));
    const note = h("input", { value: e.note || "", placeholder: t("gl_note"), title: e.project || "", oninput: () => { e.note = note.value; } });
    const el = h("div", { class: "gl-entry" }, form, vars, kind, note,
      h("button", { class: "ghost small", title: t("delete"), onclick: () => { entries.splice(entries.indexOf(e), 1); el.remove(); } }, "×"));
    return el;
  }
  for (const e of entries) rows.append(row(e));
  modal((close) => h("div", { class: "gl-edit" }, h("h2", {}, t("gl_edit")), name,
    h("div", { class: "gl-entry head small muted" }, h("span", {}, t("gl_form")), h("span", {}, t("gl_variants")), h("span", {}, t("gl_kind")), h("span", {}, t("gl_note")), h("span", {})),
    rows,
    h("div", { class: "row" }, h("button", { class: "small", onclick: () => {
      const e = { variants: [], form: "", kind: "", note: "" }; entries.push(e); const r = row(e); rows.append(r); r.querySelector("input").focus();
    } }, t("gl_add"))),
    h("div", { class: "actions" },
      h("button", { class: "primary", onclick: async () => {
        try { await api.put(`/api/glossaries/${gid}`, { name: name.value, entries }); close(); toast(t("saved")); after(); } catch (e) { fail(e); }
      } }, t("save")),
      h("button", { onclick: close }, t("cancel")))));
}

async function settingsView() {
  setTop(null);
  const s = await api.get("/api/settings");
  const root = h("input", { value: s.root, style: "width:100%" });
  const outDir = h("input", { value: s.output_dir || "", style: "width:100%" });
  const calibreLib = h("input", { value: s.calibre_library || "", style: "width:100%" });
  const designSel = (kind) => h("select", {}, ["ornamented", "plain"].map((v) =>
    h("option", { value: v, selected: ((s.design || {})[kind] || (kind === "essay" ? "plain" : "ornamented")) === v }, t("design_" + v))));
  const designEssay = designSel("essay"), designBook = designSel("book");
  const theme = h("select", {}, ["system", "light", "dark"].map((v) => h("option", { value: v, selected: (localStorage.getItem("translatio.theme") || "system") === v }, t("theme_" + v))));
  const keys = {}, bases = {};
  const provRows = ["gemini", "anthropic", "openai", "deepl"].flatMap((pv) => {
    keys[pv] = h("input", { type: "password", placeholder: s.providers[pv].has_key ? t("key_set") : "", autocomplete: "off", style: "width:100%" });
    const rows = [h("label", {}, `${PROVIDER_NAMES[pv]} · ${t("api_key")}`), keys[pv]];
    if (pv === "openai") {
      bases[pv] = h("input", { value: s.providers[pv].base_url || "", style: "width:100%" });
      rows.push(h("label", {}, t("base_url")), h("div", {}, bases[pv], h("div", { class: "small muted" }, t("openai_hint"))));
    }
    if (pv === "deepl") rows[1] = h("div", {}, keys[pv], h("div", { class: "small muted" }, t("deepl_hint")));
    return rows;
  });
  const taskInputs = {};
  const taskRows = ["correction", "translation", "questions"].flatMap((tk) => {
    const prov = h("select", {}, ["gemini", "anthropic", "openai"].map((v) => h("option", { value: v, selected: s.tasks[tk].provider === v }, PROVIDER_NAMES[v])));
    const model = h("input", { value: s.tasks[tk].model });
    taskInputs[tk] = { prov, model };
    return [h("label", {}, t("task_" + tk)), h("div", { style: "display:flex;gap:8px" }, prov, model)];
  });
  // help by an agent: the one for new conversations, and the settings of each;
  // a mode an agent names as another does ("auto") has words of its own
  const modeText = (id, v) => { const k = `assist_mode_${id}_${v}`, s = t(k); return s === k ? t("assist_mode_" + v) : s; };
  const ai = await assistInfo().catch(() => ({ agents: {} }));
  const sa = s.assist || {};
  const agentIds = Object.keys(ai.agents || {}).length ? Object.keys(ai.agents) : ["claude"];
  const agentConf = {}, agentRows = {};
  for (const id of agentIds) {
    const a = (ai.agents || {})[id] || { name: id, program: id, modes: [], available: false };
    const c = sa[id] || {};
    const f = agentConf[id] = {
      command: h("input", { value: c.command || "", placeholder: a.command || id, style: "width:100%" }),
      mode: h("select", {}, (a.modes || []).map((v) => h("option", { value: v, selected: (c.mode || a.modes[0]) === v }, modeText(id, v)))),
      model: h("input", { value: c.model || "", placeholder: t("assist_model_hint") }),
    };
    const limit = [];
    if (id === "claude") {
      f.max_budget_usd = h("input", { type: "number", min: "0", step: "1", style: "width:7em", value: c.max_budget_usd ?? 5 });
      limit.push(h("label", {}, t("assist_budget")), h("div", {}, f.max_budget_usd, h("div", { class: "small muted" }, t("assist_budget_hint"))));
    } else if (id === "gemini") {
      f.auth = h("select", {}, ["key", "login"].map((v) => h("option", { value: v, selected: (c.auth || "key") === v }, t("assist_auth_" + v))));
      limit.push(h("label", {}, t("assist_auth")), h("div", {}, f.auth, h("div", { class: "small muted" }, t("assist_auth_hint"))));
      f.max_turns = h("input", { type: "number", min: "0", step: "10", style: "width:7em", value: c.max_turns ?? 60 });
      limit.push(h("label", {}, t("assist_turns")), h("div", {}, f.max_turns, h("div", { class: "small muted" }, t("assist_turns_hint"))));
    } else if (id === "antigravity") {
      f.max_minutes = h("input", { type: "number", min: "0", step: "5", style: "width:7em", value: c.max_minutes ?? 20 });
      limit.push(h("label", {}, t("assist_minutes")), h("div", {}, f.max_minutes, h("div", { class: "small muted" }, t("assist_minutes_hint"))));
    } else if (id === "codex") {
      limit.push(h("div", { class: "small muted", style: "grid-column: 1 / -1" }, t("assist_codex_hint")));
    }
    agentRows[id] = h("div", { class: "card form" },
      h("label", {}, t("assist_command")), h("div", {}, f.command,
        h("div", { class: "small muted" }, a.available ? t("assist_found", { cmd: a.command }) : t("assist_none", agentWords(id)))),
      h("label", {}, t("assist_mode")), f.mode,
      h("label", {}, t("assist_model")), f.model, ...limit);
  }
  const agentSel = h("select", { onchange: () => { for (const id of agentIds) agentRows[id].hidden = id !== agentSel.value; } },
    agentIds.map((id) => h("option", { value: id, selected: (sa.agent || "claude") === id },
      `${(ai.agents[id] || {}).program || id}${(ai.agents[id] || {}).available ? "" : " —"}`)));
  for (const id of agentIds) agentRows[id].hidden = id !== agentSel.value;
  const assistSettings = () => {
    const out = { agent: agentSel.value };
    for (const [id, f] of Object.entries(agentConf)) {
      out[id] = { command: f.command.value.trim(), mode: f.mode.value, model: f.model.value.trim() };
      if (f.max_budget_usd) out[id].max_budget_usd = Math.max(+f.max_budget_usd.value || 0, 0);
      if (f.max_turns) out[id].max_turns = Math.max(Math.round(+f.max_turns.value || 0), 0);
      if (f.auth) out[id].auth = f.auth.value;
      if (f.max_minutes) out[id].max_minutes = Math.max(Math.round(+f.max_minutes.value || 0), 0);
    }
    return out;
  };
  const prices = h("textarea", { rows: 4, style: "width:100%;font-family:var(--mono)", placeholder: "gemini-3.8-flash 0.30 2.50" },
    Object.entries(s.prices || {}).map(([m, [i, o]]) => `${m} ${i} ${o}`).join("\n"));
  main.append(h("div", { class: "page" }, h("h1", {}, t("settings")),
    h("h2", {}, t("s_projects")), h("div", { class: "card" }, root),
    h("h2", {}, t("s_output")), h("div", { class: "card" }, outDir, h("div", { class: "small muted" }, t("s_output_hint"))),
    h("h2", {}, t("s_calibre")), h("div", { class: "card" }, calibreLib, h("div", { class: "small muted" }, t("s_calibre_hint"))),
    h("h2", {}, t("s_design")), h("div", { class: "card form" },
      h("label", {}, t("kind_essay")), designEssay, h("label", {}, t("kind_book")), designBook,
      h("div", { class: "small muted", style: "grid-column: 1 / -1" }, t("s_design_hint"))),
    h("h2", {}, t("s_interface")), h("div", { class: "card form" }, h("label", {}, t("s_theme")), theme),
    h("h2", {}, t("s_providers")), h("div", { class: "card form" }, provRows),
    h("h2", {}, t("s_tasks")), h("div", { class: "card form" }, taskRows),
    h("h2", {}, t("s_assist")), h("div", { class: "card form" },
      h("label", {}, t("assist_agent")), agentSel,
      h("div", { class: "small muted", style: "grid-column: 1 / -1" }, t("s_assist_hint"))),
    ...agentIds.map((id) => agentRows[id]),
    h("h2", {}, t("s_prices")), h("div", { class: "card" }, prices, h("div", { class: "small muted" }, t("prices_hint"))),
    h("h2", {}, t("s_glossaries")), await glossaryCard(),
    h("div", { class: "actions" }, h("button", { class: "primary", onclick: async () => {
      const providers = {};
      for (const pv of Object.keys(keys)) { providers[pv] = {}; if (keys[pv].value) providers[pv].api_key = keys[pv].value; if (bases[pv]) providers[pv].base_url = bases[pv].value; }
      const tasks = {};
      for (const [tk, { prov, model }] of Object.entries(taskInputs)) tasks[tk] = { provider: prov.value, model: model.value.trim() };
      const pr = {};
      for (const line of prices.value.split("\n")) { const [m, i, o] = line.trim().split(/\s+/); if (m && !isNaN(+i) && !isNaN(+o)) pr[m] = [+i, +o]; }
      try {
        await api.put("/api/settings", { root: root.value.trim(), output_dir: outDir.value.trim(), calibre_library: calibreLib.value.trim(), providers, tasks, prices: pr,
          design: { essay: designEssay.value, book: designBook.value },
          assist: assistSettings() });
        applyTheme(theme.value);
        await assistInfo();
        toast(t("saved")); route();
      } catch (e) { fail(e); }
    } }, t("save")))));
}
