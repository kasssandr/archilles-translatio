// The master editor: plain Markdown underneath, the marks made legible on top,
// findings and notes as underlines with a bubble at their end.
import {
  EditorState, EditorSelection, StateField, StateEffect, RangeSetBuilder, EditorView, Decoration, ViewPlugin, Compartment,
  WidgetType, keymap, drawSelection, hoverTooltip, defaultKeymap, history, historyKeymap,
  search, searchKeymap, highlightSelectionMatches,
} from "./vendor/codemirror.js";

// ----- the marks of the master, made legible ---------------------------------

const RX = {
  page: /\[p\. [^\]\n]+\]/g,
  region: /\[region: [^\]\n]+\]/g,
  // every [^N] but a definition's marker at the line's start; also before a colon
  ref: /(?:(?<!^)|(?=\[\^\d+\](?!:)))\[\^\d+\]/g,
  italic: /(?<![\\*])\*(?![\s*])([^*\n]+?)(?<![\s\\*])\*(?!\*)/g,
  bold: /(?<![\\*])\*\*(?=[^\s*])([^\n]+?)(?<=[^\s\\*])\*\*(?!\*)/g,
  dnt: /<dnt>[\s\S]*?<\/dnt>/g,
};
const M = {
  page: Decoration.mark({ class: "t-page" }), region: Decoration.mark({ class: "t-region" }),
  ref: Decoration.mark({ class: "t-ref" }), it: Decoration.mark({ class: "t-it" }), b: Decoration.mark({ class: "t-b" }),
  syntax: Decoration.mark({ class: "t-syntax" }), dnt: Decoration.mark({ class: "t-dnt" }),
  defnum: Decoration.mark({ class: "t-defnum" }),
};
const L = {
  front: Decoration.line({ class: "t-front" }), def: Decoration.line({ class: "t-def" }),
  defDim: Decoration.line({ class: "t-def t-dim" }),
  gap: Decoration.line({ class: "t-gap" }),
  par: Decoration.line({ class: "t-par" }),
  h: [1, 2, 3, 4, 5, 6].map((n) => Decoration.line({ class: `t-h t-h${Math.min(n, 3)}` })),
};

function frontEnd(doc) {
  if (doc.lines < 2 || doc.line(1).text !== "---") return 0;
  for (let i = 2; i <= Math.min(doc.lines, 80); i++) if (doc.line(i).text === "---") return i;
  return 0;
}

