"""Claude's help: Claude Code, called from the interface for the hard cases.

Claude Code runs on this machine, under the person's own login, in the
project's folder: it reads there what it needs, the pages of the original,
the versions, the notes, the decisions of stage 3. Nothing goes through an API
key of Translatio's.

The text of a stage is not written to unasked. At the start of each turn
Translatio copies the stage's working copy into a draft (``assist/draft-<stage>.md``)
and Claude changes the draft; when the turn ends, what Claude changed is
offered as a proposal (``proposals``), each change accepted or refused, all of
them preselected.

A conversation is Claude Code's own session, kept by Claude Code. It can be
taken on in a terminal (``claude --resume <id>`` in the project's folder) and
back again: the conversation is read from Claude Code's transcript, so what
was said in the terminal shows in the interface too, and the draft changed
there becomes a proposal at the press of a button.

Kept in the project::

    CLAUDE.md                 what Claude Code is told of the folder, its rules
    assist/sessions.json      the conversations: id, stage, title, dates
    assist/draft-<stage>.md   the draft of a stage's text
    assist/drafts.json        each draft's base: the checksum of the working copy it was copied from
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from translatio import anchors, checks, diffing, pipeline, proposals, settings
from translatio.jobs import Job
from translatio.project import STAGES, VERSIONED, Project, ProjectError, now, sha

AUTHOR = "claude"
MODES = ("auto", "acceptEdits", "bypassPermissions")
CONTEXT = re.compile(r"<translatio>.*?</translatio>\s*", re.S)


# ----- Claude Code ---------------------------------------------------------

def command() -> list[str] | None:
    """How Claude Code is started: the command set in the settings, else
    ``claude`` on the PATH; ``None`` where there is none."""
    conf = settings.load().get("assist") or {}
    cmd = (conf.get("command") or "").strip().strip('"')
    if not cmd:
        found = shutil.which("claude")
        return [found] if found else None
    if cmd.lower().endswith(".py"):
        return [sys.executable, cmd]
    found = shutil.which(cmd) or (cmd if Path(cmd).is_file() else None)
    return [found] if found else None


def available() -> dict:
    cmd = command()
    conf = settings.load().get("assist") or {}
    return {"available": cmd is not None, "command": cmd[-1] if cmd else None,
            "permission_mode": conf.get("permission_mode") or "auto", "model": conf.get("model") or ""}


def _config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


# ----- conversations -------------------------------------------------------

def _dir(project: Project) -> Path:
    d = project.dir / "assist"
    d.mkdir(exist_ok=True)
    return d


def sessions(project: Project, stage: str | None = None) -> list[dict]:
    p = project.dir / "assist" / "sessions.json"
    out = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []
    return [s for s in out if stage is None or s.get("stage") == stage]


def _save_sessions(project: Project, items: list[dict]) -> None:
    p = _dir(project) / "sessions.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _session(project: Project, sid: str) -> dict:
    for s in sessions(project):
        if s["id"] == sid:
            return s
    raise ProjectError(f"no conversation {sid}")


def _touch(project: Project, sid: str, **changes) -> dict:
    with project.lock:
        items = sessions(project)
        for s in items:
            if s["id"] == sid:
                s.update(changes, updated=now())
                _save_sessions(project, items)
                return s
    raise ProjectError(f"no conversation {sid}")


def _new_session(project: Project, stage: str, message: str) -> dict:
    title = " ".join(message.split())[:80]
    s = {"id": str(uuid.uuid4()), "stage": stage, "title": title, "created": now(), "updated": now()}
    with project.lock:
        _save_sessions(project, sessions(project) + [s])
    return s


def transcript(sid: str) -> Path | None:
    """Claude Code's own record of the conversation, wherever it was held:
    in the interface or in a terminal, both in the project's folder."""
    root = _config_dir() / "projects"
    found = sorted(root.glob(f"*/{sid}.jsonl"), key=lambda p: p.stat().st_mtime) if root.is_dir() else []
    return found[-1] if found else None


