"""Differences between two texts as hunks one can accept or refuse one by one.

Two levels, so a book compares quickly: lines first (a paragraph of the
master is one line), then words within lines that were changed in place.
"""

from __future__ import annotations

import difflib
import re

TOKEN = re.compile(r"\s+|[^\s]+")


def _line_offsets(lines: list[str]) -> list[int]:
    offs, pos = [], 0
    for ln in lines:
        offs.append(pos)
        pos += len(ln)
    offs.append(pos)
    return offs


def diff(a: str, b: str) -> list[dict]:
    la, lb = a.splitlines(keepends=True), b.splitlines(keepends=True)
    oa, ob = _line_offsets(la), _line_offsets(lb)
    hunks: list[dict] = []

    def add(a0, a1, b0, b1):
        hunks.append({"id": len(hunks), "a": [a0, a1], "b": [b0, b1],
                      "old": a[a0:a1], "new": b[b0:b1]})

    sm = difflib.SequenceMatcher(None, la, lb, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        if op == "replace" and i2 - i1 == j2 - j1:
            for k in range(i2 - i1):
                _word_hunks(la[i1 + k], lb[j1 + k], oa[i1 + k], ob[j1 + k], add)
        else:
            add(oa[i1], oa[i2], ob[j1], ob[j2])
    return hunks


def _word_hunks(x: str, y: str, ox: int, oy: int, add) -> None:
    tx, ty = TOKEN.findall(x), TOKEN.findall(y)
    px, py = _line_offsets(tx), _line_offsets(ty)
    sm = difflib.SequenceMatcher(None, tx, ty, autojunk=False)
    ops = [o for o in sm.get_opcodes()]
    # Changes separated only by a space are one change to the eye.
    merged: list[list[int]] = []
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            if merged and i2 - i1 == 1 and tx[i1].isspace():
                merged[-1].append(-1)
            continue
        if merged and merged[-1][-1] == -1:
            last = merged[-1]
            last[:] = [last[0], i2, last[2], j2]
        else:
            merged.append([i1, i2, j1, j2])
    for m in merged:
        i1, i2, j1, j2 = m[:4]
        add(ox + px[i1], ox + px[i2], oy + py[j1], oy + py[j2])


def apply(a: str, hunks: list[dict], accept: set[int]) -> str:
    """``a`` with the accepted hunks' new text in place of their old."""
    out, pos = [], 0
    for h in sorted(hunks, key=lambda h: h["a"][0]):
        a0, a1 = h["a"]
        if h["id"] in accept:
            out.append(a[pos:a0])
            out.append(h["new"])
            pos = a1
    out.append(a[pos:])
    return "".join(out)
