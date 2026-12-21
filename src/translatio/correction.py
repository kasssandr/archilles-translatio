"""Page correction: a model reads the page image and corrects the master's
section of that page. The result is a proposal (``proposals``); the person
accepts or refuses each change. A guard throws out any page whose marks (page
marks, note references, note definitions) the model lost, doubled or reordered.
"""

from __future__ import annotations

import json
import re

from translatio import anchors, diffing, models, pages, proposals, settings
from translatio.jobs import Job
from translatio.project import Project, ProjectError, sha

# a note reference, also before a colon; not a definition's marker (translate.REF)
NOTE_REF = re.compile(r"(?:(?<!^)|(?=\[\^\d+\](?!:)))\[\^(\d+)\]", re.M)
NOTE_DEF_LINE = re.compile(r"^\[\^(\d+)\]:[^\n]*$", re.M)

SYSTEM = """You correct a transcription of one printed page against the image of that page.

The transcription is Markdown made by a program from the PDF. It may contain reading errors:
wrong or missing characters, broken words, words glued together, lost italics, text from
margins, running heads or stamps that does not belong to the text, wrong Greek, Hebrew or
other scripts.

Rules:
- Change only what the image shows to be wrong. Keep the printed spelling, even if old or odd.
  Do not modernise, translate, summarise or improve the style.
- Keep every mark exactly and in its place: page marks like [p. 12], note references like [^7],
  headings (#), list markers. Never add, drop, renumber or move them.
- One paragraph is one line. Keep the paragraph breaks of the transcription unless the image
  clearly shows two paragraphs joined or one paragraph split.
- Italics are *like this*. Mark italics only where the image shows them.
- The notes printed on the page are given separately as NOTES; correct their text the same
  way, never their numbers.
- If something cannot be read with certainty, leave it as it is and ask a question.

Answer with JSON only:
{"text": "<the corrected section>", "notes": {"<number>": "<corrected note text>"},
 "questions": [{"quote": "<exact words from your corrected text>", "question": "<short question>"}]}
"""


def page_labels(text: str) -> list[str]:
    return [lab for lab, _, _ in anchors.page_spans(text) if lab is not None]


def _defs(text: str) -> dict[str, tuple[int, int, str]]:
    return {m.group(1): (m.start(), m.end(), m.group(0)) for m in NOTE_DEF_LINE.finditer(text)}


def _section(text: str, label: str) -> tuple[int, int]:
    """The page's section, without the note definitions at the document's end."""
    for lab, s, e in anchors.page_spans(text):
        if lab == label:
            first_def = NOTE_DEF_LINE.search(text, s)
            if first_def and first_def.start() < e:
                e = first_def.start()
            return s, e
    raise ProjectError(f"no page {label}")


def _marks(t: str) -> list[str]:
    return re.findall(r"\[p\. [^\]]+\]|(?:(?<!^)|(?=\[\^\d+\](?!:)))\[\^\d+\]", t, re.M)


def estimate(project: Project, labels: list[str]) -> dict:
    s = settings.load()
    task = s["tasks"]["correction"]
    text = project.working_text("master")
    defs = _defs(text)
    tin = tout = 0
    for lab in labels:
        a, b = _section(text, lab)
        sec = text[a:b]
        notes = "".join(defs[n][2] for n in NOTE_REF.findall(sec) if n in defs)
        tin += models.estimate_tokens(SYSTEM + sec + notes) + models.IMAGE_TOKENS
        tout += models.estimate_tokens(sec + notes) + 60
    price = s["prices"].get(task["model"])
    cost = round((tin * price[0] + tout * price[1]) / 1e6, 4) if price else None
    return {"pages": len(labels), "tokens_in": tin, "tokens_out": tout, "cost_usd": cost,
            "provider": task["provider"], "model": task["model"]}


def _parse(reply: str) -> dict:
    t = reply.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


