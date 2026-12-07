"""User settings: project root, Calibre library, interface, model providers and the model per task.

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
    # A Calibre library (the folder with metadata.db). With it a new project
    # looks up which Calibre title its file is; empty leaves Calibre out.
    "calibre_library": "",
    "ui_lang": "en",
    "theme": "system",
    "providers": {
        "gemini": {"api_key": ""},
        "anthropic": {"api_key": ""},
        "openai": {"api_key": "", "base_url": "https://api.openai.com/v1"},
    },
    "tasks": {
        "correction": {"provider": "gemini", "model": "gemini-3.8-flash"},
        "translation": {"provider": "gemini", "model": "gemini-3.8-flash"},
        "questions": {"provider": "gemini", "model": "gemini-3.8-flash"},
    },
    # USD per million tokens [input, output], entered by the user; without a
    # price the estimate shows tokens only.
    "prices": {},
}

_lock = threading.Lock()


def _path() -> Path:
    return paths.config_dir() / "settings.json"


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load() -> dict:
    p = _path()
    data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    s = _merge(DEFAULTS, data)
    if not s["root"]:
        s["root"] = str(paths.default_root())
    return s


def save(new: dict) -> dict:
    with _lock:
        s = _merge(load(), new)
        if "prices" in new:                 # a price list is replaced, not merged
            s["prices"] = dict(new["prices"])
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return s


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


def calibre_library() -> Path | None:
    """The Calibre library a project may name its title in, if one is set and there."""
    value = (load().get("calibre_library") or "").strip()
    if not value:
        return None
    path = Path(value).expanduser()
    return path if (path / "metadata.db").is_file() else None
