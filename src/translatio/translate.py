"""Stage 4, the translation: the template sent to a model in batches.

The logic follows the Archillator's, taken over once and gone its own way:

* batches of paragraphs (up to thirty, or some 14,000 characters), joined by
  a separator the model keeps;
* when the number of paragraphs that come back is wrong, the batch is
  halved and each half sent again, down to single paragraphs, so that none
  is put in the wrong place (the Archillator sends each paragraph alone; a
  free quota of a few requests a day cannot afford that);
* what models are known to invent is not taken: note definitions the source
  paragraph does not have, and page marks made from a plain page reference
  ("p. 209" turned into "[p. 209]");
* no error text ever goes into the translation. A paragraph that fails stays
  open; the run can be continued later, and only at the person's word is the
  original put in its place.

Each batch is saved in ``translation/run.json`` as soon as it is done: a run
broken off loses nothing, and it goes on with the browser closed. When every
paragraph is translated, the <dnt> tags are taken out and the text becomes a
version of the stage.
"""

from __future__ import annotations

import json
import re

from translatio import models, settings, template
from translatio.jobs import Job
from translatio.project import Project, ProjectError, now, sha

STAGE = "translation"
BATCH = 30            # paragraphs; a free quota counts requests, not tokens
BATCH_CHARS = 14000
SEPARATOR = "\n\n===PARAGRAPH_BREAK===\n\n"
SPLIT = re.compile(r"\n*\s*={2,}\s*PARAGRAPH_?BREAK\s*={2,}\s*\n*", re.I)

NOTE_REF = re.compile(r"\[\^\d+\](?!:)")
NOTE_DEF = re.compile(r"^\s*(\[\^\d+\]:)", re.M)
PAGE = re.compile(r"\[p\. ([^\]\n]+)\]")
DNT_TAG = re.compile(r"</?dnt>")
# Nothing to translate: page marks, note references, a region marker.
MARKER_ONLY = re.compile(r"^\s*(?:(?:\[\^\d+\]|\[p\. [^\]\n]+\](?:\{#[^}\n]*\})?|\[region: [^\]\n]+\])\s*)+$")
FRONT = re.compile(r"^---\n.*?\n---\n", re.S)

RULES = """
How the text comes to you: several paragraphs, separated by a line
===PARAGRAPH_BREAK===
Give back exactly as many paragraphs, in the same order, separated by the same
line. Translate each paragraph exactly once; never repeat the source wording beside
the translation. Output only the translation: no preamble, no explanation.
A line that starts with [^N]: is a footnote definition: keep the marker and the colon,
translate the text after it. Never add a footnote definition the paragraph does not have.
Keep # and ## at the start of a heading; translate the heading.
Keep *…* and **…** around the same words.
A plain page reference in the running text ("see p. 30") is no marker: translate it,
never put it in square brackets.
"""


# ----- the paragraphs ---------------------------------------------------------

def _source(project: Project) -> tuple[str, int]:
    st = project.stage(template.STAGE)
    n = st.get("closed_version") or project.latest(template.STAGE)
    if n is None:
        raise ProjectError("the template has no version yet")
    return project.read_version(template.STAGE, n), n


def split(text: str) -> tuple[str, list[str]]:
    """The front matter, untouched, and the paragraphs of the body."""
    m = FRONT.match(text)
    front = m.group(0) if m else ""
    body = text[len(front):]
    return front, [p for p in re.split(r"\n{2,}", body.strip("\n")) if p.strip()]


def _todo(par: str) -> bool:
    return not MARKER_ONLY.match(par)


# ----- the run's state --------------------------------------------------------

def _run_path(project: Project):
    d = project.dir / STAGE
    d.mkdir(exist_ok=True)
    return d / "run.json"


def load_run(project: Project) -> dict | None:
    p = _run_path(project)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _save_run(project: Project, run: dict) -> None:
    with project.lock:
        _run_path(project).write_text(json.dumps(run, indent=1, ensure_ascii=False), encoding="utf-8")


def _new_run(project: Project) -> dict:
    text, n = _source(project)
    front, pars = split(text)
    return {"template": n, "template_sha": sha(text), "front": front, "started": now(),
            "briefing": template.briefing(project), "model": None,
            "segments": [{"src": p, "out": None if _todo(p) else p, "status": "todo" if _todo(p) else "kept",
                          "issues": []} for p in pars]}


