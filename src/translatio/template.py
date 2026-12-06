"""Stage 3, the template: the master made ready for translation.

Scriptor's translation profile protects what a translator must leave alone
(titles, references, URLs) with <dnt>…</dnt>. Here two things are added, both
proposed by a model and decided by the person:

* passages in a third language -- neither the source's nor the target's:
  Greek, Latin, Hebrew … -- stay as they stand and may get a translation into
  the target language beside them, ``[Übers.: …]``. Decided on three levels:
  all of them, per language, per passage.
* the names whose usual form in the target language differs from the text's
  (Johanan b. Zakkai -> Jochanan ben Sakkai). The confirmed list goes into the
  briefing the translating model reads.

The decisions live in ``template/plan.json``; applying them writes a new
version of the template. Applying is repeatable: a passage already protected
is found again, and its translation replaced or taken away.
"""

from __future__ import annotations

import json
import re
import uuid

from translatio import models, settings
from translatio.jobs import Job
from translatio.project import Project, ProjectError, now

STAGE = "template"

# The word that introduces a translation, in the target language.
LABELS = {"de": "Übers.", "en": "Transl.", "fr": "Trad.", "it": "Trad.", "es": "Trad.", "pt": "Trad.",
          "nl": "Vert.", "pl": "Tłum.", "cs": "Překl.", "ru": "Пер.", "he": "תרגום"}

DNT = re.compile(r"<dnt>(.*?)</dnt>", re.S)
_CHUNK = 14000


def label_for(lang: str) -> str:
    return LABELS.get((lang or "").lower()[:2], "Transl.")


# ----- the plan ---------------------------------------------------------------

def _plan_path(project: Project):
    d = project.dir / STAGE
    d.mkdir(exist_ok=True)
    return d / "plan.json"


def load_plan(project: Project) -> dict:
    p = _plan_path(project)
    plan = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    plan.setdefault("third", {"all": True, "langs": {}})
    plan.setdefault("passages", [])
    plan.setdefault("names", [])
    plan.setdefault("extra", "")
    plan.setdefault("scanned", None)
    return plan


def save_plan(project: Project, plan: dict) -> dict:
    keep = {k: plan[k] for k in ("third", "passages", "names", "extra", "scanned") if k in plan}
    merged = {**load_plan(project), **keep}
    with project.lock:
        _plan_path(project).write_text(json.dumps(merged, indent=1, ensure_ascii=False), encoding="utf-8")
    return merged


def wanted(plan: dict, passage: dict) -> bool:
    """Is this passage to be translated? The passage's own exception first,
    then its language, then the setting for all."""
    if passage.get("override") is not None:
        return bool(passage["override"])
    langs = plan["third"].get("langs", {})
    if passage.get("lang") in langs:
        return bool(langs[passage["lang"]])
    return bool(plan["third"].get("all", True))


# ----- making the template ----------------------------------------------------

def prepare(project: Project) -> int:
    """The template's first version: Scriptor's translation profile of the
    master as it was closed."""
    from scriptor.reflow.translation import prepare_translation

    st = project.stage("master")
    n = st.get("closed_version") or project.latest("master")
    if n is None:
        raise ProjectError("the master has no version yet")
    text = prepare_translation(project.read_version("master", n))
    if not text.endswith("\n"):
        text += "\n"
    v = project.add_version(STAGE, text, author="scriptor", label=f"translate-prep of master v{n:03d}",
                            master=n)
    if project.stage(STAGE)["status"] == "todo":
        project.open_stage(STAGE)
    return v


def master_moved(project: Project) -> bool:
    """The master was closed again after the template was made from it."""
    vs = project.versions(STAGE)
    made_from = next((v.get("master") for v in vs if v.get("master")), None)
    closed = project.stage("master").get("closed_version")
    return bool(made_from and closed and closed != made_from)


# ----- the model's search -----------------------------------------------------