const MARK_LINE = /^\s*(?:\[p\. [^\]\n]+\]|\[region: [^\]\n]+\])\s*$/;
const NOT_PAR = /^(?:#{1,6} |\[\^\d+\]:|\s*(?:[-*+]|\d+[.)])\s|>|\||!\[)/;
const isPar = (text) => !!text.trim() && !NOT_PAR.test(text) && !MARK_LINE.test(text);

// Whether line n belongs to a note: its first line "[^N]:", the lines that run
// on from it (also after a backslash at the end of a line, Markdown's hard line
// break), and a paragraph indented by four blanks or a tab after a blank line,
// Pandoc's further paragraph of a note. Scriptor sets them all in the note.
const DEF_LINE = /^\[\^\d+\]:/;
const INDENTED = /^(?: {4}|\t)/;
function inNote(doc, n, fEnd) {
  for (let k = n, steps = 0; k > fEnd && steps < 500; steps++) {
    const tx = doc.line(k).text;
    if (DEF_LINE.test(tx)) return true;
    if (k - 1 <= fEnd) return false;
    if (doc.line(k - 1).text.trim()) { k -= 1; continue; }
    // the line opens a block: a note goes on only where it is indented
    if (!INDENTED.test(tx)) return false;
    k -= 1;
    while (k > fEnd && !doc.line(k).text.trim()) k -= 1;
  }
  return false;
}

// The first paragraph after a heading or after the header: blank lines and
// marks on a line of their own between them do not count.
function firstAfterHead(doc, n, fEnd) {
  for (let k = n - 1; k >= 1; k--) {
    if (k <= fEnd) return true;
    const tx = doc.line(k).text;
    if (!tx.trim() || MARK_LINE.test(tx)) continue;
    return /^#{1,6} /.test(tx);
  }
  return true;
}

function buildSyntax(view) {
  const ranges = [];
  const doc = view.state.doc, fEnd = frontEnd(doc);
  const def = view.state.field(notesField, false)?.on ? L.defDim : L.def;
  for (const { from, to } of view.visibleRanges) {
    for (let pos = from; pos <= to;) {
      const line = doc.lineAt(pos), text = line.text, base = line.from;
      if (line.number <= fEnd) { ranges.push([base, base, L.front]); pos = line.to + 1; continue; }
      // the blank line between paragraphs: its height can be set apart from the leading
      if (!text.trim()) { ranges.push([base, base, L.gap]); pos = line.to + 1; continue; }
      // a paragraph of running text gets the first-line indent, as in a book:
      // not the first after a heading or the header, not headings, marks on a
      // line of their own, note definitions, lists, quotations, tables, images
      const note = inNote(doc, line.number, fEnd);
      if (!note && isPar(text) && !firstAfterHead(doc, line.number, fEnd)) ranges.push([base, base, L.par]);
      const hm = /^(#{1,6}) /.exec(text);
      if (hm) { ranges.push([base, base, L.h[hm[1].length - 1]]); ranges.push([base, base + hm[1].length, M.syntax]); }
      const dm = /^\[\^(\d+)\]:/.exec(text);
      if (dm) { ranges.push([base, base, def]); ranges.push([base, base + dm[0].length, M.defnum]); }
      else if (note) ranges.push([base, base, def]);
      // the backslash that breaks the line (verse, a note's next paragraph): shown, but dimmed
      if (text.endsWith("\\") && !text.endsWith("\\\\")) ranges.push([line.to - 1, line.to, M.syntax]);
      for (const [rx, deco] of [[RX.page, M.page], [RX.region, M.region], [RX.ref, M.ref], [RX.dnt, M.dnt]]) {
        rx.lastIndex = 0;
        for (let m; (m = rx.exec(text));) ranges.push([base + m.index, base + m.index + m[0].length, deco]);
      }
      // bold first; italics are then looked for in the text with the bold marks blanked
      RX.bold.lastIndex = 0;
      let rest = text;
      for (let m; (m = RX.bold.exec(text));) {
        const s = base + m.index, e = s + m[0].length;
        ranges.push([s, s + 2, M.syntax], [s + 2, e - 2, M.b], [e - 2, e, M.syntax]);
        rest = rest.slice(0, m.index) + "  " + rest.slice(m.index + 2, m.index + m[0].length - 2) + "  " + rest.slice(m.index + m[0].length);
      }
      RX.italic.lastIndex = 0;
      for (let m; (m = RX.italic.exec(rest));) {
        const s = base + m.index, e = s + m[0].length;
        ranges.push([s, s + 1, M.syntax], [s + 1, e - 1, M.it], [e - 1, e, M.syntax]);
      }
      pos = line.to + 1;
    }
  }
  ranges.sort((a, b) => a[0] - b[0] || (a[2].startSide ?? 0) - (b[2].startSide ?? 0) || a[1] - b[1]);
  const b = new RangeSetBuilder();
  for (const [s, e, d] of ranges) { try { b.add(s, e, d); } catch (_) { /* overlapping order */ } }
  return b.finish();
}

const syntaxPlugin = ViewPlugin.fromClass(class {
  constructor(view) { this.decorations = buildSyntax(view); }
  update(u) {
    if (u.docChanged || u.viewportChanged || u.startState.field(notesField).on !== u.state.field(notesField).on)
      this.decorations = buildSyntax(u.view);
  }
}, { decorations: (v) => v.decorations });

// ----- the notes at their references -------------------------------------------
//
// A note is defined far from where it is referred to: at the text's end, as
// Pandoc wants it. Whether a note belongs to its sentence, and says what it
// should there, is read with both together. Over a reference its note shows;
// Ctrl+click goes from the reference to the note and from the note's number
// back; and the notes can stand below each paragraph that refers to them,
// where a click opens them for editing, while their definitions at the end are
// dimmed.

const DEF_START = /^\[\^(\d+)\]:[ \t]*/;
const indexes = new WeakMap();

// The notes' definitions (number -> where, and its paragraphs of lines) and the
// blocks of text that refer to notes (where they end, which notes), in one pass.
function noteIndex(doc) {
  let idx = indexes.get(doc);
  if (idx) return idx;
  const defs = new Map(), blocks = [], fEnd = frontEnd(doc);
  let cur = null, blank = false, block = null;
  const endBlock = () => { if (block && block.refs.length) blocks.push(block); block = null; };
  for (let n = fEnd + 1; n <= doc.lines; n++) {
    const line = doc.line(n), tx = line.text;
    const m = DEF_START.exec(tx);
    if (m) {
      endBlock();
      cur = { n: m[1], from: line.from, body: line.from + m[0].length, to: line.to, paras: [[tx.slice(m[0].length)]] };
      if (!defs.has(m[1])) defs.set(m[1], cur);
      blank = false;
      continue;
    }
    if (!tx.trim()) { blank = true; endBlock(); continue; }
    if (cur && (!blank || INDENTED.test(tx))) {          // the note goes on
      if (blank) cur.paras.push([tx.trim()]); else cur.paras[cur.paras.length - 1].push(tx.trim());
      cur.to = line.to; blank = false;
      continue;
    }
    cur = null; blank = false;
    if (!block) block = { refs: [], end: line.to };
    RX.ref.lastIndex = 0;
    for (let r; (r = RX.ref.exec(tx));) { const k = r[0].slice(2, -1); if (!block.refs.includes(k)) block.refs.push(k); }
    block.end = line.to;
  }
  endBlock();
  idx = { defs, blocks };
  indexes.set(doc, idx);
  return idx;
}

// A note's text for reading: its lines broken where a backslash breaks them.
const noteText = (d) => d.paras.map((ls) => ls.map((l) => l.replace(/\\$/, "")).join("\n")).join("\n\n");

// A note's text for editing: as in the master, without the indents of its
// further paragraphs; and back again. A line that would leave the note, after a
// blank line or by looking like a definition, is indented.
const noteSource = (d) => d.paras.map((ls) => ls.join("\n")).join("\n\n");
function toMaster(value) {
  const lines = value.replace(/\r\n?/g, "\n").trimStart().replace(/[\s\\]+$/, "").split("\n");
  return lines.map((l, i) => {
    if (!l.trim()) return "";
    return i && (!lines[i - 1].trim() || DEF_LINE.test(l.trimStart())) ? "    " + l.trimStart() : l;
  }).join("\n");
}

// Where a character of the note as read stands in the note as edited, which
// has a backslash more at the end of each broken line.
function sourceOffset(d, offset) {
  let read = 0, src = 0;
  for (const line of noteSource(d).split("\n")) {
    const shown = line.replace(/\\$/, "").length;
    if (offset <= read + shown) return src + offset - read;
    read += shown + 1; src += line.length + 1;
  }
  return Math.max(0, src - 1);
}

// The character of a note's text under the pointer, or null.
function charAt(body, ev) {
  const p = document.caretPositionFromPoint?.(ev.clientX, ev.clientY);
  if (p) return body.contains(p.offsetNode) ? p.offset : null;
  const r = document.caretRangeFromPoint?.(ev.clientX, ev.clientY);
  return r && body.contains(r.startContainer) ? r.startOffset : null;
}

// Editing a note below its paragraph. Every change goes into the definition at
// once, so that saving, undoing and leaving the page work as for the text.
function editNote(view, row, ev) {
  const n = row.dataset.note, body = row.querySelector(".t-fn-text");
  const def = () => noteIndex(view.state.doc).defs.get(n);
  const d = def();
  if (!d || !body) return;
  const caret = sourceOffset(d, charAt(body, ev) ?? noteText(d).length);
  const ta = document.createElement("textarea");
  ta.className = "t-fn-edit"; ta.rows = 1;
  ta.setAttribute("aria-label", view.state.field(notesField).say("note_edit", { n }));
  ta.value = noteSource(d);
  let held = ta.value, writing = false, closed = false;   // held: the note's text in the master
  const fit = () => { ta.style.height = "auto"; ta.style.height = `${ta.scrollHeight + 2}px`; view.requestMeasure(); };
  const close = () => {
    if (closed) return;
    closed = true;
    const now = def();
    body.textContent = now ? noteText(now) : view.state.field(notesField).say("note_missing");
    ta.replaceWith(body);
    view.requestMeasure();
    view.plugin(notesFollow)?.soon();
  };
  ta.addEventListener("input", () => {
    const now = def();
    if (!now) { close(); return; }
    const old = view.state.sliceDoc(now.body, now.to);
    let text = toMaster(ta.value), a = 0, b = 0;
    if (now.body === now.from + `[^${n}]:`.length) text = " " + text;
    // only what differs is replaced: places anchored in the note stay
    while (a < old.length && a < text.length && old[a] === text[a]) a++;
    while (b < old.length - a && b < text.length - a && old[old.length - 1 - b] === text[text.length - 1 - b]) b++;
    if (old !== text) {
      writing = true;
      try {
        view.dispatch({ changes: { from: now.body + a, to: now.to - b, insert: text.slice(a, text.length - b) }, userEvent: "input.type" });
      } finally { writing = false; }
      const after = def();
      if (after) held = noteSource(after);
    }
    fit();
  });
  ta.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if (e.key === "Escape" || (e.key === "Enter" && (e.ctrlKey || e.metaKey))) {
      e.preventDefault(); e.stopPropagation(); close(); view.focus();
    } else if (e.key === "Enter") {
      // a new line in a note is a backslash at the end of the line before
      e.preventDefault();
      document.execCommand("insertText", false, "\\\n");
    }
  });
  // another window in front, the PDF say, does not close it
  ta.addEventListener("blur", () => { if (document.activeElement !== ta) close(); });
  // the note changed elsewhere meanwhile: that text shows here
  ta.follow = () => {
    if (writing) return;
    const now = def(), text = now ? noteSource(now) : null;
    if (text !== null && text !== held) { ta.value = held = text; fit(); }
  };
  ta.gone = close;
  body.replaceWith(ta);
  fit();
  ta.focus({ preventScroll: true });
  ta.setSelectionRange(caret, caret);
}

