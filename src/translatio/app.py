"""The local server: a JSON interface for the browser and the static interface itself."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from translatio import __version__, anchors, archillator, assist, calibre, checks, correction, diffing, glossary, jobs, pages, pipeline, preparation, production, proposals, readers, settings, structure, translate, upstream
from translatio.project import STAGES, VERSIONED, Project, ProjectError

WEB = Path(__file__).parent / "web"


def _code_stamp() -> float:
    """The newest change to the Python code this server runs. The interface is
    read from disk on every load, the code only at start: after an update the
    page would talk to a server that lacks what it asks for."""
    dirs = [Path(__file__).parent]
    try:
        import scriptor
        dirs.append(Path(scriptor.__file__).parent)
    except ImportError:
        pass
    return max((f.stat().st_mtime for d in dirs for f in d.rglob("*.py")), default=0.0)


_STARTED_WITH = _code_stamp()
ACCEPTED = readers.ACCEPTED

app = FastAPI(title="Translatio", version=__version__)
app.mount("/static", StaticFiles(directory=WEB), name="static")

LOCAL_HOSTS = ("127.0.0.1", "localhost", "testserver")


@app.middleware("http")
async def _local_only(request: Request, call_next):
    """Only this machine's browser, and only Translatio's own page: a foreign
    host name (DNS rebinding) is refused, and a request that changes anything
    must carry a header no other web page can send without our consent."""
    from fastapi.responses import JSONResponse
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if host not in LOCAL_HOSTS:
        return JSONResponse({"detail": "forbidden host"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-translatio") != "1":
        return JSONResponse({"detail": "missing X-Translatio header"}, status_code=403)
    response = await call_next(request)
    # The interface asks every time whether it changed (a cheap 304 on this
    # machine). Without it the browser guesses a lifetime of its own and keeps
    # running the old scripts after an update.
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(ProjectError)
async def _project_error(_req: Request, exc: ProjectError):
    from fastapi.responses import JSONResponse
    body = {"detail": str(exc)}
    if getattr(exc, "rescued", None):
        body["rescued"] = exc.rescued        # a refused save's text, held as this version
    return JSONResponse(body, status_code=409)


@app.exception_handler(glossary.GlossaryError)
async def _glossary_error(_req: Request, exc: glossary.GlossaryError):
    from fastapi.responses import JSONResponse
    return JSONResponse({"detail": str(exc)}, status_code=404 if str(exc).startswith("no glossary") else 400)


def _disposition(kind: str, name: str) -> str:
    """A file name every browser takes: UTF-8 where it can, a plain ASCII form
    beside it for one that cannot (WebKit)."""
    import unicodedata
    from urllib.parse import quote
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().replace('"', "")
    return f"{kind}; filename=\"{plain or 'file'}\"; filename*=UTF-8''{quote(name)}"


def _project(pid: str) -> Project:
    folder = settings.root() / pid
    if not (folder / "project.json").is_file() or folder.parent != settings.root():
        raise HTTPException(404, "no such project")
    return Project(folder)


def _versioned(stage: str) -> str:
    if stage not in VERSIONED:
        raise HTTPException(404, "this stage has no text")
    return stage


# ----- interface ----------------------------------------------------------

@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/info")
def info():
    return {"version": __version__, "stages": STAGES, "stale": _code_stamp() > _STARTED_WITH}


# ----- settings -----------------------------------------------------------

@app.get("/api/settings")
def get_settings():
    return settings.public(settings.load())


@app.put("/api/settings")
def put_settings(body: dict):
    body = dict(body)
    for prov in (body.get("providers") or {}).values():   # an empty key field keeps the key
        if isinstance(prov, dict) and not prov.get("api_key"):
            prov.pop("api_key", None)
        if isinstance(prov, dict):
            prov.pop("has_key", None)
    if body.get("root"):
        Path(body["root"]).expanduser().mkdir(parents=True, exist_ok=True)
    return settings.public(settings.save(body))


# ----- projects -----------------------------------------------------------

@app.get("/api/projects")
def list_projects():
    return [p.summary() for p in Project.list(settings.root())]


@app.post("/api/projects")
async def create_project(file: UploadFile = File(...), meta: str = Form("{}"),
                         extras: list[UploadFile] = File(default=[])):
    """A new project from its original; ``extras`` are what a bundle carries
    beside its text: the pagination sidecar and the PDF with the pages."""
    name = Path(file.filename or "source.pdf").name
    if not name.lower().endswith(ACCEPTED):
        raise HTTPException(415, "Translatio reads PDF, EPUB, DOCX, Markdown, text and Kindle (AZW3, MOBI) files")
    for extra in extras:
        if not (extra.filename or "").lower().endswith((".json", ".pdf")):
            raise HTTPException(415, f"{extra.filename}: a bundle carries a pagination sidecar (.json) or a PDF beside its text")
    content = await file.read()
    p = Project.create(settings.root(), name, content, meta=json.loads(meta or "{}"))
    for extra in extras:
        try:
            p.attach(extra.filename or "", await extra.read())
        except ProjectError as e:
            p.log("attach_refused", file=extra.filename, reason=str(e))
    pipeline.take_metadata(p)
    library = settings.calibre_library()
    if library:
        try:
            found = calibre.candidates(library, name)
        except (OSError, sqlite3.Error):         # a locked or odd library never stops a project
            found = []
        if len(found) == 1:
            p.set_calibre(found[0], fill=True)
    return p.summary()


class FromCalibre(BaseModel):
    id: int
    format: str | None = None
    source_lang: str | None = None
    target_lang: str | None = None


def _library() -> Path:
    library = settings.calibre_library()
    if library is None:
        raise HTTPException(409, "no Calibre library is set: choose it in the settings first")
    return library


@app.get("/api/calibre/{book_id}")
def calibre_title(book_id: int):
    """A Calibre title and the formats a project could begin from."""
    library = _library()
    found = calibre.book(library, book_id)
    if found is None:
        raise HTTPException(404, f"no Calibre title {book_id}")
    return {**found, "formats": sorted(calibre.formats(library, book_id))}


@app.post("/api/projects/calibre")
def create_project_from_calibre(body: FromCalibre):
    """A new project from a title of the Calibre library, named by its id:
    the format asked for, or the first Translatio prefers that the title has."""
    library = _library()
    book = calibre.book(library, body.id)
    if book is None:
        raise HTTPException(404, f"no Calibre title {body.id}")
    try:
        src = calibre.source(library, body.id, body.format)
    except LookupError as e:
        raise HTTPException(404, str(e))
    meta = {k: v for k, v in (("source_lang", body.source_lang), ("target_lang", body.target_lang)) if v}
    p = Project.create(settings.root(), src.name, src.read_bytes(), origin=f"calibre:{body.id}", meta=meta)
    for extra in calibre.bundle(library, body.id, src):     # a Scriptor master's sidecar and PDF
        try:
            p.attach(extra.name, extra.read_bytes())
        except (OSError, ProjectError) as e:
            p.log("attach_refused", file=extra.name, reason=str(e))
    pipeline.take_metadata(p)
    p.set_calibre(book, fill=True)
    return p.summary()


@app.post("/api/projects/{pid}/attach")
async def attach(pid: str, file: UploadFile = File(...)):
    """A file of the bundle given after the original: its pagination sidecar
    or the PDF with the original's pages."""
    p = _project(pid)
    try:
        kind = p.attach(file.filename or "", await file.read())
    except ProjectError as e:
        raise HTTPException(400, str(e))
    return {**p.summary(), "attached": kind}