def run(project: Project, labels: list[str], job: Job) -> dict:
    s = settings.load()
    task = s["tasks"]["correction"]
    conf = s["providers"][task["provider"]]
    base = project.working_text("master")
    base_sha = project.data["working"].get("master", {}).get("sha") or sha(base)
    side = project.dir / "master" / "pagination.json"
    lmap = pages.label_map(side if side.exists() else None)
    notes_by_page: dict[str, list[str]] = {}
    for n in project.placed_notes("master", base):
        if n["kind"] == "note" and n["status"] == "open" and n.get("span"):
            notes_by_page.setdefault(anchors.page_at(base, n["span"][0]) or "", []).append(
                f'- at "{n["anchor"]["quote"][:80]}": {n["text"]}')

    new = base
    questions, failures, done = [], [], []
    tin = tout = 0
    for i, lab in enumerate(labels, 1):
        job.check()
        pos = lmap.get(lab) or (int(lab) if lab.isdigit() else None)
        if pos is None:
            failures.append({"page": lab, "reason": "page not found in the PDF"})
            continue
        a, b = _section(new, lab)
        sec = new[a:b]
        defs = _defs(new)
        refs = [n for n in dict.fromkeys(NOTE_REF.findall(sec)) if n in defs]
        notes_txt = "\n".join(defs[n][2] for n in refs)
        png = pages.render(project.pages_source, pos, 1600, project.data["id"]).read_bytes()
        user = f"SECTION (page {lab}):\n{sec}\n\nNOTES:\n{notes_txt or '(none)'}"
        if notes_by_page.get(lab):
            user += "\n\nTHE EDITOR'S REMARKS ON THIS PAGE:\n" + "\n".join(notes_by_page[lab])
        job.emit("page", page=lab, n=i, of=len(labels))
        try:
            reply = models.complete(task["provider"], conf, task["model"], SYSTEM,
                                    [{"png": png}, {"text": user}], json_out=True, thinking="low")
            tin, tout = tin + reply.tokens_in, tout + reply.tokens_out
            out = _parse(reply.text)
        except (models.ModelError, json.JSONDecodeError, ValueError) as e:
            failures.append({"page": lab, "reason": str(e)[:300]})
            job.emit("page_failed", page=lab, reason=str(e)[:200])
            continue
        fixed = str(out.get("text", "")).replace("\r\n", "\n")
        if sec.endswith("\n") and not fixed.endswith("\n"):
            fixed += "\n" * (len(sec) - len(sec.rstrip("\n")))
        if _marks(fixed) != _marks(sec):
            failures.append({"page": lab, "reason": "marks changed (page marks or note references)"})
            job.emit("page_refused", page=lab)
            continue
        new_notes = {str(k): str(v) for k, v in (out.get("notes") or {}).items() if str(k) in refs}
        # Replace the section first, then the note lines (they stand after it).
        new = new[:a] + fixed + new[b:]
        defs = _defs(new)
        for n, body in sorted(new_notes.items(), key=lambda kv: -defs[kv[0]][0]):
            ds, de, old = defs[n]
            prefix = f"[^{n}]:"
            body = body[len(prefix):].lstrip() if body.startswith(prefix) else body.strip()
            if "\n" in body:
                continue
            new = new[:ds] + f"{prefix} {body}" + new[de:]
        for q in out.get("questions") or []:
            if isinstance(q, dict) and q.get("question"):
                questions.append({"page": lab, "quote": str(q.get("quote", ""))[:200],
                                  "question": str(q["question"])[:500]})
        done.append(lab)
        job.emit("page_done", page=lab)

    prop = proposals.save(project, "master", base_sha, new, author="model", label="page correction",
                          questions=questions, pages=done, failures=failures,
                          provider=task["provider"], model=task["model"], tokens_in=tin, tokens_out=tout)
    project.log("correction", proposal=prop["id"], pages=done, failures=len(failures),
                tokens_in=tin, tokens_out=tout)
    return {"proposal": prop["id"], "pages": done, "failures": failures,
            "changes": len(diffing.diff(base, new))}