SCAN = """You prepare a scholarly text for translation from {src} into {tgt}.

Find two things in the text you are given.

1. PASSAGES in a third language: neither {src} nor {tgt}. Quotations, phrases and
   sentences in Ancient Greek, Latin, Hebrew, Aramaic, Syriac, Arabic, Akkadian,
   Avestan, Sanskrit, Middle Persian, or any other language, also when transliterated.
   Leave out: titles of books and articles, bibliographic references, names, single
   words the text itself explains, and the Latin of ordinary scholarly prose (et al.,
   inter alia, i.e., e.g., cf., passim, sic, ibid., vice versa, a fortiori). Text inside
   <dnt>…</dnt> is a protected title or reference: leave it out too.
   For each passage give
   - "quote": the passage exactly as it stands in the text, character for character,
   - "lang": its ISO 639 code (grc = Ancient Greek, la = Latin, he = Hebrew,
     arc = Aramaic, syc = Syriac, ar = Arabic, akk = Akkadian, ae = Avestan, sa = Sanskrit,
     pal = Middle Persian; another code where none of these fits),
   - "translation": a faithful translation into {tgt}, plain text.

2. NAMES of persons, places, peoples, gods and ancient works whose usual form in {tgt}
   differs from the form in the text. Give "name" exactly as in the text, "form" as
   scholars writing in {tgt} usually spell it, and "kind" (person, place, people, god,
   work, other). Only names whose form in {tgt} is different. Once per name.
   Persons: historical figures, not modern scholars or the authors the text cites.
   Works: only ancient and medieval works (Bible books, classical, rabbinic, patristic,
   medieval texts); a modern book or article keeps its title and is no name here.

Answer with JSON only:
{{"passages": [{{"quote": "...", "lang": "...", "translation": "..."}}],
 "names": [{{"name": "...", "form": "...", "kind": "..."}}]}}
"""


def _chunks(text: str) -> list[str]:
    body = re.sub(r"^---\n.*?\n---\n", "", text, count=1, flags=re.S)
    out, cur = [], ""
    for par in body.split("\n\n"):
        if cur and len(cur) + len(par) > _CHUNK:
            out.append(cur)
            cur = ""
        cur += par + "\n\n"
    if cur.strip():
        out.append(cur)
    return out


def _lang_name(code: str) -> str:
    return {"de": "German", "en": "English", "fr": "French", "it": "Italian", "es": "Spanish",
            "nl": "Dutch", "pt": "Portuguese", "pl": "Polish", "ru": "Russian", "he": "Hebrew",
            "la": "Latin", "grc": "Ancient Greek"}.get((code or "").lower(), code or "the source language")


def estimate(project: Project) -> dict:
    s = settings.load()
    task = s["tasks"]["questions"]
    chunks = _chunks(project.working_text(STAGE))
    tin = sum(models.estimate_tokens(SCAN + c) for c in chunks)
    tout = max(200, tin // 8)
    price = s["prices"].get(task["model"])
    cost = round((tin * price[0] + tout * price[1]) / 1e6, 4) if price else None
    return {"chunks": len(chunks), "tokens_in": tin, "tokens_out": tout, "cost_usd": cost,
            "provider": task["provider"], "model": task["model"]}


def _parse(reply: str) -> dict:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply.strip())
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.S)
        return json.loads(m.group(0)) if m else {}


def _locate(text: str, quote: str) -> tuple[int, int] | None:
    """Where the quote stands; tolerant of how the model spaced it."""
    if not quote:
        return None
    i = text.find(quote)
    if i >= 0:
        return i, i + len(quote)
    words = quote.split()
    if not words:
        return None
    m = re.search(r"\s+".join(re.escape(w) for w in words), text)
    return (m.start(), m.end()) if m else None


def scan(project: Project, job: Job) -> dict:
    s = settings.load()
    task = s["tasks"]["questions"]
    conf = s["providers"][task["provider"]]
    text = project.working_text(STAGE)
    src = _lang_name(project.data.get("source_lang"))
    tgt = _lang_name(project.data.get("target_lang"))
    system = SCAN.format(src=src, tgt=tgt)
    plan = load_plan(project)
    known_q = {p["quote"] for p in plan["passages"]}
    known_n = {n["name"] for n in plan["names"]}
    found_p = found_n = 0
    failures, tin, tout = [], 0, 0
    chunks = _chunks(text)
    for i, chunk in enumerate(chunks, 1):
        job.check()
        job.emit("chunk", n=i, of=len(chunks))
        try:
            reply = models.complete(task["provider"], conf, task["model"], system,
                                    [{"text": chunk}], json_out=True)
            tin, tout = tin + reply.tokens_in, tout + reply.tokens_out
            out = _parse(reply.text)
        except (models.ModelError, json.JSONDecodeError, ValueError) as e:
            failures.append({"chunk": i, "reason": str(e)[:300]})
            job.emit("chunk_failed", n=i, reason=str(e)[:200])
            continue
        for p in out.get("passages") or []:
            q = str(p.get("quote", "")).strip()
            if not q or q in known_q or not _locate(text, q):
                continue
            known_q.add(q)
            found_p += 1
            plan["passages"].append({"id": uuid.uuid4().hex[:8], "quote": q,
                                     "lang": str(p.get("lang", "")).strip().lower() or "und",
                                     "translation": str(p.get("translation", "")).strip(),
                                     "override": None})
        for n in out.get("names") or []:
            name, form = str(n.get("name", "")).strip(), str(n.get("form", "")).strip()
            if not name or not form or name == form or name in known_n:
                continue
            known_n.add(name)
            found_n += 1
            plan["names"].append({"id": uuid.uuid4().hex[:8], "name": name, "form": form,
                                  "kind": str(n.get("kind", "")).strip(), "keep": True})
    # Passages in reading order.
    plan["passages"].sort(key=lambda p: (_locate(text, p["quote"]) or (len(text), 0))[0])
    plan["scanned"] = {"at": now(), "provider": task["provider"], "model": task["model"],
                       "tokens_in": tin, "tokens_out": tout, "failures": failures}
    save_plan(project, plan)
    project.log("template_scan", passages=found_p, names=found_n, failures=len(failures),
                tokens_in=tin, tokens_out=tout)
    return {"passages": found_p, "names": found_n, "failures": failures}


