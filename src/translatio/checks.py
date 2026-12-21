"""Checks of a master: findings with their place in the text.

The checks are those of the Scriptor workshop's ``pruefen.py``; here each one
reports where it stands (character offsets), so the interface can mark the
place. A finding carries a ``code`` and ``params``; the interface words it.
"""

from __future__ import annotations

import collections
import hashlib
import json
import re
from pathlib import Path

from translatio.readers import CLOSE_BEFORE_REF

NOTE_REF = re.compile(r"(?<!^)(?<!\n)\[\^(\d+)\]|^\[\^(\d+)\](?!:)", re.M)
NOTE_DEF = re.compile(r"^\[\^(\d+)\]:", re.M)
REF_SPACING = re.compile(
    r"[^\s" + re.escape(CLOSE_BEFORE_REF) + r"]\[\^\d+\]"
    r"|\[\^\d+\](?![\s.,;:!?…)\]\[“”'’«»\"‘]|$)")
PAGE = re.compile(r"\[p\. ([^\]]+)\]")
FRONT = re.compile(r"^---\n(.*?)\n---\n", re.S)

STAMPS = [
    (r"\b\d{1,2}-\d{1,2}-\d{2}\b", "date_stamp"),
    (r"\b[A-Z]{1,2} ?\d{2,3}\.\d\b", "shelfmark"),
    (r"(?<![\d.])\d{6,}(?![\d.])", "long_number"),
    (r"[A-ZÄÖÜ][a-zäöü]+ [IVXLC]+\.\n\s*\d{1,3}\b", "signature"),
]


def _finding(level: str, code: str, start: int, end: int, **params) -> dict:
    fid = hashlib.sha1(f"{code}|{start}|{json.dumps(params, sort_keys=True)}".encode()).hexdigest()[:10]
    return {"id": fid, "level": level, "code": code, "start": start, "end": max(end, start + 1),
            "params": params}


def _bracket_open(body: str, at: int) -> bool:
    """Whether a round bracket is open at ``at``, counted from the start of
    its paragraph."""
    start = body.rfind("\n\n", 0, at) + 1
    depth = 0
    for ch in body[start:at]:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
    return depth > 0


