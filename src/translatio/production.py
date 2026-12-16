"""Stage 5, production: the text set as the person orders it, by Scriptor.

The text is the translation; in a project that does not translate
(``Project.translates``) it is the source text, where its stage is closed and
it carries the enrichments of a study edition, or else the master.

An order is one choice or more on each of three axes (docs/GLOSSARY.md):
which text (reading or study edition), how a PDF is set (page for page,
reflow, tablet, parallel text) and which files (Markdown, PDF, EPUB, Word,
InDesign).
Every file is
made by Scriptor from the text as it stands at its last version, and
lands in the output folder of the settings under a name that says what it is.

Before Scriptor sets it, the translation's header is completed: its own title
and language, the original's title, year, publisher and DOI, so that the
colophon can cite the original. The project's files are not changed by it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from translatio import calibre, settings
from translatio.jobs import Cancelled, Job
from translatio.project import Project, ProjectError, now

STAGE = "production"
TEXTS = ("reading", "study")
SETTINGS = ("page_for_page", "reflow", "tablet", "parallel")
# The settings' names until 2026-12; an order saved then is read with these.
RENAMED = {"reference": "page_for_page", "synopsis": "parallel"}
FILES = ("md", "pdf", "epub", "docx", "idml")
# The design of a PDF, its face and the paper of a reflowed one (Scriptor:
# --design, --font, --paper); "auto" leaves the design to the text and the
# settings, the face to the design. An InDesign document (IDML) is set as
# the reflowed PDF is, on its paper, in its design and face.
DESIGNS = ("auto", "ornamented", "plain")
FONTS = ("auto", "garamond", "libertinus", "noto", "gentium")
PAPERS = ("octavo", "a5", "a4", "letter")
OVERRUNS = ("extended", "extra")
MARKS = ("margin", "inline")
# The colophon note of an order (``order["colophon_note"]``): words the person
# adds to every file's colophon behind the citation of the original, such as
# a note on an older translation the study edition documents. Scriptor reads
# it from this file beside the text (``--colophon-note``).
NOTE_FILE = "colophon-note.md"
# Settings that keep the original's pages, and so need its PDF.
PAGED = ("page_for_page", "tablet", "parallel")

# What a file's name says of it, in the language of the interface.
LABELS = {
    "en": {"reading": "reading edition", "study": "study edition", "page_for_page": "page for page",
           "reflow": "reflow", "tablet": "tablet", "parallel": "parallel text", "master": "master",
           "extended": "extended pages", "extra": "extra pages",
           "a5": "A5", "a4": "A4 working copy", "letter": "Letter working copy"},
    "de": {"reading": "Leseausgabe", "study": "Studienausgabe", "page_for_page": "seitengetreu",
           "reflow": "Neuumbruch", "tablet": "Tablet", "parallel": "Synopse", "master": "Master",
           "extended": "verlängerte Seiten", "extra": "Zusatzseiten",
           "a5": "A5", "a4": "A4-Arbeitsexemplar", "letter": "Letter-Arbeitsexemplar"},
}

_BLOCK = re.compile(r"\A---\n(.*?)\n---\n", re.S)


# ----- the text --------------------------------------------------------------

_DNT = re.compile(r"</?dnt>")


def text_stage(p: Project) -> str:
    """The stage whose text production sets: the translation; without one,
    the source text where its stage is closed, else the master."""
    if p.translates:
        return "translation"
    if p.stage("preparation")["status"] == "done" and p.taken_version("preparation"):
        return "preparation"
    return "master"


def taken_text(p: Project) -> tuple[str, int, str]:
    """The stage, version and text production sets: the version the stage
    was closed with (taking in what was changed after the close), else its
    latest. The source text's protection marks are taken out: they are for a
    translator, and nothing is translated."""
    stage = text_stage(p)
    n = p.taken_version(stage)
    if not n:
        raise ProjectError("there is no translation yet" if stage == "translation" else "there is no master yet")
    body = p.read_version(stage, n).replace("\r\n", "\n")
    return stage, n, _DNT.sub("", body) if stage == "preparation" else body


def translation(p: Project) -> tuple[int, str]:
    """The version production sets and its text (``taken_text``)."""
    _, n, body = taken_text(p)
    return n, body


def _fields(text: str) -> tuple[list[tuple[str, list[str]]], str]:
    """The header as (key, lines) in order, and the body. A key's lines are
    its own and the indented ones below it (a YAML list)."""
    m = _BLOCK.match(text)
    if not m:
        return [], text
    fields: list[tuple[str, list[str]]] = []
    for line in m.group(1).split("\n"):
        key = re.match(r"^([A-Za-z_][\w-]*):", line)
        if key or not fields:
            fields.append((key.group(1) if key else "", [line]))
        else:
            fields[-1][1].append(line)
    return fields, text[m.end():]


def _value(fields: list[tuple[str, list[str]]], key: str) -> str:
    for k, lines in fields:
        if k == key:
            v = lines[0].split(":", 1)[1].strip()
            return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v
    return ""


def _quote(value: str) -> str:
    return '"' + str(value).replace('"', "'") + '"'


def _plain(s: str) -> str:
    """A heading's text without its emphasis and note references."""
    s = re.sub(r"\[\^[^\]]+\]", "", s)
    return re.sub(r"[*_]+", "", s).strip()


