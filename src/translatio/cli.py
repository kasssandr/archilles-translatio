"""``translatio``: start the local server and open the interface in the browser.

Beside it, a few commands for work done in the terminal: a project made from
files on disk, and a text worked on outside handed in to one of its stages,
so that the project stays the one place the text is kept and production goes
on from there::

    translatio                                  the server and the interface
    translatio list                             the projects
    translatio new FILE [--pagination F] [--pdf F] [--from en] [--to de] [--read]
    translatio show PROJECT                     stages, versions, folder
    translatio put PROJECT STAGE FILE [--close] [--tool T] [--models M]
    translatio note PROJECT [TEXT | --file F | --clear]   the work note
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path


def _free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise SystemExit("no free port")


def _serve(args) -> int:
    import uvicorn

    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Translatio runs at {url}  (Ctrl+C ends it)")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run("translatio.app:app", host="127.0.0.1", port=port, log_level="warning")
    return 0


def _find(ref: str):
    """A project by its folder, its id, or the start of its id where only
    one begins so."""
    from translatio import settings
    from translatio.project import Project
    path = Path(ref)
    if (path / "project.json").is_file():
        return Project(path)
    root = settings.root()
    if (root / ref / "project.json").is_file():
        return Project(root / ref)
    found = [p for p in Project.list(root) if p.data["id"].startswith(ref)]
    if len(found) == 1:
        return found[0]
    raise SystemExit(f"no project {ref!r}" if not found else
                     f"{ref!r} fits several projects: " + ", ".join(p.data["id"] for p in found))


def _show(p) -> None:
    from translatio.project import STAGES, VERSIONED
    d = p.data
    langs = f"{d['source_lang'] or '?'} → {d['target_lang']}" if p.translates else f"{d['source_lang'] or '?'}, not translated"
    print(f"{p.data['id']}\n  {d['title']}" + (f" — {d['author']}" if d["author"] else ""))
    print(f"  {langs}\n  folder: {p.dir}")
    extras = [x for x in (p.pages_pdf and p.pages_pdf != p.original_path and f"pages: {p.pages_pdf.name}",
                          (p.dir / "master" / "pagination.json").is_file() and "pagination") if x]
    print(f"  original: {d['original']['file']}" + (f" ({', '.join(extras)})" if extras else ""))
    for s in STAGES:
        st = p.stage(s)
        status = "not needed" if s == "translation" and not p.translates and st["status"] == "todo" else st["status"]
        line = f"  {s:<12} {status}"
        if s in VERSIONED and p.versions(s):
            line += f"  v{p.latest(s):03d}" + (f", closed with v{st['closed_version']:03d}" if st.get("closed_version") else "")
        print(line)
    if note := p.data.get("work_note"):
        print(f"  work note ({(p.data.get('work_note_changed') or '')[:10]}):")
        print("\n".join("    " + ln for ln in note.splitlines()))


def _list(_args) -> int:
    from translatio import settings
    from translatio.project import Project
    for p in Project.list(settings.root()):
        now = next((s for s, st in p.data["stages"].items() if st["status"] == "open"), "")
        print(f"{p.data['id']:<62} {now}")
        if note := p.data.get("work_note"):
            print(f"  note: {note.splitlines()[0][:100]}")
    return 0


def _note(args) -> int:
    """Show the work note, or set it: from the words given, from a file, or
    empty with --clear."""
    p = _find(args.project)
    if args.clear or args.text is not None or args.file:
        text = "" if args.clear else (Path(args.file).read_text(encoding="utf-8-sig") if args.file
                                      else args.text)
        p.set_work_note(text)
    print(p.data.get("work_note") or "(no work note)")
    return 0


def _new(args) -> int:
    from translatio import calibre, pipeline, readers, settings
    from translatio.project import Project, ProjectError
    library = settings.calibre_library()
    book = None
    if args.calibre is not None:
        if args.file:
            raise SystemExit("give a file or --calibre, not both")
        if library is None:
            raise SystemExit("no Calibre library is set: choose it in the settings first")
        book = calibre.book(library, args.calibre)
        if book is None:
            raise SystemExit(f"no Calibre title {args.calibre}")
        try:
            src = calibre.source(library, args.calibre, args.format)
        except LookupError as e:
            raise SystemExit(str(e))
    elif not args.file:
        raise SystemExit("give the original's file, or --calibre with a Calibre id")
    else:
        src = Path(args.file)
    if not src.is_file():
        raise SystemExit(f"no file {src}")
    if not src.name.lower().endswith(readers.ACCEPTED):
        raise SystemExit("Translatio reads PDF, EPUB, DOCX, Markdown, text and Kindle (AZW3, MOBI) files")
    meta = {k: v for k, v in (("title", args.title), ("author", args.author), ("year", args.year),
                              ("published_in", args.published_in), ("source_lang", args.source),
                              ("target_lang", args.target)) if v}
    origin = f"calibre:{book['id']}" if book else f"file:{src.resolve()}"
    p = Project.create(settings.root(), src.name, src.read_bytes(), origin=origin, meta=meta)
    # A bundle's sidecar and PDF lie beside its text under its name; a
    # Scriptor master in Calibre has them in the title's folder.
    found = {}
    if not args.no_bundle:
        if book:
            found = {("pagination" if c.suffix == ".json" else "pdf"): str(c)
                     for c in calibre.bundle(library, book["id"], src)}
        elif (c := src.with_name(src.name + ".pagination.json")).is_file():
            found["pagination"] = str(c)
    pagination = args.pagination or found.get("pagination")
    for extra in (pagination, args.pdf or found.get("pdf")):
        if extra:
            try:
                print(f"  {p.attach(Path(extra).name, Path(extra).read_bytes())}: {Path(extra).name}")
            except (OSError, ProjectError) as e:
                print(f"  not taken: {extra}: {e}", file=sys.stderr)
    pipeline.take_metadata(p)
    if book:
        p.set_calibre(book, fill=True)
    elif library:
        try:
            found = calibre.candidates(library, src.name)
        except Exception:                           # a locked library never stops a project
            found = []
        if len(found) == 1:
            p.set_calibre(found[0], fill=True)
    if args.read:
        p.close_stage("intake", "master")
        job = _PrintingJob("scriptor", p.data["id"])
        try:
            pipeline.first_run(p, job)
        except RuntimeError as e:
            print(f"  the master was not made: {e}", file=sys.stderr)
    _show(Project(p.dir))
    return 0


def _PrintingJob(kind: str, project_id: str):
    """A job whose progress goes to the terminal."""
    from translatio.jobs import Job

    class PrintingJob(Job):
        def emit(self, message: str, **data) -> None:
            super().emit(message, **data)
            if data.get("line"):
                print("  " + data["line"])

    return PrintingJob(kind, project_id)


def _put(args) -> int:
    from translatio.project import VERSIONED, ProjectError
    p = _find(args.project)
    if args.stage not in VERSIONED:
        raise SystemExit(f"a text is handed in to one of {', '.join(VERSIONED)}")
    text = Path(args.file).read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    st = p.stage(args.stage)
    extra = {}
    if args.stage == "translation":
        extra = {k: v for k, v in (("tool", args.tool), ("models", args.models)) if v}
    try:
        if st["status"] == "todo":
            p.open_stage(args.stage)
        elif st["status"] in ("done", "stale"):
            p.open_stage(args.stage)            # reopened: what follows it is out of date
        p.commit_working(args.stage, label="before a text was handed in")
        n = p.add_version(args.stage, text, author="terminal",
                          label=args.label or f"handed in: {Path(args.file).name}", **extra)
        print(f"{args.stage} v{n:03d}")
        if args.close:
            p.close_stage(args.stage, args.next or p.next_stage(args.stage))
    except ProjectError as e:
        raise SystemExit(str(e))
    _show(p)
    return 0


def main(argv: list[str] | None = None) -> int:
    # Titles and languages contain characters ("→", "—") that a Windows
    # console code page such as cp1252 cannot encode.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="translatio", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--root", help="folder for the projects (overrides the setting for this run)")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("list", help="the projects, each with its open stage")

    n = sub.add_parser("new", help="a project from a file on disk")
    n.add_argument("file", nargs="?", help="the original: PDF, EPUB, DOCX, Markdown (a bundle's text) …")
    n.add_argument("--calibre", type=int, metavar="ID",
                   help="instead of a file: the title of this id in the Calibre library of the settings")
    n.add_argument("--format", help="with --calibre: the format to take (default: a Scriptor master (MD), then PDF, EPUB, DOCX, …)")
    n.add_argument("--pagination", help="the pagination sidecar (default: FILE.pagination.json beside it)")
    n.add_argument("--pdf", help="the PDF with the original's pages, for an original without them")
    n.add_argument("--no-bundle", action="store_true", help="do not look for a sidecar beside the file")
    n.add_argument("--from", dest="source", help="the original's language (ISO code)")
    n.add_argument("--to", dest="target",
                   help="the target language; leave it out, or give the original's, and nothing is translated")
    n.add_argument("--title")
    n.add_argument("--author")
    n.add_argument("--year")
    n.add_argument("--published-in", dest="published_in")
    n.add_argument("--read", action="store_true",
                   help="close the intake and make the master's first version (Scriptor for a PDF)")

    s = sub.add_parser("show", help="a project's stages and versions")
    s.add_argument("project", help="its id, the start of it, or its folder")

    p = sub.add_parser("put", help="hand in a text worked on outside as a stage's new version")
    p.add_argument("project", help="its id, the start of it, or its folder")
    p.add_argument("stage", choices=("master", "preparation", "translation"))
    p.add_argument("file", help="the Markdown")
    p.add_argument("--label", help="what the version says of itself")
    p.add_argument("--close", action="store_true", help="close the stage and open the next on the project's way")
    p.add_argument("--next", help="with --close: the stage to open instead")
    p.add_argument("--tool", help="translation: the tool it was made with, as the colophon names it")
    p.add_argument("--models", help="translation: the models, comma-separated, as the colophon names them")

    w = sub.add_parser("note", help="a project's work note: what is missing, what is still to do")
    w.add_argument("project", help="its id, the start of it, or its folder")
    w.add_argument("text", nargs="?", help="the note; without it, the note is shown")
    w.add_argument("--file", help="the note from a text file")
    w.add_argument("--clear", action="store_true", help="remove the note")

    args = ap.parse_args(argv)
    if args.root:                                   # for this run only, never stored
        from translatio import settings
        os.environ[settings.ROOT_ENV] = os.path.abspath(args.root)
    if args.cmd == "list":
        return _list(args)
    if args.cmd == "new":
        return _new(args)
    if args.cmd == "show":
        _show(_find(args.project))
        return 0
    if args.cmd == "put":
        return _put(args)
    if args.cmd == "note":
        return _note(args)
    return _serve(args)
