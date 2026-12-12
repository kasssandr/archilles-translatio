"""A project that does not translate, a bundle read in with its pagination and
PDF, and texts handed in from the terminal."""

import json

from conftest import make_pdf, wait


def _bundle(client, env):
    """A Scriptor bundle as it lies on disk: the master of a PDF, its
    pagination sidecar beside it, and the PDF."""
    pdf = make_pdf(env / "sample.pdf")
    r = client.post("/api/projects", files={"file": ("Sample Article.pdf", pdf.read_bytes(), "application/pdf")},
                    data={"meta": json.dumps({"source_lang": "en", "target_lang": "en"})})
    pid = r.json()["id"]
    assert wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])["status"] == "done"
    from translatio import settings
    folder = settings.root() / pid / "master"
    out = env / "bundle"
    out.mkdir()
    (out / "Sample Article.md").write_text((folder / "current.md").read_text(encoding="utf-8"), encoding="utf-8")
    (out / "Sample Article.md.pagination.json").write_bytes((folder / "pagination.json").read_bytes())
    (out / "Sample Article.pdf").write_bytes(pdf.read_bytes())
    return out


def test_same_language_is_no_translation(env):
    from translatio import settings
    from translatio.project import Project
    p = Project.create(settings.root(), "a.md", b"# A\n\nText.\n", meta={"source_lang": "de", "target_lang": "de"})
    assert not p.translates and p.target_lang == "de"
    assert p.next_stage("master") == "production" and p.next_stage("preparation") == "production"
    p.update_meta({"target_lang": ""})
    assert not p.translates and p.target_lang == "de"
    p.update_meta({"target_lang": "en"})
    assert p.translates and p.next_stage("master") == "preparation"


def test_a_bundle_goes_from_master_to_production(client, env):
    import pymupdf
    b = _bundle(client, env)
    r = client.post("/api/projects", files=[
        ("file", ("Sample Article.md", (b / "Sample Article.md").read_bytes(), "text/markdown")),
        ("extras", ("Sample Article.md.pagination.json", (b / "Sample Article.md.pagination.json").read_bytes(), "application/json")),
        ("extras", ("Sample Article.pdf", (b / "Sample Article.pdf").read_bytes(), "application/pdf"))],
        data={"meta": json.dumps({"source_lang": "en"})})
    assert r.status_code == 200, r.text
    p = r.json()
    pid = p["id"]
    assert p["translates"] is False and p["pages_pdf"] == "Sample Article.pdf" and p["pagination"]
    assert p["next"]["master"] == "production"
    # The pages are shown from the bundle's PDF.
    assert client.get(f"/api/projects/{pid}/pages").json()["count"] == 3

    assert wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])["status"] == "done"
    client.post(f"/api/projects/{pid}/stages/intake/close", json={"next": "master"})
    # Without a next stage named, the project's own way is taken.
    s = client.post(f"/api/projects/{pid}/stages/master/close", json={}).json()["stages"]
    assert s["master"]["status"] == "done" and s["production"]["status"] == "open"
    assert s["preparation"]["status"] == "todo" and s["translation"]["status"] == "todo"

    st = client.get(f"/api/projects/{pid}/production?lang=de").json()
    assert st["ready"] and st["stage"] == "master" and st["has_pages"] and st["translates"] is False
    st = client.put(f"/api/projects/{pid}/production/order?lang=de", json={
        "settings": ["reflow", "page_for_page"], "files": ["md", "pdf"]}).json()
    # Set from the master, the Markdown is the master: it is not made twice.
    assert [i["name"] for i in st["plan"]] == [
        "Sample Article.md", "Sample Article (seitengetreu).pdf", "Sample Article (Neuumbruch).pdf"]
    job = wait(client, client.post(f"/api/projects/{pid}/production/run", json={"lang": "de"}).json()["id"])
    assert job["status"] == "done" and job["result"]["failed"] == [], job
    st = client.get(f"/api/projects/{pid}/production?lang=de").json()
    assert all(m["current"] and m["stage"] == "master" for m in st["made"])

    out = env / "projects" / "Output"
    md = (out / "Sample Article.md").read_text(encoding="utf-8")
    assert 'language: "en"' in md and "translated_with" not in md
    colophon = pymupdf.open(out / "Sample Article (Neuumbruch).pdf")[1].get_text()
    assert "Original: " in colophon and "Translated" not in colophon
    # An essay is set plain, and the colophon names its face.
    assert "Noto Serif" in " ".join(colophon.split())


def test_a_bundle_file_given_later(client, env):
    b = _bundle(client, env)
    r = client.post("/api/projects", files={"file": ("Sample Article.md", (b / "Sample Article.md").read_bytes(), "text/markdown")})
    pid = r.json()["id"]
    assert r.json()["pages_pdf"] is None and not r.json()["pagination"]
    r = client.post(f"/api/projects/{pid}/attach", files={"file": ("x.pdf", (b / "Sample Article.pdf").read_bytes(), "application/pdf")})
    assert r.json()["attached"] == "pdf" and r.json()["pages_pdf"] == "x.pdf"
    bad = client.post(f"/api/projects/{pid}/attach", files={"file": ("x.txt", b"no", "text/plain")})
    assert bad.status_code == 400


