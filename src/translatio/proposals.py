"""Proposals: a changed text offered for a stage, never written into it unasked.

The person accepts or refuses each change (a hunk of the diff against the
working copy); what they accept becomes a new version. The page correction
makes them for the master, Claude's help for any stage with a text.

A proposal is kept in ``<stage>/proposals/<id>.json`` with the whole changed
text and the checksum of the working copy it was made from: once that copy
has changed, the proposal is stale and no longer applied.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from translatio import anchors, diffing
from translatio.project import VERSIONED, Project, ProjectError, now, sha


def _dir(project: Project, stage: str) -> Path:
    if stage not in VERSIONED:
        raise ProjectError(f"stage {stage!r} has no text")
    d = project.dir / stage / "proposals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write(project: Project, prop: dict) -> None:
    (_dir(project, prop.get("stage", "master")) / f"{prop['id']}.json").write_text(
        json.dumps(prop, indent=1, ensure_ascii=False), encoding="utf-8")


def save(project: Project, stage: str, base_sha: str, text: str, *, author: str,
         label: str, questions: list[dict] | None = None, **extra) -> dict:
    """Keep a proposal for ``stage``. ``label`` names the version it becomes;
    ``questions`` (``page``, ``quote``, ``question``) become notes when it is applied."""
    prop = {"id": uuid.uuid4().hex[:10], "stage": stage, "created": now(), "base_sha": base_sha,
            "author": author, "label": label, "questions": questions or [], "text": text,
            "status": "open", **extra}
    prop.setdefault("pages", [])
    prop.setdefault("failures", [])
    _write(project, prop)
    project.log("proposal", id=prop["id"], stage=stage, author=author)
    return prop


def load(project: Project, pid: str) -> dict:
    for stage in VERSIONED:
        p = project.dir / stage / "proposals" / f"{pid}.json"
        if p.is_file():
            prop = json.loads(p.read_text(encoding="utf-8"))
            prop.setdefault("stage", stage)          # the page correction's, made before stages had them
            return prop
    raise ProjectError(f"no proposal {pid}")


def review(project: Project, pid: str) -> dict:
    """The proposal's changes to the working copy. A stale one no longer fits
    it: where the proposal kept the text it was made from (``base_text``, an
    agent's), its changes are shown against that, with both texts, so that they
    can be carried over by hand."""
    prop = load(project, pid)
    base = project.working_text(prop["stage"])
    stale = sha(base) != prop["base_sha"]
    out = {k: v for k, v in prop.items() if k not in ("text", "base_text")}
    if not stale:
        return {**out, "stale": False, "hunks": diffing.diff(base, prop["text"])}
    start = prop.get("base_text")
    hunks = diffing.diff(start, prop["text"]) if start is not None else []
    return {**out, "stale": True, "hunks": hunks, "text": prop["text"], "base_text": start}


def apply(project: Project, pid: str, accept: list[int] | None) -> dict:
    """Take in the accepted changes (``None``: all of them) as a new version."""
    with project.lock:
        prop = load(project, pid)
        stage = prop["stage"]
        if prop["status"] != "open":
            raise ProjectError("this proposal is already settled")
        project.commit_working(stage, label=f"before {prop.get('label') or 'a proposal'}")
        base = project.working_text(stage)
        if sha(base) != prop["base_sha"]:
            raise ProjectError("the text changed since the proposal was made")
        hunks = diffing.diff(base, prop["text"])
        if accept is None:
            accept = [hk["id"] for hk in hunks]
        new = diffing.apply(base, hunks, set(accept))
        if prop.get("kind") == "upstream":
            # what the person left out belongs to the source text only
            from translatio import upstream
            upstream.keep(project, base, [hk for hk in hunks if hk["id"] not in set(accept)])
        n = None
        if accept:
            extra = {k: prop[k] for k in ("model", "provider", "tokens_in", "tokens_out", "pages", "session")
                     if prop.get(k) not in (None, [], "")}
            label = prop.get("label") or "page correction"
            n = project.add_version(stage, new, author=prop.get("author", "model"),
                                    label=f"{label}, {len(accept)} of {len(hunks)} changes", **extra)
        for q in prop.get("questions") or []:
            anchor = None
            if q.get("quote"):
                i = new.find(q["quote"])
                if i >= 0:
                    anchor = anchors.make(new, i, i + len(q["quote"]))
            project.add_note(stage, "question", q["question"],
                             anchor or {"page": q.get("page"), "quote": "", "occ": 0},
                             author=prop.get("model") or prop.get("author", "model"))
        prop["status"] = "applied"
        prop["accepted"] = sorted(accept)
        _write(project, prop)
        return {"version": n, "accepted": len(accept), "of": len(hunks), "stage": stage}


def discard(project: Project, pid: str) -> None:
    prop = load(project, pid)
    if prop["status"] == "open":
        prop["status"] = "discarded"
        _write(project, prop)


def open_ones(project: Project, stage: str | None = None) -> list[dict]:
    """The open proposals, of one stage or of all, without their texts."""
    out = []
    for s in ([stage] if stage else VERSIONED):
        d = project.dir / s / "proposals"
        for p in sorted(d.glob("*.json")) if d.exists() else []:
            prop = json.loads(p.read_text(encoding="utf-8"))
            if prop["status"] == "open":
                out.append({"stage": s, **{k: v for k, v in prop.items() if k != "text"}})
    return out