@app.get("/api/projects/{pid}/calibre")
def get_calibre(pid: str):
    """The Calibre title the project names, or, while it names none, the
    titles its file name fits."""
    p = _project(pid)
    library = settings.calibre_library()
    current = p.data["original"].get("calibre_id")
    out = {"configured": library is not None, "id": current, "book": None, "candidates": []}
    if library is None:
        return out
    try:
        if current is not None:
            out["book"] = calibre.book(library, current)
        else:
            out["candidates"] = calibre.candidates(library, p.data["original"]["file"])
    except (OSError, sqlite3.Error):
        pass
    return out


class CalibreChoice(BaseModel):
    id: int | None = None


@app.put("/api/projects/{pid}/calibre")
def put_calibre(pid: str, body: CalibreChoice):
    p = _project(pid)
    if body.id is None:
        p.set_calibre(None)
        return p.summary()
    library = settings.calibre_library()
    book = {"id": body.id}
    if library is not None:
        found = calibre.book(library, body.id)
        if found is None:
            raise HTTPException(404, f"no Calibre title {body.id}")
        book = found
    p.set_calibre(book)
    return p.summary()


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    p = _project(pid)
    return {**p.summary(), "jobs": [j.public() for j in jobs.for_project(pid)],
            "proposals": proposals.open_ones(p), "upstream": upstream.count(p)}


