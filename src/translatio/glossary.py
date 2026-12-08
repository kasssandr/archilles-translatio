"""Glossaries: names and terms decided once and used again.

Stage 3 decides, per project, which form a name takes in the target language.
A glossary keeps those decisions beyond the project: a project that uses it
starts stage 3 with them already set, and closing stage 3 offers to take the
new and changed decisions back into it. Whoever translates from one field again
and again decides each name once.

A glossary belongs to the user, not to a project. It is kept as one JSON file
in the user's config directory, beside the settings, and has one target
language. An entry:

* ``variants``: the spellings in texts (Johanan b. Zakkai, Yohanan ben Zakkai),
* ``form``: the form in the target language (Jochanan ben Sakkai),
* ``kind``: person, place, people, god, work, term or other,
* ``note``: why this form, for the person; the model does not see it,
* ``project``: the title of the project it came from, and ``updated``.
"""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
import threading
import uuid

from translatio import paths
from translatio.project import now

KINDS = ("person", "place", "people", "god", "work", "term", "other")
DNT = re.compile(r"<dnt>.*?</dnt>", re.S)
_ID = re.compile(r"[0-9a-f]{8}")
_lock = threading.Lock()


class GlossaryError(ValueError):
    pass


def _dir():
    d = paths.config_dir() / "glossaries"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(gid: str):
    if not _ID.fullmatch(gid or ""):
        raise GlossaryError(f"no glossary {gid!r}")
    return _dir() / f"{gid}.json"


