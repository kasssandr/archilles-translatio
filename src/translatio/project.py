"""A project: one text, its stages, its versions, its notes.

Everything lives as readable files in the project's folder::

    project.json      metadata, original, languages, state of each stage, work note
    original/         the copy of the original
    master/           v001.md + v001.json …, current.md (working copy), current.md.last,
                      pagination.json
    preparation/      the source text, versioned the same way; plan.json, briefing.md
    translation/      the translation, versioned the same way; run.json
    notes.json        notes and questions, each with an anchor
    places.json       the last position in each stage's text and the bookmarks
    log.jsonl         what happened when

Versions are never overwritten. The working copy ``current.md`` is the file
one edits, here or in any editor outside; a change made outside is noticed by
its checksum and taken in as a version of its own. ``current.md.last`` keeps
what Translatio itself last wrote there, so that the hand edits a change made
outside replaces are held as a version first.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import threading
import unicodedata
import uuid
from pathlib import Path

from translatio import anchors

STAGES = ("intake", "master", "preparation", "translation", "production")
VERSIONED = ("master", "preparation", "translation")

# Stage 3 was called "template" and stage 5 "output" until 2026-12. A project
# from then is moved on to the present names when it is opened
# (``Project._rename_stages``), and so is its original, kept as "source" then
# (``Project._rename_original``).
RENAMED = {"template": "preparation", "output": "production"}

_locks: dict[str, threading.RLock] = {}


def now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def slugify(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()
    return s[:60] or "project"


class ProjectError(Exception):
    pass


class SaveConflict(ProjectError):
    """A save refused because the working copy changed meanwhile. ``rescued``
    is the version that now holds the refused text, or ``None`` where a
    version or the working copy held it already."""

    def __init__(self, message: str, rescued: int | None):
        super().__init__(message)
        self.rescued = rescued


class Project:
    def __init__(self, folder: Path):
        self.dir = Path(folder)
        self.lock = _locks.setdefault(str(self.dir.resolve()), threading.RLock())
        self.data = json.loads((self.dir / "project.json").read_text(encoding="utf-8"))
        if any(old in self.data.get("stages", {}) for old in RENAMED):
            self._rename_stages()
        if "source" in self.data and "original" not in self.data:
            self._rename_original()

    # ----- creation and listing -------------------------------------------

    @classmethod
    def create(cls, root: Path, filename: str, content: bytes, *,
               origin: str | None = None, meta: dict | None = None) -> "Project":
        stem = Path(filename).stem
        base = slugify(stem)
        folder, i = root / base, 2
        while folder.exists():
            folder, i = root / f"{base}-{i}", i + 1
        (folder / "original").mkdir(parents=True)
        (folder / "original" / Path(filename).name).write_bytes(content)
        data = {
            "id": folder.name,
            "title": stem,
            "author": "",
            "year": "",
            # Where the original appeared: a journal or a collection with
            # volume, year and pages, or for a book place and publisher.
            "published_in": "",
            "source_lang": "",
            "target_lang": "",
            "original": {"file": Path(filename).name, "ref": origin or f"file:{filename}"},
            "created": now(),
            "stages": {s: {"status": "todo", "closed_version": None} for s in STAGES},
            "working": {},
        }
        data["stages"]["intake"]["status"] = "open"
        data.update({k: v for k, v in (meta or {}).items() if k in data and k not in ("id", "stages")})
        (folder / "project.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        p = cls(folder)
        p.log("created", original=data["original"])
        return p

    @staticmethod
    def list(root: Path) -> list["Project"]:
        out = []
        for d in sorted(root.iterdir()) if root.exists() else []:
            if (d / "project.json").is_file():
                try:
                    out.append(Project(d))
                except (OSError, ValueError):
                    pass
        return out

    def _rename_stages(self) -> None:
        """Move a project on from a stage's old name to its present one: in
        ``project.json``, the stage's folder, the notes, and the translation's
        run and versions, which name the version of stage 3 they come from."""
        with self.lock:
            for old, new in RENAMED.items():
                stages = self.data.get("stages", {})
                if old not in stages:
                    continue
                self.data["stages"] = {(new if k == old else k): v for k, v in stages.items()}
                if old in self.data.get("working", {}):
                    self.data["working"][new] = self.data["working"].pop(old)
                if (self.dir / old).is_dir() and not (self.dir / new).exists():
                    (self.dir / old).rename(self.dir / new)
                notes = self.notes()
                if any(n.get("stage") == old for n in notes):
                    self._save_notes([dict(n, stage=new) if n.get("stage") == old else n
                                      for n in notes])
                # The translation's run and versions name the version of stage 3
                # they come from; no other stage is named there.
                for path in ([self.dir / "translation" / "run.json",
                              *sorted((self.dir / "translation").glob("v*.json"))]
                             if old == "template" else []):
                    if not path.is_file():
                        continue
                    data = json.loads(path.read_text(encoding="utf-8"))
                    for key in (old, f"{old}_sha"):
                        if key in data:
                            data[key.replace(old, new)] = data.pop(key)
                    if isinstance(data.get("label"), str):
                        data["label"] = data["label"].replace("of template v", "of source text v")
                    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
                self.save()
                self.log("stage_renamed", old=old, new=new)

    def _rename_original(self) -> None:
        """Move a project on from keeping its original as "source": the key in
        ``project.json`` and the folder."""
        with self.lock:
            self.data = {("original" if k == "source" else k): v for k, v in self.data.items()}
            if (self.dir / "source").is_dir() and not (self.dir / "original").exists():
                (self.dir / "source").rename(self.dir / "original")
            self.save()
            self.log("renamed", old="source", new="original")

    # ----- persistence ----------------------------------------------------

    def save(self) -> None:
        with self.lock:
            tmp = self.dir / "project.json.tmp"
            tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.dir / "project.json")

    def log(self, event: str, **data) -> None:
        with self.lock, (self.dir / "log.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now(), "event": event, **data}, ensure_ascii=False) + "\n")

    @property
    def original_path(self) -> Path:
        return self.dir / "original" / self.data["original"]["file"]

    @property
    def pages_pdf(self) -> Path | None:
        """The PDF that has the original's pages: the original itself, or
        for an original without pages (Markdown, EPUB …) the PDF given with
        it, as a bundle carries one."""
        if self.original_path.suffix.lower() == ".pdf":
            return self.original_path if self.original_path.is_file() else None
        name = self.data["original"].get("pdf")
        path = self.dir / "original" / name if name else None
        return path if path and path.is_file() else None

    @property
    def pages_source(self) -> Path:
        """Where the pages are shown from and corrected against: the PDF with
        the original's pages, else the original, which then has none."""
        return self.pages_pdf or self.original_path

    @property
    def target_lang(self) -> str:
        """The language of the text production sets: the target language, or
        where none is given the original's."""
        return self.data.get("target_lang") or self.data.get("source_lang") or ""

    @property
    def translates(self) -> bool:
        """Whether the project translates. One whose target language is left
        empty or is the original's does not: its master, or its source text
        where it has the enrichments of a study edition, is what production
        sets, and the translation stage has no part in it."""
        target = (self.data.get("target_lang") or "").split("-")[0].lower()
        return bool(target) and target != (self.data.get("source_lang") or "").split("-")[0].lower()

    def next_stage(self, s: str) -> str | None:
        """The stage that follows ``s`` on this project's way. Without a
        translation the master and the source text lead to production; the
        source text is the way to a study edition."""
        i = STAGES.index(s)
        if i + 1 >= len(STAGES):
            return None
        if not self.translates and s in ("master", "preparation"):
            return "production"
        return STAGES[i + 1]

    def attach(self, filename: str, content: bytes) -> str:
        """Take in a file a bundle carries beside its text: its pagination
        sidecar (``….pagination.json``) or the PDF with the original's
        pages. Returns which it was: ``pagination`` or ``pdf``."""
        name = Path(filename).name
        low = name.lower()
        with self.lock:
            if low.endswith(".json"):
                try:
                    json.loads(content.decode("utf-8-sig"))
                except (UnicodeDecodeError, ValueError) as e:
                    raise ProjectError(f"{name} is no pagination sidecar: {e}") from e
                (self.dir / "master").mkdir(exist_ok=True)
                (self.dir / "master" / "pagination.json").write_bytes(content)
                self.log("attached", kind="pagination", file=name)
                return "pagination"
            if low.endswith(".pdf"):
                if self.original_path.suffix.lower() == ".pdf":
                    raise ProjectError("the original is a PDF already and has its pages")
                if name == self.data["original"]["file"]:
                    raise ProjectError(f"{name} is the original's own name")
                old = self.data["original"].get("pdf")
                if old and old != name:
                    (self.dir / "original" / old).unlink(missing_ok=True)
                (self.dir / "original" / name).write_bytes(content)
                self.data["original"]["pdf"] = name
                self.save()
                self.log("attached", kind="pdf", file=name)
                return "pdf"
        raise ProjectError(f"{name}: a bundle carries a pagination sidecar (.json) or a PDF beside its text")

    def summary(self) -> dict:
        d = {k: self.data[k] for k in ("id", "title", "author", "year", "source_lang",
                                       "target_lang", "original", "created", "stages")}
        d["published_in"] = self.data.get("published_in", "")   # not in projects made before it
        d["work_note"] = self.data.get("work_note", "")
        d["work_note_changed"] = self.data.get("work_note_changed")
        d["versions"] = {s: len(self.versions(s)) for s in VERSIONED}
        d["translates"] = self.translates
        d["next"] = {s: self.next_stage(s) for s in STAGES}
        d["pages_pdf"] = self.pages_pdf.name if self.pages_pdf else None
        d["pagination"] = (self.dir / "master" / "pagination.json").is_file()
        d["changed"] = self.changed()
        return d

    def changed(self) -> str:
        """When the project was last worked on: the newest of its record, its
        log and the working copies of its stages, which an edit made outside
        Translatio changes too."""
        files = [self.dir / "project.json", self.dir / "log.jsonl",
                 *(self.dir / s / "current.md" for s in VERSIONED)]
        stamps = [f.stat().st_mtime for f in files if f.is_file()]
        if not stamps:
            return self.data["created"]
        return _dt.datetime.fromtimestamp(max(stamps)).astimezone().isoformat(timespec="seconds")

    def set_calibre(self, book: dict | None, *, fill: bool = False) -> None:
        """Name the Calibre title this project's original is (``book`` with an
        ``id``), or forget it (``None``). With ``fill`` an untouched title and
        an empty author are taken from Calibre."""
        with self.lock:
            if book is None:
                self.data["original"].pop("calibre_id", None)
            else:
                self.data["original"]["calibre_id"] = int(book["id"])
                if fill and book.get("title") and self.data["title"] == Path(self.data["original"]["file"]).stem:
                    self.data["title"] = book["title"]
                if fill and book.get("authors") and not self.data["author"]:
                    self.data["author"] = book["authors"]
            self.save()
        self.log("calibre", calibre_id=self.data["original"].get("calibre_id"))

    def update_meta(self, meta: dict) -> None:
        with self.lock:
            for k in ("title", "author", "year", "published_in", "source_lang", "target_lang"):
                if k in meta:
                    self.data[k] = str(meta[k]).strip()
            if "work_note" in meta:
                self.set_work_note(str(meta["work_note"] or ""))
            self.save()

    def set_work_note(self, text: str) -> None:
        """The work note: what the person notes of the state of the work, for
        when they come back to it, such as what is missing and why the
        project is not done. It stands in no edition. Its date is that of its
        last change."""
        text = text.replace("\r\n", "\n").strip()
        with self.lock:
            if text == self.data.get("work_note", ""):
                return
            self.data["work_note"] = text
            self.data["work_note_changed"] = now() if text else None
            self.save()

    # ----- stages ---------------------------------------------------------

    def stage(self, s: str) -> dict:
        if s not in STAGES:
            raise ProjectError(f"unknown stage {s!r}")
        return self.data["stages"][s]

    def open_stage(self, s: str) -> None:
        with self.lock:
            st = self.stage(s)
            reopened = st["status"] == "done"
            st["status"] = "open"
            if reopened:
                for later in STAGES[STAGES.index(s) + 1:]:
                    if self.data["stages"][later]["status"] in ("done", "open"):
                        self.data["stages"][later]["status"] = "stale"
            self.save()
            self.log("stage_opened", stage=s, reopened=reopened)

    def close_stage(self, s: str, next_stage: str | None = None) -> None:
        with self.lock:
            st = self.stage(s)
            if s in VERSIONED:
                self.commit_working(s, label="at close")
                st["closed_version"] = self.latest(s)
            st["status"] = "done"
            self.save()
            self.log("stage_closed", stage=s, version=st["closed_version"], next=next_stage)
        if next_stage:
            self.open_stage(next_stage)

    # An edit made while a stage stands closed is no draft: the reader corrected
    # a text they had finished, and expects the correction in what follows. The
    # editor takes such edits; the later stages and the products used to take
    # the version the stage was closed with, and left them out without a word.
    AMENDABLE = ("done", "stale")

    def amended(self, s: str) -> bool:
        """The closed stage's text was changed after it was closed: its working
        copy, held as a version or not, is no longer the text it was closed
        with. The text decides, not the number of versions: one that only
        holds something aside, such as the text of a refused save, or that
        repeats the closed text, changes nothing."""
        st = self.stage(s)
        if st["status"] not in self.AMENDABLE or s not in VERSIONED:
            return False
        if not self.versions(s):
            return False
        closed = self.version_sha(s, st.get("closed_version") or self.latest(s))
        return sha(self.working_text(s).replace("\r\n", "\n")) != closed

    def taken_version(self, s: str) -> int | None:
        """The version of stage ``s`` that the later stages and the products
        take: the one it was closed with, or, where it was changed after it was
        closed, that change, held as a version the stage now counts as closed
        with. An open stage gives the version it was last closed with."""
        with self.lock:
            st = self.stage(s)
            if self.amended(s):
                self.commit_working(s, label="edited after close")
                n = self.latest(s)
                st["closed_version"] = n
                self.save()
                self.log("stage_amended", stage=s, version=n)
            return st.get("closed_version") or self.latest(s)

    # ----- versions -------------------------------------------------------

    def _vdir(self, s: str) -> Path:
        if s not in VERSIONED:
            raise ProjectError(f"stage {s!r} has no versions")
        d = self.dir / s
        d.mkdir(exist_ok=True)
        return d

    def versions(self, s: str) -> list[dict]:
        d = self.dir / s
        if not d.exists():
            return []
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("v[0-9][0-9][0-9].json"))]

    def latest(self, s: str) -> int | None:
        v = self.versions(s)
        return v[-1]["n"] if v else None

    def version_sha(self, s: str, n: int) -> str | None:
        """The checksum of version ``n``, ``None`` if there is no such version."""
        v = next((v for v in self.versions(s) if v["n"] == n), None)
        return None if v is None else v.get("sha") or sha(self.read_version(s, n))

    def read_version(self, s: str, n: int) -> str:
        p = self._vdir(s) / f"v{n:03d}.md"
        if not p.exists():
            raise ProjectError(f"no version {n} in {s}")
        return p.read_text(encoding="utf-8")

    def add_version(self, s: str, text: str, *, author: str, label: str = "",
                    working: bool = True, **extra) -> int:
        """Store ``text`` as the next version and, unless ``working`` is false,
        make it the working copy."""
        with self.lock:
            d = self._vdir(s)
            n = (self.latest(s) or 0) + 1
            (d / f"v{n:03d}.md").write_text(text, encoding="utf-8", newline="\n")
            meta = {"n": n, "created": now(), "author": author, "label": label,
                    "base": n - 1 if n > 1 else None, "sha": sha(text), **extra}
            (d / f"v{n:03d}.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
            if working:
                self._write_working(s, text)
            self.log("version", stage=s, n=n, author=author, label=label)
            return n

    # ----- working copy ---------------------------------------------------

    def working_path(self, s: str) -> Path:
        return self._vdir(s) / "current.md"

    def _last_written_path(self, s: str) -> Path:
        return self._vdir(s) / "current.md.last"

    def _write_working(self, s: str, text: str) -> None:
        self.working_path(s).write_text(text, encoding="utf-8", newline="\n")
        self._last_written_path(s).write_text(text, encoding="utf-8", newline="\n")
        self.data["working"][s] = {"sha": sha(text), "saved": now()}
        self.save()

    def working_text(self, s: str) -> str:
        p = self.working_path(s)
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def save_working(self, s: str, text: str, expect_sha: str | None = None) -> str:
        """Save an edit made in Translatio. ``expect_sha`` guards against
        overwriting a change made meanwhile: in another window, by a run, or
        outside. Such a save is refused, and its text held as a version, so
        that what was typed is not lost with the refusal."""
        with self.lock:
            self.check_external(s)
            current = self.data["working"].get(s, {}).get("sha")
            if expect_sha and current and expect_sha != current:
                raise SaveConflict("the working copy changed meanwhile; reload", self._hold_refused(s, text))
            self._write_working(s, text)
            return self.data["working"][s]["sha"]

    def save_change(self, s: str, base_sha: str, start: int, end: int, insert: str) -> str | None:
        """Save an edit sent as a change to the text whose hash is ``base_sha``
        rather than as the whole text: what a tab being closed can still send,
        since a request that outlives its page carries at most 64 KB. Offsets
        count characters. ``None`` while the working copy holds another text,
        as long as a save sent just before has not landed."""
        with self.lock:
            self.check_external(s)
            text = self.working_text(s)
            if sha(text) != base_sha:
                return None
            if not 0 <= start <= end <= len(text):
                raise ProjectError("the change lies outside the text")
            self._write_working(s, text[:start] + insert.replace("\r\n", "\n") + text[end:])
            return self.data["working"][s]["sha"]

    def _hold_refused(self, s: str, text: str) -> int | None:
        """Hold the text of a refused save as a version, leaving the working
        copy as it is; nothing if a version or the working copy has it."""
        h = sha(text)
        if h == sha(self.working_text(s).replace("\r\n", "\n")) or any(v.get("sha") == h for v in self.versions(s)):
            return None
        return self.add_version(s, text, author="human", label="kept from a refused save", working=False)

    def check_external(self, s: str) -> int | None:
        """Take in a change made to the working copy outside Translatio."""
        with self.lock:
            p = self.working_path(s)
            known = self.data["working"].get(s, {}).get("sha")
            if not p.exists() or not known:
                return None
            text = p.read_text(encoding="utf-8").replace("\r\n", "\n")
            if sha(text) == known:
                return None
            self._hold_last_written(s, known)
            return self.add_version(s, text, author="external", label="changed outside Translatio")

    def _hold_last_written(self, s: str, known: str) -> int | None:
        """Before a change made outside replaces the working copy, hold what
        Translatio last wrote there: hand edits no version holds yet. Projects
        from before ``current.md.last`` have nothing to hold."""
        last = self._last_written_path(s)
        if not last.is_file():
            return None
        text = last.read_text(encoding="utf-8")
        if sha(text) != known or (self.latest(s) is not None and self.version_sha(s, self.latest(s)) == known):
            return None
        return self.add_version(s, text, author="human", label="before a change outside Translatio")

    def commit_working(self, s: str, label: str = "") -> int | None:
        """Hold the working copy as a version if it differs from the latest."""
        with self.lock:
            self.check_external(s)
            n = self.latest(s)
            text = self.working_text(s)
            if n is None or sha(text) == self.versions(s)[-1]["sha"]:
                return None
            return self.add_version(s, text, author="human", label=label or "edited")

    # ----- notes and questions -------------------------------------------

    def _notes_path(self) -> Path:
        return self.dir / "notes.json"

    def notes(self) -> list[dict]:
        p = self._notes_path()
        notes = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
        # Who asked a question was its "source" until December 2026; the next
        # save writes it as "author", as a version names who made it.
        for n in notes:
            if "source" in n and "author" not in n:
                n["author"] = n.pop("source")
        return notes

    def _save_notes(self, notes: list[dict]) -> None:
        tmp = self._notes_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(notes, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._notes_path())

    def add_note(self, stage: str, kind: str, text: str, anchor: dict, **extra) -> dict:
        with self.lock:
            note = {"id": uuid.uuid4().hex[:10], "stage": stage, "kind": kind, "text": text,
                    "anchor": anchor, "status": "open", "created": now(), **extra}
            notes = self.notes()
            notes.append(note)
            self._save_notes(notes)
            return note

    def update_note(self, note_id: str, changes: dict) -> dict:
        with self.lock:
            notes = self.notes()
            for n in notes:
                if n["id"] == note_id:
                    n.update({k: v for k, v in changes.items() if k in ("text", "status", "answer")})
                    n["updated"] = now()
                    self._save_notes(notes)
                    return n
            raise ProjectError(f"no note {note_id}")

    def delete_note(self, note_id: str) -> None:
        with self.lock:
            self._save_notes([n for n in self.notes() if n["id"] != note_id])

    # ----- last position and bookmarks -----------------------------------
    # Where one stopped reading or correcting, and the places one marked to come
    # back to. Kept apart from the notes: neither Claude's help nor a correction
    # reads them. Each has an anchor, as a note has, and the bare offset beside
    # it for when the words at the place are gone.

    def _places_path(self) -> Path:
        return self.dir / "places.json"

    def _places(self) -> dict:
        p = self._places_path()
        data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return {"last": data.get("last", {}), "bookmarks": data.get("bookmarks", [])}

    def _save_places(self, data: dict) -> None:
        tmp = self._places_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._places_path())

    @staticmethod
    def _place_anchor(text: str, pos: int) -> dict:
        """An anchor for a point: the words from there on, to the end of the line
        or some forty characters."""
        pos = max(0, min(pos, len(text)))
        end = text.find("\n", pos)
        end = min(pos + 40, len(text) if end < 0 else end)
        return {**anchors.make(text, pos, end), "pos": pos} if end > pos else \
            {"page": anchors.page_at(text, pos), "quote": "", "occ": 0, "pos": pos}

    @staticmethod
    def _place_of(text: str, anchor: dict) -> int:
        span = anchors.resolve(text, anchor)
        return span[0] if span else max(0, min(int(anchor.get("pos", 0)), len(text)))

    def set_last_position(self, stage: str, text: str, pos: int, cursor: int | None = None) -> None:
        with self.lock:
            data = self._places()
            place = self._place_anchor(text, pos)
            if cursor is not None:
                place["cursor"] = cursor - place["pos"]
            data["last"][stage] = {**place, "at": now()}
            self._save_places(data)

    def last_position(self, stage: str, text: str) -> dict | None:
        """Where the stage's text was left: ``pos`` the top of the view, ``cursor``
        the cursor, both offsets in ``text``."""
        place = self._places()["last"].get(stage)
        if not place:
            return None
        pos = self._place_of(text, place)
        out = {"pos": pos, "at": place.get("at")}
        if "cursor" in place:
            out["cursor"] = max(0, min(pos + int(place["cursor"]), len(text)))
        return out

    def add_bookmark(self, stage: str, text: str, pos: int, label: str = "") -> dict:
        with self.lock:
            data = self._places()
            mark = {"id": uuid.uuid4().hex[:10], "stage": stage, "label": label.strip()[:200],
                    "anchor": self._place_anchor(text, pos), "created": now()}
            data["bookmarks"].append(mark)
            self._save_places(data)
            return mark

    def update_bookmark(self, mark_id: str, label: str) -> dict:
        with self.lock:
            data = self._places()
            for m in data["bookmarks"]:
                if m["id"] == mark_id:
                    m["label"] = label.strip()[:200]
                    self._save_places(data)
                    return m
            raise ProjectError(f"no bookmark {mark_id}")

    def delete_bookmark(self, mark_id: str) -> None:
        with self.lock:
            data = self._places()
            data["bookmarks"] = [m for m in data["bookmarks"] if m["id"] != mark_id]
            self._save_places(data)

    def placed_bookmarks(self, stage: str, text: str) -> list[dict]:
        """The stage's bookmarks in the order of the text, each with its offset
        ``pos`` and whether its words were found again (``found``)."""
        out = []
        for m in self._places()["bookmarks"]:
            if m["stage"] != stage:
                continue
            span = anchors.resolve(text, m["anchor"])
            out.append({**m, "pos": span[0] if span else self._place_of(text, m["anchor"]), "found": bool(span)})
        return sorted(out, key=lambda m: m["pos"])

    def placed_notes(self, stage: str, text: str) -> list[dict]:
        """The stage's notes with their place in ``text`` (``None`` if orphaned)."""
        out = []
        for n in self.notes():
            if n["stage"] != stage:
                continue
            span = anchors.resolve(text, n["anchor"])
            out.append({**n, "span": list(span) if span else None})
        return out