@app.patch("/api/projects/{pid}")
def patch_project(pid: str, body: dict):
    p = _project(pid)
    p.update_meta(body)
    return p.summary()


class StageMove(BaseModel):
    next: str | None = None


@app.post("/api/projects/{pid}/stages/{stage}/close")
def close_stage(pid: str, stage: str, body: StageMove):
    p = _project(pid)
    if body.next and body.next not in STAGES:
        raise HTTPException(400, "unknown next stage")
    if stage == preparation.STAGE and p.latest(stage):
        preparation.write_briefing(p)
    p.close_stage(stage, body.next if body.next is not None else p.next_stage(stage))
    return p.summary()


@app.post("/api/projects/{pid}/stages/{stage}/open")
def open_stage(pid: str, stage: str):
    p = _project(pid)
    p.open_stage(stage)
    return p.summary()


# ----- the text of a stage -------------------------------------------------

def _findings(p: Project, stage: str, text: str, side) -> list[dict]:
    if not text:
        return []
    out = checks.check(text, side)
    if stage == translate.STAGE:
        out = sorted(out + translate.findings(p, text), key=lambda f: (f["start"], f["level"] != "error"))
    return out


def _text_payload(p: Project, stage: str) -> dict:
    external = p.check_external(stage)
    text = p.working_text(stage)
    side = pipeline.sidecar(p) if stage == "master" else None
    return {
        "text": text,
        "sha": p.data["working"].get(stage, {}).get("sha"),
        "versions": p.versions(stage),
        "external": external,
        "findings": _findings(p, stage, text, side),
        "counts": checks.counts(text) if text else {},
        "notes": p.placed_notes(stage, text),
        "bookmarks": p.placed_bookmarks(stage, text),
        "last": p.last_position(stage, text),
    }


@app.get("/api/projects/{pid}/text/{stage}")
def get_text(pid: str, stage: str):
    return _text_payload(_project(pid), _versioned(stage))


class Save(BaseModel):
    text: str
    sha: str | None = None


def _saved(p: Project, stage: str, text: str, new_sha: str) -> dict:
    side = pipeline.sidecar(p) if stage == "master" else None
    return {"sha": new_sha, "findings": _findings(p, stage, text, side),
            "counts": checks.counts(text), "notes": p.placed_notes(stage, text),
            "bookmarks": p.placed_bookmarks(stage, text)}


@app.put("/api/projects/{pid}/text/{stage}")
def put_text(pid: str, stage: str, body: Save):
    p = _project(pid)
    new_sha = p.save_working(_versioned(stage), body.text.replace("\r\n", "\n"), body.sha)
    return _saved(p, stage, body.text, new_sha)


class Change(BaseModel):
    sha: str
    start: int
    end: int
    insert: str = ""


@app.put("/api/projects/{pid}/text/{stage}/change")
def put_change(pid: str, stage: str, body: Change):
    """The last edit of a tab being closed, sent as a change (``Project.save_change``).
    A save sent just before may land after it: wait for that up to three seconds."""
    s = _versioned(stage)
    for _ in range(30):
        p = _project(pid)
        new_sha = p.save_change(s, body.sha, body.start, body.end, body.insert)
        if new_sha:
            return _saved(p, stage, p.working_text(s), new_sha)
        time.sleep(0.1)
    raise ProjectError("the working copy changed meanwhile; reload")


class Commit(BaseModel):
    label: str = ""


@app.post("/api/projects/{pid}/text/{stage}/commit")
def commit_text(pid: str, stage: str, body: Commit):
    p = _project(pid)
    n = p.commit_working(_versioned(stage), body.label)
    return {"version": n, "versions": p.versions(stage)}


@app.get("/api/projects/{pid}/text/{stage}/versions/{n}")
def get_version(pid: str, stage: str, n: int):
    return {"text": _project(pid).read_version(_versioned(stage), n)}