def _tool_line(name: str, inp: dict, folder: Path | None = None) -> str:
    """One step of Claude's in a line: the tool and what it was given, the
    project's folder left out, which every step names."""
    inp = inp if isinstance(inp, dict) else {}
    what = (inp.get("file_path") or inp.get("path") or inp.get("command") or inp.get("pattern")
            or inp.get("url") or inp.get("query") or inp.get("description") or "")
    what = " ".join(str(what).split())
    if folder is not None:
        for form in {str(folder), str(folder).replace("\\", "/")}:
            what = re.sub(r'^cd "?' + re.escape(form) + r'"?\s*(&&|;)\s*', "", what)
            what = what.replace(form + "\\", "").replace(form + "/", "").replace(form, ".")
    return f"{name} {what[:160]}".strip()


def messages(sid: str, folder: Path | None = None) -> list[dict]:
    """The conversation as the interface shows it: the person's words
    (without the situation Translatio adds), Claude's answers, and one line
    for each thing Claude did."""
    path = transcript(sid)
    if path is None:
        return []
    out: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
            continue
        msg = d.get("message") or {}
        content = msg.get("content")
        at = d.get("timestamp")
        if d["type"] == "user":
            texts = [content] if isinstance(content, str) else [
                b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
            for text in texts:
                if not text or text.lstrip().startswith(("<local-command", "<command-", "<system-reminder")):
                    continue
                shown = CONTEXT.sub("", text).strip()
                if shown:
                    out.append({"role": "user", "text": shown, "at": at})
        else:
            for b in content or []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and b.get("text", "").strip():
                    out.append({"role": "claude", "text": b["text"].strip(), "at": at})
                elif b.get("type") == "tool_use":
                    out.append({"role": "tool", "text": _tool_line(b.get("name", ""), b.get("input"), folder), "at": at})
    return out


# ----- the draft ----------------------------------------------------------

def draft_path(project: Project, stage: str) -> Path:
    return _dir(project) / f"draft-{stage}.md"


def _drafts(project: Project) -> dict:
    p = project.dir / "assist" / "drafts.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def _save_drafts(project: Project, d: dict) -> None:
    (_dir(project) / "drafts.json").write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")


def _open_proposal(project: Project, stage: str, sid: str, base_sha: str) -> dict | None:
    """The conversation's open proposal for the stage that still fits the
    working copy: Claude goes on from it, so that a second turn adds to the first."""
    for prop in reversed(proposals.open_ones(project, stage)):
        if prop.get("author") == AUTHOR and prop.get("session") == sid and prop["base_sha"] == base_sha:
            return proposals.load(project, prop["id"])
    return None


def prepare_draft(project: Project, stage: str, sid: str) -> dict | None:
    """Copy the stage's text into the draft Claude works on: the working copy,
    or the conversation's open proposal where there is one. A draft changed
    since and not yet offered (a turn in the terminal) is kept."""
    if stage not in VERSIONED or not project.versions(stage):
        return None
    with project.lock:
        project.check_external(stage)
        base = project.working_text(stage)
        base_sha = sha(base)
        path = draft_path(project, stage)
        drafts = _drafts(project)
        known = drafts.get(stage) or {}
        if (path.is_file() and known.get("base_sha") == base_sha and known.get("session") == sid
                and sha(path.read_text(encoding="utf-8")) != known.get("draft_sha")):
            return known                      # changed in the terminal, not yet offered
        prop = _open_proposal(project, stage, sid, base_sha)
        text = prop["text"] if prop else base
        path.write_text(text, encoding="utf-8", newline="\n")
        drafts[stage] = {"base_sha": base_sha, "draft_sha": sha(text), "session": sid,
                         "from_proposal": prop["id"] if prop else None, "at": now()}
        _save_drafts(project, drafts)
        return drafts[stage]


def draft_state(project: Project, stage: str) -> dict:
    """Whether the stage's draft holds changes not yet offered as a proposal."""
    known = _drafts(project).get(stage)
    path = draft_path(project, stage)
    if not known or not path.is_file() or stage not in VERSIONED:
        return {"changed": False}
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    stale = sha(project.working_text(stage)) != known["base_sha"]
    return {"changed": sha(text) != known["draft_sha"], "stale": stale, "session": known.get("session")}


def collect(project: Project, stage: str, model: str = "") -> dict | None:
    """Offer what Claude changed in the draft as a proposal. Returns the
    proposal's id and its number of changes, or ``None`` where nothing changed."""
    with project.lock:
        known = _drafts(project).get(stage)
        path = draft_path(project, stage)
        if not known or not path.is_file():
            return None
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if sha(text) == known["draft_sha"]:
            return None
        base = project.working_text(stage)
        if sha(base) != known["base_sha"]:
            raise ProjectError("the text changed while Claude worked on the draft; ask again")
        if text == base:
            return None
        sid = known.get("session")
        for prop in proposals.open_ones(project, stage):
            if prop.get("author") == AUTHOR and prop.get("session") == sid:
                proposals.discard(project, prop["id"])      # this one holds all of it
        prop = proposals.save(project, stage, known["base_sha"], text, author=AUTHOR, label="Claude",
                              session=sid, model=model or None)
        drafts = _drafts(project)
        drafts[stage] = {**known, "draft_sha": sha(text), "from_proposal": prop["id"]}
        _save_drafts(project, drafts)
        return {"proposal": prop["id"], "changes": len(diffing.diff(base, text))}


# ----- what Claude is told ------------------------------------------------

EFFORT = """Effort: the person pays for your work out of the limited usage of their
Claude subscription, and one large task can use up most of it. Before work
beyond a short, bounded pass, stop and ask first: say what you would do, how,
and a rough estimate of the effort (small, medium, large; for large, about what
share of a five-hour usage window). Start only after a yes. Large is, for
instance: rebuilding or rewriting much of a text, going through the whole book,
writing scripts to reconstruct notes or pages, more than about twenty tool
steps. Words like "at an acceptable effort" or "if it is not too much" with no
measure mean: ask first. Small, clearly bounded tasks (a passage, a page, a list
of fixes the person named, a question) you do at once. When a task turns out
larger than you thought, stop at a sensible point, say what is done and what is
left, and ask before going on."""


GUIDE = """# This folder is a Translatio project

(Written by Translatio each time Claude's help is called; changes here are overwritten.)

Translatio takes a scholarly text from PDF (or EPUB, DOCX, Markdown) to a
faithful Markdown master and on to a translation and finished editions, stage by
stage. The person works in Translatio's interface in the browser; you were
called from there, or the conversation was taken on in a terminal.

## The folder

    project.json      metadata, original, languages, state of each stage, work note
    original/         the original: {original}{pdf}
    master/           stage 2, the master: v001.md + v001.json …, current.md (the working copy), pagination.json
    preparation/      stage 3, the source text, versioned the same way; plan.json (names, third-language passages), briefing.md
    translation/      stage 4, the translation, versioned the same way; run.json
    notes.json        notes and questions, each anchored in a stage's text
    log.jsonl         what happened when
    assist/           your part: drafts and conversations

## The rules

- **Change a stage's text only in its draft, `assist/draft-<stage>.md`.** Translatio
  copies the working copy there before each turn. When the turn ends, what you
  changed is offered to the person as a proposal; they accept all of it or
  refuse single changes. A turn in a terminal: the person fetches the draft from
  Translatio afterwards ("Fetch changes"). You may change the draft as much as the task needs,
  a single word or the whole text.
- Never change `vNNN.md` or `vNNN.json`: versions are never overwritten.
- Do not write `<stage>/current.md` directly: the editor in the browser holds it,
  and a change there becomes a version without the person's review.
  Only where the person asks for it, hand in a whole text with
  `translatio put {id} <stage> FILE`, which makes it a version at once.
- Keep the marks exactly: page marks `[p. 12]`, note references `[^7]`, note
  definitions `[^7]: …` at the end of the text, `<dnt>…</dnt>` (protected:
  titles, references, passages left in their language), headings `#`.
  One paragraph is one line; paragraphs are separated by a blank line.
- In the translation, the paragraphs correspond one to one to those of the
  source text (the version of stage 3 that `translation/run.json` names).
- The pages of the original can be read from the PDF in `original/` (the
  pagination sidecar `master/pagination.json` maps page marks to PDF pages).
- `preparation/plan.json` holds the decisions on names and third-language
  passages. Change it only when asked; the person reloads the page afterwards.
- Answer in the language the person writes in; be brief about what you did,
  and name what you could not settle.

## Effort

{effort}

## Commands

    translatio show {id}                     stages, versions, folder
    translatio put {id} STAGE FILE           a text as a new version of STAGE
    translatio note {id} TEXT                the work note
"""


def write_guide(project: Project) -> None:
    pdf = project.data["original"].get("pdf")
    text = GUIDE.format(id=project.data["id"], original=project.data["original"]["file"],
                        pdf=f" (pages: {pdf})" if pdf else "", effort=EFFORT)
    (project.dir / "CLAUDE.md").write_text(text, encoding="utf-8", newline="\n")


def _stage_line(project: Project, stage: str) -> str:
    st = project.stage(stage)
    vs = project.versions(stage) if stage in VERSIONED else []
    parts = [f"Stage now: {stage} ({st['status']})"]
    if vs:
        parts.append(f"latest version v{vs[-1]['n']:03d}")
    if st.get("closed_version"):
        parts.append(f"closed with v{st['closed_version']:03d}")
    return ", ".join(parts)


def context(project: Project, stage: str, selection: dict | None, *, first: bool, draft: dict | None) -> str:
    """The situation, put before the person's words: in full at the start of a
    conversation, the stage, the draft and the selection on every turn after."""
    d = project.data
    lines = []
    if first:
        langs = f"{d.get('source_lang') or '?'} → {d.get('target_lang') or '(no translation)'}"
        lines.append(f"Project {d['id']}: {d.get('title')}" + (f" — {d['author']}" if d.get("author") else "")
                     + (f" ({d['year']})" if d.get("year") else "") + f"; {langs}")
        if d.get("published_in"):
            lines.append(f"Published in: {d['published_in']}")
        lines.append("You are helping from inside Translatio; CLAUDE.md in this folder (the working "
                     "directory) describes the folder and the rules.")
        if d.get("work_note"):
            lines.append(f"The person's work note: {d['work_note']}")
    lines.append(_stage_line(project, stage))
    if draft:
        lines.append(f"The text of this stage: your draft is assist/draft-{stage}.md"
                     + (" (your proposal of the last turn, not yet settled, is in it)" if draft.get("from_proposal")
                        else f" (a copy of {stage}/current.md)") + ". Change the text there only.")
    elif stage in VERSIONED:
        lines.append("This stage has no text yet.")
    if selection and selection.get("quote"):
        where = f" (page {selection['page']})" if selection.get("page") else ""
        lines.append(f"Selected in the editor{where}, characters {selection.get('from')}–{selection.get('to')}:\n"
                     f"«{selection['quote'][:4000]}»")
    if first and stage in VERSIONED and draft:
        text = project.working_text(stage)
        found = checks.check(text, pipeline.sidecar(project) if stage == "master" else None)
        errors = [f for f in found if f["level"] == "error"]
        if found:
            lines.append(f"The checks find {len(found)} things ({len(errors)} errors); the first:")
            for f in (errors or found)[:8]:
                lines.append(f"- page {anchors.page_at(text, f['start']) or '?'}: {f['code']} "
                             f"«{text[f['start']:f['end']][:80]}»")
        open_notes = [n for n in project.placed_notes(stage, text) if n["status"] == "open"]
        if open_notes:
            lines.append(f"Open notes and questions in this stage: {len(open_notes)}; the first:")
            for n in open_notes[:8]:
                lines.append(f"- {n['kind']} at «{n['anchor'].get('quote', '')[:60]}»: {n['text'][:200]}")
    return "<translatio>\n" + "\n".join(lines) + "\n</translatio>\n\n"


# ----- a turn ---------------------------------------------------------------

def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":       # Claude Code's own children (a shell, a tool) go with it
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.terminate()


def _budget(conf: dict) -> float:
    """The most one turn may cost, in the dollars Claude Code reckons as if the
    API were paid (under a subscription a measure, not a bill); 0: no limit."""
    try:
        return max(float(conf.get("max_budget_usd") or 0), 0.0)
    except (TypeError, ValueError):
        return 0.0


def run(project: Project, stage: str, sid: str | None, message: str, selection: dict | None, job: Job) -> dict:
    """One turn of the conversation, in a job: Claude Code is called with the
    person's words and the situation, its answer and its steps go out as the
    job's events, and what it changed in the draft becomes a proposal."""
    if stage not in STAGES:
        raise ProjectError(f"unknown stage {stage!r}")
    cmd = command()
    if cmd is None:
        raise ProjectError("Claude Code was not found (settings: Claude's help)")
    conf = settings.load().get("assist") or {}
    first = sid is None
    session = _new_session(project, stage, message) if first else _session(project, sid)
    sid = session["id"]
    job.emit("assist_session", session=sid)
    write_guide(project)
    draft = prepare_draft(project, stage, sid)
    prompt = context(project, stage, selection, first=first, draft=draft) + message.strip()

    mode = conf.get("permission_mode") or "auto"
    args = [*cmd, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", mode,
            *(["--session-id", sid] if first else ["--resume", sid])]
    if conf.get("model"):
        args += ["--model", conf["model"]]
    # the rule on effort is in CLAUDE.md as well; here it weighs as much as Claude Code's own
    args += ["--append-system-prompt", EFFORT]
    budget = _budget(conf)
    if budget:
        args += ["--max-budget-usd", f"{budget:g}"]
    env = {**os.environ, "TRANSLATIO_PROJECT": project.data["id"]}
    proc = subprocess.Popen(args, cwd=project.dir, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    errors: list[str] = []
    threading.Thread(target=lambda: errors.extend(proc.stderr), daemon=True).start()

    def watch():
        while proc.poll() is None:
            if job.cancelled:
                _kill(proc)
                return
            time.sleep(0.3)
    threading.Thread(target=watch, daemon=True).start()
    proc.stdin.write(prompt)
    proc.stdin.close()

    result: dict = {}
    model = ""
    for line in proc.stdout:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            model = ev.get("model") or model
        elif kind == "assistant":
            for b in (ev.get("message") or {}).get("content") or []:
                if b.get("type") == "text" and b.get("text", "").strip():
                    job.emit("assist_text", text=b["text"].strip())
                elif b.get("type") == "tool_use":
                    job.emit("assist_tool", line=_tool_line(b.get("name", ""), b.get("input"), project.dir))
        elif kind == "result":
            result = ev
    proc.wait()
    _touch(project, sid)
    if job.cancelled:
        job.check()
    if proc.returncode and not result:
        detail = "".join(errors).strip()[-600:] or f"exit code {proc.returncode}"
        raise RuntimeError(f"Claude Code ended without an answer: {detail}")

    over = result.get("subtype") == "error_max_budget_usd"
    out = {"session": sid, "stage": stage, "error": bool(result.get("is_error")) and not over,
           "answer": result.get("result") or "", "cost_usd": result.get("total_cost_usd")}
    if over:
        out["budget_reached"] = budget
    if draft:
        try:
            got = collect(project, stage, model)
        except ProjectError as e:
            got = None
            out["draft_error"] = str(e)
        if got:
            out.update(got)
            job.emit("assist_proposal", **got)
    project.log("assist", session=sid, stage=stage, proposal=out.get("proposal"), model=model,
                cost_usd=out["cost_usd"], budget_reached=over)
    return out


# ----- the terminal ---------------------------------------------------------

def terminal(project: Project, sid: str) -> dict:
    """Take the conversation on in a terminal, in the project's folder. The
    draft is made ready first, so that Claude can go on changing it there."""
    s = _session(project, sid)
    cmd = command()
    if cmd is None:
        raise ProjectError("Claude Code was not found (settings: Claude's help)")
    write_guide(project)
    prepare_draft(project, s["stage"], sid)
    args = [*cmd, "--resume", sid]
    shown = " ".join(f'"{a}"' if " " in a else a for a in args)
    folder = str(project.dir)
    opened = False
    try:
        if os.name == "nt":
            wt = shutil.which("wt")
            if wt:
                subprocess.Popen([wt, "-d", folder, *args])
            else:
                subprocess.Popen(["cmd", "/c", "start", "Claude", "cmd", "/k", *args], cwd=folder)
            opened = True
        elif sys.platform == "darwin":
            script = f'tell application "Terminal" to do script "cd {folder!r} && {shown}"'
            subprocess.Popen(["osascript", "-e", script, "-e", 'tell application "Terminal" to activate'])
            opened = True
        else:
            term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal") or shutil.which("konsole")
            if term:
                subprocess.Popen([term, "--", *args] if "gnome" in term else [term, "-e", shown], cwd=folder)
                opened = True
    except OSError:
        opened = False
    _touch(project, sid, terminal=now())
    project.log("assist_terminal", session=sid)
    return {"opened": opened, "command": f'cd "{folder}" && {shown}'}