function noteLine(n, d, say) {
  const row = document.createElement("div");
  row.className = d ? "t-fn" : "t-fn t-fn-missing";
  row.dataset.note = n;
  const num = document.createElement("span"); num.className = "t-fn-num"; num.textContent = n;
  num.title = say("note_jump");
  const body = document.createElement("span"); body.className = "t-fn-text";
  body.textContent = d ? noteText(d) : say("note_missing");
  if (d) body.title = say("note_click");
  row.append(num, body);
  return row;
}

class NotesWidget extends WidgetType {
  constructor(items, say) { super(); this.items = items; this.say = say; this.key = JSON.stringify(items); }
  eq(o) { return o.key === this.key; }
  toDOM() {
    const box = document.createElement("div");
    box.className = "t-fn-block";
    for (const [n, d] of this.items) box.append(noteLine(n, d, this.say));
    return box;
  }
  // what happens in an open note is not the editor's
  ignoreEvent(ev) { return !!(ev.target.closest && ev.target.closest(".t-fn-edit")); }
  // scrolled far away or switched off: the text is in the master already
  destroy(dom) { const ta = dom.querySelector(".t-fn-edit"); if (ta) setTimeout(() => ta.gone(), 0); }
}

const notesMode = StateEffect.define(), notesRefresh = StateEffect.define();

