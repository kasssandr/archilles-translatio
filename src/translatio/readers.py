"""Sources other than PDF, read straight into a master: Markdown and plain
text, DOCX, EPUB, and Kindle books (AZW3, MOBI) by way of Calibre.

Every format goes through the same door: what comes out is a master in
Markdown with the marks Translatio knows (``[^N]`` notes, ``[p. N]`` page
marks where the source names its printed pages), and from there the way is
the same for all. What the formats differ in is only how much the master
stage still has to do.

* **Markdown, text**: taken as they are; a header is added when missing.
* **DOCX**: paragraphs, headings by their style, italics and bold, footnotes
  and endnotes as numbered notes. Word has no printed pages, so no page marks.
* **EPUB**: the spine in reading order, headings, italics and bold, notes
  (EPUB 3 ``noteref``/``footnote`` as well as plain links to a notes file),
  and page marks from the page list or the page breaks, if the book has them.
* **Kindle**: converted to EPUB by Calibre's ``ebook-convert`` when Calibre
  is installed. Files with copy protection are not touched.
"""

from __future__ import annotations

import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import unquote

from lxml import etree

PDF = (".pdf",)
TEXT = (".md", ".markdown", ".txt")
DOCX = (".docx",)
EPUB = (".epub",)
KINDLE = (".azw3", ".azw", ".mobi")
ACCEPTED = PDF + TEXT + DOCX + EPUB + KINDLE


class ReadError(Exception):
    pass


def kind(path: Path) -> str:
    s = path.suffix.lower()
    for name, group in (("pdf", PDF), ("text", TEXT), ("docx", DOCX), ("epub", EPUB), ("kindle", KINDLE)):
        if s in group:
            return name
    raise ReadError(f"Translatio cannot read {s or 'this file'}")


def _format_version() -> str:
    try:
        from scriptor.reflow.regions import FORMAT_VERSION
        return FORMAT_VERSION
    except ImportError:
        return "0.7.0"


