"""Corrections for the master: what was corrected in the source text and
belongs in the master too.

What becomes plain only in a later stage -- a slip of the transcription, a
verse set as prose, a note in several paragraphs -- is mostly corrected where
it is seen, in the source text, and the master stays as it was. Yet the master
is a text of its own, kept and delivered as such.

The source text is the master made ready line for line (Scriptor's translation
profile), and what stage 3 adds is known: the protection marks, the citations
linked to their entries, the translations beside passages in a third language.
Taken out on both sides, what still differs was changed in the source text by
hand. Each such change is offered for the master as a proposal; one the person
refuses is kept in the source text only (``preparation/upstream.json``) and not
offered again, until that place is changed once more.
"""

from __future__ import annotations

import difflib
import json
import re

from translatio import diffing, proposals
from translatio.project import Project, sha

LABEL = "corrections from the source text"
KIND = "upstream"
_CTX = 30

_REF_ENTRY = re.compile(r'<span id="\^ref-\d+"></span><dnt>(.*?)</dnt> \^ref-\d+')
_PLACED = re.compile(r" <dnt>\[[^\]\n]*?: [^\n]*?\]</dnt>")
_LINKED = re.compile(r"\[(\d+)\]\(#\^ref-\d+\)")
_FLAG = re.compile(r" ?\[\?\??FN:[^\]\n]*\]")


def as_master(text: str) -> str:
    """The source text without what stage 3 adds to the master."""
    text = _REF_ENTRY.sub(r"\1", text)
    text = _PLACED.sub("", text)
    text = _LINKED.sub(r"\1", text)
    return text.replace("<dnt>", "").replace("</dnt>", "")


def _normal(master: str) -> list[str]:
    """The master's lines as the source text has them, its additions taken
    out again: what an untouched source text gives under ``as_master``."""
    try:
        from scriptor.reflow.translation import prepare_translation
    except ImportError:                       # without Scriptor, compare plainly
        prepare_translation = None
    lines = master.split("\n")
    made = as_master(prepare_translation(master)).split("\n") if prepare_translation else []
    # the translation profile keeps the lines; should it ever not, compare plainly
    return made if len(made) == len(lines) else [_FLAG.sub("", ln) for ln in lines]


def _corrected(master: str, source: str) -> str:
    """The master with every hand change of the source text. Where the two
    agree once the additions are out, the master keeps its own line."""
    ml, nm, ns = master.split("\n"), _normal(master), as_master(source).split("\n")
    out: list[str] = []

    def take(a0, a1, b0, b1, deep):
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, nm[a0:a1], ns[b0:b1], autojunk=False).get_opcodes():
            if op == "equal":
                out.extend(ml[a0 + i1:a0 + i2])
            elif op == "replace" and deep:
                take(a0 + i1, a0 + i2, b0 + j1, b0 + j2, False)
            else:
                out.extend(ns[b0 + j1:b0 + j2])

    take(0, len(ml), 0, len(ns), True)
    return "\n".join(out)


# ----- the places kept in the source text only --------------------------------

def _kept_path(project: Project):
    return project.dir / "preparation" / "upstream.json"


def _kept(project: Project) -> set[str]:
    p = _kept_path(project)
    return set(json.loads(p.read_text(encoding="utf-8")).get("kept", [])) if p.is_file() else set()


def _key(corrected: str, hk: dict) -> str:
    """A change and the words around it in the corrected master: the same
    change elsewhere is another one. That text stays as it is while the
    master takes in corrections nearby; it changes where the source text is
    changed again."""
    b0, b1 = hk["b"]
    return sha("\x1f".join((corrected[max(0, b0 - _CTX):b0], hk["old"], hk["new"], corrected[b1:b1 + _CTX])))


def keep(project: Project, master: str, refused: list[dict]) -> None:
    """Keep these changes of ``master`` in the source text only: not offered
    again."""
    if not refused:
        return
    corrected = _corrected(master, project.working_text("preparation"))
    full = diffing.diff(master, corrected)
    keys = set()
    for r in refused:
        same = [hk for hk in full if (hk["a"], hk["old"], hk["new"]) == (r["a"], r["old"], r["new"])]
        keys |= {_key(corrected, hk) for hk in same
                 or [hk for hk in full if hk["a"][0] <= r["a"][1] and r["a"][0] <= hk["a"][1]]}
    kept = _kept(project) | keys
    p = _kept_path(project)
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"kept": sorted(kept)}, indent=1), encoding="utf-8")
    project.log("upstream_kept", n=len(refused))


# ----- what is offered ------------------------------------------------------------

_cache: dict[tuple, tuple[str, int]] = {}


def offered(project: Project) -> tuple[str, int] | None:
    """The master as the source text's corrections would make it, and their
    number, without those kept in the source text only. ``None`` where there
    is no source text yet."""
    if not project.versions("preparation") or not project.versions("master"):
        return None
    master, source = project.working_text("master"), project.working_text("preparation")
    if not master.strip() or not source.strip():
        return None
    kept = _kept(project)
    key = (str(project.dir), sha(master), sha(source), hash(frozenset(kept)))
    if key not in _cache:
        corrected = _corrected(master, source)
        hunks = diffing.diff(master, corrected)
        take = {hk["id"] for hk in hunks if _key(corrected, hk) not in kept}
        _cache.clear()
        _cache[key] = (diffing.apply(master, hunks, take), len(take))
    return _cache[key]


def count(project: Project) -> int:
    """The number of corrections offered; a text this cannot read costs the
    project's page nothing."""
    try:
        got = offered(project)
    except Exception as e:                    # noqa: BLE001
        project.log("upstream_failed", error=str(e)[:200])
        return 0
    return got[1] if got else 0


def propose(project: Project) -> dict | None:
    """The source text's corrections as a proposal for the master, in place
    of one made before. ``None`` where there are none."""
    for old in proposals.open_ones(project, "master"):
        if old.get("kind") == KIND:
            proposals.discard(project, old["id"])
    got = offered(project)
    if not got or not got[1]:
        return None
    master = project.working_text("master")
    return proposals.save(project, "master", sha(master), got[0], author="translatio", label=LABEL, kind=KIND)


def master_has_news(made_from: str, master: str, source: str) -> bool:
    """The master holds a change the source text does not: one made since the
    source text was made from it (``made_from``) that the source text lacks.
    What came into the master from the source text is no news to it."""
    base = "\n".join(_normal(made_from))
    theirs = diffing.diff(base, as_master(source))

    def known(h):
        return any(s["a"] == h["a"] and s["new"] == h["new"]
                   or s["a"][0] <= h["a"][0] and h["a"][1] <= s["a"][1] and h["new"] in s["new"] for s in theirs)

    return not all(known(h) for h in diffing.diff(base, "\n".join(_normal(master))))