def guess_title(text: str) -> str:
    """The translation's own title: its first heading of the first rank, if it
    opens the text (among its first blocks), as Scriptor reads a translation's
    title. '' where none does: a book opens with its front matter."""
    _, body = _fields(text)
    blocks = [b for b in body.split("\n\n") if b.strip() and not re.fullmatch(r"\[p\. [^\]]+\]", b.strip())]
    for b in blocks[:6]:
        if m := re.match(r"^# (.+)$", b.strip()):
            return _plain(m.group(1))
    return ""


def prepared(p: Project, text: str, title: str) -> str:
    """The translation with its header completed for the setting: its own
    title and language, and what the colophon's citation needs of the
    original (``original_title``, ``year``, and from Calibre publisher and
    DOI). A field the header has keeps its value."""
    fields, body = _fields(text)
    d = p.data
    original_title = _original_title(p, text)
    have = {k for k, _ in fields}
    # The translation's own title, where its header has one of its own and
    # Stage 5 names none: it is not to be overwritten by the original's.
    own = _value(fields, "title")
    title = title or (own if own and own != original_title else "")
    put: dict[str, str] = {"title": title or original_title, "original_title": original_title,
                           "language": p.target_lang,
                           "original_language": d.get("source_lang") or ""}
    extra: dict[str, str] = {}
    if d.get("author") and "author" not in have:
        extra["author"] = d["author"]
    if d.get("year"):
        extra["year"] = d["year"]
    extra.update(published_in(d.get("published_in") or ""))
    library, book = settings.calibre_library(), d["original"].get("calibre_id")
    if library and book:
        try:
            extra = {**calibre.details(library, book), **extra}
        except Exception:                      # a citation without them is still one
            pass
    if p.translates:
        # The colophon says it is a translation, and one made with the help of AI.
        # One handed in without naming its tool claims none.
        if made_with := [x for x in (tool(p), *models(p, body)) if x]:
            extra["translated_with"] = ", ".join(made_with)
    put.update({k: v for k, v in extra.items() if k not in have and v})
    out, done = [], set()
    for key, lines in fields:
        if key in put and key not in done:
            if put[key]:
                out.append(f"{key}: {_quote(put[key])}")
            done.add(key)
        else:
            out.extend(lines)
    out += [f"{k}: {_quote(v)}" for k, v in put.items() if k not in done and v]
    return "---\n" + "\n".join(out) + "\n---\n" + body.lstrip("\n")


def published_in(value: str) -> dict[str, str]:
    """The intake's "published in" as the header's fields: "Berlin: Weidmann
    1915" is a place and a publisher, anything else ("Hermes 50 (1915),
    395–415", "in: Festschrift für …") the journal or collection the text
    appeared in."""
    v = value.strip()
    if not v:
        return {}
    m = re.match(r"^([^:\d]{2,40}):\s*(\S.*)$", v)
    if m and len(m.group(1).split()) <= 3 and m.group(1).strip().lower() != "in":
        return {"place": m.group(1).strip(), "publisher": m.group(2).strip()}
    return {"journal": re.sub(r"^in:\s*", "", v, flags=re.I)}


def _handed_in(p: Project) -> dict | None:
    """What a translation handed in from the terminal (``translatio put``)
    says of itself in its version: the tool and the models it was made with,
    where they were named. ``None`` for a translation made here."""
    n = p.taken_version("translation") or 0
    # An edit by hand keeps what the text was made with: the last version
    # that was not one decides.
    made = [v for v in p.versions("translation") if v["n"] <= n and v.get("author") not in ("human", "external")]
    return made[-1] if made and made[-1].get("author") == "terminal" else None