def status(project: Project) -> dict:
    run = load_run(project)
    try:
        text, n = _source(project)
    except ProjectError:
        return {"run": None, "ready": False}
    if not run:
        return {"run": None, "ready": True, "template": n}
    segs = run["segments"]
    done = sum(s["status"] in ("done", "kept") for s in segs)
    return {"run": {"template": run["template"], "started": run["started"], "model": run.get("model"),
                    "total": len(segs), "done": done, "failed": sum(s["status"] == "failed" for s in segs),
                    "issues": sum(bool(s["issues"]) for s in segs),
                    "outdated": run["template_sha"] != sha(text), "stopped": run.get("stopped")},
            "ready": True, "template": n}


def estimate(project: Project) -> dict:
    s = settings.load()
    task = s["tasks"]["translation"]
    run = load_run(project) or _new_run(project)
    todo = [x["src"] for x in run["segments"] if x["status"] in ("todo", "failed")]
    batches = len(_batches(list(range(len(todo))), todo))
    sysp = run["briefing"] + RULES
    tin = models.estimate_tokens("".join(todo)) + batches * models.estimate_tokens(sysp)
    tout = round(models.estimate_tokens("".join(todo)) * 1.2)
    price = s["prices"].get(task["model"])
    cost = round((tin * price[0] + tout * price[1]) / 1e6, 4) if price else None
    return {"paragraphs": len(todo), "batches": batches, "tokens_in": tin, "tokens_out": tout,
            "cost_usd": cost, "provider": task["provider"], "model": task["model"],
            "target": project.data.get("target_lang")}


def _batches(idx: list[int], texts: list[str]) -> list[list[int]]:
    out, cur, size = [], [], 0
    for i, t in zip(idx, texts):
        if cur and (len(cur) >= BATCH or size + len(t) > BATCH_CHARS):
            out.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += len(t)
    if cur:
        out.append(cur)
    return out


# ----- what is not taken ------------------------------------------------------

def clean(source: str, out: str) -> tuple[str, list[str]]:
    """Drop invented note definitions, turn invented page marks back into
    plain references. Returns the text and what was done to it."""
    notes = []
    own = set(NOTE_DEF.findall(source))
    lines = []
    for line in out.split("\n"):
        d = NOTE_DEF.match(line)
        if d and d.group(1) not in own:
            notes.append(f"invented {d.group(1)} dropped")
            continue
        lines.append(line)
    out = "\n".join(lines).strip()
    allowed: dict[str, int] = {}
    for m in PAGE.finditer(source):
        allowed[m.group(0)] = allowed.get(m.group(0), 0) + 1

    def keep(m):
        left = allowed.get(m.group(0), 0)
        if left:
            allowed[m.group(0)] = left - 1
            return m.group(0)
        notes.append(f"{m.group(0)} made a plain reference")
        return f"p. {m.group(1)}"

    return PAGE.sub(keep, out), notes


def issues(source: str, out: str) -> list[dict]:
    """Where the translation does not carry what the source carries."""
    found = []
    a, b = sorted(NOTE_REF.findall(source)), sorted(NOTE_REF.findall(out))
    if a != b:
        found.append({"code": "tr_notes", "params": {"missing": " ".join(sorted(set(a) - set(b))),
                                                      "extra": " ".join(sorted(set(b) - set(a)))}})
    if PAGE.findall(source) != PAGE.findall(out):
        found.append({"code": "tr_pages", "params": {"source": " ".join(PAGE.findall(source))}})
    if NOTE_DEF.findall(source) != NOTE_DEF.findall(out):
        found.append({"code": "tr_note_def", "params": {}})
    if len(re.findall(r"<dnt>", source)) != len(re.findall(r"<dnt>", out)):
        found.append({"code": "tr_dnt", "params": {}})
    return found


# ----- the run ----------------------------------------------------------------

def _send(task, conf, system, text) -> models.Reply:
    return models.complete(task["provider"], conf, task["model"], system, [{"text": text}],
                           max_tokens=16384, temperature=0.2)


def _take(seg: dict, out: str) -> None:
    out, notes = clean(seg["src"], out)
    seg["out"], seg["status"] = out, "done"
    seg["issues"] = issues(seg["src"], out)
    seg["cleaned"] = notes


