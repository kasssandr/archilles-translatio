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

NOTE_REF = re.compile(r"(?<!^)(?<!\n)\[\^(\d+)\]|^\[\^(\d+)\](?!:)", re.M)
NOTE_DEF = re.compile(r"^\[\^(\d+)\]:", re.M)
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
    for mm in re.finditer(r"\S\[\^\d+\](?!:)|\[\^\d+\](?![\s.,;:)\]“”'’]|$)", body):
        out.append(_finding("hint", "note_ref_spacing", off + mm.start(), off + mm.end()))
    for mm in re.finditer(r"\[\^\d+\]\)", body):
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
    out.sort(key=lambda f: (f["start"], f["level"] != "error"))
    return out


def counts(text: str) -> dict:
    _, body = (FRONT.match(text) and (None, text[FRONT.match(text).end():])) or (None, text)
    refs = {mm.group(1) or mm.group(2) for mm in NOTE_REF.finditer(body)}
    labels = PAGE.findall(body)
    return {"notes": len(refs), "pages": len(labels),
            "first_page": labels[0] if labels else None, "last_page": labels[-1] if labels else None}
