"""Where Translatio keeps its settings, its cache and, by default, its projects."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP = "Translatio"


def config_dir() -> Path:
    if env := os.environ.get("TRANSLATIO_CONFIG_DIR"):
        return Path(env)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP.lower()


def cache_dir() -> Path:
    if env := os.environ.get("TRANSLATIO_CACHE_DIR"):
        return Path(env)
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP / "Cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / APP
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / APP.lower()


def default_root() -> Path:
    return Path.home() / "Documents" / APP