def test_the_source_text_is_set_without_its_protection(env):
    from translatio import production, settings
    from translatio.project import Project
    p = Project.create(settings.root(), "a.md", b"x", meta={"source_lang": "de"})
    p.close_stage("intake", "master")
    p.add_version("master", "# Titel\n\nEr sprach <dnt>arma virumque cano</dnt>.\n", author="t")
    p.close_stage("master", "preparation")
    assert production.text_stage(p) == "master"
    p.add_version("preparation", "# Titel\n\nEr sprach <dnt>arma virumque cano</dnt>"
                                 " <dnt>[Transl.: Waffen und den Mann besinge ich]</dnt>.\n", author="t")
    p.close_stage("preparation")
    stage, n, text = production.taken_text(p)
    assert stage == "preparation" and n == 1 and "<dnt>" not in text
    assert production.enrichments(text) == 1


def test_terminal_new_and_put(env, capsys):
    from translatio import cli, production
    b = _bundle_files(env)
    assert cli.main(["new", str(b / "Aufsatz.md"), "--from", "de", "--to", "en", "--read"]) == 0
    out = capsys.readouterr().out
    pid = _id_from(out)
    from translatio import settings
    from translatio.project import Project
    p = Project(settings.root() / pid)
    assert (p.dir / "master" / "pagination.json").is_file()       # the sidecar beside it came along
    assert p.stage("master")["status"] == "open" and p.latest("master") == 1

    tr = env / "translation.md"
    tr.write_text("# Essay\n\nText.\n", encoding="utf-8")
    assert cli.main(["put", pid[:12], "translation", str(tr), "--close",
                     "--tool", "Claude Code", "--models", "claude-opus-5-5"]) == 0
    p = Project(p.dir)
    assert p.stage("translation")["status"] == "done" and p.stage("production")["status"] == "open"
    assert production.tool(p) == "Claude Code" and production.models(p, "") == ["claude-opus-5-5"]
    assert production.taken_text(p)[0] == "translation"


def _bundle_files(env):
    d = env / "b"
    d.mkdir()
    (d / "Aufsatz.md").write_text("# Aufsatz\n\n[p. 1]\n\nText.\n", encoding="utf-8")
    (d / "Aufsatz.md.pagination.json").write_text(json.dumps({"pages": []}), encoding="utf-8")
    return d


def _id_from(out: str) -> str:
    return next(line.strip() for line in out.splitlines() if line and not line.startswith(" "))


def test_a_translation_handed_in_without_its_tool_claims_none(env):
    from translatio import production, settings
    from translatio.project import Project
    p = Project.create(settings.root(), "a.md", b"x", meta={"source_lang": "it", "target_lang": "de"})
    p.add_version("master", "# Titolo\n\nTesto.\n", author="t")
    p.add_version("translation", "# Titel\n\nText.\n", author="terminal", label="handed in")
    p.add_version("translation", "# Titel\n\nDer Text.\n", author="human")
    assert production.tool(p) == "" and production.models(p, "") == []
    header = production.prepared(p, production.taken_text(p)[2], "")
    assert "translated_with" not in header and 'original_language: "it"' in header


def test_the_order_chooses_design_font_and_paper(env, monkeypatch):
    from pathlib import Path

    from translatio import production, settings
    from translatio.project import Project
    p = Project.create(settings.root(), "a.md", b"x", meta={"source_lang": "de"})
    p.close_stage("intake", "master")
    essay = "# Titel\n\nText.\n"
    book = "# Eins\n\nText.\n\n# Zwei\n\nText.\n"
    p.add_version("master", essay, author="t")
    p.close_stage("master")
    o = production.save_order(p, {"design": "baroque", "font": "auto", "paper": "a4", "settings": ["reflow", "tablet"]})
    assert o["design"] == "auto" and o["paper"] == "a4"
    assert production.is_essay(essay) and not production.is_essay(book)
    assert production.design(o, essay) == "plain" and production.design(o, book) == "ornamented"
    settings.save({"design": {"essay": "ornamented"}})
    assert production.design(o, essay) == "ornamented" and production.design(o, book) == "ornamented"
    assert production.design(dict(o, design="plain"), book) == "plain"

    names = [i["name"] for i in production.plan(p, o, "de")]
    assert names == ["Titel (Neuumbruch, A4-Arbeitsexemplar).pdf"]       # no pages: no tablet
    src = env / "s.md"
    src.write_text(essay, encoding="utf-8")
    item = {"kind": "pdf", "text": "reading", "setting": "reflow"}
    cmd = production._command(item, src, Path("x.pdf"), p, dict(o, font="gentium"))
    assert cmd[cmd.index("--design") + 1] == "ornamented" and cmd[cmd.index("--font") + 1] == "gentium"
    assert cmd[cmd.index("--paper") + 1] == "a4"
    cmd = production._command(dict(item, setting="tablet"), src, Path("x.pdf"), p, o)
    assert "--paper" not in cmd and "--font" not in cmd
