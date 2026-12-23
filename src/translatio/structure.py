"""Structure from the translation: paragraphs joined or split by line breaks.

Verses, a note of several paragraphs: the translation sometimes sets as one
paragraph, its lines broken by a backslash at their end, what the source text
has as several paragraphs, or the other way round. Then the two no longer pair
paragraph by paragraph, and the master keeps a structure the work has left.

The line breaks tell which paragraphs belong together. Both texts are cut
into lines (a paragraph is its lines, broken by ``\\`` at a line's end);
marks found once in each text (note definitions and references, page marks)
pin their paragraphs together, as in the comparison column; between two pins,
where both sides have as many lines, they are walked side by side, and a
paragraph that holds the lines of several on the other side is a join, or a
split. The marks of what is joined must be those of what it is joined to.
What cannot be told so -- a paragraph of prose split without a line break --
is named, not changed.

The changes are made in the source text, and in the run, so that its
paragraphs stay one to one with the translation's and ask for no new
translation; from the source text they are offered for the master.
"""

from __future__ import annotations

import re
from collections import Counter

from translatio import translate
from translatio.project import Project, ProjectError, sha

LINE = re.compile(r"\\\n")
INDENT = re.compile(r"^(?: {4}|\t)")
_DEF = re.compile(r"^\s*\[\^(\d+)\]:")
_MARK = re.compile(r"\[\^(\d+)\]|\[p\. ([^\]\n]+)\]")


def anchors(par: str) -> list[str]:
    """The marks of a paragraph: its note definition, references, page marks."""
    out, start = [], 0
    if m := _DEF.match(par):
        out.append("d" + m.group(1))
        start = m.end()
    out += ["r" + m.group(1) if m.group(1) else "p" + m.group(2) for m in _MARK.finditer(par, start)]
    return out


def _units(par: str) -> int:
    return len(LINE.split(par.rstrip().rstrip("\\")))


def _pins(a: list[str], b: list[str]) -> list[tuple[int, int]]:
    """Paragraphs pinned together by a mark found once in each text, in the
    longest run that keeps the order on both sides."""
    def index(texts):
        at, twice = {}, set()
        for i, t in enumerate(texts):
            for k in set(anchors(t)):
                (twice.add(k) if k in at else at.__setitem__(k, i))
        return {k: i for k, i in at.items() if k not in twice}

    A, B = index(a), index(b)
    to_b, to_a = {}, {}
    for key, i in A.items():
        j = B.get(key)
        if j is None:
            continue
        to_b[i] = -1 if i in to_b and to_b[i] != j else j
        to_a[j] = -1 if j in to_a and to_a[j] != i else i
    pins = sorted((i, j) for i, j in to_b.items() if j >= 0 and to_a.get(j) == i)
    # patience sorting: the longest run whose second members rise
    tails, prev = [], []
    for n, (_, j) in enumerate(pins):
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if pins[tails[mid]][1] < j:
                lo = mid + 1
            else:
                hi = mid
        prev.append(tails[lo - 1] if lo else -1)
        if lo == len(tails):
            tails.append(n)
        else:
            tails[lo] = n
    out, n = [], tails[-1] if tails else -1
    while n >= 0:
        out.append(pins[n])
        n = prev[n]
    return out[::-1]


def _walk(a, b, a0, a1, b0, b1) -> list[tuple] | None:
    """The joins and splits between two pins, or ``None`` where the lines do
    not tell them."""
    i, j, found = a0, b0, []
    while i < a1 and j < b1:
        u, v = _units(a[i]), _units(b[j])
        if u == v:
            i, j = i + 1, j + 1
            continue
        if v > u:                                # b[j] holds the lines of a[i:k]
            k, tot = i, 0
            while k < a1 and tot < v:
                tot, k = tot + _units(a[k]), k + 1
            if tot != v or Counter(sum((anchors(x) for x in a[i:k]), [])) != Counter(anchors(b[j])):
                return None
            found.append(("join", i, k, j, j + 1))
            i, j = k, j + 1
        else:                                    # a[i] holds the lines of b[j:k]
            k, tot = j, 0
            while k < b1 and tot < u:
                tot, k = tot + _units(b[k]), k + 1
            if tot != u or Counter(anchors(a[i])) != Counter(sum((anchors(x) for x in b[j:k]), [])):
                return None
            found.append(("split", i, i + 1, j, k))
            i, j = i + 1, k
    return found if (i, j) == (a1, b1) else None


def compare(a: list[str], b: list[str]) -> tuple[list[tuple], list[int]]:
    """Joins and splits that make paragraphs ``a`` (the source text's) one to
    one with ``b`` (the translation's): ``(kind, a0, a1, b0, b1)``; and where a
    stretch could not be told, the index in ``a`` it starts at."""
    found, unclear = [], []
    marks = [(0, 0)] + [p for p in _pins(a, b) if p != (0, 0)] + [(len(a), len(b))]
    for (a0, b0), (a1, b1) in zip(marks, marks[1:]):
        if a1 - a0 == b1 - b0:
            continue
        got = _walk(a, b, a0, a1, b0, b1)
        if got is None:
            unclear.append(a0)
        else:
            found += got
    return found, unclear