def tool(p: Project) -> str:
    """The tool the translation was made with: Translatio, the Archillator
    for a translation read in from it, or the one a translation handed in
    names."""
    if (handed := _handed_in(p)) is not None:
        return handed.get("tool") or ""
    path = p.dir / "translation" / "run.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8")).get("tool") or "Translatio"
    return "Translatio"


def models(p: Project, body: str) -> list[str]:
    """The models whose words stand in the translation: the run's, and that
    of a paragraph translated anew whose wording was kept."""
    if (handed := _handed_in(p)) is not None:
        return [m.strip() for m in (handed.get("models") or "").split(",") if m.strip()]
    path = p.dir / "translation" / "run.json"
    if not path.is_file():
        return []
    run_ = json.loads(path.read_text(encoding="utf-8"))
    found = [run_["model"]] if run_.get("model") else []
    for seg in run_.get("segments", []):
        for alt in seg.get("alternatives", []):
            if alt.get("model") and alt.get("out") and alt["out"].strip() in body:
                found.append(alt["model"])
    return list(dict.fromkeys(found))


def _original_title(p: Project, text: str) -> str:
    """The original's title: as the translation's header names it as such,
    else as the master's header has it, else as the intake has it. The
    translation's own ``title`` is the original's only where there is no
    master to ask: a reader may set it to the translated title, and the
    colophon then called the original by the translation's name."""
    fields, _ = _fields(text)
    if found := _value(fields, "original_title"):
        return found
    n = p.taken_version("master")
    if n:
        return _value(_fields(p.read_version("master", n))[0], "title") or p.data["title"]
    return _value(fields, "title") or p.data["title"]


def enrichments(text: str) -> int:
    """How many enrichments the text carries: translations of passages in
    third languages, and the corrigenda and addenda its header declares."""
    from scriptor.typeset.enrichments import LABELS as KNOWN
    fields, body = _fields(text)
    declared = [s.strip() for s in _value(fields, "enrichments").split(";") if s.strip()]
    labels = "|".join(re.escape(lb.rstrip(":")) for lb in (*KNOWN, *declared))
    return len(re.findall(r"\[(?:" + labels + r")[^\]\n:]*:", body))


# ----- the order -------------------------------------------------------------

def _dir(p: Project) -> Path:
    d = p.dir / STAGE
    d.mkdir(exist_ok=True)
    return d


def original_is_pdf(p: Project) -> bool:
    return p.original_path.suffix.lower() == ".pdf" and p.original_path.is_file()


def has_pages(p: Project) -> bool:
    """Whether the settings that keep the original's pages can be made: there
    is a PDF with them, and for an original that is not that PDF, the
    pagination that says which page of it carries which page mark."""
    if p.pages_pdf is None:
        return False
    return original_is_pdf(p) or (p.dir / "master" / "pagination.json").is_file()


def default_order(p: Project) -> dict:
    try:
        title = guess_title(taken_text(p)[2])
    except ProjectError:
        title = ""
    return {"texts": ["reading"], "settings": ["reflow"], "files": ["pdf"],
            "overrun": "extra", "marks": "margin", "title": title,
            "design": "auto", "font": "auto", "paper": "octavo", "colophon_note": ""}


def order(p: Project) -> dict:
    path = p.dir / STAGE / "order.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if "settings" in saved:
        saved["settings"] = [RENAMED.get(x, x) for x in saved["settings"]]
    return {**default_order(p), **saved}


def save_order(p: Project, new: dict) -> dict:
    o = order(p)
    o.update({k: v for k, v in new.items() if k in o})
    o["texts"] = [x for x in TEXTS if x in o["texts"]]
    o["settings"] = [x for x in SETTINGS if x in o["settings"]]
    o["files"] = [x for x in FILES if x in o["files"]]
    if o["overrun"] not in OVERRUNS:
        o["overrun"] = "extra"
    if o["marks"] not in MARKS:
        o["marks"] = "margin"
    for key, known in (("design", DESIGNS), ("font", FONTS), ("paper", PAPERS)):
        if o[key] not in known:
            o[key] = known[0]
    o["title"] = str(o.get("title") or "").strip()
    o["colophon_note"] = str(o.get("colophon_note") or "").replace("\r\n", "\n").strip()
    (_dir(p) / "order.json").write_text(json.dumps(o, indent=1, ensure_ascii=False), encoding="utf-8")
    return o