function noteWidgets(doc, say) {
  const { defs, blocks } = noteIndex(doc);
  return Decoration.set(blocks.map((b) => Decoration.widget({
    widget: new NotesWidget(b.refs.map((k) => { const d = defs.get(k); return [k, d ? { paras: d.paras } : null]; }), say),
    block: true, side: 1,
  }).range(b.end)));
}

// Block widgets may come only from a state field. Typing moves them along;
// a moment after, they are made anew from the text, but not while one of them
// is open for editing.
const notesSay = StateEffect.define();
const notesField = StateField.define({
  create: () => ({ on: false, say: (k, p = {}) => k.replace(/\{(\w+)\}/g, (_, x) => p[x] ?? ""), deco: Decoration.none }),
  update(val, tr) {
    let { on, say } = val, rebuild = false;
    for (const e of tr.effects) {
      if (e.is(notesMode)) { on = e.value; rebuild = true; }
      if (e.is(notesSay)) say = e.value;
      if (e.is(notesRefresh)) rebuild = true;
    }
    if (!on) return val.on || say !== val.say ? { on, say, deco: Decoration.none } : val;
    if (rebuild) return { on, say, deco: noteWidgets(tr.state.doc, say) };
    if (tr.docChanged) return { on, say, deco: val.deco.map(tr.changes) };
    return say !== val.say ? { ...val, say } : val;
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.deco),
});

const notesFollow = ViewPlugin.fromClass(class {
  constructor(view) { this.view = view; this.timer = null; }
  open() { return this.view.dom.querySelector(".t-fn-edit"); }
  update(u) {
    if (!u.docChanged || !u.state.field(notesField).on) return;
    this.open()?.follow();
    this.soon();
  }
  soon() {
    clearTimeout(this.timer);
    if (this.dead) return;
    this.timer = setTimeout(() => { if (!this.open()) this.view.dispatch({ effects: notesRefresh.of(null) }); }, 400);
  }
  destroy() { this.dead = true; clearTimeout(this.timer); }
});