def check(text: str, sidecar: Path | None = None) -> list[dict]:
    out: list[dict] = []
    m = FRONT.match(text)
    front, off = (m.group(1), m.end()) if m else ("", 0)
    body = text[off:]
    if not m:
        out.append(_finding("hint", "no_front_matter", 0, 1))
    else:
        for key in ("format_version", "pagination", "title"):
            if not re.search(rf"^{key}:", front, re.M):
                out.append(_finding("error" if key == "format_version" else "hint",
                                    "front_missing", 0, 3, key=key))

    refs = [(mm.group(1) or mm.group(2), off + mm.start(), off + mm.end()) for mm in NOTE_REF.finditer(body)]
    defs = [(mm.group(1), off + mm.start(), off + mm.end()) for mm in NOTE_DEF.finditer(body)]
    if refs:
        start_n = 0 if refs[0][0] == "0" else 1
        expect, seen = start_n, set()
        for n, s, e in refs:
            if n in seen:
                out.append(_finding("hint", "note_ref_repeated", s, e, n=n))
                continue
            seen.add(n)
            if n != str(expect):
                out.append(_finding("error", "note_ref_order", s, e, n=n, expected=str(expect)))
                expect = int(n) + 1 if n.isdigit() else expect + 1
            else:
                expect += 1
        expect = start_n
        ref_set = {n for n, _, _ in refs}
        for n, s, e in defs:
            if n != str(expect):
                out.append(_finding("error", "note_def_order", s, e, n=n, expected=str(expect)))
            if n not in ref_set:
                out.append(_finding("error", "note_def_orphan", s, e, n=n))
            expect = (int(n) if n.isdigit() else expect) + 1
        def_set = {n for n, _, _ in defs}
        for n, s, e in refs:
            if n not in def_set:
                out.append(_finding("error", "note_ref_undefined", s, e, n=n))
        if defs:
            first = defs[0][1]
            pos = first
            for line in text[first:].split("\n"):
                if line.strip() and not line.startswith("[^") and not line.startswith((" ", "\t")):
                    out.append(_finding("error", "text_between_defs", pos, pos + len(line)))
                    break
                pos += len(line) + 1
    # A reference stands as a word of its own (spec §4.3, Spacing): a space
    # before it, but not after an opening bracket, and none needed after it
    # before punctuation or a closing bracket. Beside a quotation mark that
    # opens in one language and closes in another, the text decides.
    for mm in REF_SPACING.finditer(body):
        out.append(_finding("hint", "note_ref_spacing", off + mm.start(), off + mm.end()))
    # A bracket after a reference is left over from a note number printed as
    # "5)" only where it closes nothing: "(… du péché originel [^9])" is text.
    for mm in re.finditer(r"\[\^\d+\]\)", body):
        if not _bracket_open(body, mm.start()):
            out.append(_finding("hint", "note_ref_bracket", off + mm.start(), off + mm.end()))

    marks = [(mm.group(1), off + mm.start(), off + mm.end()) for mm in PAGE.finditer(body)]
    prev = None
    for label, s, e in marks:
        if label.isdigit():
            if prev is not None and int(label) <= prev:
                out.append(_finding("error", "page_order", s, e, label=label, prev=str(prev)))
            elif prev is not None and int(label) > prev + 1:
                out.append(_finding("hint", "page_gap", s, e, label=label, prev=str(prev)))
            prev = int(label)
    if sidecar and sidecar.is_file() and marks:
        model = json.loads(sidecar.read_text(encoding="utf-8"))
        known = ({str(p["label"]) for p in model.get("pages", []) if p.get("label") is not None}
                 | {str(s["start_label"]) for s in model.get("segments", [])})
        # A pagination that read no labels at all cannot judge marks set by hand.
        for label, s, e in (marks if known else []):
            if label not in known:
                out.append(_finding("error", "page_unknown", s, e, label=label))

    pos = off
    for line in body.split("\n"):
        if line.count("<dnt>") != line.count("</dnt>"):
            out.append(_finding("error", "dnt_open", pos, pos + len(line)))
        line = re.sub(r"</?dnt>", lambda m: " " * len(m.group(0)), line)
        stripped = re.sub(r"^\s*[*-] ", "", line.replace("\\*", ""))
        plain = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", stripped)   # bold pairs
        if "**" in plain:
            out.append(_finding("error", "bold_open", pos, pos + len(line)))
        elif plain.count("*") % 2:
            out.append(_finding("error", "italic_open", pos, pos + len(line)))
        ind = re.match(r"^( +)[-*] ", line)
        if ind and len(ind.group(1)) % 4:
            out.append(_finding("hint", "list_indent", pos, pos + len(line)))
        st = line.strip()
        if st and len(st) <= 3 and not st.startswith("#") and not re.fullmatch(r"[IVX]+\.", st) \
                and not PAGE.fullmatch(st):
            out.append(_finding("hint", "short_line", pos, pos + len(line), line=st))
        pos += len(line) + 1
    for pat, code in STAMPS:
        for mm in re.finditer(pat, body):
            out.append(_finding("hint", code, off + mm.start(), off + mm.end()))
    lang = re.search(r"^language:\s*\"?([A-Za-z]+)", front, re.M)
    out += typography(body, off, lang.group(1) if lang else "")
    out.sort(key=lambda f: (f["start"], f["level"] != "error"))
    return out


# ----- typography: what the eye does not see, what OCR leaves behind ------------

def _script(c: str) -> str | None:
    o = ord(c)
    if o < 0x250 or 0x1E00 <= o <= 0x1EFF:
        return "Latin"
    if 0x370 <= o <= 0x3FF or 0x1F00 <= o <= 0x1FFF:
        return "Greek"
    if 0x400 <= o <= 0x52F:
        return "Cyrillic"
    return None


ODD = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "ſt", "ﬆ": "st",
       "­": "soft hyphen", "¬": "¬", "​": "zero width space", "﻿": "BOM", "�": "�"}
# Markdown of the master that is no prose: page and region marks, note references, URLs.
_NOT_PROSE = re.compile(r"\[p\. [^\]\n]+\](?:\{#[^}\n]*\})?|\[region: [^\]\n]+\]|\[\^\d+\]:?|https?://\S+|<[^>\n]+>")
_HYPHEN_OK = ("und", "oder", "bis", "sowie", "wie", "als", "noch", "and", "or", "to", "nor", "et", "ou", "e", "o", "y")


