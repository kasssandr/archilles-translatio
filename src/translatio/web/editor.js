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
      if (dm) { ranges.push([base, base, L.def]); ranges.push([base, base + dm[0].length, M.defnum]); }
      else if (note) ranges.push([base, base, L.def]);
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
  update(u) { if (u.docChanged || u.viewportChanged) this.decorations = buildSyntax(u.view); }
}, { decorations: (v) => v.decorations });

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

export function createEditor(parent, { doc = "", onChange, onBubble, onScroll, onNote, onSelect, onBookmark } = {}) {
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
        syntaxPlugin, itemsField, flashField, tips,
        spell.of(EditorView.contentAttributes.of({ spellcheck: "false" })),
        EditorView.updateListener.of((u) => {
          if (u.docChanged && onChange) onChange(u);
          if (u.selectionSet && onSelect) onSelect(u);
        }),
        EditorView.domEventHandlers({
          mousedown(ev) {
            const b = ev.target.closest && ev.target.closest(".bubble");
            if (b && onBubble) { onBubble(b.dataset.item); ev.preventDefault(); return true; }
            return false;
          },
        }),
      ],
    }),
  });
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