@app.post("/api/projects/{pid}/text/{stage}/versions/{n}/restore")
def restore_version(pid: str, stage: str, n: int):
    p = _project(pid)
    _versioned(stage)
    p.commit_working(stage, label="before restoring")
    v = p.add_version(stage, p.read_version(stage, n), author="human", label=f"restored v{n:03d}")
    return {"version": v}


@app.get("/api/projects/{pid}/text/{stage}/diff")
def diff_versions(pid: str, stage: str, a: int, b: str = "working"):
    p = _project(pid)
    _versioned(stage)
    old = p.read_version(stage, a)
    new = p.working_text(stage) if b == "working" else p.read_version(stage, int(b))
    return {"hunks": diffing.diff(old, new), "a": a, "b": b}


# ----- notes and questions ------------------------------------------------

class NoteIn(BaseModel):
    stage: str
    kind: str = "note"
    text: str
    start: int
    end: int


@app.post("/api/projects/{pid}/notes")
def add_note(pid: str, body: NoteIn):
    p = _project(pid)
    if body.kind not in ("note", "question"):
        raise HTTPException(400, "unknown kind")
    text = p.working_text(_versioned(body.stage))
    note = p.add_note(body.stage, body.kind, body.text, anchors.make(text, body.start, body.end))
    return note


@app.patch("/api/projects/{pid}/notes/{nid}")
def patch_note(pid: str, nid: str, body: dict):
    return _project(pid).update_note(nid, body)


@app.delete("/api/projects/{pid}/notes/{nid}")
def delete_note(pid: str, nid: str):
    _project(pid).delete_note(nid)
    return {"ok": True}


# ----- last position and bookmarks ----------------------------------------

class LastIn(BaseModel):
    pos: int
    cursor: int | None = None


@app.put("/api/projects/{pid}/text/{stage}/last")
def put_last(pid: str, stage: str, body: LastIn):
    p = _project(pid)
    p.set_last_position(_versioned(stage), p.working_text(stage), body.pos, body.cursor)
    return {"ok": True}


class BookmarkIn(BaseModel):
    stage: str
    pos: int
    label: str = ""


@app.post("/api/projects/{pid}/bookmarks")
def add_bookmark(pid: str, body: BookmarkIn):
    p = _project(pid)
    return p.add_bookmark(_versioned(body.stage), p.working_text(body.stage), body.pos, body.label)


class BookmarkPatch(BaseModel):
    label: str


@app.patch("/api/projects/{pid}/bookmarks/{bid}")
def patch_bookmark(pid: str, bid: str, body: BookmarkPatch):
    return _project(pid).update_bookmark(bid, body.label)


@app.delete("/api/projects/{pid}/bookmarks/{bid}")
def delete_bookmark(pid: str, bid: str):
    _project(pid).delete_bookmark(bid)
    return {"ok": True}


# ----- the source's pages -------------------------------------------------

@app.get("/api/projects/{pid}/pages")
def get_pages(pid: str):
    p = _project(pid)
    return pages.info(p.pages_source, pipeline.sidecar(p))


@app.get("/api/projects/{pid}/pages/{pos}.png")
def get_page(pid: str, pos: int, w: int = 900):
    p = _project(pid)
    if not pages.has_pages(p.pages_source):
        raise HTTPException(404, "the source has no page images")
    return FileResponse(pages.render(p.pages_source, pos, w, pid), media_type="image/png",
                        headers={"Cache-Control": "max-age=3600"})


class PageLabel(BaseModel):
    label: str


@app.post("/api/projects/{pid}/pagination")
def adopt_page_label(pid: str, body: PageLabel):
    """A page mark set by hand, taken into the pagination (pages.adopt_label)."""
    p = _project(pid)
    side = pipeline.sidecar(p)
    if side is None:
        raise HTTPException(409, "the project has no pagination")
    pos = pages.adopt_label(side, p.working_text("master") or "", body.label.strip())
    if pos is None:
        raise HTTPException(422, "no page mark the pagination knows gives this page's place")
    return {"label": body.label.strip(), "pos": pos}


@app.get("/api/projects/{pid}/layout")
def get_layout(pid: str, stage: str = "master"):
    p = _project(pid)
    text = p.working_text(_versioned(stage))
    if not text or not pages.has_pages(p.pages_source):
        return []
    return pages.layout(p.pages_source, text, pipeline.sidecar(p),
                        stage + ":" + p.data["working"].get(stage, {}).get("sha", ""))


