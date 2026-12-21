"""DeepL as a second voice for one paragraph in the parallel view.

DeepL is no language model: it takes no briefing and no remark, and it is
not offered for a whole run. What it is good at is one paragraph, quickly,
in a different hand from the model's. So it is used only there.

The paragraph goes to DeepL as XML, so that it carries the marks back itself:

* note references and page marks become empty tags ``<x i="0"/>``, which
  DeepL keeps beside the words they belonged to;
* ``<dnt>`` passages are left untranslated (``ignore_tags``);
* ``*…*`` and ``**…**`` become ``<i>`` and ``<b>``, a line break ``<br/>``;
* a heading's ``#`` and a note definition's ``[^N]:`` are kept aside and put
  back in front.

The names and terms decided in stage 3 go along as a DeepL glossary, made for
the request and deleted after it. The neighbouring paragraphs go along as
``context``: DeepL reads them and does not translate or bill them.

A key that ends in ``:fx`` is a free key and goes to api-free.deepl.com.
"""

from __future__ import annotations

import html
import re

import httpx

from translatio import models

HEADING = re.compile(r"^(#{1,6}[ \t]+)")
DEF_PREFIX = re.compile(r"^\s*(\[\^\d+\]:)\s*")
# a note reference (translate.REF: also before a colon), or a page mark
MARK = re.compile(r"(?:(?<!^)|(?=\[\^\d+\](?!:)))\[\^\d+\]|\[p\. [^\]\n]+\](?:\{#[^}\n]*\})?", re.M)
BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.S)
ITALIC = re.compile(r"(?<![*\w])\*(?=\S)(.+?)(?<=\S)\*(?![*\w])", re.S)
X_TAG = re.compile(r"\s*<x i=\"(\d+)\"\s*/>")

# DeepL's target codes where the two letters are not enough.
TARGETS = {"en": "EN-GB", "pt": "PT-PT", "zh": "ZH-HANS"}


class DeepLError(models.ModelError):
    pass


def base_url(key: str) -> str:
    return "https://api-free.deepl.com" if key.endswith(":fx") else "https://api.deepl.com"


def target_code(lang: str) -> str:
    lang = (lang or "").strip().lower()
    if not lang:
        raise DeepLError("the project names no target language")
    return TARGETS.get(lang[:2], lang[:2].upper()) if "-" not in lang else lang.upper()


def source_code(lang: str) -> str | None:
    lang = (lang or "").strip().lower()
    return lang[:2].upper() if lang else None


def to_xml(src: str) -> tuple[str, dict]:
    """The paragraph as DeepL is to get it, and what is needed to undo it."""
    lead = ""
    if m := HEADING.match(src):
        lead, src = m.group(1), src[m.end():]
    elif m := DEF_PREFIX.match(src):
        lead, src = m.group(1) + " ", src[m.end():]
    marks = MARK.findall(src)
    n = 0

    def mark(_):
        nonlocal n
        n += 1
        return f"\x00{n - 1}\x00"

    text = MARK.sub(mark, src)
    text = html.escape(text, quote=False).replace("&lt;dnt&gt;", "<dnt>").replace("&lt;/dnt&gt;", "</dnt>")
    text = BOLD.sub(r"<b>\1</b>", text)
    text = ITALIC.sub(r"<i>\1</i>", text)
    text = re.sub(r"\x00(\d+)\x00", r'<x i="\1"/>', text).replace("\n", "<br/>")
    return text, {"lead": lead, "marks": marks}


def from_xml(xml: str, saved: dict) -> str:
    """DeepL's answer back into the master's form."""
    marks = saved["marks"]

    def mark(m):
        k = int(m.group(1))
        if k >= len(marks):
            return ""
        mk = marks[k]
        # a page mark stands apart by spaces; a note reference follows its word
        return (" " + mk + " ") if mk.startswith("[p.") else mk

    text = X_TAG.sub(mark, xml)
    text = re.sub(r"<br\s*/>", "\n", text)
    text = re.sub(r"</?b>", "**", text)
    text = re.sub(r"</?i>", "*", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" +\n|\n +", "\n", text).strip()
    return saved["lead"] + text


def _key(conf: dict) -> str:
    key = (conf.get("api_key") or "").strip()
    if not key:
        raise DeepLError("no DeepL API key set")
    return key


def _headers(key: str) -> dict:
    return {"Authorization": f"DeepL-Auth-Key {key}"}


def _glossary_entries(names: list[dict]) -> str:
    seen, lines = set(), []
    for n in names:
        for v in n.get("variants") or []:
            v, form = v.strip(), n["form"].strip()
            if not v or not form or v == form or v in seen or any(c in v + form for c in "\t\n\r"):
                continue
            seen.add(v)
            lines.append(f"{v}\t{form}")
    return "\n".join(lines)


def _make_glossary(key: str, src: str, tgt: str, entries: str) -> str | None:
    """A glossary for one request; None when DeepL will not take one for this pair."""
    try:
        data = models._post(f"{base_url(key)}/v2/glossaries", headers=_headers(key), retries=2,
                            payload={"name": "Translatio", "source_lang": src, "target_lang": tgt.split("-")[0],
                                     "entries": entries, "entries_format": "tsv"})
    except models.ModelError:
        return None
    return data.get("glossary_id")


def _drop_glossary(key: str, gid: str) -> None:
    try:
        httpx.delete(f"{base_url(key)}/v2/glossaries/{gid}", headers=_headers(key), timeout=30)
    except httpx.HTTPError:
        pass                    # a glossary left behind costs nothing; DeepL lists them


def translate(conf: dict, src: str, *, source_lang: str, target_lang: str, names: list[dict] = (),
              context: str = "") -> dict:
    """One paragraph through DeepL. Returns the text, the characters DeepL
    bills and whether a glossary went along."""
    key = _key(conf)
    tgt = target_code(target_lang)
    srcl = source_code(source_lang)
    xml, saved = to_xml(src)
    payload = {"text": [xml], "target_lang": tgt, "tag_handling": "xml", "ignore_tags": ["dnt"],
               "split_sentences": "nonewlines", "preserve_formatting": True, "show_billed_characters": True}
    if srcl:
        payload["source_lang"] = srcl
    if context.strip():
        payload["context"] = context.strip()
    gid = None
    entries = _glossary_entries(list(names)) if srcl else ""
    if entries:
        gid = _make_glossary(key, srcl, tgt, entries)
        if gid:
            payload["glossary_id"] = gid
    try:
        data = models._post(f"{base_url(key)}/v2/translate", headers=_headers(key), payload=payload, timeout=120)
    except models.QuotaError:
        raise
    except models.ModelError as e:
        if str(e).startswith("HTTP 456"):
            raise models.QuotaError("DeepL: the characters of this month are used up") from e
        if str(e).startswith("HTTP 403"):
            raise DeepLError("DeepL does not take this key") from e
        raise
    finally:
        if gid:
            _drop_glossary(key, gid)
    out = (data.get("translations") or [{}])[0]
    if not out.get("text"):
        raise DeepLError(f"no answer: {str(data)[:300]}")
    return {"text": from_xml(out["text"], saved), "chars": out.get("billed_characters", len(xml)),
            "glossary": bool(gid)}


def characters(src: str) -> int:
    """What a request costs of the monthly character allowance, about."""
    return len(to_xml(src)[0])
