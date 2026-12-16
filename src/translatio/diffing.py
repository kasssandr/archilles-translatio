"""Differences between two texts as hunks one can accept or refuse one by one.

Two levels, so a book compares quickly: lines first (a paragraph of the
master is one line), then the words of each stretch of changed lines.
"""

from __future__ import annotations

import bisect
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

    # Only the lines with text are compared. Blank lines may not anchor: where
    # a paragraph was split or joined, they would pair each old paragraph with
    # the next new one. Nor may they cut the stretches that agree into single
    # paragraphs, as junk would: then lines that recur (a lone '"' or '-')
    # anchor in the wrong place, and paragraphs far apart are compared.
    ia = [i for i, ln in enumerate(la) if ln.strip()]
    ib = [j for j, ln in enumerate(lb) if ln.strip()]
    sm = difflib.SequenceMatcher(None, [la[i] for i in ia], [lb[j] for j in ib], autojunk=False)
    # Between two lines that agree lies a gap on each side, blank lines
    # included; where the gaps differ, they are compared word by word as a
    # whole, so paragraphs split, joined or moved still meet their own words.
    pairs = [(ia[k + d], ib[m + d]) for k, m, n in sm.get_matching_blocks() for d in range(n)]
    pi, pj = 0, 0
    for i, j in pairs + [(len(la), len(lb))]:
        if a[oa[pi]:oa[i]] != b[ob[pj]:ob[j]]:
            _word_hunks(a[oa[pi]:oa[i]], b[ob[pj]:ob[j]], oa[pi], ob[pj], add)
        pi, pj = i + 1, j + 1
    return hunks


SMALL = 2000    # tokens two stretches may have together to be compared directly


def _matches(x: list[str], y: list[str], x0: int, x1: int, y0: int, y1: int, out: list) -> None:
    """The stretches of x[x0:x1] and y[y0:y1] that agree, as (i, j, n).
    Long stretches are first anchored on the words that occur once in each,
    in the order both share (patience), and compared between the anchors;
    difflib alone takes minutes over the changed chapters of a book."""
    if x0 >= x1 or y0 >= y1:
        return
    if (x1 - x0) + (y1 - y0) <= SMALL:
        sm = difflib.SequenceMatcher(None, x[x0:x1], y[y0:y1], autojunk=False)
        out.extend((x0 + i, y0 + j, n) for i, j, n in sm.get_matching_blocks() if n)
        return
    anchors = _anchors(x, y, x0, x1, y0, y1)
    if not anchors:
        sm = difflib.SequenceMatcher(None, x[x0:x1], y[y0:y1], autojunk=True)
        out.extend((x0 + i, y0 + j, n) for i, j, n in sm.get_matching_blocks() if n)
        return
    pi, pj = x0, y0
    for i, j in anchors:
        _matches(x, y, pi, i, pj, j, out)
        out.append((i, j, 1))
        pi, pj = i + 1, j + 1
    _matches(x, y, pi, x1, pj, y1, out)


def _anchors(x, y, x0, x1, y0, y1) -> list[tuple[int, int]]:
    once_x: dict[str, int] = {}
    seen: set[str] = set()
    for i in range(x0, x1):
        t = x[i]
        if t in seen:
            once_x.pop(t, None)
        else:
            seen.add(t)
            if not t.isspace():
                once_x[t] = i
    once_y: dict[str, int] = {}
    seen = set()
    for j in range(y0, y1):
        t = y[j]
        if t in seen:
            once_y.pop(t, None)
        else:
            seen.add(t)
            if t in once_x:
                once_y[t] = j
    pairs = sorted((once_x[t], once_y[t]) for t in once_y)
    # the longest run of pairs in the same order on both sides
    tails: list[int] = []
    back: list[int] = [-1] * len(pairs)
    ends: list[int] = []
    for k, (_, j) in enumerate(pairs):
        n = bisect.bisect_left(tails, j)
        if n == len(tails):
            tails.append(j)
            ends.append(k)
        else:
            tails[n] = j
            ends[n] = k
        back[k] = ends[n - 1] if n else -1
    run, k = [], ends[-1] if ends else -1
    while k >= 0:
        run.append(pairs[k])
        k = back[k]
    return run[::-1]


def _opcodes(x: list[str], y: list[str]) -> list[tuple]:
    found: list = []
    _matches(x, y, 0, len(x), 0, len(y), found)
    blocks: list[list[int]] = []
    for i, j, n in sorted(found):
        if blocks and blocks[-1][0] + blocks[-1][2] == i and blocks[-1][1] + blocks[-1][2] == j:
            blocks[-1][2] += n
        else:
            blocks.append([i, j, n])
    ops, i0, j0 = [], 0, 0
    for i, j, n in blocks + [[len(x), len(y), 0]]:
        if i > i0 or j > j0:
            ops.append(("replace", i0, i, j0, j))
        if n:
            ops.append(("equal", i, i + n, j, j + n))
        i0, j0 = i + n, j + n
    return ops


def _word_hunks(x: str, y: str, ox: int, oy: int, add) -> None:
    tx, ty = TOKEN.findall(x), TOKEN.findall(y)
    px, py = _line_offsets(tx), _line_offsets(ty)
    ops = _opcodes(tx, ty)
    # Changes separated only by a space are one change to the eye; a change of
    # paragraph keeps them apart.
    merged: list[list[int]] = []
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            if merged and i2 - i1 == 1 and tx[i1].isspace() and "\n" not in tx[i1]:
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