def _safe(s: str, limit: int = 60) -> str:
    s = re.split(r":\s|\s[–—]\s", s, maxsplit=1)[0]
    s = re.sub(r'[<>:"/\\|?*„“”«»‚‘’]', "", s)
    s = re.sub(r"\s+", " ", s).strip(" .…")
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(" ,;.")
    return s or "untitled"


def _surname(author: str) -> str:
    first = re.split(r"\s*(?:&|;| and | und |/)\s*", author.strip())[0]
    if "," in first:
        return _safe(first.split(",")[0], 30)
    return _safe(first.split()[-1], 30) if first.split() else ""


def base_name(p: Project, o: dict, text: str) -> str:
    """What every file of the order is called before what says which it is:
    the author's surname and the translation's title, shortened."""
    title = o.get("title") or guess_title(text) or p.data["title"]
    surname = _surname(p.data.get("author") or "")
    return f"{surname} - {_safe(title)}" if surname else _safe(title)


def plan(p: Project, o: dict, lang: str = "en") -> list[dict]:
    """The files an order makes, each with its name and how Scriptor makes it."""
    lab = LABELS.get(lang, LABELS["en"])
    stage, _, text = taken_text(p)
    surname = _surname(p.data.get("author") or "")
    base = base_name(p, o, text)
    # Where the text carries no enrichments, both editions are the same text:
    # it is made once, and its name does not say which.
    texts = o["texts"] if enrichments(text) else o["texts"][:1]
    named = len(texts) > 1 or bool(enrichments(text))
    out: list[dict] = []
    if "md" in o["files"]:
        out.append({"kind": "md", "name": f"{base}.md"})
    if "md" in o["files"] and stage != "master":
        # Set from the master itself, the Markdown above is the master already.
        orig = _safe(_original_title(p, text))
        out.append({"kind": "master", "name": f"{surname} - {orig} ({lab['master']}).md" if surname
                    else f"{orig} ({lab['master']}).md"})
    for kind in ("pdf", "epub", "docx", "idml"):
        if kind not in o["files"]:
            continue
        for tx in texts:
            for st in (o["settings"] if kind == "pdf" else [None]):
                if st in PAGED and not has_pages(p):
                    continue
                parts = [lab[tx]] if named else []
                if st:
                    parts.append(lab[st])
                if st == "parallel":
                    # The two forms are two files: one does not replace the other.
                    parts.append(lab[o["overrun"]])
                if (st == "reflow" or kind == "idml") and o["paper"] != "octavo":
                    parts.append(lab[o["paper"]])
                suffix = f" ({', '.join(parts)})" if parts else ""
                out.append({"kind": kind, "text": tx, "setting": st, "name": f"{base}{suffix}.{kind}"})
    return out


def is_essay(text: str) -> bool:
    """A text of one chapter at most, as Scriptor tells an essay from a book:
    at most one heading of the first rank outside its front matter."""
    _, body = _fields(text)
    body = re.sub(r"\[region: front-matter\].*?(?=\[region: |\Z)", "", body, flags=re.S)
    return len(re.findall(r"^# ", body, re.M)) <= 1


def design(o: dict, text: str) -> str:
    """The design a PDF of the order is set in: the order's, or where it
    leaves it to the text, the one the settings give an essay or a book."""
    if o.get("design") in DESIGNS[1:]:
        return o["design"]
    chosen = settings.load().get("design") or {}
    return chosen.get("essay" if is_essay(text) else "book") or ("plain" if is_essay(text) else "ornamented")


def _command(item: dict, src: Path, dest: Path, p: Project, o: dict) -> list[str]:
    cmd = [sys.executable, "-m", "scriptor"]
    mode = "none" if item["text"] == "reading" else "notes"
    # The colophon note, written beside the text by ``run``.
    note = src.with_name(NOTE_FILE)
    noted = ["--colophon-note", str(note)] if note.is_file() else []
    if item["kind"] == "pdf":
        cmd += ["typeset", str(src), "--out", str(dest), "--enrichments", mode, *noted,
                "--design", design(o, src.read_text(encoding="utf-8"))]
        if o.get("font", "auto") != "auto":
            cmd += ["--font", o["font"]]
        st = item["setting"]
        if st == "reflow":
            cmd += ["--flow", "--marks", o["marks"], "--paper", o.get("paper", "octavo")]
        elif st == "tablet":
            cmd += ["--profile", "tablet"]
        elif st == "parallel":
            cmd += ["--profile", "parallel", "--original", str(p.pages_pdf), "--overrun", o["overrun"]]
        return cmd
    if item["kind"] == "idml":
        # Set by DesignCraft as the reflowed PDF is; its face lands beside it
        # in the output folder, in "Document Fonts".
        cmd += ["idml", str(src), "--out", str(dest), "--enrichments", mode, *noted,
                "--design", design(o, src.read_text(encoding="utf-8")), "--paper", o.get("paper", "octavo"),
                "--marks", o["marks"]]
        if o.get("font", "auto") != "auto":
            cmd += ["--font", o["font"]]
        return cmd
    return cmd + [item["kind"], str(src), "--out", str(dest), "--enrichments", mode, *noted]


