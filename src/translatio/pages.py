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


def info(pdf: Path, sidecar: Path | None) -> dict:
    """Page count, page proportions and the printed label of each page."""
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
    with pymupdf.open(pdf) as doc:
        spans = anchors.page_spans(text)
        last_pos = 1
        for label, s, e in spans:
            pos = labels.get(label) if label is not None else None
            if pos is None:
                pos = last_pos if label is None else (int(label) if label.isdigit() and
                                                      int(label) <= len(doc) else last_pos)
            last_pos = pos
            page = doc[pos - 1]
            h = page.rect.height or 1
            seg = text[s:e]
            for m in re.finditer(r"[^\n]+", seg):
                par = m.group(0)
                if anchors.PAGE_MARK.fullmatch(par.strip()) or par.startswith("[^") or par.startswith("---"):
                    continue
                y = None
                for snip in _snippets(par):
                    hits = page.search_for(snip)
                    if hits:
                        y = hits[0].y0 / h
                        break
                found = y is not None
                if not found:
                    y = (m.start() / max(1, len(seg))) * 0.9 + 0.05
                out.append({"offset": s + m.start(), "pos": pos, "y": round(y, 4), "found": found})
    # Heights found out of order (a heading searched on the wrong line) are
    # smoothed: on one page a later paragraph stands no higher than an earlier.
    for a, b in zip(out, out[1:]):
        if a["pos"] == b["pos"] and b["y"] < a["y"]:
            b["y"] = a["y"]
    if len(_layout_cache) > 64:
        _layout_cache.clear()
    _layout_cache[cache_key] = out
    return out