def typography(body: str, off: int = 0, lang: str = "") -> list[dict]:
    """Findings no dictionary is needed for: letters of another script inside a
    word, digits inside a word, ligatures and invisible characters, hyphens left
    from the line ends, spaces missing or doubled, brackets and quotation marks
    without their partner, straight quotes and hyphens in ranges where the text
    otherwise sets typographic ones. Hints, except what is never right."""
    out: list[dict] = []
    # The marks become a filler of the same length (no letter, no space), so that positions stay.
    prose = _NOT_PROSE.sub(lambda m: "\x00" * len(m.group(0)), body)
    french = lang.lower().startswith(("fr", "französ", "franz"))

    for m in re.finditer(r"[^\W\d_]+", prose):
        w = m.group(0)
        if w.isascii():
            continue
        scripts = {s for s in map(_script, w) if s}
        if len(scripts) > 1:
            major = max(scripts, key=lambda s: sum(_script(c) == s for c in w))
            odd = "".join(sorted({c for c in w if _script(c) not in (major, None)}))
            out.append(_finding("error", "mixed_script", off + m.start(), off + m.end(), word=w, chars=odd))
    for m in re.finditer(r"\b\w*[^\W\d_]\d+[^\W\d_]\w*\b|\b[^\W\d_]{2,}[01]\b", prose):
        out.append(_finding("hint", "digit_in_word", off + m.start(), off + m.end(), word=m.group(0)))
    for m in re.finditer("[" + "".join(ODD) + "]", body):
        c = m.group(0)
        out.append(_finding("error" if c == "�" else "hint", "odd_char", off + m.start(), off + m.end(),
                            char=ODD[c], uni=f"U+{ord(c):04X}"))
    for m in re.finditer(r"([^\W\d_]{2,})- ([a-zäöüßàâçéèêëîïôûùüÿœæ]{2,})", prose):
        if m.group(2) not in _HYPHEN_OK:
            out.append(_finding("hint", "hyphen_rest", off + m.start(), off + m.end(), text=m.group(0)))
    for m in re.finditer(r"[a-zäöüßàâçéèêëîïôûùÿœæ]{2,}([.!?;:,])(?=[A-ZÄÖÜ][a-zäöüß])", prose):
        out.append(_finding("hint", "space_missing", off + m.start(1), off + m.end(1), mark=m.group(1)))
    # not spaced dots of an omission, . . . .
    before = r"(?<=\w) +([,.])(?!\.)(?! \.)" if french else r"(?<=\w) +([,.;:!?])(?![.\w])(?! \.)"
    for m in re.finditer(before, prose):
        out.append(_finding("hint", "space_before", off + m.start(), off + m.end(), mark=m.group(1)))
    for m in re.finditer(r"(?<=\S) {2,}(?=\S)", prose):
        out.append(_finding("hint", "double_space", off + m.start(), off + m.end()))

    # partners within a paragraph
    pos = 0
    for par in re.split(r"(\n\s*\n)", prose):
        if par.strip() and not par.startswith("\n"):
            par_ = par
            par = re.sub(r"(?m)^\s*(?:\d+|[a-zIVXivx]+)\)", "", par)      # list numbering 1) a) iv)
            unpaired = []
            if par.count("(") != par.count(")"):
                unpaired.append("(" if par.count("(") > par.count(")") else ")")
            if par.count("[") != par.count("]"):
                unpaired.append("[" if par.count("[") > par.count("]") else "]")
            if par.count("»") != par.count("«"):
                unpaired.append("»«")
            if "„" in par:
                if par.count("„") != par.count("“") + par.count("”"):
                    unpaired.append("„“")
            elif par.count("“") != par.count("”"):
                unpaired.append("“”")
            for ch in unpaired:
                out.append(_finding("hint", "unpaired", off + pos, off + pos + len(par_.rstrip()), char=ch))
            par = par_
        pos += len(par)

    # straight quotes and hyphened ranges, where the text otherwise sets typographic ones
    if sum(prose.count(c) for c in "„“”»«") >= 4:
        for m in re.finditer(r'"', prose):
            out.append(_finding("hint", "quote_straight", off + m.start(), off + m.end()))
    # A text that mostly sets the hyphen in ranges does so on purpose: only the
    # few hyphens among en dashes are worth a look.
    dashed = re.findall(r"(?<![\w–-])\d{1,4}–\d{1,4}(?![\w–-])", prose)
    hyphened = list(re.finditer(r"(?<![\w–\-/.])\d{1,4}-\d{1,4}(?![\w–\-/])", prose))
    if len(hyphened) < len(dashed):
        for m in hyphened:
            out.append(_finding("hint", "range_hyphen", off + m.start(), off + m.end(), text=m.group(0)))
    return _collapse(out)


def _collapse(found: list[dict], limit: int = 40) -> list[dict]:
    """A hint met more than ``limit`` times is a habit of the text or of its OCR,
    to be mended at once: it stands once, at its first place, with the count."""
    by_code: dict[str, list[dict]] = {}
    for f in found:
        by_code.setdefault(f["code"], []).append(f)
    out = []
    for code, fs in by_code.items():
        if len(fs) > limit and all(f["level"] == "hint" for f in fs):
            first = dict(fs[0], params={**fs[0]["params"], "more": str(len(fs) - 1)})
            out.append(first)
        else:
            out += fs
    return out


def counts(text: str) -> dict:
    _, body = (FRONT.match(text) and (None, text[FRONT.match(text).end():])) or (None, text)
    refs = {mm.group(1) or mm.group(2) for mm in NOTE_REF.finditer(body)}
    labels = PAGE.findall(body)
    return {"notes": len(refs), "pages": len(labels),
            "first_page": labels[0] if labels else None, "last_page": labels[-1] if labels else None}