def made(p: Project) -> list[dict]:
    path = p.dir / STAGE / "made.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def _record(p: Project, entries: list[dict]) -> None:
    names = {e["name"] for e in entries}
    kept = [e for e in made(p) if e["name"] not in names]
    (_dir(p) / "made.json").write_text(json.dumps(kept + entries, indent=1, ensure_ascii=False),
                                       encoding="utf-8")


def run(p: Project, job: Job, lang: str = "en") -> dict:
    """Make every file of the saved order. One that fails does not stop the
    others; the result names it."""
    o = order(p)
    items = plan(p, o, lang)
    if not items:
        raise ProjectError("the order makes no file")
    stage, version, text = taken_text(p)
    folder = settings.output_dir()
    work = _dir(p) / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    # Named as the Markdown output is: the colophon names the file it was set from.
    src = work / f"{base_name(p, o, text)}.md"
    src.write_text(prepared(p, text, o.get("title") or ""), encoding="utf-8", newline="\n")
    pagination = p.dir / "master" / "pagination.json"
    if pagination.is_file():
        shutil.copyfile(pagination, src.with_name(src.name + ".pagination.json"))
    if o.get("colophon_note"):
        src.with_name(NOTE_FILE).write_text(o["colophon_note"] + "\n", encoding="utf-8", newline="\n")
    done, failed = [], []
    for i, item in enumerate(items, 1):
        job.check()
        dest = folder / item["name"]
        job.emit("output", line=f"[{i}/{len(items)}] {item['name']}")
        try:
            if item["kind"] in ("md", "master"):
                _copy_md(p, item, src, dest)
            else:
                _scriptor(_command(item, src, dest, p, o), work, job)
            if not dest.is_file():
                raise RuntimeError("Scriptor made no file")
        except Cancelled:
            raise
        except Exception as e:                  # the next file may still be made
            failed.append({"name": item["name"], "error": str(e)[-600:]})
            job.emit("output", line=f"  failed: {str(e).splitlines()[-1] if str(e) else e}")
            continue
        done.append({**item, "path": str(dest), "stage": stage, "version": version, "made": now(),
                     "bytes": dest.stat().st_size})
    _record(p, done)
    p.log("production", made=[d["name"] for d in done], failed=[f["name"] for f in failed],
          stage=stage, version=version, folder=str(folder))
    return {"made": [d["name"] for d in done], "failed": failed, "folder": str(folder)}


def _copy_md(p: Project, item: dict, src: Path, dest: Path) -> None:
    """The Markdown as Translatio keeps it: the translation with its header
    completed, or the master in the original's language; each with the
    pagination sidecar beside it, as a bundle has it."""
    if item["kind"] == "md":
        shutil.copyfile(src, dest)
    else:
        n = p.taken_version("master")
        if not n:
            raise ProjectError("there is no master")
        dest.write_text(p.read_version("master", n), encoding="utf-8", newline="\n")
    pagination = p.dir / "master" / "pagination.json"
    if pagination.is_file():
        shutil.copyfile(pagination, dest.with_name(dest.name + ".pagination.json"))


def _scriptor(cmd: list[str], cwd: Path, job: Job) -> None:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", cwd=cwd)
    log = []
    assert proc.stdout is not None
    for line in proc.stdout:
        log.append(line.rstrip())
        job.emit("scriptor", line="  " + line.rstrip())
        if job.cancelled:
            proc.kill()
            raise Cancelled()
    if proc.wait() != 0:
        raise RuntimeError("\n".join(log[-8:]) or "Scriptor failed")


def reveal(path: Path) -> None:
    """Show a folder in the system's file manager."""
    if sys.platform == "win32":
        import os
        os.startfile(path)                      # noqa: S606 -- a local folder of our own
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
