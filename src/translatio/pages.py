"""The source's pages: images for the review, and where each paragraph of the
master stands on its page, so both sides can scroll together.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pymupdf

from translatio import anchors, paths

_render_lock = threading.Lock()
_layout_cache: dict[tuple[str, str], list[dict]] = {}

MARKUP = re.compile(r"\[\^\d+\]|\[p\. [^\]]+\]|[*_#>]|<[^>]+>")


def has_pages(source: Path) -> bool:
    """Only a PDF has page images; EPUB, DOCX and text are read without."""
    return source.suffix.lower() == ".pdf"


def info(pdf: Path, sidecar: Path | None) -> dict:
    """Page count, page proportions and the printed label of each page."""
    if not has_pages(pdf):
        return {"count": 0, "sizes": [], "labels": {}}
    with pymupdf.open(pdf) as doc:
        sizes = [[round(p.rect.width, 1), round(p.rect.height, 1)] for p in doc]
    labels = label_map(sidecar)
    return {"count": len(sizes), "sizes": sizes,
            "labels": {str(pos): lab for lab, pos in labels.items()}}


def label_map(sidecar: Path | None) -> dict[str, int]:
    """Printed label -> physical page (1-based) from Scriptor's pagination sidecar."""
    if not sidecar or not sidecar.is_file():
        return {}
    model = json.loads(sidecar.read_text(encoding="utf-8"))
    out: dict[str, int] = {}
    for p in model.get("pages", []):
        if p.get("label") is not None and p.get("pos") is not None:
            out.setdefault(str(p["label"]), int(p["pos"]))
    return out


PAGE_MARK = re.compile(r"\[p\. ([^\]]+)\]")


def adopt_label(sidecar: Path, text: str, label: str) -> int | None:
    """Take a page mark set by hand into the pagination, as the reader's word.

    The reading finds the pages it can; a blank page, the flaps, a page whose
    number it could not read are added by hand, and the pagination is what
    the setting and the page view believe. The physical page is counted from
    the nearest mark the pagination knows, after the new one in the text or
    else before it: the marks between them are pages between them. Returns the
    physical page; None, and nothing written, where no known mark gives it.
    """
    model = json.loads(sidecar.read_text(encoding="utf-8"))
    entries = model.setdefault("pages", [])
    if any(str(e.get("label")) == label for e in entries):
        return next(e.get("pos") for e in entries if str(e.get("label")) == label)
    known = label_map(sidecar)
    marks = [m.group(1) for m in PAGE_MARK.finditer(text)]
    pos = None
    if label in marks:
        k = marks.index(label)
        after = next(((j, known[m]) for j, m in enumerate(marks) if j > k and m in known), None)
        before = next(((j, known[m]) for j, m in reversed(list(enumerate(marks))) if j < k and m in known), None)
        if after and after[1] - (after[0] - k) >= 1:
            pos = after[1] - (after[0] - k)
        elif before:
            pos = before[1] + (k - before[0])
    if pos is None:
        # Scriptor orders the pagination by physical page; one without it
        # cannot stand there.
        return None
    blank = next((e for e in entries if e.get("pos") == pos and e.get("label") is None), None)
    if blank is not None:
        blank.update(label=label, source="hand", confidence=1.0)
    else:
        entries.append({"pos": pos, "label": label, "source": "hand", "confidence": 1.0})
        entries.sort(key=lambda e: e.get("pos") or 0)
    sidecar.write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
    return pos


def render(pdf: Path, pos: int, width: int, project_id: str) -> Path:
    """PNG of physical page ``pos`` (1-based), ``width`` pixels wide, cached."""
    width = max(200, min(int(width), 2400))
    out = paths.cache_dir() / "pages" / project_id / f"{pos}-{width}.png"
    if out.exists() and out.stat().st_mtime >= pdf.stat().st_mtime:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    with _render_lock, pymupdf.open(pdf) as doc:
        page = doc[pos - 1]
        zoom = width / page.rect.width
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        pix.save(out)
    return out


def _snippets(par: str) -> list[str]:
    words = MARKUP.sub(" ", par).split()
    words = [w for w in words if not re.fullmatch(r"\d+", w)]
    return [" ".join(words[i:i + n]) for n in (6, 4, 3) for i in (0, 1) if len(words) >= n + i]


def layout(pdf: Path, text: str, sidecar: Path | None, key: str) -> list[dict]:
    """For each paragraph of ``text``: its offset, its physical page and its
    height on that page (0 = top, 1 = bottom). Found by searching the
    paragraph's first words on the page; where they are not found, the height
    is interpolated from the paragraph's place in the page's text."""
    cache_key = (str(pdf), key)
    if cache_key in _layout_cache:
        return _layout_cache[cache_key]
    labels = label_map(sidecar)
    out: list[dict] = []
    front = re.match(r"^---\n.*?\n---\n", text, re.S)
    body_start = front.end() if front else 0

    def find(page, par):
        for snip in _snippets(par):
            hits = page.search_for(snip)
            if hits:
                return hits[0].y0 / (page.rect.height or 1)
        return None

    with pymupdf.open(pdf) as doc:
        cur = 1
        for label, s, e in anchors.page_spans(text):
            pos = labels.get(label) if label is not None else None
            if pos is None and label is not None and label.isdigit() and int(label) <= len(doc):
                pos = int(label)
            seg_start = max(s, body_start)
            seg = text[seg_start:e]
            for m in re.finditer(r"[^\n]+", seg):
                par = m.group(0)
                if anchors.PAGE_MARK.fullmatch(par.strip()) or par.startswith("[^") \
                        or anchors.PAGE_MARK.sub("", par).strip() == "":
                    continue
                if pos is not None:
                    # The page is known from its mark: search there only.
                    y = find(doc[pos - 1], par)
                    found, at = y is not None, pos
                    if not found:
                        y = (m.start() / max(1, len(seg))) * 0.9 + 0.05
                else:
                    # No page mark (slides, unnumbered prints, text before the
                    # first mark): search forward from the last page found.
                    found, at, y = False, cur, None
                    for q in range(cur, min(cur + 4, len(doc)) + 1):
                        y = find(doc[q - 1], par)
                        if y is not None:
                            found, at = True, q
                            break
                    if not found:
                        y = out[-1]["y"] if out and out[-1]["pos"] == cur else 0.05
                cur = at
                out.append({"offset": seg_start + m.start(), "pos": at, "y": round(y, 4), "found": found})
    # Heights found out of order (a heading searched on the wrong line) are
    # smoothed: on one page a later paragraph stands no higher than an earlier.
    for a, b in zip(out, out[1:]):
        if a["pos"] == b["pos"] and b["y"] < a["y"]:
            b["y"] = a["y"]
    if len(_layout_cache) > 64:
        _layout_cache.clear()
    _layout_cache[cache_key] = out
    return out
