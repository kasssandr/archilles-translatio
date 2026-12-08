"""The way through the Archillator: the source text out, the translation back.

The Archillator translates in the browser, with nothing to install. It reads
the same source text as stage 4 and the same briefing, so a translation can be
made there and checked and set here:

* ``export`` gives the source text of stage 3, as the translation run reads
  it, and its briefing, named as ``scriptor translate-prep`` names its pair
  (``X.translate.md``, ``X.translate.briefing.txt``);
* ``take`` reads a translation the Archillator made of that source text into
  the run, paragraph by paragraph, with the same cleaning and the same checks
  as a run of stage 4, and makes it a version of the stage.
"""

from __future__ import annotations

import re

from translatio import preparation, production, translate
from translatio.project import Project, ProjectError

TOOL = "Archillator"
_FAILED = re.compile(r"^\[(?:ERROR|CONTENT FILTER)\b", re.M)


def _base(p: Project) -> str:
    surname = production._surname(p.data.get("author") or "")
    title = production._safe(p.data.get("title") or p.id)
    return f"{surname} - {title}" if surname else title


def export(p: Project) -> dict[str, str]:
    """The source text and its briefing as files for the Archillator."""
    text, n = translate._source_text(p)
    base = _base(p) + ".translate"
    return {"source_text_name": f"{base}.md", "source_text": text, "version": n,
            "briefing_name": f"{base}.briefing.txt", "briefing": preparation.briefing(p)}


def _models(header_value: str) -> str:
    """What the Archillator wrote into ``translated_with``, without its own
    name: the models."""
    parts = [s.strip() for s in header_value.split(",") if s.strip()]
    return ", ".join(s for s in parts if s.lower() != TOOL.lower())


def take(p: Project, text: str, name: str = "") -> dict:
    """A translation made in the Archillator, as a version of stage 4.

    It must be a translation of the source text the run reads: as many
    paragraphs, and the paragraphs that are only page marks where the
    source text has them. Then each paragraph goes through the run's
    cleaning and checks, as if a model of stage 4 had given it back."""
    text = text.replace("\r\n", "\n")
    run_ = translate.current_run(p)
    segs = run_["segments"]
    fields, _ = production._fields(text)
    _, pars = translate.split(text)
    if len(pars) != len(segs):
        failed = len(_FAILED.findall(text))
        raise ProjectError(
            f"the translation has {len(pars)} paragraphs, the source text {len(segs)}"
            + (f"; {failed} paragraphs the Archillator could not translate ([ERROR …]) "
               "must be translated there again first" if failed else ""))
    for i, (seg, par) in enumerate(zip(segs, pars)):
        if seg["status"] == "kept" and translate.PAGE.findall(seg["src"]) != translate.PAGE.findall(par):
            raise ProjectError(f"paragraph {i + 1} does not fit the source text: "
                               "the translation was made from another one")
    for seg, par in zip(segs, pars):
        if seg["status"] == "kept":
            continue
        out, notes = translate.clean(seg["src"], par)
        seg.update(out=out, status="done", issues=translate.issues(seg["src"], out), cleaned=notes)
        seg.pop("error", None)
    used = _models(production._value(fields, "translated_with"))
    run_.update(tool=TOOL, model=used or None, stopped=None, imported=name or True)
    translate._save_run(p, run_)
    p.log("translation_imported", tool=TOOL, file=name, model=used)
    v = translate.assemble(p, label=f"translation from the {TOOL}" + (f" ({name})" if name else ""),
                           author="archillator")
    return {"version": v, "paragraphs": len(segs),
            "issues": sum(bool(s["issues"]) for s in segs if s["status"] == "done")}