# ----- runs ---------------------------------------------------------------

@app.post("/api/projects/{pid}/scriptor")
def run_scriptor(pid: str):
    p = _project(pid)
    try:
        job = jobs.start("scriptor", pid, lambda j: pipeline.first_run(p, j))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return job.public()


class Pages(BaseModel):
    pages: list[str] | None = None
    scope: str = "pages"            # pages | findings | all


def _correction_pages(p: Project, body: Pages) -> list[str]:
    if not pages.has_pages(p.pages_source):
        raise HTTPException(400, "the source has no page images to correct against")
    text = p.working_text("master")
    labels = correction.page_labels(text)
    if body.scope == "all":
        return labels
    if body.scope == "findings":
        side = pipeline.sidecar(p)
        hit = {anchors.page_at(text, f["start"]) for f in checks.check(text, side)}
        return [lab for lab in labels if lab in hit]
    return [lab for lab in (body.pages or []) if lab in labels]


@app.post("/api/projects/{pid}/correction/estimate")
def correction_estimate(pid: str, body: Pages):
    p = _project(pid)
    labels = _correction_pages(p, body)
    return {**correction.estimate(p, labels), "labels": labels}


@app.post("/api/projects/{pid}/correction")
def run_correction(pid: str, body: Pages):
    p = _project(pid)
    labels = _correction_pages(p, body)
    if not labels:
        raise HTTPException(400, "no pages to correct")
    p.commit_working("master", label="before page correction")
    try:
        job = jobs.start("correction", pid, lambda j: correction.run(p, labels, j))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return job.public()


@app.get("/api/projects/{pid}/proposals/{prop}")
def get_proposal(pid: str, prop: str):
    return proposals.review(_project(pid), prop)


class Accept(BaseModel):
    accept: list[int] | None = None          # None: all changes


@app.post("/api/projects/{pid}/proposals/{prop}/apply")
def apply_proposal(pid: str, prop: str, body: Accept):
    return proposals.apply(_project(pid), prop, body.accept)


@app.post("/api/projects/{pid}/proposals/{prop}/discard")
def discard_proposal(pid: str, prop: str):
    proposals.discard(_project(pid), prop)
    return {"ok": True}


@app.post("/api/projects/{pid}/upstream")
def propose_upstream(pid: str):
    """The source text's corrections, offered for the master as a proposal."""
    prop = upstream.propose(_project(pid))
    return {"proposal": prop["id"] if prop else None}


# ----- help by an agent ------------------------------------------------------

def _assist_job(pid: str):
    return next((j for j in jobs.for_project(f"{pid}/assist") if j.status == "running"), None)


@app.get("/api/assist")
def assist_info():
    return assist.available()


@app.get("/api/projects/{pid}/assist")
def assist_state(pid: str, stage: str):
    """The stage's conversations, newest first, the draft's state, the
    agents' open proposals and a turn still running."""
    p = _project(pid)
    if stage not in STAGES:
        raise HTTPException(404, "unknown stage")
    job = _assist_job(pid)
    return {**assist.available(),
            "sessions": sorted(assist.sessions(p, stage), key=lambda s: s["updated"], reverse=True),
            "draft": assist.draft_state(p, stage),
            "proposals": [x for x in proposals.open_ones(p, stage) if x.get("author") in assist.AUTHORS]
                         if stage in VERSIONED else [],
            "job": {**job.public(), "log": job.events} if job else None}


@app.get("/api/projects/{pid}/assist/sessions/{sid}")
def assist_session(pid: str, sid: str):
    p = _project(pid)
    s = next((x for x in assist.sessions(p) if x["id"] == sid), None)
    if s is None:
        raise HTTPException(404, "no such conversation")
    return {**s, "messages": assist.messages(p, sid)}


class AssistTurn(BaseModel):
    stage: str
    message: str
    session: str | None = None
    selection: dict | None = None


