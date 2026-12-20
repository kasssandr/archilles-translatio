"""`translatio --root` is for one run: it wins over the stored root and is never stored."""

import json
import os

from translatio import cli, settings


def _stored_root():
    return json.loads(settings._path().read_text(encoding="utf-8"))["root"]


def test_root_for_one_run_is_not_stored(env, monkeypatch):
    stored = _stored_root()
    other = env / "elsewhere"
    monkeypatch.setenv(settings.ROOT_ENV, "")      # undone after the test
    cli.main(["--root", str(other), "list"])
    assert os.environ[settings.ROOT_ENV] == os.path.abspath(other)
    assert settings.root() == other
    assert settings.load()["output_dir"] == str(other / "Output")
    assert _stored_root() == stored


def test_settings_page_sending_the_run_root_back_keeps_the_stored_one(env, monkeypatch):
    stored = _stored_root()
    other = str(env / "elsewhere")
    monkeypatch.setenv(settings.ROOT_ENV, other)
    settings.save({"root": other, "ui_lang": "de"})
    assert _stored_root() == stored
    assert settings.load()["ui_lang"] == "de"
    # A root changed on the page while the run root is in force is stored.
    settings.save({"root": str(env / "chosen")})
    assert _stored_root() == str(env / "chosen")