def _yaml(value: str) -> str:
    value = " ".join(str(value).split())
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"' if re.search(r"[:#\"'\[\]{}]|^[-?!&*|>%@`]", value) else value


# What a note reference may stand close to (spec §4.3, Spacing): an opening
# bracket, and a quotation mark that opens in one language and closes in
# another, beside which the spacing is left as the text has it.
CLOSE_BEFORE_REF = "([{\"'“‘«»"


def spaced_refs(text: str) -> str:
    """A note reference stands apart from the word before it, as in
    Scriptor's masters: ``afar. [^1] Its``, also before a colon. A
    definition's marker opens its line and stays as it is."""
    return re.sub(r"(?<=[^\s" + re.escape(CLOSE_BEFORE_REF) + r"])(\[\^\d+\])", r" \1", text)


def front_matter(meta: dict, source_format: str, pages: bool) -> str:
    lines = ["---"]
    for key in ("title", "author", "language"):
        if meta.get(key):
            lines.append(f"{key}: {_yaml(meta[key])}")
    lines += [f"format_version: {_format_version()}", f"source_format: {source_format}",
              f"pagination: {'from the source' if pages else 'none'}", "---", ""]
    return "\n".join(lines) + "\n"


def read(path: Path, meta: dict | None = None) -> tuple[str, dict]:
    """The master read from ``path``, and what is known about it:
    ``{"format", "pages", "notes", "title", "author", "language"}``."""
    meta = dict(meta or {})
    k = kind(path)
    if k == "text":
        return _read_text(path, meta)
    if k == "docx":
        body, info = read_docx(path)
    elif k == "epub":
        body, info = read_epub(path)
    elif k == "kindle":
        body, info = _read_kindle(path)
    else:
        raise ReadError("a PDF is read by Scriptor")
    for key in ("title", "author", "language"):
        meta[key] = meta.get(key) or info.get(key) or ""
    body = spaced_refs(body)
    return front_matter(meta, info["format"], info["pages"]) + body.strip() + "\n", {**info, **meta}


# ----- Markdown and plain text -------------------------------------------------

def _read_text(path: Path, meta: dict) -> tuple[str, dict]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        from charset_normalizer import from_bytes
        best = from_bytes(raw).best()
        text = str(best) if best else raw.decode("latin-1")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    pages = bool(re.search(r"\[p\. [^\]\n]+\]", text))
    info = {"format": "markdown" if path.suffix.lower() != ".txt" else "text", "pages": pages,
            "notes": len(set(re.findall(r"^\[\^(\d+)\]:", text, re.M)))}
    if text.startswith("---\n") and "\n---\n" in text[4:]:
        head, rest = text[4:].split("\n---\n", 1)
        add = []
        if not re.search(r"^format_version:", head, re.M):
            add.append(f"format_version: {_format_version()}")
        if not re.search(r"^pagination:", head, re.M):
            add.append(f"pagination: {'from the source' if pages else 'none'}")
        if not re.search(r"^title:", head, re.M) and meta.get("title"):
            add.append(f"title: {_yaml(meta['title'])}")
        head = "\n".join([head.rstrip("\n")] + add)
        return f"---\n{head}\n---\n\n{spaced_refs(rest.lstrip(chr(10)))}", info
    if path.suffix.lower() == ".txt":
        # Plain text: a paragraph per blank-line block; hard line breaks inside
        # a block are joined, unless every line of the file is a paragraph.
        blocks = [b for b in re.split(r"\n\s*\n", text) if b.strip()]
        if len(blocks) == 1 and text.count("\n") > 3:
            blocks = [ln for ln in text.split("\n") if ln.strip()]
        text = "\n\n".join(" ".join(b.split()) for b in blocks)
    return front_matter(meta, info["format"], pages) + spaced_refs(text.strip()) + "\n", info


# ----- inline text with italics and bold -----------------------------------------

class _Inline:
    """Collects text pieces with their italic and bold state and writes them
    out as Markdown: neighbouring pieces of the same kind are joined, spaces
    stay outside the stars."""

    def __init__(self):
        self.parts: list[tuple[str, bool, bool]] = []

    def add(self, text: str, it: bool = False, b: bool = False) -> None:
        if text:
            self.parts.append((text, it, b))

    def raw(self, text: str) -> None:            # a mark: never inside stars
        self.parts.append((text, None, None))

    def empty(self) -> bool:
        return not "".join(p[0] for p in self.parts).strip()

    def markdown(self) -> str:
        merged: list[list] = []
        for text, it, b in self.parts:
            if merged and merged[-1][1] == it and merged[-1][2] == b and it is not None:
                merged[-1][0] += text
            else:
                merged.append([text, it, b])
        out = []
        for text, it, b in merged:
            text = re.sub(r"\s+", " ", text)
            if it is None or not (it or b) or not text.strip():
                out.append(text)
                continue
            lead = text[:len(text) - len(text.lstrip())]
            trail = text[len(text.rstrip()):]
            mark = ("**" if b else "") + ("*" if it else "")
            out.append(f"{lead}{mark}{text.strip()}{mark[::-1]}{trail}")
        return re.sub(r"[ \t]+", " ", "".join(out)).strip()


# ----- DOCX ----------------------------------------------------------------------

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _w(tag: str) -> str:
    return f"{{{W}}}{tag}"


def _on(rpr, tag: str) -> bool:
    if rpr is None:
        return False
    el = rpr.find(_w(tag))
    return el is not None and el.get(_w("val"), "true").lower() not in ("0", "false", "none")


def _docx_xml(z: zipfile.ZipFile, name: str):
    try:
        return etree.fromstring(z.read(name))
    except KeyError:
        return None


def read_docx(path: Path) -> tuple[str, dict]:
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ReadError(f"not a DOCX file: {e}") from e
    with z:
        doc = _docx_xml(z, "word/document.xml")
        if doc is None:
            raise ReadError("not a DOCX file: word/document.xml missing")
        styles = _docx_xml(z, "word/styles.xml")
        notes = {"footnote": _docx_xml(z, "word/footnotes.xml"), "endnote": _docx_xml(z, "word/endnotes.xml")}
        core = _docx_xml(z, "docProps/core.xml")

    levels: dict[str, int] = {}
    char_style: dict[str, tuple[bool, bool]] = {}
    if styles is not None:
        for st in styles.iter(_w("style")):
            sid, name_el = st.get(_w("styleId")), st.find(_w("name"))
            name = (name_el.get(_w("val")) if name_el is not None else "").lower()
            m = re.fullmatch(r"heading (\d)", name)
            lvl = st.find(f"{_w('pPr')}/{_w('outlineLvl')}")
            if m:
                levels[sid] = int(m.group(1))
            elif name == "title":
                levels[sid] = 1
            elif lvl is not None and lvl.get(_w("val"), "").isdigit() and int(lvl.get(_w("val"))) < 6:
                levels[sid] = int(lvl.get(_w("val"))) + 1
            rpr = st.find(_w("rPr"))
            if st.get(_w("type")) == "character" and rpr is not None:
                char_style[sid] = (_on(rpr, "i"), _on(rpr, "b"))

    numbers: dict[tuple[str, str], int] = {}

    def para(p, refs: bool = True) -> str:
        line = _Inline()
        for r in p.iter(_w("r")):
            rpr = r.find(_w("rPr"))
            it, b = _on(rpr, "i"), _on(rpr, "b")
            rs = rpr.find(_w("rStyle")) if rpr is not None else None
            if rs is not None and rs.get(_w("val")) in char_style:
                si, sb = char_style[rs.get(_w("val"))]
                it, b = it or si, b or sb
            for child in r:
                tag = etree.QName(child).localname
                if tag == "t":
                    line.add(child.text or "", it, b)
                elif tag in ("tab", "br", "cr"):
                    line.add(" ")
                elif tag in ("footnoteReference", "endnoteReference") and refs:
                    key = (tag[:-9], child.get(_w("id")))
                    numbers.setdefault(key, len(numbers) + 1)
                    line.raw(f"[^{numbers[key]}]")
        return line.markdown()

    body = doc.find(_w("body"))
    out = []
    for el in body if body is not None else []:
        tag = etree.QName(el).localname
        if tag == "p":
            text = para(el)
            if not text:
                continue
            ps = el.find(f"{_w('pPr')}/{_w('pStyle')}")
            ol = el.find(f"{_w('pPr')}/{_w('outlineLvl')}")
            lvl = levels.get(ps.get(_w("val"))) if ps is not None else None
            if lvl is None and ol is not None and ol.get(_w("val"), "").isdigit() and int(ol.get(_w("val"))) < 6:
                lvl = int(ol.get(_w("val"))) + 1
            out.append(f"{'#' * lvl} {text}" if lvl else text)
        elif tag == "tbl":
            for row in el.iter(_w("tr")):
                cells = [" ".join(t for t in (para(p) for p in tc.iter(_w("p"))) if t) for tc in row.iter(_w("tc"))]
                if any(cells):
                    out.append(" | ".join(cells))

    defs = []
    for (kind_, nid), n in sorted(numbers.items(), key=lambda kv: kv[1]):
        root = notes.get(kind_)
        node = None
        if root is not None:
            node = next((x for x in root.iter(_w(kind_)) if x.get(_w("id")) == nid), None)
        if node is None:
            continue
        text = " ".join(t for t in (para(p, refs=False) for p in node.iter(_w("p"))) if t)
        defs.append(f"[^{n}]: {text.strip()}")

    info = {"format": "docx", "pages": False, "notes": len(defs)}
    if core is not None:
        dc = "http://purl.org/dc/elements/1.1/"
        for key, tag in (("title", "title"), ("author", "creator"), ("language", "language")):
            el = core.find(f"{{{dc}}}{tag}")
            if el is not None and (el.text or "").strip():
                info[key] = el.text.strip()
    return "\n\n".join(out + defs), info


# ----- EPUB ----------------------------------------------------------------------

OPS = "http://www.idpf.org/2007/ops"
BLOCK = {"p", "div", "section", "article", "aside", "blockquote", "li", "ul", "ol", "dl", "dt", "dd",
         "figure", "figcaption", "header", "footer", "main", "nav", "table", "tr", "td", "th", "pre",
         "h1", "h2", "h3", "h4", "h5", "h6", "hr", "body"}
SKIP = {"head", "script", "style", "svg", "math", "img", "audio", "video"}
NOTE_TYPES = {"footnote", "endnote", "rearnote", "note"}
NOTE_ROLES = {"doc-footnote", "doc-endnote"}


def _local(el) -> str:
    return etree.QName(el).localname.lower() if isinstance(el.tag, str) else ""


def _types(el) -> set[str]:
    return set((el.get(f"{{{OPS}}}type") or el.get("epub:type") or "").split()) | set((el.get("role") or "").split())


def _parse_xhtml(data: bytes):
    try:
        return etree.fromstring(data, etree.XMLParser(recover=True, resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError:
        from lxml import html
        return html.fromstring(data)


def _page_label(text: str) -> str | None:
    label = re.sub(r"^\s*(?:s\.|seite|p\.|pp\.|pg\.?|page|pag\.)\s*", "", " ".join((text or "").split()), flags=re.I)
    label = label.strip("[]{} ")
    return label if re.fullmatch(r"\d{1,4}[a-z]?|[ivxlcdm]{1,8}", label, re.I) else None


def read_epub(path: Path) -> tuple[str, dict]:
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ReadError(f"not an EPUB file: {e}") from e
    with z:
        names = set(z.namelist())
        if "META-INF/encryption.xml" in names:
            enc = z.read("META-INF/encryption.xml")
            if b"EncryptedData" in enc and b"obfuscation" not in enc.lower():
                raise ReadError("this EPUB is copy-protected; Translatio does not read it")
        try:
            container = etree.fromstring(z.read("META-INF/container.xml"))
        except KeyError as e:
            raise ReadError("not an EPUB file: META-INF/container.xml missing") from e
        opf_path = next((el.get("full-path") for el in container.iter() if _local(el) == "rootfile"), None)
        if not opf_path or opf_path not in names:
            raise ReadError("not an EPUB file: no package document")
        opf = etree.fromstring(z.read(opf_path))
        base = posixpath.dirname(opf_path)

        def href(h: str) -> str:
            return posixpath.normpath(posixpath.join(base, unquote(h)))

        manifest = {el.get("id"): el for el in opf.iter() if _local(el) == "item"}
        spine = [href(manifest[el.get("idref")].get("href")) for el in opf.iter()
                 if _local(el) == "itemref" and el.get("idref") in manifest and el.get("linear", "yes") != "no"]
        meta = {}
        for el in opf.iter():
            ln = _local(el)
            if ln in ("title", "creator", "language") and (el.text or "").strip():
                meta.setdefault({"creator": "author"}.get(ln, ln), el.text.strip())
        docs = {name: _parse_xhtml(z.read(name)) for name in spine if name in names}

        # the page list: EPUB 3 nav, or EPUB 2 NCX
        targets: dict[tuple[str, str | None], str] = {}
        for el in manifest.values():
            props = (el.get("properties") or "").split()
            if "nav" not in props and el.get("media-type") != "application/x-dtbncx+xml":
                continue
            name = href(el.get("href"))
            if name not in names:
                continue
            tree = docs.get(name) if name in docs else _parse_xhtml(z.read(name))
            pairs = []
            for nav in tree.iter():
                ln = _local(nav)
                if ln == "nav" and "page-list" in _types(nav):
                    pairs += [("".join(a.itertext()), a.get("href")) for a in nav.iter() if _local(a) == "a"]
                elif ln == "pagetarget":
                    txt = next((x for x in nav.iter() if _local(x) == "text"), None)
                    src = next((x for x in nav.iter() if _local(x) == "content"), None)
                    pairs.append(("".join(txt.itertext()) if txt is not None else nav.get("value", ""),
                                  src.get("src") if src is not None else None))
            nbase = posixpath.dirname(name)
            for text, h in pairs:
                label = _page_label(text)
                if not h or label is None:
                    continue
                f, _, anchor = h.partition("#")
                target = posixpath.normpath(posixpath.join(nbase, unquote(f))) if f else name
                targets[(target, anchor or None)] = label

    # what the note references point at, in the order they are met
    found = []
    for name, root in docs.items():
        for a in root.iter():
            if _local(a) != "a" or not a.get("href") or "#" not in a.get("href"):
                continue
            t = _types(a)
            text = "".join(a.itertext()).strip()
            parent = a.getparent()
            in_sup = parent is not None and _local(parent) == "sup"
            looks = bool(re.fullmatch(r"\[?\(?\d{1,4}[a-z]?\)?\]?|\*{1,3}|[†‡§]", text)) and (
                in_sup or "noteref" in t or "doc-noteref" in t or re.search(r"note|fn|ref", a.get("class") or "", re.I))
            if not ("noteref" in t or "doc-noteref" in t or looks):
                continue
            f, _, anchor = a.get("href").partition("#")
            key = (posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(f))) if f else name, anchor)
            found.append((a, name, key))
    # A link from a note back to its reference looks like a reference too;
    # it is known by pointing at one.
    at_ref = set()
    for a, name, _ in found:
        for el in (a, a.getparent()):
            if el is not None and el.get("id") and (el is a or _local(el) in ("sup", "span")):
                at_ref.add((name, el.get("id")))
    refs: dict[tuple[str, str], int] = {}
    ref_els = set()
    for a, name, key in found:
        if key in at_ref:
            continue
        refs.setdefault(key, len(refs) + 1)
        ref_els.add(a)

    note_bodies: dict[int, str] = {}
    note_of: dict = {}                       # element -> note number
    for name, root in docs.items():
        for el in root.iter():
            if not isinstance(el.tag, str) or not el.get("id"):
                continue
            n = refs.get((name, el.get("id")))
            if n is None:
                continue
            node = el
            # an empty anchor in front of the note: the note is its block
            while _local(node) not in BLOCK and node.getparent() is not None and _local(node) != "aside":
                node = node.getparent()
            note_of[node] = n

    out: list[str] = []
    pages = False

    def flush(buf: _Inline, prefix: str = "") -> _Inline:
        if not buf.empty():
            out.append(prefix + buf.markdown())
        return _Inline()

    def page_of(el, name) -> str | None:
        if "pagebreak" in _types(el) or "doc-pagebreak" in _types(el):
            return _page_label(el.get("title") or el.get("aria-label") or "".join(el.itertext()))
        if el.get("id") and (name, el.get("id")) in targets:
            return targets[(name, el.get("id"))]
        return None

    def note_text(node, name) -> str:
        buf = _Inline()

        def walk(e, it, b):
            for ch in e:
                if not isinstance(ch.tag, str):
                    continue
                ln = _local(ch)
                if ln in SKIP:
                    pass
                elif ln == "a" and re.fullmatch(r"\[?\(?\d{1,4}[a-z]?\)?\]?\.?|↩|\^|[↑⤴]", "".join(ch.itertext()).strip()):
                    pass                                         # the way back, or the number
                else:
                    if ch.text:
                        buf.add(ch.text, it or ln in ("i", "em", "cite"), b or ln in ("b", "strong"))
                    walk(ch, it or ln in ("i", "em", "cite"), b or ln in ("b", "strong"))
                    if ln in BLOCK:
                        buf.add(" ")
                if ch.tail:
                    buf.add(ch.tail, it, b)

        if node.text:
            buf.add(node.text)
        walk(node, False, False)
        text = buf.markdown()
        return re.sub(r"^\s*(?:\[?\(?\d{1,4}[a-z]?\)?\]?\.?\s+)", "", text)

    seen_pages: set[str] = set()
    for name in spine:
        root = docs.get(name)
        if root is None:
            continue
        body = next((e for e in root.iter() if _local(e) == "body"), root)
        if (name, None) in targets and targets[(name, None)] not in seen_pages:
            out.append(f"[p. {targets[(name, None)]}]")
            seen_pages.add(targets[(name, None)])
            pages = True
        buf = _Inline()
        prefix = ""

        def walk(e, it, b):
            nonlocal buf, prefix, pages
            for ch in e:
                if not isinstance(ch.tag, str):
                    continue
                ln = _local(ch)
                lab = page_of(ch, name)
                if lab and lab not in seen_pages:
                    seen_pages.add(lab)
                    pages = True
                    if buf.empty():
                        buf = flush(buf, prefix)
                        prefix = ""
                        out.append(f"[p. {lab}]")
                    else:
                        buf.raw(f" [p. {lab}] ")
                if ch in note_of:
                    note_bodies.setdefault(note_of[ch], note_text(ch, name))
                elif ln in SKIP or ({"footnote", "endnote", "rearnote"} & _types(ch)) or (NOTE_ROLES & _types(ch)):
                    pass                              # a note never referred to stays out of the text
                elif ch in ref_els:
                    f, _, anchor = ch.get("href").partition("#")
                    key = (posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(f))) if f else name, anchor)
                    buf.raw(f"[^{refs[key]}]")
                elif ln == "br":
                    buf.add(" ")
                elif ln in BLOCK:
                    buf = flush(buf, prefix)
                    prefix = f"{'#' * int(ln[1])} " if re.fullmatch(r"h[1-6]", ln) else ""
                    if ch.text:
                        buf.add(ch.text, it, b)
                    walk(ch, it, b)
                    buf = flush(buf, prefix)
                    prefix = ""
                else:
                    ci = it or ln in ("i", "em", "cite", "dfn", "var")
                    cb = b or ln in ("b", "strong")
                    if ln == "sup" and len(ch) == 1 and ch[0] in ref_els and not (ch.text or "").strip():
                        pass
                    elif ch.text:
                        buf.add(ch.text, ci, cb)
                    walk(ch, ci, cb)
                if ch.tail:
                    buf.add(ch.tail, it, b)

        if body.text:
            buf.add(body.text)
        walk(body, False, False)
        flush(buf, prefix)

    # note definitions at the end, in their numbers' order
    out += [f"[^{n}]: {note_bodies[n]}" for n in sorted(note_bodies) if note_bodies[n]]
    text = "\n\n".join(p for p in out if p.strip())
    text = re.sub(r"[ \t]+", " ", text)
    return text, {"format": "epub", "pages": pages, "notes": len(note_bodies), **meta}