// The reference under pos: [from, to, number], or null.
function refAt(doc, pos) {
  const line = doc.lineAt(pos);
  RX.ref.lastIndex = 0;
  for (let m; (m = RX.ref.exec(line.text));) {
    const s = line.from + m.index, e = s + m[0].length;
    if (pos >= s && pos <= e) return [s, e, m[0].slice(2, -1)];
  }
  return null;
}

const refTips = hoverTooltip((view, pos) => {
  const ref = refAt(view.state.doc, pos);
  if (!ref) return null;
  const say = view.state.field(notesField).say, d = noteIndex(view.state.doc).defs.get(ref[2]);
  return {
    pos: ref[0], end: ref[1], above: true,
    create() {
      const dom = document.createElement("div");
      dom.className = "t-tip t-fn-tip";
      const k = document.createElement("span"); k.className = "k"; k.textContent = say("note_tip", { n: ref[2] });
      const body = document.createElement("div"); body.className = d ? "t-fn-text" : "t-fn-text t-fn-missing";
      body.textContent = d ? noteText(d) : say("note_missing");
      dom.append(k, body);
      return { dom };
    },
  };
}, { hideOnChange: true });

function goNote(view, from, to) {
  view.dispatch({ selection: { anchor: from }, effects: [EditorView.scrollIntoView(from, { y: "center" }),
    flashEffect.of([from, Math.max(to, from + 1)])] });
  view.focus();
  setTimeout(() => view.dispatch({ effects: flashEffect.of(null) }), 1300);
}

// From a reference to its note; from a note's number to its first reference.
function jumpNote(view, pos) {
  const doc = view.state.doc, line = doc.lineAt(pos), m = DEF_START.exec(line.text);
  if (m && pos <= line.from + m[0].length) {
    const re = new RegExp(`\\[\\^${m[1]}\\]`, "g"), text = doc.toString();
    for (let r; (r = re.exec(text));) {
      const l = doc.lineAt(r.index);
      if (r.index === l.from && text[r.index + r[0].length] === ":") continue;   // a definition
      goNote(view, r.index, r.index + r[0].length);
      return true;
    }
    return false;
  }
  const ref = refAt(doc, pos);
  const d = ref && noteIndex(doc).defs.get(ref[2]);
  if (!d) return false;
  goNote(view, d.from, d.to);
  return true;
}

// ----- findings and notes ----------------------------------------------------

const setItems = StateEffect.define();
const SYMBOL = { error: "!", hint: "i", note: "✎", question: "?", bookmark: "⚑" };

class Bubble extends WidgetType {
  constructor(item) { super(); this.item = item; }
  eq(o) { return o.item.id === this.item.id && o.item.kind === this.item.kind; }
  toDOM() {
    const s = document.createElement("span");
    s.className = `bubble ${this.item.kind}`;
    s.textContent = SYMBOL[this.item.kind] || "•";
    s.dataset.item = this.item.id;
    s.title = this.item.text;
    return s;
  }
  ignoreEvent() { return false; }
}

const itemsField = StateField.define({
  create: () => ({ items: [], deco: Decoration.none }),
  update(val, tr) {
    for (const e of tr.effects) if (e.is(setItems)) return build(e.value, tr.state.doc.length);
    if (!tr.docChanged) return val;
    const items = val.items.map((it) => ({ ...it, from: tr.changes.mapPos(it.from, 1), to: tr.changes.mapPos(it.to, -1) }));
    return { items, deco: val.deco.map(tr.changes) };
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.deco),
});

function build(items, len) {
  const ok = items.filter((it) => it.from >= 0 && it.to <= len && it.from <= it.to)
    .sort((a, b) => a.from - b.from || a.to - b.to);
  const ranges = [];
  for (const it of ok) {
    const cls = it.kind === "error" ? "f-error" : it.kind === "hint" ? "f-hint" : `n-${it.kind}`;
    if (it.to > it.from) ranges.push(Decoration.mark({ class: cls }).range(it.from, it.to));
    ranges.push(Decoration.widget({ widget: new Bubble(it), side: 1 }).range(it.to));
  }
  return { items: ok, deco: Decoration.set(ranges, true) };
}

