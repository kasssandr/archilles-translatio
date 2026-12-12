"""The two notes beside the text: the colophon note an order adds to every
file it makes, and the work note on the state of a project, which stands in
no edition."""

import json

from conftest import make_pdf, wait

NOTE = ("Beside the translation, an older verse translation is given for some passages.\n"
        "Translator: Alfred von Reumont\n"
        "Title: *Des Claudius Rutilius Namatianus Heimkehr* (Berlin 1872)")


def _master_project(client, env):
    pdf = make_pdf(env / "sample.pdf")
    r = client.post("/api/projects", files={"file": ("Sample Article.pdf", pdf.read_bytes(), "application/pdf")},
                    data={"meta": json.dumps({"source_lang": "en"})})
    pid = r.json()["id"]
    assert wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])["status"] == "done"
    client.post(f"/api/projects/{pid}/stages/intake/close", json={"next": "master"})
    client.post(f"/api/projects/{pid}/stages/master/close", json={})
    return pid


def test_the_work_note_is_kept_with_its_date_and_shown_in_the_list(client, env):
    pid = client.post("/api/projects", files={"file": ("a.md", b"# A\n\nText.\n", "text/markdown")}).json()["id"]
    p = client.patch(f"/api/projects/{pid}", json={"work_note": "  Notes 12-14 are missing.\r\nCheck p. 7.\n"}).json()
    assert p["work_note"] == "Notes 12-14 are missing.\nCheck p. 7." and p["work_note_changed"]
    assert client.get("/api/projects").json()[0]["work_note"].startswith("Notes 12-14")
    # Other fields leave it alone; emptied, it has no date.
    assert client.patch(f"/api/projects/{pid}", json={"year": "1915"}).json()["work_note"].startswith("Notes")
    p = client.patch(f"/api/projects/{pid}", json={"work_note": ""}).json()
    assert p["work_note"] == "" and p["work_note_changed"] is None


def test_the_work_note_from_the_terminal(client, env, capsys):
    from translatio import cli
    pid = client.post("/api/projects", files={"file": ("a.md", b"# A\n\nText.\n", "text/markdown")}).json()["id"]
    cli.main(["note", pid, "Waiting for the second volume."])
    assert client.get(f"/api/projects/{pid}").json()["work_note"] == "Waiting for the second volume."
    cli.main(["list"])
    assert "note: Waiting for the second volume." in capsys.readouterr().out
    cli.main(["note", pid, "--clear"])
    assert client.get(f"/api/projects/{pid}").json()["work_note"] == ""


def test_the_colophon_note_stands_in_every_file_the_order_makes(client, env):
    import pymupdf
    pid = _master_project(client, env)
    st = client.put(f"/api/projects/{pid}/production/order", json={
        "files": ["pdf", "docx"], "colophon_note": NOTE + "\r\n\n"}).json()
    assert st["order"]["colophon_note"] == NOTE
    job = wait(client, client.post(f"/api/projects/{pid}/production/run", json={"lang": "en"}).json()["id"])
    assert job["status"] == "done" and job["result"]["failed"] == [], job
    out = env / "projects" / "Output"
    colophon = " ".join(pymupdf.open(out / "Sample Article (reflow).pdf")[1].get_text().split())
    assert colophon.index("Original: ") < colophon.index("Translator: Alfred von Reumont") < colophon.index("Set anew")
    import zipfile
    doc = zipfile.ZipFile(out / "Sample Article.docx").read("word/document.xml").decode("utf-8")
    assert "Translator: Alfred von Reumont" in doc
    # The Markdown and the project's own files do not carry it.
    from translatio import settings
    assert NOTE not in (settings.root() / pid / "master" / "current.md").read_text(encoding="utf-8")