# ----- the project ------------------------------------------------------------

def _texts(project: Project):
    """The run, the source text with its paragraphs' places, and the two sides
    compared: the source text's paragraphs of text and the translation's."""
    run_ = translate.load_run(project)
    if not run_:
        raise ProjectError("nothing translated yet")
    src = project.working_text("preparation")
    spans = translate.par_spans(src)
    if [src[x:y] for x, y in spans] != [s["src"] for s in run_["segments"]]:
        raise ProjectError("the source text was changed since the translation took it; "
                           "let the translation run take it in first")
    todo = [k for k, s in enumerate(run_["segments"]) if translate._todo(s["src"])]
    a = [run_["segments"][k]["src"] for k in todo]
    b = [p for p in translate.split(project.working_text("translation"))[1] if translate._todo(p)]
    return run_, src, spans, todo, a, b


def found(project: Project) -> dict:
    """What the translation joined or split by its line breaks, for the
    person to take into the source text, and where that could not be told.
    Numbers are those of the parallel view's paragraphs, from 1."""
    run_, src, spans, todo, a, b = _texts(project)
    changes, unclear = compare(a, b)
    return {"sig": sha("\x1e".join(a) + "\x1d" + "\x1e".join(b)), "source": len(a), "translation": len(b),
            "changes": [{"id": n, "kind": kind, "at": todo[a0] + 1, "src": a[a0:a1], "tr": b[b0:b1]}
                        for n, (kind, a0, a1, b0, b1) in enumerate(changes)],
            "unclear": [todo[x] + 1 if x < len(todo) else len(run_["segments"]) for x in unclear]}


def _joined(paragraphs: list[str]) -> str:
    """Paragraphs as the lines of one: a mark standing alone between them goes
    before the next line; a note's further paragraph loses its indent."""
    lines, held = [], []
    for k, p in enumerate(paragraphs):
        if not translate._todo(p):
            held.append(p.strip())
            continue
        line = p.rstrip().rstrip("\\").rstrip()
        if lines:
            line = INDENT.sub("", line)
        lines.append(" ".join(held + [line]) if held else line)
        held = []
    return "\\\n".join(lines) + (" " + " ".join(held) if held else "")


def _split(par: str, beside: list[str]) -> list[str]:
    """A paragraph's lines as paragraphs, as many lines to each as its
    translation has; one the translation indents, as a note's further
    paragraph, is indented here too."""
    lines, out, r = LINE.split(par.rstrip().rstrip("\\")), [], 0
    for t in beside:
        u = _units(t)
        p = "\\\n".join(ln.rstrip() for ln in lines[r:r + u])
        if r and INDENT.match(t) and not INDENT.match(p):
            p = "    " + p
        out.append(p)
        r += u
    return out


def apply(project: Project, sig: str, accept: list[int] | None) -> dict:
    """Take the accepted joins and splits (``None``: all) into the source text
    and the run."""
    from translatio import preparation, upstream

    with project.lock:
        run_, src, spans, todo, a, b = _texts(project)
        if sha("\x1e".join(a) + "\x1d" + "\x1e".join(b)) != sig:
            raise ProjectError("the texts changed meanwhile; look again")
        changes, _ = compare(a, b)
        take = [c for n, c in enumerate(changes) if accept is None or n in set(accept)]
        if not take:
            return {"version": None, "joined": 0, "split": 0, "upstream": upstream.count(project)}
        segs = run_["segments"]
        for kind, a0, a1, b0, b1 in sorted(take, key=lambda c: c[1], reverse=True):
            first, last = todo[a0], todo[a1 - 1]
            if kind == "join":
                new = [_joined([s["src"] for s in segs[first:last + 1]])]
            else:
                new = _split(segs[first]["src"], b[b0:b1])
            x, y = spans[first][0], spans[last][1]
            src = src[:x] + "\n\n".join(new) + src[y:]
            segs[first:last + 1] = [{"src": p, "out": out, "status": "done", "issues": translate.issues(p, out)}
                                    for p, out in zip(new, b[b0:b1])]
        joined = sum(c[0] == "join" for c in take)
        in_step = run_["preparation_sha"] == sha(translate._source_text(project)[0])
        project.save_working(preparation.STAGE, src)
        n = project.commit_working(preparation.STAGE, label=f"structure taken from the translation, {len(take)} places")
        now_text, taken = translate._source_text(project)
        if in_step and [now_text[x:y] for x, y in translate.par_spans(now_text)] == [s["src"] for s in segs]:
            run_["preparation"], run_["preparation_sha"] = taken, sha(now_text)
        translate._save_run(project, run_)
        project.log("structure_taken", joined=joined, split=len(take) - joined, version=n)
    return {"version": n, "joined": joined, "split": len(take) - joined, "upstream": upstream.count(project)}
