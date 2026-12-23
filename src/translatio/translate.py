"""Stage 4, the translation: the source text sent to a model in batches.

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
* the right number of paragraphs is not enough: a paragraph far shorter than
  its source, one still in the source's script, or one that is the model's
  own reasoning ("Wait, rule 3 says ...") is not taken either. The batch is
  halved as for a wrong count; a single paragraph stays open;
* a thinking model is asked to think little: Gemini counts thinking against
  the output limit and, on a hard text, gives back nothing at all;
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
from collections import Counter

from translatio import deepl, models, preparation, settings
from translatio.jobs import Job
from translatio.project import Project, ProjectError, now, sha

STAGE = "translation"
BATCH = 30            # paragraphs; a free quota counts requests, not tokens
BATCH_CHARS = 14000
SEPARATOR = "\n\n===PARAGRAPH_BREAK===\n\n"
SPLIT = re.compile(r"\n*\s*={2,}\s*PARAGRAPH_?BREAK\s*={2,}\s*\n*", re.I)

# A note reference: every [^N] but the marker of a definition, which opens its
# line and is followed by its colon. A reference may stand before a colon
# ("widerrufen können [^43]: hier"), as German sets it.
REF = r"(?:(?<!^)|(?=\[\^\d+\](?!:)))\[\^\d+\]"
NOTE_REF = re.compile(REF, re.M)
NOTE_DEF = re.compile(r"^\s*(\[\^\d+\]:)", re.M)
PAGE = re.compile(r"\[p\. ([^\]\n]+)\]")
# Markdown's hard line break: a backslash or two blanks at the end of a line.
HARD_BREAK = re.compile(r"(?:(?<!\\)\\| {2,})$", re.M)
# Pandoc's further paragraph of a note: indented by four blanks or a tab.
INDENT = re.compile(r"^(?: {4}|\t)")
DNT_TAG = re.compile(r"</?dnt>")
DNT_SPAN = re.compile(r"<dnt>(.*?)</dnt>", re.S)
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
Keep a paragraph's line breaks, and a backslash \\ at the end of a line where the source
has one: it breaks the line there, in verse or before a note's next paragraph.
A plain page reference in the running text ("see p. 30") is no marker: translate it,
never put it in square brackets.
Keep <dnt> and </dnt> around the same words, whatever the briefing says: they are taken
out afterwards, once the protected passages have been checked.
"""


# ----- the paragraphs ---------------------------------------------------------

def _source_text(project: Project) -> tuple[str, int]:
    n = project.taken_version(preparation.STAGE)
    if n is None:
        raise ProjectError("the source text has no version yet")
    return project.read_version(preparation.STAGE, n), n


def split(text: str) -> tuple[str, list[str]]:
    """The front matter, untouched, and the paragraphs of the body."""
    m = FRONT.match(text)
    front = m.group(0) if m else ""
    body = text[len(front):]
    return front, [p for p in re.split(r"\n{2,}", body.strip("\n")) if p.strip()]


_PAR = re.compile(r"(?:[^\n]|\n(?!\n))+")


def par_spans(text: str) -> list[tuple[int, int]]:
    """Where the body's paragraphs stand in ``text``, as ``split`` gives them."""
    m = FRONT.match(text)
    start, out = (m.end() if m else 0), []
    for p in _PAR.finditer(text, start):
        a, b = p.start(), p.end()
        while a < b and text[a] == "\n":
            a += 1
        while b > a and text[b - 1] == "\n":
            b -= 1
        if text[a:b].strip():
            out.append((a, b))
    return out


def _todo(par: str) -> bool:
    return not MARKER_ONLY.match(par)


# Regions of the Scriptor format that stay in the original: a list of works
# cited or an index is not translated; in the edition, and beside the
# translation, it stands as printed. A region opens at its mark and runs to
# the next one. Note definitions are not part of a region.
ORIGINAL_REGIONS = ("bibliography", "index")
REGION = re.compile(r"\[region: ([^\]\n]+)\]")


