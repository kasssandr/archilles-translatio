"""User settings: project root, output folder, Calibre library, interface, model providers and the model per task.

Kept in one JSON file in the user's config directory, never inside a project,
so a project folder can be passed on without its owner's keys.
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

from translatio import paths

TASKS = ("correction", "translation", "questions")

DEFAULTS: dict = {
    "root": "",
    # Where stage 5 puts the files it makes; empty is "Output" in the root.
    "output_dir": "",
    # A Calibre library (the folder with metadata.db). With it a new project
    # looks up which Calibre title its file is; empty leaves Calibre out.
    "calibre_library": "",
    "ui_lang": "en",
    "theme": "system",
    "providers": {
        "gemini": {"api_key": ""},
        "anthropic": {"api_key": ""},
        "openai": {"api_key": "", "base_url": "https://api.openai.com/v1"},
        # Not a model: only for one paragraph anew in the parallel view.
        "deepl": {"api_key": ""},
    },
    "tasks": {
        "correction": {"provider": "gemini", "model": "gemini-3.8-flash"},
        "translation": {"provider": "gemini", "model": "gemini-3.8-flash"},
        "questions": {"provider": "gemini", "model": "gemini-3.8-flash"},
    },
    # USD per million tokens [input, output], entered by the user; without a
    # price the estimate shows tokens only.
    "prices": {},
    # The design production sets a PDF in where its order leaves it to the
    # text: an essay (one chapter at most) and a book (docs/GLOSSARY.md).
    "design": {"essay": "plain", "book": "ornamented"},
    # Claude's help (assist.py): Claude Code on this machine, under the
    # person's own login. ``command`` empty is "claude" as found on the PATH;
    # ``permission_mode`` is Claude Code's own (auto, acceptEdits,
    # bypassPermissions); ``model`` empty is Claude Code's choice.
    "assist": {"command": "", "permission_mode": "auto", "model": "", "max_budget_usd": 5},
}

_lock = threading.Lock()


def _path() -> Path:
    return paths.config_dir() / "settings.json"


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _stored() -> dict:
    p = _path()
    data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return _merge(DEFAULTS, data)


def _filled(s: dict) -> dict:
    """The settings with the folders a setting leaves empty: derived anew on
    every load and never stored, so that the output folder follows the root."""
    s = copy.deepcopy(s)
    if not s["root"]:
        s["root"] = str(paths.default_root())
    if not s["output_dir"]:
        s["output_dir"] = str(Path(s["root"]) / "Output")
    return s


def load() -> dict:
    return _filled(_stored())


def save(new: dict) -> dict:
    with _lock:
        s = _merge(_stored(), new)
        if s.get("output_dir") and s["output_dir"] == _filled({**s, "output_dir": ""})["output_dir"]:
            s["output_dir"] = ""            # the default, kept as such
        if "prices" in new:                 # a price list is replaced, not merged
            s["prices"] = dict(new["prices"])
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return _filled(s)


def public(s: dict) -> dict:
    """Settings as the interface may see them: keys reduced to whether they are set."""
    out = copy.deepcopy(s)
    for prov in out["providers"].values():
        key = prov.pop("api_key", "")
        prov["has_key"] = bool(key)
    return out


def root() -> Path:
    r = Path(load()["root"])
    r.mkdir(parents=True, exist_ok=True)
    return r


def output_dir() -> Path:
    d = Path(load()["output_dir"]).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def calibre_library() -> Path | None:
    """The Calibre library a project may name its title in, if one is set and there."""
    value = (load().get("calibre_library") or "").strip()
    if not value:
        return None
    path = Path(value).expanduser()
    return path if (path / "metadata.db").is_file() else None