def run(project: Project, job: Job) -> dict:
    s = settings.load()
    task = s["tasks"]["translation"]
    conf = s["providers"][task["provider"]]
    run_ = load_run(project)
    if not run_ or run_["template_sha"] != sha(_source(project)[0]):
        run_ = _new_run(project)
    run_["model"] = task["model"]
    system = run_["briefing"] + RULES
    segs = run_["segments"]
    todo = [i for i, x in enumerate(segs) if x["status"] in ("todo", "failed")]
    batches = _batches(todo, [segs[i]["src"] for i in todo])
    tin = tout = 0
    stopped = reason = None

    def send(idx: list[int]) -> None:
        """One batch. When the paragraphs that come back cannot be matched,
        each half is sent again, down to single paragraphs: few extra
        requests, where a free quota counts every one."""
        nonlocal tin, tout
        job.check()
        try:
            reply = _send(task, conf, system, SEPARATOR.join(segs[i]["src"] for i in idx))
            tin, tout = tin + reply.tokens_in, tout + reply.tokens_out
            parts = [p.strip() for p in SPLIT.split(reply.text.strip())]
            if len(idx) == 1 and parts and all(parts):
                parts = ["\n\n".join(parts)]
            if len(parts) != len(idx) or not all(parts):
                raise ValueError(f"{len(parts)} paragraphs back, {len(idx)} sent")
        except models.QuotaError:
            raise
        except (models.ModelError, ValueError) as e:
            if len(idx) == 1:
                segs[idx[0]]["status"], segs[idx[0]]["error"] = "failed", str(e)[:300]
                job.emit("paragraph_failed", n=idx[0] + 1, reason=str(e)[:200])
                return
            job.emit("batch_split", first=idx[0] + 1, last=idx[-1] + 1, reason=str(e)[:200])
            half = len(idx) // 2
            send(idx[:half])
            send(idx[half:])
            return
        for i, out in zip(idx, parts):
            _take(segs[i], out)

    for b, idx in enumerate(batches, 1):
        job.emit("batch", n=b, of=len(batches), first=idx[0] + 1, last=idx[-1] + 1)
        try:
            send(idx)
        except models.QuotaError as e:
            stopped, reason = "quota", str(e)
            job.emit("quota", reason=reason[:200])
            break
        finally:
            _save_run(project, run_)
    run_["stopped"] = {"at": now(), "reason": reason} if stopped else None
    _save_run(project, run_)
    left = sum(x["status"] in ("todo", "failed") for x in segs)
    project.log("translation_run", model=task["model"], tokens_in=tin, tokens_out=tout,
                left=left, stopped=stopped)
    v = assemble(project) if not left else None
    return {"version": v, "left": left, "stopped": stopped, "reason": reason,
            "tokens_in": tin, "tokens_out": tout}


def assemble(project: Project, fill_with_source: bool = False) -> int:
    """The translation as a version of the stage. With ``fill_with_source``
    a paragraph still open keeps the source text and is reported."""
    run_ = load_run(project)
    if not run_:
        raise ProjectError("nothing translated yet")
    pars, kept = [], 0
    for x in run_["segments"]:
        if x["out"] is None:
            if not fill_with_source:
                raise ProjectError("paragraphs are still open")
            pars.append(x["src"])
            kept += 1
        else:
            pars.append(x["out"])
    text = run_["front"] + "\n\n".join(DNT_TAG.sub("", p) for p in pars) + "\n"
    if project.latest(STAGE):
        project.commit_working(STAGE, label="before a new translation")
    label = f"translation of template v{run_['template']:03d}" + (f", {kept} paragraphs in the original" if kept else "")
    v = project.add_version(STAGE, text, author="model", label=label, model=run_.get("model"),
                            template=run_["template"])
    if project.stage(STAGE)["status"] == "todo":
        project.open_stage(STAGE)
    return v


def findings(project: Project, text: str) -> list[dict]:
    """The translation against its template, paragraph by paragraph, as it
    stands now: notes, page marks, note definitions."""
    run_ = load_run(project)
    if not run_:
        return []
    srcs = [DNT_TAG.sub("", x["src"]) for x in run_["segments"]]
    _, pars = split(text)
    if len(pars) != len(srcs):
        return [{"id": "tr-count", "level": "hint", "code": "tr_count", "start": 0, "end": 1,
                 "params": {"source": str(len(srcs)), "now": str(len(pars))}}]
    out, pos = [], len(FRONT.match(text).group(0)) if FRONT.match(text) else 0
    for src, par in zip(srcs, pars):
        at = text.find(par, pos)
        pos = at + len(par) if at >= 0 else pos
        for it in issues(src, par):
            out.append({"id": sha(f"{it['code']}|{par[:60]}")[:10], "level": "error", "code": it["code"],
                        "start": max(at, 0), "end": max(at, 0) + len(par), "params": it["params"]})
    return out
