"""Anchors: a place in a text that outlives a change of version.

An anchor is the page (the label of the ``[p. N]`` mark that opens it, if the
text has pages), the words at the place, and which occurrence of those words
on that page is meant. A new version keeps the words, so the anchor finds its
place again; if the words are gone, the anchor is orphaned, not moved.
"""

from __future__ import annotations

import re

PAGE_MARK = re.compile(r"\[p\. ([^\]]+)\]")


def page_spans(text: str) -> list[tuple[str | None, int, int]]:
    """``(label, start, end)`` for each page of the text, in order. What stands
    before the first mark belongs to a page without label."""
    spans, label, start = [], None, 0
    for m in PAGE_MARK.finditer(text):
        if m.start() > start or label is not None:
            spans.append((label, start, m.start()))
        label, start = m.group(1), m.start()
    spans.append((label, start, len(text)))
    return spans


def page_at(text: str, pos: int) -> str | None:
    for label, s, e in page_spans(text):
        if s <= pos < e or (pos == e == len(text)):
            return label
    return None


def _span_of(text: str, label: str | None) -> tuple[int, int]:
    for lab, s, e in page_spans(text):
        if lab == label:
            return s, e
    return 0, len(text)


def make(text: str, start: int, end: int) -> dict:
    """Anchor for ``text[start:end]``. An empty selection takes the word at ``start``."""
    if end <= start:
        m = re.compile(r"\S+").search(text, max(0, start - 40))
        while m and m.end() < start:
            m = re.compile(r"\S+").search(text, m.end())
        start, end = (m.start(), m.end()) if m else (start, start)
    quote = text[start:end][:200]
    label = page_at(text, start)
    ps, _ = _span_of(text, label)
    occ = text.count(quote, ps, start) if quote else 0
    return {"page": label, "quote": quote, "occ": occ}


def resolve(text: str, anchor: dict) -> tuple[int, int] | None:
    quote = anchor.get("quote") or ""
    if not quote:
        return None
    s, e = _span_of(text, anchor.get("page"))
    found, i = [], text.find(quote, s, e)
    while i >= 0:
        found.append(i)
        i = text.find(quote, i + 1, e)
    if not found:                      # page gone or words moved: try the whole text
        i = text.find(quote)
        return (i, i + len(quote)) if i >= 0 and text.count(quote) == 1 else None
    i = found[min(anchor.get("occ", 0), len(found) - 1)]
    return i, i + len(quote)