@app.post("/api/projects/{pid}/assist")
def assist_turn(pid: str, body: AssistTurn):
    p = _project(pid)
    if body.stage not in STAGES:
        raise HTTPException(400, "unknown stage")
    if not body.message.strip():
        raise HTTPException(400, "no message")
    agent = assist.agent_for(p, body.session)
    if agent.command() is None:
        raise HTTPException(400, f"{agent.program} was not found")
    try:
        job = jobs.start("assist", f"{pid}/assist",
                         lambda j: assist.run(p, body.stage, body.session, body.message, body.selection, j))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return job.public()


@app.post("/api/projects/{pid}/assist/sessions/{sid}/terminal")
def assist_terminal(pid: str, sid: str):
    return assist.terminal(_project(pid), sid)


class AssistCollect(BaseModel):
    stage: str


@app.post("/api/projects/{pid}/assist/collect")
def assist_collect(pid: str, body: AssistCollect):
    """The draft changed in a terminal, offered as a proposal."""
    p = _project(pid)
    if _assist_job(pid):
        raise HTTPException(409, "the agent is still at work")
    return assist.collect(p, _versioned(body.stage)) or {"proposal": None, "changes": 0}


# ----- stage 3: the preparation, the source text ----------------------------

@app.post("/api/projects/{pid}/preparation/prepare")
def preparation_prepare(pid: str):
    p = _project(pid)
    if p.latest(preparation.STAGE):
        p.commit_working(preparation.STAGE, label="before a new translate-prep")
    return {"version": preparation.prepare(p)}


@app.get("/api/projects/{pid}/preparation/plan")
def preparation_plan(pid: str):
    p = _project(pid)
    return {**preparation.load_plan(p), "master_moved": preparation.master_moved(p),
            "label": preparation.label_for(p.target_lang),
            "glossaries": preparation.glossaries(p)}


@app.put("/api/projects/{pid}/preparation/plan")
def preparation_plan_put(pid: str, body: dict):
    return preparation.save_plan(_project(pid), body)


@app.post("/api/projects/{pid}/preparation/scan/estimate")
def preparation_scan_estimate(pid: str):
    return preparation.estimate(_project(pid))


@app.post("/api/projects/{pid}/preparation/scan")
def preparation_scan(pid: str):
    p = _project(pid)
    if not p.working_text(preparation.STAGE):
        raise HTTPException(400, "make the source text first")
    try:
        job = jobs.start("preparation_scan", pid, lambda j: preparation.scan(p, j))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return job.public()


@app.post("/api/projects/{pid}/preparation/apply")
def preparation_apply(pid: str):
    return preparation.apply(_project(pid))


@app.get("/api/projects/{pid}/preparation/briefing")
def preparation_briefing(pid: str):
    return {"text": preparation.briefing(_project(pid))}


@app.get("/api/projects/{pid}/preparation/export")
def preparation_export(pid: str, file: str = "source_text"):
    """The source text or its briefing as a file, for the Archillator."""
    from fastapi.responses import Response
    if file not in ("source_text", "briefing"):
        raise HTTPException(400, "file is source_text or briefing")
    try:
        ex = archillator.export(_project(pid))
    except ProjectError as e:
        raise HTTPException(400, str(e))
    name = ex[f"{file}_name"]
    return Response(ex[file], media_type="text/markdown; charset=utf-8" if file == "source_text" else "text/plain; charset=utf-8",
                    headers={"Content-Disposition": _disposition("attachment", name)})


class GlossaryChoice(BaseModel):
    ids: list[str] = []


@app.put("/api/projects/{pid}/preparation/glossaries")
def preparation_glossaries(pid: str, body: GlossaryChoice):
    """Choose the project's glossaries; their entries go into the names at once."""
    return preparation.set_glossaries(_project(pid), body.ids)


@app.post("/api/projects/{pid}/preparation/glossaries/seed")
def preparation_glossaries_seed(pid: str):
    return preparation.seed_glossaries(_project(pid))


@app.get("/api/projects/{pid}/preparation/glossaries/{gid}/harvest")
def preparation_glossary_harvest(pid: str, gid: str):
    """What the project's names would add to or change in a glossary."""
    return {"items": glossary.harvest(preparation.load_plan(_project(pid)), gid)}


class Adopt(BaseModel):
    names: list[str] = []


@app.post("/api/projects/{pid}/preparation/glossaries/{gid}/adopt")
def preparation_glossary_adopt(pid: str, gid: str, body: Adopt):
    return preparation.adopt_into_glossary(_project(pid), gid, body.names)