# ----- applying the decisions -------------------------------------------------

def _protected(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in DNT.finditer(text)]


def apply(project: Project) -> dict:
    """Protect every passage and put the wanted translations beside them, in a
    new version of the template. Repeatable."""
    plan = load_plan(project)
    lab = label_for(project.data.get("target_lang", ""))
    text = project.working_text(STAGE)
    done = missing = 0
    for p in plan["passages"]:
        q = p["quote"]
        trans = f" <dnt>[{lab}: {p['translation']}]</dnt>" if wanted(plan, p) and p.get("translation") else ""
        wrapped = f"<dnt>{q}</dnt>"
        # Already protected by an earlier round: replace what follows it.
        old = re.compile(re.escape(wrapped) + r"(?: <dnt>\[[^\]\n]*?: [^\n]*?\]</dnt>)?")
        m = old.search(text)
        if m:
            text = text[:m.start()] + wrapped + trans + text[m.end():]
            done += 1
            continue
        at = _locate(text, q)
        if not at:
            missing += 1
            continue
        s, e = at
        inside = next(((a, b) for a, b in _protected(text) if a <= s and e <= b), None)
        if inside:
            # Within a protected title or reference already: the translation
            # goes behind the protected span.
            text = text[:inside[1]] + trans + text[inside[1]:]
        else:
            text = text[:s] + f"<dnt>{text[s:e]}</dnt>" + trans + text[e:]
        done += 1
    write_briefing(project, plan)
    if text == project.working_text(STAGE):
        return {"version": None, "applied": done, "missing": missing}
    project.commit_working(STAGE, label="before applying")
    v = project.add_version(STAGE, text, author="translatio", label="passages applied")
    return {"version": v, "applied": done, "missing": missing}


# ----- the briefing -------------------------------------------------------------

def briefing(project: Project, plan: dict | None = None) -> str:
    from scriptor.reflow.translation import BRIEFING

    plan = plan or load_plan(project)
    tgt = _lang_name(project.data.get("target_lang"))
    src = _lang_name(project.data.get("source_lang"))
    lab = label_for(project.data.get("target_lang", ""))
    parts = [BRIEFING.rstrip(), "",
             f"Source language: {src}. Target language: {tgt}.",
             "",
             f"6. A passage in a third language is protected with <dnt> and may be followed by",
             f"   its translation in square brackets, [{lab}: …], protected as well. Keep both",
             "   exactly where they stand; do not translate the passage a second time."]
    names = [n for n in plan["names"] if n.get("keep", True) and n.get("form")]
    if names:
        parts += ["", f"7. In the running text and the notes' prose, write these names in the form",
                  f"   usual in {tgt}. Never change a name inside a bibliographic reference or",
                  "   inside <dnt>…</dnt>; there it stays as printed:"]
        parts += [f"   {n['name']} -> {n['form']}" for n in names]
    if plan.get("extra", "").strip():
        parts += ["", "Further instructions:", plan["extra"].strip()]
    return "\n".join(parts) + "\n"


def write_briefing(project: Project, plan: dict | None = None) -> str:
    text = briefing(project, plan)
    (project.dir / STAGE).mkdir(exist_ok=True)
    (project.dir / STAGE / "briefing.md").write_text(text, encoding="utf-8", newline="\n")
    return text