const tips = hoverTooltip((view, pos) => {
  const hit = view.state.field(itemsField).items.filter((it) => it.from <= pos && pos <= it.to);
  if (!hit.length) return null;
  return {
    pos: hit[0].from, end: hit[0].to, above: true,
    create() {
      const dom = document.createElement("div");
      dom.className = "t-tip";
      for (const it of hit) {
        const k = document.createElement("span"); k.className = "k"; k.textContent = it.label || it.kind;
        const p = document.createElement("div"); p.append(k, it.text);
        dom.append(p);
      }
      return { dom };
    },
  };
}, { hideOnChange: true });

const flashEffect = StateEffect.define();
const flashField = StateField.define({
  create: () => Decoration.none,
  update(d, tr) {
    for (const e of tr.effects) if (e.is(flashEffect))
      return e.value ? Decoration.set([Decoration.mark({ class: "n-flash" }).range(e.value[0], e.value[1])]) : Decoration.none;
    return d.map(tr.changes);
  },
  provide: (f) => EditorView.decorations.from(f),
});

// ----- markup by keyboard ----------------------------------------------------

// Wrap the selection (or the word at the cursor) in a mark, or take the mark
// away if it is already there.
function toggleMark(mark) {
  return (view) => {
    const { state } = view, n = mark.length;
    const tr = state.changeByRange((r) => {
      let { from, to } = r;
      if (from === to) { const w = state.wordAt(from); if (w) ({ from, to } = w); }
      // Runs of stars around the word: italics are an odd run (1 or 3), bold a run of 2 or more.
      const run = (a, b, step) => { let k = 0; while (state.sliceDoc(a + step * k, b + step * k) === "*") k++; return k; };
      const lb = run(from - 1, from, -1), la = run(to, to + 1, 1);
      const has = n === 1 ? lb % 2 === 1 && la % 2 === 1 : lb >= 2 && la >= 2;
      const inner = state.sliceDoc(from, to);
      if (has)
        return { changes: [{ from: from - n, to: from }, { from: to, to: to + n }], range: EditorSelection.range(from - n, to - n) };
      if (inner.length > 2 * n && inner.startsWith(mark) && inner.endsWith(mark))
        return { changes: [{ from, to: from + n }, { from: to - n, to }], range: EditorSelection.range(from, to - 2 * n) };
      if (from === to)
        return { changes: { from, insert: mark + mark }, range: EditorSelection.cursor(from + n) };
      return { changes: [{ from, insert: mark }, { from: to, insert: mark }], range: EditorSelection.range(from + n, to + n) };
    });
    view.dispatch(state.update(tr, { scrollIntoView: true, userEvent: "input" }));
    return true;
  };
}

// Insert a page mark at the cursor: the label after the last one before it,
// as a block of its own on an empty line, otherwise inside the paragraph.
function insertPageMark(view) {
  const { state } = view, at = state.selection.main.head;
  const before = state.sliceDoc(0, at);
  let last = null;
  for (const m of before.matchAll(/\[p\. ([^\]\n]+)\]/g)) last = m[1];
  const label = last == null ? "1" : /^\d+$/.test(last) ? String(+last + 1) : last + "+";
  const line = state.doc.lineAt(at);
  let insert = `[p. ${label}]`;
  if (line.text.trim() === "") {
    const prevEmpty = line.number === 1 || state.doc.line(line.number - 1).text.trim() === "";
    const nextEmpty = line.number === state.doc.lines || state.doc.line(line.number + 1).text.trim() === "";
    insert = (prevEmpty ? "" : "\n") + insert + (nextEmpty ? "" : "\n");
  } else {
    const l = state.sliceDoc(at - 1, at), r = state.sliceDoc(at, at + 1);
    insert = (l && !/\s/.test(l) ? " " : "") + insert + (r && !/\s/.test(r) ? " " : "");
  }
  view.dispatch({ changes: { from: at, insert }, selection: { anchor: at + insert.length }, scrollIntoView: true, userEvent: "input" });
  return true;
}

const markupKeys = [
  { key: "Mod-i", run: toggleMark("*"), preventDefault: true },
  { key: "Mod-b", run: toggleMark("**"), preventDefault: true },
  { key: "Mod-Alt-p", run: insertPageMark, preventDefault: true },
];

// ----- the editor ------------------------------------------------------------