# ----- glossaries ------------------------------------------------------------

@app.get("/api/glossaries")
def glossaries_list(tgt: str | None = None):
    return glossary.list_all(tgt)


class NewGlossary(BaseModel):
    name: str
    tgt: str = ""
    csv: str = ""


@app.post("/api/glossaries")
def glossaries_create(body: NewGlossary):
    return glossary.summary(glossary.create(body.name, body.tgt, glossary.parse_csv(body.csv) if body.csv else None))


@app.get("/api/glossaries/{gid}")
def glossaries_get(gid: str):
    return glossary.load(gid)


@app.put("/api/glossaries/{gid}")
def glossaries_put(gid: str, body: dict):
    return glossary.update(gid, body)


@app.delete("/api/glossaries/{gid}")
def glossaries_delete(gid: str):
    glossary.delete(gid)
    return {"ok": True}


class CsvIn(BaseModel):
    csv: str


@app.post("/api/glossaries/{gid}/import")
def glossaries_import(gid: str, body: CsvIn):
    return glossary.import_csv(gid, body.csv)


@app.get("/api/glossaries/{gid}/export")
def glossaries_export(gid: str, format: str = "csv"):
    from fastapi.responses import Response
    if format not in ("csv", "deepl"):
        raise HTTPException(400, "format is csv or deepl")
    g = glossary.load(gid)
    text = glossary.export_csv(gid) if format == "csv" else glossary.export_deepl(gid)
    ext = "csv" if format == "csv" else "tsv"
    name = f"{g['name']}{' (DeepL)' if format == 'deepl' else ''}.{ext}"
    return Response(text, media_type=f"text/{'csv' if ext == 'csv' else 'tab-separated-values'}; charset=utf-8",
                    headers={"Content-Disposition": _disposition("attachment", name)})


# ----- stage 4: the translation ---------------------------------------------

@app.get("/api/projects/{pid}/translation/status")
def translation_status(pid: str):
    return translate.status(_project(pid))


@app.post("/api/projects/{pid}/translation/estimate")
def translation_estimate(pid: str):
    try:
        return translate.estimate(_project(pid))
    except ProjectError as e:
        raise HTTPException(400, str(e))


@app.post("/api/projects/{pid}/translation/run")
def translation_run(pid: str):
    p = _project(pid)
    try:
        translate._source_text(p)
        job = jobs.start("translation", pid, lambda j: translate.run(p, j))
    except ProjectError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return job.public()


@app.get("/api/projects/{pid}/translation/paragraphs")
def translation_paragraphs(pid: str):
    return translate.paragraphs(_project(pid))


class Paragraph(BaseModel):
    note: str = ""
    current: str = ""
    provider: str | None = None
    model: str | None = None


@app.post("/api/projects/{pid}/translation/paragraphs/{i}/estimate")
def translation_paragraph_estimate(pid: str, i: int, body: Paragraph):
    try:
        return translate.estimate_paragraph(_project(pid), i, body.note, body.current, body.provider, body.model)
    except ProjectError as e:
        raise HTTPException(400, str(e))


@app.post("/api/projects/{pid}/translation/paragraphs/{i}/translate")
def translation_paragraph(pid: str, i: int, body: Paragraph):
    from translatio import models
    try:
        return translate.retranslate(_project(pid), i, body.note, body.current, body.provider, body.model)
    except models.QuotaError as e:
        raise HTTPException(429, str(e))
    except models.ModelError as e:
        raise HTTPException(502, str(e))
    except ProjectError as e:
        raise HTTPException(400, str(e))


class Paste(BaseModel):
    text: str


@app.post("/api/projects/{pid}/translation/paragraphs/{i}/paste")
def translation_paste(pid: str, i: int, body: Paste):
    try:
        return translate.paste(_project(pid), i, body.text)
    except ProjectError as e:
        raise HTTPException(400, str(e))


@app.post("/api/projects/{pid}/translation/paragraphs/{i}/source")
def translation_source(pid: str, i: int, body: Paste):
    """A paragraph of the source text corrected beside its translation."""
    try:
        return translate.correct_source(_project(pid), i, body.text)
    except ProjectError as e:
        raise HTTPException(400, str(e))