def _keep_regions(segs: list[dict]) -> int:
    """Paragraphs not yet translated in a region that stays in the original
    take their source as it is; how many there are."""
    region, n = "main", 0
    for x in segs:
        marks = REGION.findall(x["src"])
        if marks:
            region = marks[-1].strip()
        # note definitions stand at the end of the text, after the index, yet
        # belong where they are referred to: they are translated
        if region in ORIGINAL_REGIONS and _todo(x["src"]) and not NOTE_DEF.match(x["src"]):
            n += 1
            # what is still open, and what an earlier run kept as it was
            if x["status"] in ("todo", "failed") or x.get("out") == x["src"]:
                x.update(out=x["src"], status="kept", issues=[], region=region)
                x.pop("carried", None)
                x.pop("error", None)
    return n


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


def _new_run(project: Project, prev: dict | None = None) -> dict:
    """A run over the present source text. With ``prev``, the run of an earlier
    source text, every paragraph whose source is unchanged keeps its
    translation, as it stands in the working copy (with the person's edits),
    and only what changed is sent again."""
    text, n = _source_text(project)
    front, pars = split(text)
    carry: dict[str, list[str]] = {}
    if prev:
        _, now_pars = split(project.working_text(STAGE))
        prev_text = [x for x in prev["segments"] if _todo(x["src"])]
        now_text = [p for p in now_pars if _todo(p)]
        outs = (now_text if len(now_text) == len(prev_text)
                else [x["out"] for x in prev_text])
        for x, out in zip(prev_text, outs):
            if out is not None and x["status"] in ("done", "kept"):
                carry.setdefault(x["src"], []).append(out)
    segs = []
    for p in pars:
        if not _todo(p):
            segs.append({"src": p, "out": p, "status": "kept", "issues": []})
        elif carry.get(p):
            out = carry[p].pop(0)
            segs.append({"src": p, "out": out, "status": "done", "issues": issues(p, out),
                         "carried": True})
        else:
            segs.append({"src": p, "out": None, "status": "todo", "issues": []})
    _keep_regions(segs)
    return {"preparation": n, "preparation_sha": sha(text), "front": front, "started": now(),
            "briefing": preparation.briefing(project), "model": None, "segments": segs}


def current_run(project: Project) -> dict:
    """The run to go on with: the saved one while its source text stands,
    otherwise a new one that carries over what did not change."""
    run_ = load_run(project)
    if run_ and run_["preparation_sha"] == sha(_source_text(project)[0]):
        _keep_regions(run_["segments"])     # a run begun before this rule
        return run_
    return _new_run(project, run_)


def status(project: Project) -> dict:
    run = load_run(project)
    try:
        text, n = _source_text(project)
    except ProjectError:
        return {"run": None, "ready": False}
    if not run:
        return {"run": None, "ready": True, "preparation": n}
    segs = run["segments"]
    done = sum(s["status"] in ("done", "kept") for s in segs)
    outdated = run["preparation_sha"] != sha(text)
    changed = sum(x["status"] == "todo" for x in _new_run(project, run)["segments"]) if outdated else 0
    return {"run": {"preparation": run["preparation"], "started": run["started"], "model": run.get("model"),
                    "total": len(segs), "done": done, "failed": sum(s["status"] == "failed" for s in segs),
                    "issues": sum(bool(s["issues"]) for s in segs),
                    "outdated": outdated, "changed": changed, "stopped": run.get("stopped")},
            "ready": True, "preparation": n}