export function createEditor(parent, { doc = "", onChange, onBubble, onScroll, onNote, onSelect, onBookmark, say } = {}) {
  const spell = new Compartment();   // the browser's spelling check, off unless asked for
  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc,
      extensions: [
        history(), drawSelection(), search({ top: true }), highlightSelectionMatches(),
        keymap.of([...markupKeys,
          // a note on the selection, as in Word and Google Docs
          { key: "Mod-Alt-m", run: () => { if (onNote) onNote(); return !!onNote; }, preventDefault: true },
          { key: "Mod-Alt-b", run: () => { if (onBookmark) onBookmark(); return !!onBookmark; }, preventDefault: true },
          ...defaultKeymap, ...historyKeymap, ...searchKeymap]),
        EditorView.lineWrapping, EditorView.perLineTextDirection.of(true),
        notesField, notesFollow, syntaxPlugin, itemsField, flashField, tips, refTips,
        spell.of(EditorView.contentAttributes.of({ spellcheck: "false" })),
        EditorView.updateListener.of((u) => {
          if (u.docChanged && onChange) onChange(u);
          if (u.selectionSet && onSelect) onSelect(u);
        }),
        EditorView.domEventHandlers({
          mousedown(ev, v) {
            const b = ev.target.closest && ev.target.closest(".bubble");
            if (b && onBubble) { onBubble(b.dataset.item); ev.preventDefault(); return true; }
            // a note below its paragraph: opened for editing; its number, or
            // Ctrl+click, goes to its definition
            const fn = ev.target.closest && ev.target.closest(".t-fn[data-note]");
            if (fn && ev.button === 0) {
              ev.preventDefault();
              const d = noteIndex(v.state.doc).defs.get(fn.dataset.note);
              if (d && (ev.ctrlKey || ev.metaKey || ev.target.closest(".t-fn-num"))) goNote(v, d.from, d.to);
              else if (d) editNote(v, fn, ev);
              return true;
            }
            if ((ev.ctrlKey || ev.metaKey) && ev.button === 0) {
              const pos = v.posAtCoords({ x: ev.clientX, y: ev.clientY });
              if (pos != null && jumpNote(v, pos)) { ev.preventDefault(); return true; }
            }
            return false;
          },
        }),
      ],
    }),
  });
  if (say) view.dispatch({ effects: notesSay.of(say) });
  parent.cmEditorView = view;   // for tests and the browser console
  if (onScroll) view.scrollDOM.addEventListener("scroll", () => onScroll(view), { passive: true });
  return {
    view,
    text: () => view.state.doc.toString(),
    setDoc(text) {
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } });
    },
    replace(from, to, text) {
      view.dispatch({ changes: { from, to, insert: text }, userEvent: "input" });
    },
    setItems(items) { view.dispatch({ effects: setItems.of(items) }); },
    // the notes below the paragraphs that refer to them
    setNotesInline(on) { view.dispatch({ effects: notesMode.of(!!on) }); },
    setSpell(on, lang) {
      view.dispatch({ effects: spell.reconfigure(EditorView.contentAttributes.of(on
        ? { spellcheck: "true", lang: lang || "", autocorrect: "off", autocapitalize: "off" } : { spellcheck: "false" })) });
    },
    selection() { const r = view.state.selection.main; return { from: r.from, to: r.to }; },
    // the first character at the top of the view: where one is reading
    topPos() {
      const r = view.scrollDOM.getBoundingClientRect(), c = view.contentDOM.getBoundingClientRect();
      const at = view.posAtCoords({ x: c.left + 4, y: Math.max(r.top, c.top) + 4 }, false);
      return Math.max(0, Math.min(at ?? 0, view.state.doc.length));
    },
    // back to a place: that character at the top of the view, the cursor where it was
    goTo(pos, cursor = pos) {
      const len = view.state.doc.length;
      pos = Math.max(0, Math.min(pos, len)); cursor = Math.max(0, Math.min(cursor, len));
      view.dispatch({ selection: { anchor: cursor }, effects: EditorView.scrollIntoView(pos, { y: "start", yMargin: 4 }) });
    },
    reveal(from, to = from) {
      view.dispatch({ selection: { anchor: from }, effects: [EditorView.scrollIntoView(from, { y: "center" }),
        flashEffect.of([from, Math.max(to, from + 1)])] });
      view.focus();
      setTimeout(() => view.dispatch({ effects: flashEffect.of(null) }), 1300);
    },
  };
}