@app.get("/api/projects/{pid}/translation/structure")
def translation_structure(pid: str):
    """What the translation joined or split by its line breaks."""
    try:
        return structure.found(_project(pid))
    except ProjectError as e:
        raise HTTPException(409, str(e))


class Structure(BaseModel):
    sig: str
    accept: list[int] | None = None          # None: all of them


@app.post("/api/projects/{pid}/translation/structure")
def translation_structure_apply(pid: str, body: Structure):
    try:
        return structure.apply(_project(pid), body.sig, body.accept)
    except ProjectError as e:
        raise HTTPException(409, str(e))


class Imported(BaseModel):
    name: str = ""
    text: str


@app.post("/api/projects/{pid}/translation/import")
def translation_import(pid: str, body: Imported):
    """A translation made in the Archillator from this source text."""
    try:
        return archillator.take(_project(pid), body.text, body.name)
    except ProjectError as e:
        raise HTTPException(400, str(e))


class Assemble(BaseModel):
    fill_with_source: bool = False


@app.post("/api/projects/{pid}/translation/assemble")
def translation_assemble(pid: str, body: Assemble):
    try:
        return {"version": translate.assemble(_project(pid), body.fill_with_source)}
    except ProjectError as e:
        raise HTTPException(400, str(e))


# ----- stage 5: production -------------------------------------------------

def _production_state(p: Project, lang: str) -> dict:
    """The order, what it makes, and what was made, each file with whether it
    is still there and still the translation's present version."""
    try:
        stage, version, text = production.taken_text(p)
    except ProjectError as e:
        return {"ready": False, "reason": str(e), "translates": p.translates}
    o = production.order(p)
    # A file made before production named its stage was made from the translation.
    made = [{**m, "stage": m.get("stage", "translation"), "exists": Path(m["path"]).is_file(),
             "current": m.get("stage", "translation") == stage and m["version"] == version}
            for m in production.made(p)]
    return {"ready": True, "stage": stage, "version": version, "translates": p.translates,
            "enrichments": production.enrichments(text),
            "essay": production.is_essay(text), "design": production.design(o, text),
            "has_pages": production.has_pages(p), "order": o, "plan": production.plan(p, o, lang),
            "made": made, "folder": str(settings.output_dir())}


@app.get("/api/projects/{pid}/production")
def production_get(pid: str, lang: str = "en"):
    return _production_state(_project(pid), lang)


@app.put("/api/projects/{pid}/production/order")
def production_order(pid: str, body: dict, lang: str = "en"):
    p = _project(pid)
    production.save_order(p, body)
    return _production_state(p, lang)


class ProductionRun(BaseModel):
    lang: str = "en"


@app.post("/api/projects/{pid}/production/run")
def production_run(pid: str, body: ProductionRun):
    p = _project(pid)
    try:
        production.taken_text(p)
        if not production.plan(p, production.order(p), body.lang):
            raise ProjectError("the order makes no file")
        job = jobs.start("production", pid, lambda j: production.run(p, j, body.lang))
    except ProjectError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return job.public()


@app.get("/api/projects/{pid}/production/file")
def production_file(pid: str, name: str):
    """A file production made, by its name: only those it recorded."""
    entry = next((m for m in production.made(_project(pid)) if m["name"] == name), None)
    if not entry or not Path(entry["path"]).is_file():
        raise HTTPException(404, "no such file")
    return FileResponse(entry["path"], headers={"Content-Disposition": _disposition("inline", name)})


@app.post("/api/projects/{pid}/production/reveal")
def production_reveal(pid: str):
    _project(pid)
    production.reveal(settings.output_dir())
    return {"folder": str(settings.output_dir())}


# ----- jobs ---------------------------------------------------------------

@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404, "no such job")
    return {**j.public(), "log": j.events[-200:]}


@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404, "no such job")
    j.cancel()
    return j.public()


@app.get("/api/jobs/{jid}/events")
async def job_events(jid: str, request: Request):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404, "no such job")

    async def stream():
        i = 0
        while True:
            if await request.is_disconnected():
                return
            while i < len(j.events):
                yield f"data: {json.dumps(j.events[i], ensure_ascii=False)}\n\n"
                i += 1
            if j.status != "running":
                yield f"event: end\ndata: {json.dumps(j.public(), ensure_ascii=False)}\n\n"
                return
            await asyncio.sleep(0.3)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})