def _key(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def _entry(e: dict, project: str = "") -> dict:
    variants = []
    for v in e.get("variants") or []:
        v = re.sub(r"\s+", " ", str(v)).strip()
        if v and _key(v) not in {_key(x) for x in variants}:
            variants.append(v)
    kind = str(e.get("kind") or "").strip()
    return {"id": e.get("id") if _ID.fullmatch(str(e.get("id") or "")) else uuid.uuid4().hex[:8],
            "variants": variants,
            "form": re.sub(r"\s+", " ", str(e.get("form") or "")).strip(),
            "kind": kind if kind in KINDS else ("other" if kind else ""),
            "note": str(e.get("note") or "").strip(),
            "project": str(e.get("project") or project).strip(),
            "updated": e.get("updated") or now()}


# ----- the glossaries ---------------------------------------------------------

def load(gid: str) -> dict:
    p = _path(gid)
    if not p.exists():
        raise GlossaryError(f"no glossary {gid!r}")
    return json.loads(p.read_text(encoding="utf-8"))


def _write(g: dict) -> dict:
    g["updated"] = now()
    p = _path(g["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(g, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return g


def summary(g: dict) -> dict:
    return {"id": g["id"], "name": g["name"], "tgt": g.get("tgt", ""), "entries": len(g["entries"]),
            "updated": g.get("updated", "")}


def list_all(tgt: str | None = None) -> list[dict]:
    out = []
    for p in sorted(_dir().glob("*.json")):
        try:
            g = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if tgt and g.get("tgt") and g["tgt"] != tgt:
            continue
        out.append(summary(g))
    return sorted(out, key=lambda s: s["name"].casefold())


def create(name: str, tgt: str, entries: list[dict] | None = None) -> dict:
    name = name.strip()
    if not name:
        raise GlossaryError("a glossary needs a name")
    with _lock:
        return _write({"id": uuid.uuid4().hex[:8], "name": name, "tgt": (tgt or "").strip(),
                       "created": now(), "entries": [_entry(e) for e in entries or [] if e.get("form")]})


def update(gid: str, body: dict) -> dict:
    """Rename, or replace the entries (the interface sends the whole list)."""
    with _lock:
        g = load(gid)
        if str(body.get("name") or "").strip():
            g["name"] = body["name"].strip()
        if "entries" in body:
            old = {e["id"]: e for e in g["entries"]}
            entries = []
            for e in body["entries"]:
                if not str(e.get("form") or "").strip():
                    continue
                prev = old.get(e.get("id"))
                n = _entry(e)
                if prev and all(prev.get(k) == n[k] for k in ("variants", "form", "kind", "note")):
                    n["updated"] = prev.get("updated", n["updated"])
                elif prev:
                    n["updated"] = now()
                entries.append(n)
            g["entries"] = entries
        return _write(g)


def delete(gid: str) -> None:
    """Into a folder beside the glossaries, not gone: a glossary is years of decisions."""
    p = _path(gid)
    if p.exists():
        gone = _dir() / "deleted"
        gone.mkdir(exist_ok=True)
        shutil.move(str(p), str(gone / f"{gid}-{now().replace(':', '')[:15]}.json"))


# ----- exchange -----------------------------------------------------------------

def export_csv(gid: str) -> str:
    g = load(gid)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["form", "variants", "kind", "note", "project"])
    for e in g["entries"]:
        w.writerow([e["form"], " | ".join(e["variants"]), e["kind"], e["note"], e["project"]])
    return buf.getvalue()


def export_deepl(gid: str) -> str:
    """One spelling per line, tab, the form: what DeepL takes as a glossary."""
    g = load(gid)
    lines = [f"{v}\t{e['form']}" for e in g["entries"] for v in e["variants"]
             if v != e["form"] and "\t" not in v]
    return "\n".join(lines) + ("\n" if lines else "")


def parse_csv(text: str) -> list[dict]:
    """A CSV as ``export_csv`` writes it; also plain two columns (spelling, form),
    with comma, semicolon or tab."""
    text = text.lstrip("﻿")
    try:
        dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if not rows:
        return []
    head = [c.strip().casefold() for c in rows[0]]
    if "form" in head:
        idx = {k: head.index(k) for k in ("form", "variants", "kind", "note", "project") if k in head}
        get = lambda r, k: r[idx[k]].strip() if k in idx and idx[k] < len(r) else ""
        out = [{"form": get(r, "form"), "variants": [v for v in get(r, "variants").split("|")],
                "kind": get(r, "kind"), "note": get(r, "note"), "project": get(r, "project")} for r in rows[1:]]
    else:
        out = [{"variants": [r[0]], "form": r[1].strip()} for r in rows if len(r) >= 2]
    return [_entry(e) for e in out if e.get("form")]


def import_csv(gid: str, text: str) -> dict:
    """Entries from a CSV into a glossary. A spelling the glossary has already
    keeps its entry; the file adds spellings and entries, it changes no form."""
    new = parse_csv(text)
    with _lock:
        g = load(gid)
        added = joined = 0
        for e in new:
            hit = _find(g, e["variants"], e["form"])
            if hit:
                more = [v for v in e["variants"] if _key(v) not in {_key(x) for x in hit["variants"]}]
                if more:
                    hit["variants"] += more
                    hit["updated"] = now()
                    joined += 1
            else:
                g["entries"].append(e)
                added += 1
        _write(g)
    return {"added": added, "joined": joined}


# ----- glossary and plan ------------------------------------------------------------

def _find(g: dict, variants: list[str], form: str, entry_id: str | None = None) -> dict | None:
    if entry_id:
        hit = next((e for e in g["entries"] if e["id"] == entry_id), None)
        if hit:
            return hit
    keys = {_key(v) for v in variants}
    hit = next((e for e in g["entries"] if keys & {_key(v) for v in e["variants"]}), None)
    if hit:
        return hit
    return next((e for e in g["entries"] if form and _key(e["form"]) == _key(form)), None)


def _occurs(text: str, s: str) -> bool:
    return bool(s) and re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", text) is not None


def seed(plan: dict, text: str, gids: list[str]) -> int:
    """Put the glossaries' entries whose spellings occur in the text into the
    plan's names: decided, so neither the model's search nor its grouping
    changes the form. A form the person changed in this project stays; it is a
    decision for this project. Repeatable. Returns how many names it set."""
    body = DNT.sub(" ", text)
    names = plan.setdefault("names", [])
    n = 0
    for gid in gids:
        try:
            g = load(gid)
        except GlossaryError:
            continue
        for e in g["entries"]:
            occ = [v for v in e["variants"] if _occurs(body, v)]
            if not occ or not e["form"]:
                continue
            keys = {_key(v) for v in occ}
            hit = next((x for x in names if x.get("glossary") == gid and x.get("entry") == e["id"]), None) \
                or next((x for x in names if keys & {_key(v) for v in x["variants"]}), None)
            if hit is None:
                names.append({"id": uuid.uuid4().hex[:8], "variants": occ, "form": e["form"],
                              "kind": e["kind"], "keep": True, "edited": True,
                              "glossary": gid, "entry": e["id"]})
                n += 1
                continue
            if hit.get("glossary") and hit.get("glossary") != gid:
                continue                                  # the first glossary chosen wins
            hit["variants"] += [v for v in occ if _key(v) not in {_key(x) for x in hit["variants"]}]
            if not hit.get("glossary"):
                if not hit.get("edited"):                 # the model's proposal gives way
                    hit["form"] = e["form"]
                    hit["edited"] = True
                    n += 1
                hit["glossary"], hit["entry"] = gid, e["id"]
                hit.setdefault("kind", e["kind"])
    return n


def harvest(plan: dict, gid: str) -> list[dict]:
    """What the plan's decisions would add to or change in the glossary: names
    it lacks, forms decided differently, spellings it does not know."""
    g = load(gid)
    out = []
    for nm in plan.get("names", []):
        if nm.get("keep") is False or not nm.get("form"):
            continue
        hit = _find(g, nm["variants"], nm["form"], nm.get("entry") if nm.get("glossary") == gid else None)
        if hit is None:
            out.append({"name": nm["id"], "action": "new", "form": nm["form"], "variants": nm["variants"],
                        "kind": nm.get("kind", "")})
            continue
        more = [v for v in nm["variants"] if _key(v) not in {_key(x) for x in hit["variants"]}]
        if nm["form"] != hit["form"]:
            out.append({"name": nm["id"], "action": "change", "form": nm["form"], "old_form": hit["form"],
                        "variants": more, "kind": nm.get("kind", "")})
        elif more:
            out.append({"name": nm["id"], "action": "variants", "form": nm["form"], "variants": more,
                        "kind": nm.get("kind", "")})
    return out


def adopt(plan: dict, gid: str, name_ids: list[str], project: str = "") -> dict:
    """Take the chosen names into the glossary; the plan's names are linked to
    their entries afterwards."""
    chosen = set(name_ids)
    counts = {"new": 0, "change": 0, "variants": 0}
    with _lock:
        g = load(gid)
        for nm in plan.get("names", []):
            if nm["id"] not in chosen or nm.get("keep") is False or not nm.get("form"):
                continue
            hit = _find(g, nm["variants"], nm["form"], nm.get("entry") if nm.get("glossary") == gid else None)
            if hit is None:
                hit = _entry({"variants": nm["variants"], "form": nm["form"], "kind": nm.get("kind", "")}, project)
                g["entries"].append(hit)
                counts["new"] += 1
            else:
                more = [v for v in nm["variants"] if _key(v) not in {_key(x) for x in hit["variants"]}]
                if nm["form"] != hit["form"]:
                    hit["form"] = nm["form"]
                    counts["change"] += 1
                elif more:
                    counts["variants"] += 1
                hit["variants"] += more
                hit["project"] = project or hit.get("project", "")
                hit["updated"] = now()
            nm["glossary"], nm["entry"] = gid, hit["id"]
        _write(g)
    return counts