# ----- Kindle, by way of Calibre ---------------------------------------------------

def ebook_convert() -> str | None:
    found = shutil.which("ebook-convert")
    if found:
        return found
    candidates = {
        "win32": [r"C:\Program Files\Calibre2\ebook-convert.exe", r"C:\Program Files (x86)\Calibre2\ebook-convert.exe"],
        "darwin": ["/Applications/calibre.app/Contents/MacOS/ebook-convert"],
    }.get(sys.platform, ["/usr/bin/ebook-convert", "/opt/calibre/ebook-convert"])
    return next((c for c in candidates if Path(c).is_file()), None)


def _read_kindle(path: Path) -> tuple[str, dict]:
    exe = ebook_convert()
    if not exe:
        raise ReadError("Kindle books are read by way of Calibre: install Calibre (calibre-ebook.com), then try again")
    with tempfile.TemporaryDirectory() as tmp:
        epub = Path(tmp) / (path.stem + ".epub")
        r = subprocess.run([exe, str(path), str(epub)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        if r.returncode != 0 or not epub.exists():
            tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
            if any("DRM" in ln for ln in tail):
                raise ReadError("this book is copy-protected; Translatio does not read it")
            raise ReadError("Calibre could not convert the book: " + " ".join(tail))
        body, info = read_epub(epub)
    return body, {**info, "format": path.suffix.lower().lstrip(".")}