def estimate(project: Project) -> dict:
    s = settings.load()
    task = s["tasks"]["translation"]
    run = current_run(project)
    todo = [x["src"] for x in run["segments"] if x["status"] in ("todo", "failed")]
    batches = len(_batches(list(range(len(todo))), todo))
    sysp = run["briefing"] + RULES
    tin = models.estimate_tokens("".join(todo)) + batches * models.estimate_tokens(sysp)
    tout = round(models.estimate_tokens("".join(todo)) * 1.2)
    price = s["prices"].get(task["model"])
    cost = round((tin * price[0] + tout * price[1]) / 1e6, 4) if price else None
    original = sum(bool(x.get("region")) for x in run["segments"])
    return {"paragraphs": len(todo), "original": original, "batches": batches, "tokens_in": tin, "tokens_out": tout,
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

    return _indent_like(source, PAGE.sub(keep, out)), notes


def _spaced(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _occurrences(hay: str, t: str) -> int:
    """How often ``t`` stands in ``hay`` as a whole: not as part of a longer word."""
    pattern = (r"(?<!\w)" if t[0].isalnum() else "") + re.escape(t) + (r"(?!\w)" if t[-1].isalnum() else "")
    return len(re.findall(pattern, hay))


def changed_protected(source: str, out: str) -> list[str]:
    """The passages the source protects with <dnt> that the translation does
    not carry word for word, with its tags or without them."""
    bare = _spaced(DNT_TAG.sub("", out))
    need = Counter(_spaced(m) for m in DNT_SPAN.findall(source) if m.strip())
    return [t for t, n in need.items() if _occurrences(bare, t) < n]


def _short(s: str, limit: int = 40) -> str:
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


# The label of a translation stage 3 set beside a passage in a third language.
ADDED = re.compile(r"\[(" + "|".join(re.escape(x) for x in sorted({*preparation.LABELS.values(), "Transl."})) + r"):")


def issues(source: str, out: str) -> list[dict]:
    """Where the translation does not carry what the source carries. The
    source is the paragraph of the source text, with its <dnt> tags; the
    translation may have them or not."""
    found = []
    a, b = sorted(NOTE_REF.findall(source)), sorted(NOTE_REF.findall(out))
    if a != b:
        found.append({"code": "tr_notes", "params": {"missing": " ".join(sorted(set(a) - set(b))),
                                                      "extra": " ".join(sorted(set(b) - set(a)))}})
    if PAGE.findall(source) != PAGE.findall(out):
        found.append({"code": "tr_pages", "params": {"source": " ".join(PAGE.findall(source))}})
    if NOTE_DEF.findall(source) != NOTE_DEF.findall(out):
        found.append({"code": "tr_note_def", "params": {}})
    if gone := changed_protected(source, out):
        found.append({"code": "tr_dnt", "params": {"passages": " · ".join(_short(x) for x in gone)}})
    if (a := len(HARD_BREAK.findall(source.rstrip()))) != (b := len(HARD_BREAK.findall(out.rstrip()))):
        found.append({"code": "tr_breaks", "params": {"source": str(a), "now": str(b)}})
    # A label the source paragraph lacks marks as an addition of the editor
    # what is most likely the author's own translation: an edition moves it
    # into the notes, or leaves it out.
    if len(labels := ADDED.findall(out)) > len(ADDED.findall(source)):
        found.append({"code": "tr_added", "params": {"label": labels[0]}})
    return found


def _indent_like(source: str, out: str) -> str:
    """A note's further paragraph keeps its indent, or Scriptor reads it as text
    of the body: a model gives it back flush left, and the text is stripped."""
    m = INDENT.match(source)
    return m.group(0) + out.lstrip() if m and not INDENT.match(out) else out


# ----- what came back may be no translation -------------------------------------

# Scripts a text may be in; Latin is the rest. An abjad writes no vowels and
# is short: its translation into an alphabet is longer than elsewhere.
SCRIPTS = {"hebrew": r"֐-׿יִ-ﭏ", "arabic": r"؀-ۿݐ-ݿ",
           "syriac": r"܀-ݏ", "greek": r"Ͱ-Ͽἀ-῿",
           "cyrillic": r"Ѐ-ӿ"}
ABJADS = {"hebrew", "arabic", "syriac"}
LANG_SCRIPT = {"he": "hebrew", "yi": "hebrew", "ar": "arabic", "fa": "arabic", "ur": "arabic",
               "syr": "syriac", "el": "greek", "grc": "greek", "ru": "cyrillic", "uk": "cyrillic",
               "bg": "cyrillic", "sr": "cyrillic", "be": "cyrillic", "mk": "cyrillic"}
MIN_CHARS = 200            # below this a length says little
# The model writing about the task instead of doing it. Only words no
# translated paragraph of a book has.
REASONING = re.compile(r"PARAGRAPH_?BREAK|\bthe (?:user|briefing|source paragraph)\b|\b[Rr]ule \d+ says\b"
                       r"|^\s*(?:Wait|Hmm|Let me|Okay, so)\b|^\s*Next sentence:", re.M)


def _script_letters(text: str) -> dict[str, int]:
    return {k: len(re.findall(f"[{r}]", text)) for k, r in SCRIPTS.items()}


def _main_script(text: str) -> str | None:
    """The script most of the paragraph's letters are in, if not Latin."""
    counts = _script_letters(text)
    letters = sum(ch.isalpha() for ch in text) or 1
    best = max(counts, key=counts.get)
    return best if counts[best] / letters > 0.5 else None


def content_issues(source: str, out: str, target: str = "") -> list[dict]:
    """Where what came back is no translation of the paragraph: far too short,
    still in the source's script, or the model's reasoning. The source is
    measured without its protected passages, which stay as they are."""
    bare_src = DNT_SPAN.sub(" ", source)
    bare_out = DNT_TAG.sub("", out)
    for p in DNT_SPAN.findall(source):
        bare_out = bare_out.replace(p, " ")
    bare_src, bare_out = MARK.sub("", bare_src), MARK.sub("", bare_out)
    found = []
    if REASONING.search(out):
        found.append({"code": "tr_reasoning", "params": {}})
    n_src = len(_spaced(bare_src))
    if n_src < MIN_CHARS:
        return found
    script = _main_script(bare_src)
    share = len(_spaced(bare_out)) / n_src
    floor = 0.9 if script in ABJADS else 0.5
    if share < floor:
        found.append({"code": "tr_short", "params": {"percent": str(round(share * 100))}})
    if script and LANG_SCRIPT.get(target.split("-")[0].lower()) != script:
        letters = sum(ch.isalpha() for ch in bare_out) or 1
        rest = _script_letters(bare_out)[script] / letters
        if rest > 0.4:
            found.append({"code": "tr_untranslated", "params": {"percent": str(round(rest * 100))}})
    return found


# ----- the run ----------------------------------------------------------------

def _send(task, conf, system, text) -> models.Reply:
    return models.complete(task["provider"], conf, task["model"], system, [{"text": text}],
                           max_tokens=16384, temperature=0.2, thinking="low")


def _take(seg: dict, out: str) -> None:
    out, notes = clean(seg["src"], out)
    seg["out"], seg["status"] = out, "done"
    seg["issues"] = issues(seg["src"], out)
    seg["cleaned"] = notes


def run(project: Project, job: Job) -> dict:
    s = settings.load()
    task = s["tasks"]["translation"]
    conf = s["providers"][task["provider"]]
    run_ = current_run(project)
    system = run_["briefing"] + RULES
    segs = run_["segments"]
    todo = [i for i, x in enumerate(segs) if x["status"] in ("todo", "failed")]
    if not run_.get("tool"):
        run_["model"] = task["model"]
    elif todo and task["model"] not in (run_.get("model") or ""):
        # A translation from the Archillator, completed here: both models wrote it.
        run_["model"] = ", ".join(x for x in (run_.get("model"), task["model"]) if x)
    batches = _batches(todo, [segs[i]["src"] for i in todo])
    target = project.target_lang
    tin = tout = 0
    stopped = reason = None
    paragraphs = [i for i, x in enumerate(segs) if _todo(x["src"]) and not x.get("region")]
    left_open: set[int] = set()            # failed in this run

    def progress() -> None:
        """Where the run stands, for the progress bar; and what is done is
        saved, a split batch included: a run broken off loses nothing."""
        _save_run(project, run_)
        job.emit("progress", done=sum(segs[i]["status"] == "done" for i in paragraphs),
                 failed=len(left_open), total=len(paragraphs), unit="paragraphs")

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
            for i, out in zip(idx, parts):
                if bad := content_issues(segs[i]["src"], out, target):
                    raise ValueError(f"paragraph {i + 1}: no translation ("
                                     + ", ".join(x["code"] for x in bad) + ")")
        except models.QuotaError:
            raise
        except (models.ModelError, ValueError) as e:
            if len(idx) == 1:
                segs[idx[0]]["status"], segs[idx[0]]["error"] = "failed", str(e)[:300]
                left_open.add(idx[0])
                job.emit("paragraph_failed", n=idx[0] + 1, reason=str(e)[:200])
                progress()
                return
            job.emit("batch_split", first=idx[0] + 1, last=idx[-1] + 1, reason=str(e)[:200])
            half = len(idx) // 2
            send(idx[:half])
            send(idx[half:])
            return
        for i, out in zip(idx, parts):
            _take(segs[i], out)
        progress()

    progress()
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


def assemble(project: Project, fill_with_source: bool = False, label: str = "", author: str = "model") -> int:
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
    text = run_["front"] + ("\n" if run_["front"] else "") + "\n\n".join(DNT_TAG.sub("", p) for p in pars) + "\n"
    if project.latest(STAGE):
        project.commit_working(STAGE, label="before a new translation")
    label = (label or f"translation of source text v{run_['preparation']:03d}") + (
        f", {kept} paragraphs in the source language" if kept else "")
    v = project.add_version(STAGE, text, author=author, label=label, model=run_.get("model"),
                            preparation=run_["preparation"])
    if project.stage(STAGE)["status"] == "todo":
        project.open_stage(STAGE)
    return v


def findings(project: Project, text: str) -> list[dict]:
    """The translation against its source text, paragraph by paragraph, as it
    stands now: notes, page marks, note definitions; and, as hints, names and
    terms not in the form stage 3 decided."""
    run_ = load_run(project)
    if not run_:
        return []
    names = _decided_names(project)
    # Only paragraphs of text are paired: a line of nothing but marks -- a page
    # mark set by hand, a region -- may stand on either side alone.
    segs = [x for x in run_["segments"] if _todo(x["src"])]
    _, pars = split(text)
    pars = [p for p in pars if _todo(p)]
    if len(pars) != len(segs):
        return [{"id": "tr-count", "level": "hint", "code": "tr_count", "start": 0, "end": 1,
                 "params": {"source": str(len(segs)), "now": str(len(pars))}}]
    out, pos = [], len(FRONT.match(text).group(0)) if FRONT.match(text) else 0
    for x, par in zip(segs, pars):
        src = x["src"]
        at = text.find(par, pos)
        pos = at + len(par) if at >= 0 else pos
        if x.get("region"):         # stays in the original: nothing to hold against it
            continue
        for it in issues(src, par) + content_issues(src, par, project.target_lang):
            out.append({"id": sha(f"{it['code']}|{par[:60]}")[:10], "level": "error", "code": it["code"],
                        "start": max(at, 0), "end": max(at, 0) + len(par), "params": it["params"]})
        for it in name_issues(names, src, par):
            out.append({"id": sha(f"tr_name|{it['name']}|{par[:60]}")[:10], "level": "hint", "code": "tr_name",
                        "start": max(at, 0), "end": max(at, 0) + len(par), "params": it})
    return out


def _decided_names(project: Project) -> list[dict]:
    plan = preparation.load_plan(project)
    return [n for n in plan["names"] if n.get("keep", True) and n.get("form") and n.get("variants")]


def name_issues(names: list[dict], source: str, out: str) -> list[dict]:
    """Names and terms the source paragraph has outside its protected passages,
    for which the translation lacks the decided form. A hint: an inflected form
    is found by its stem, a reference the source did not protect may rightly
    keep the printed spelling."""
    body = re.sub(r"<dnt>.*?</dnt>", " ", source, flags=re.S)
    low = out.casefold()
    found = []
    for n in names:
        hit = next((v for v in n["variants"] if v != n["form"]
                    and re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", body)), None)
        if not hit:
            continue
        form = n["form"].casefold()
        stem = form[:max(4, len(form) - 2)] if len(form) > 5 else form
        if stem not in low:
            found.append({"name": hit, "form": n["form"]})
    return found


# ----- one paragraph: the parallel view, a new translation, a version from outside

MARK = re.compile(REF + r"|\[p\. [^\]\n]+\](?:\{#[^}\n]*\})?", re.M)
DEF_PREFIX = re.compile(r"^\s*(\[\^\d+\]:)\s*")
# A sentence ends after . ! ? … : ; and any closing quote or bracket.
SENTENCE_END = re.compile(r"[.!?…:;][\"”’»)\]]*(?=\s|$)")


def plain(src: str) -> str:
    """A paragraph as it goes to a translator by hand: no note references,
    no page marks, no protection tags, no note number in front."""
    s = DEF_PREFIX.sub("", DNT_TAG.sub("", src), count=1)
    s = MARK.sub("", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r" +([.,;:!?])", r"\1", s)
    return s.strip()


def paragraphs(project: Project) -> dict:
    """The source side of the parallel view: the source text's paragraphs as the
    translation run took them, one to one with the translation's."""
    run_ = load_run(project)
    if not run_:
        return {"paragraphs": [], "outdated": False}
    outdated = run_["preparation_sha"] != sha(_source_text(project)[0])
    return {"outdated": outdated,
            "paragraphs": [{"src": x["src"], "plain": plain(x["src"]), "status": x["status"],
                            "marks_only": not _todo(x["src"]), "original": bool(x.get("region"))}
                           for x in run_["segments"]]}


def correct_source(project: Project, i: int, text: str) -> dict:
    """Paragraph ``i`` of the source text corrected beside its translation.
    It goes into the source text, held as a version of its own, and into the
    run, so that a correction asks for no new translation; from the source
    text it is offered for the master (``upstream``). A blank line would make
    two paragraphs of one: a change of the structure, made in stage 3."""
    from translatio import upstream

    text = text.replace("\r\n", "\n").strip("\n").rstrip()
    if not text.strip():
        raise ProjectError("a paragraph cannot be emptied here")
    if re.search(r"\n[ \t]*\n", text):
        raise ProjectError("a blank line would make two paragraphs of one; split it in stage 3")
    with project.lock:
        run_, seg = _segment(project, i)
        old = seg["src"]
        if text == old:
            return {"src": old, "plain": plain(old), "version": None, "upstream": upstream.count(project)}
        in_step = run_["preparation_sha"] == sha(_source_text(project)[0])
        work = project.working_text(preparation.STAGE)
        spans = par_spans(work)
        hits = [k for k, (a, b) in enumerate(spans) if work[a:b] == old]
        if not hits:
            raise ProjectError("the source text no longer has this paragraph as it was translated; correct it in stage 3")
        a, b = spans[min(hits, key=lambda k: abs(k - i))]
        project.save_working(preparation.STAGE, work[:a] + text + work[b:])
        n = project.commit_working(preparation.STAGE, label=f"paragraph {i + 1} corrected beside the translation")
        now_text, taken = _source_text(project)
        seg["src"] = text
        if seg.get("out") is not None and seg["status"] == "done":
            seg["issues"] = issues(text, seg["out"])
        if in_step and text in split(now_text)[1]:
            run_["preparation"], run_["preparation_sha"] = taken, sha(now_text)
        _save_run(project, run_)
        project.log("source_corrected", n=i + 1, version=n)
    return {"src": text, "plain": plain(text), "version": n, "upstream": upstream.count(project)}


def _segment(project: Project, i: int) -> tuple[dict, dict]:
    run_ = load_run(project)
    if not run_:
        raise ProjectError("nothing translated yet")
    if not 0 <= i < len(run_["segments"]):
        raise ProjectError(f"no paragraph {i + 1}")
    return run_, run_["segments"][i]


def _boundaries(text: str) -> list[int]:
    return [0] + [m.end() for m in SENTENCE_END.finditer(text) if m.end() < len(text.rstrip())] + [len(text)]


def _snap(text: str, at: int, gap: bool = False) -> int:
    """The nearest place right after a word (a note reference), or with
    ``gap`` the nearest space between words (a page mark); either end will do."""
    at = max(0, min(len(text), at))
    best = None
    for d in range(0, len(text) + 1):
        for j in (at - d, at + d):
            if 0 < j < len(text) and (text[j].isspace() if gap else
                                      not text[j - 1].isspace() and (text[j].isspace() or text[j] in ".,;:!?)]»”’\"")):
                best = j
                break
            if j in (0, len(text)):
                best = j
                break
        if best is not None:
            return best
    return at


def restore_marks(src: str, text: str) -> tuple[str, int]:
    """Put the source paragraph's note references and page marks into a
    translation made without them (by hand, in another program). A mark at
    a sentence end goes to the same sentence end when both have as many
    sentences; otherwise to the same share of the length, after a word.
    Returns the text and how many marks were set this way."""
    text = text.strip()
    bare_src = DNT_TAG.sub("", src)
    if not [x for x in issues(src, text) if x["code"] != "tr_breaks"]:
        return _indent_like(src, text), 0
    d = DEF_PREFIX.match(bare_src)
    body_src = bare_src[d.end():] if d else bare_src
    text = DEF_PREFIX.sub("", MARK.sub("", text), count=1).strip()
    text = re.sub(r"[ \t]{2,}", " ", text)

    # each mark at its place in the source without marks, and whether a
    # space stands before it there (Scriptor writes "afar. [^1] Its")
    marks, pieces, last = [], [], 0
    for m in MARK.finditer(body_src):
        piece = body_src[last:m.start()]
        lead = piece.endswith(" ") and m.group(0).startswith("[^")
        pieces.append(piece[:-1] if lead else piece)
        marks.append((len("".join(pieces)), m.group(0), lead))
        last = m.end()
    stripped = "".join(pieces) + body_src[last:]
    b_src, b_out = _boundaries(stripped), _boundaries(text)
    if len(b_src) != len(b_out):
        b_src, b_out = [0, len(stripped)], [0, len(text)]

    placed, floor = [], 0
    for pos, mark, lead in marks:
        if pos in b_src:                                 # at a sentence end, or at either end
            at = b_out[b_src.index(pos)]
        else:
            k = max(i for i, b in enumerate(b_src[:-1]) if b <= pos)
            share = (pos - b_src[k]) / max(1, b_src[k + 1] - b_src[k])
            at = _snap(text, round(b_out[k] + share * (b_out[k + 1] - b_out[k])), gap=mark.startswith("[p."))
        at = max(at, floor)
        floor = at
        placed.append((at, mark, lead))

    out, last = [], 0
    for at, mark, lead in placed:
        before = text[last:at]
        out.append(before)
        if mark.startswith("[p."):                     # a page mark stands apart by spaces
            left = "" if not "".join(out).strip() or "".join(out).endswith((" ", "\n")) else " "
            out.append(left + mark + ("" if at >= len(text) or text[at].isspace() else " "))
        else:
            out.append((" " if lead and before and not before.endswith(" ") else "") + mark)
        last = at
    out.append(text[last:])
    result = "".join(out).strip()
    if d:
        result = f"{d.group(1)} {result}"
    return _indent_like(src, result), len(marks) + (1 if d else 0)


def paste(project: Project, i: int, text: str) -> dict:
    _, seg = _segment(project, i)
    out, placed = restore_marks(seg["src"], text)
    return {"text": out, "placed": placed, "issues": issues(seg["src"], out)}


def _paragraph_call(project: Project, seg: dict, note: str, current: str, provider: str | None,
                    model: str | None):
    s = settings.load()
    task = dict(s["tasks"]["translation"])
    if provider:
        task["provider"] = provider
    if model:
        task["model"] = model
    if task["provider"] not in s["providers"]:
        raise ProjectError(f"unknown provider {task['provider']!r}")
    run_ = load_run(project)
    system = run_["briefing"] + RULES
    if note.strip():
        system += ("\nThe reader asks for a new translation of this one paragraph."
                   f"\nTheir remark, to be followed: {note.strip()}\n")
        if current.strip():
            system += f"\nThe earlier translation, for reference only (do not return it):\n{current.strip()}\n"
    return s, task, system


def estimate_paragraph(project: Project, i: int, note: str = "", current: str = "",
                       provider: str | None = None, model: str | None = None) -> dict:
    _, seg = _segment(project, i)
    if provider == "deepl":
        return {"provider": "deepl", "model": "DeepL", "chars": deepl.characters(seg["src"]),
                "tokens_in": 0, "tokens_out": 0, "cost_usd": None}
    s, task, system = _paragraph_call(project, seg, note, current, provider, model)
    tin = models.estimate_tokens(system + seg["src"])
    tout = round(models.estimate_tokens(seg["src"]) * 1.2)
    price = s["prices"].get(task["model"])
    return {"tokens_in": tin, "tokens_out": tout, "provider": task["provider"], "model": task["model"],
            "cost_usd": round((tin * price[0] + tout * price[1]) / 1e6, 5) if price else None}


def retranslate(project: Project, i: int, note: str = "", current: str = "",
                provider: str | None = None, model: str | None = None) -> dict:
    """One paragraph translated anew, with the person's remark and, if they
    choose, another model. The result is a proposal: it goes into the text
    only when the person takes it; the run keeps it as an alternative."""
    run_, seg = _segment(project, i)
    if provider == "deepl":
        return _by_deepl(project, run_, i, seg)
    s, task, system = _paragraph_call(project, seg, note, current, provider, model)
    reply = _send(task, s["providers"][task["provider"]], system, seg["src"])
    parts = [p.strip() for p in SPLIT.split(reply.text.strip()) if p.strip()]
    if not parts:
        raise ProjectError("the model gave back nothing")
    out, cleaned = clean(seg["src"], "\n\n".join(parts))
    out = DNT_TAG.sub("", out)
    found = issues(seg["src"], out) + content_issues(seg["src"], out, project.target_lang)
    _keep_alternative(project, run_, i, task["model"], note, out)
    project.log("paragraph_translated", n=i + 1, model=task["model"], tokens_in=reply.tokens_in,
                tokens_out=reply.tokens_out)
    return {"text": out, "issues": found, "cleaned": cleaned, "model": task["model"],
            "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out}


def _keep_alternative(project: Project, run_: dict, i: int, model: str, note: str, out: str) -> None:
    with project.lock:                       # a run may have saved meanwhile
        fresh = load_run(project)
        if fresh and fresh["preparation_sha"] == run_["preparation_sha"] and i < len(fresh["segments"]):
            fresh["segments"][i].setdefault("alternatives", []).append(
                {"at": now(), "model": model, "note": note.strip(), "out": out})
            _save_run(project, fresh)


def _neighbours(run_: dict, i: int) -> str:
    """The paragraphs before and after, as DeepL's context: read, not translated."""
    segs = run_["segments"]
    near = [segs[k]["src"] for k in (i - 1, i + 1) if 0 <= k < len(segs) and segs[k]["status"] != "kept"]
    return "\n\n".join(plain(x) for x in near)


def _by_deepl(project: Project, run_: dict, i: int, seg: dict) -> dict:
    """The paragraph through DeepL, with the decided names as its glossary. The
    marks come back as tags; where DeepL lost one, it is set by its place."""
    conf = settings.load()["providers"].get("deepl") or {}
    r = deepl.translate(conf, seg["src"], source_lang=project.data.get("source_lang", ""),
                        target_lang=project.data.get("target_lang", ""), names=_decided_names(project),
                        context=_neighbours(run_, i))
    out, cleaned = clean(seg["src"], r["text"])
    out = DNT_TAG.sub("", out)
    placed = 0
    if any(x["code"] in ("tr_notes", "tr_pages") for x in issues(seg["src"], out)):
        out, placed = restore_marks(seg["src"], out)
    _keep_alternative(project, run_, i, "DeepL", "", out)
    project.log("paragraph_translated", n=i + 1, model="DeepL", chars=r["chars"])
    return {"text": out, "issues": issues(seg["src"], out), "cleaned": cleaned, "model": "DeepL",
            "chars": r["chars"], "glossary": r["glossary"], "placed": placed,
            "tokens_in": 0, "tokens_out": 0}
