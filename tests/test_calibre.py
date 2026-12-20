"""A project finds its Calibre title by the file name; the library is only read."""

import sqlite3

import pytest

from conftest import make_pdf


def _library(path):
    path.mkdir()
    con = sqlite3.connect(path / "metadata.db")
    con.executescript("""
        CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INTEGER, author INTEGER);
        CREATE TABLE data (id INTEGER PRIMARY KEY, book INTEGER, format TEXT, name TEXT);
        INSERT INTO books VALUES (7, 'Kingship in the Frankish Realm'), (8, 'Twin A'), (9, 'Twin B');
        INSERT INTO authors VALUES (1, 'Ann Author'), (2, 'Bea Second');
        INSERT INTO books_authors_link VALUES (1, 7, 1), (2, 7, 2), (3, 8, 1), (4, 9, 1);
        INSERT INTO data VALUES (1, 7, 'PDF', 'Kingship in the Frankish - Ann Author'),
                                (2, 8, 'PDF', 'Twin - Ann Author'), (3, 9, 'PDF', 'Twin - Ann Author'),
                                (4, 9, 'EPUB', 'Kingship in the Frankish - Ann Author');
    """)
    con.commit()
    con.close()
    return path


@pytest.fixture()
def library(env):
    from translatio import settings
    lib = _library(env / "calibre")
    settings.save({"calibre_library": str(lib)})
    return lib


def _upload(client, env, filename):
    pdf = make_pdf(env / "sample.pdf")
    r = client.post("/api/projects", files={"file": (filename, pdf.read_bytes(), "application/pdf")},
                    data={"meta": "{}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_one_title_by_name_and_format_is_taken_with_its_metadata(client, env, library):
    p = _upload(client, env, "Kingship in the Frankish - Ann Author.pdf")
    assert p["original"]["calibre_id"] == 7                 # the EPUB of 9 has the name, not the format
    assert p["title"] == "Kingship in the Frankish Realm"
    assert p["author"] == "Ann Author & Bea Second"
    cal = client.get(f"/api/projects/{p['id']}/calibre").json()
    assert cal["configured"] and cal["book"]["id"] == 7


def test_several_titles_are_offered_and_one_is_chosen(client, env, library):
    p = _upload(client, env, "Twin - Ann Author.pdf")
    assert "calibre_id" not in p["original"]
    cal = client.get(f"/api/projects/{p['id']}/calibre").json()
    assert [b["id"] for b in cal["candidates"]] == [8, 9]
    chosen = client.put(f"/api/projects/{p['id']}/calibre", json={"id": 9}).json()
    assert chosen["original"]["calibre_id"] == 9
    assert chosen["title"] == "Twin - Ann Author"         # a choice later does not rename


def test_none_found_an_id_by_hand_is_checked_and_can_be_removed(client, env, library):
    p = _upload(client, env, "Something else.pdf")
    assert client.get(f"/api/projects/{p['id']}/calibre").json()["candidates"] == []
    assert client.put(f"/api/projects/{p['id']}/calibre", json={"id": 99}).status_code == 404
    assert client.put(f"/api/projects/{p['id']}/calibre", json={"id": 8}).json()["original"]["calibre_id"] == 8
    assert "calibre_id" not in client.put(f"/api/projects/{p['id']}/calibre", json={"id": None}).json()["original"]


def test_without_a_library_calibre_stays_out(client, env):
    p = _upload(client, env, "Kingship in the Frankish - Ann Author.pdf")
    assert "calibre_id" not in p["original"]
    assert client.get(f"/api/projects/{p['id']}/calibre").json()["configured"] is False


def test_the_library_is_not_written(client, env, library):
    before = (library / "metadata.db").read_bytes()
    p = _upload(client, env, "Twin - Ann Author.pdf")
    client.put(f"/api/projects/{p['id']}/calibre", json={"id": 8})
    assert (library / "metadata.db").read_bytes() == before


def test_calibre_tells_what_a_citation_needs(env):
    from translatio import calibre
    lib = _library(env / "calibre")
    con = sqlite3.connect(lib / "metadata.db")
    con.executescript("""
        ALTER TABLE books ADD COLUMN pubdate TEXT;
        UPDATE books SET pubdate = '1983-06-01 00:00:00+00:00' WHERE id = 7;
        UPDATE books SET pubdate = '0101-01-01 00:00:00+00:00' WHERE id = 8;
        CREATE TABLE publishers (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_publishers_link (id INTEGER PRIMARY KEY, book INTEGER, publisher INTEGER);
        CREATE TABLE identifiers (id INTEGER PRIMARY KEY, book INTEGER, type TEXT, val TEXT);
        INSERT INTO publishers VALUES (1, 'Thorbecke');
        INSERT INTO books_publishers_link VALUES (1, 7, 1);
        INSERT INTO identifiers VALUES (1, 7, 'doi', '10.1000/xyz'), (2, 7, 'isbn', '9783799501');
    """)
    con.commit()
    con.close()
    assert calibre.details(lib, 7) == {"year": "1983", "publisher": "Thorbecke", "doi": "10.1000/xyz"}
    assert calibre.details(lib, 8) == {}                 # Calibre's "unknown" is the year 101


# ----- a project begun from a Calibre id ------------------------------------

def _library_with_files(path):
    """A library whose titles have folders and files, as Calibre keeps them."""
    lib = _library(path)
    con = sqlite3.connect(lib / "metadata.db")
    con.executescript("""
        ALTER TABLE books ADD COLUMN path TEXT;
        UPDATE books SET path = 'Ann Author/Kingship in the Frankish Realm (7)' WHERE id = 7;
        UPDATE books SET path = 'Ann Author/Twin B (9)' WHERE id = 9;
        INSERT INTO data VALUES (5, 7, 'EPUB', 'Kingship in the Frankish - Ann Author'),
                                (6, 7, 'ORIGINAL_EPUB', 'Kingship in the Frankish - Ann Author');
    """)
    con.commit()
    con.close()
    folder = lib / "Ann Author" / "Kingship in the Frankish Realm (7)"
    folder.mkdir(parents=True)
    make_pdf(folder / "Kingship in the Frankish - Ann Author.pdf")
    (folder / "Kingship in the Frankish - Ann Author.epub").write_bytes(b"not read here")
    (lib / "Ann Author" / "Twin B (9)").mkdir(parents=True)  # its files are listed, not there
    return lib


@pytest.fixture()
def filed_library(env):
    from translatio import settings
    lib = _library_with_files(env / "calibre")
    settings.save({"calibre_library": str(lib)})
    return lib


def test_formats_name_only_the_files_that_are_there(env):
    from translatio import calibre
    lib = _library_with_files(env / "calibre")
    assert sorted(calibre.formats(lib, 7)) == ["EPUB", "PDF"]
    assert calibre.formats(lib, 9) == {}
    assert calibre.source(lib, 7).suffix == ".pdf"               # a PDF first: it brings its pages
    assert calibre.source(lib, 7, "epub").suffix == ".epub"
    with pytest.raises(LookupError, match="no DOCX"):
        calibre.source(lib, 7, "docx")
    with pytest.raises(LookupError, match="nothing Translatio reads"):
        calibre.source(lib, 9)


def test_a_project_begins_from_a_calibre_id(client, env, filed_library):
    info = client.get("/api/calibre/7").json()
    assert info["title"] == "Kingship in the Frankish Realm" and info["formats"] == ["EPUB", "PDF"]
    r = client.post("/api/projects/calibre", json={"id": 7, "source_lang": "en", "target_lang": "de"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["original"]["calibre_id"] == 7
    assert p["original"]["file"].endswith(".pdf")
    assert p["title"] == "Kingship in the Frankish Realm"
    assert p["author"] == "Ann Author & Bea Second"
    assert (p["source_lang"], p["target_lang"]) == ("en", "de")


def test_a_calibre_id_without_a_file_or_library_is_refused(client, env, filed_library):
    from translatio import settings
    assert client.post("/api/projects/calibre", json={"id": 99}).status_code == 404
    assert "nothing Translatio reads" in client.post("/api/projects/calibre", json={"id": 9}).text
    settings.save({"calibre_library": ""})
    assert client.post("/api/projects/calibre", json={"id": 7}).status_code == 409


def test_the_terminal_begins_from_a_calibre_id(env, filed_library, capsys):
    from translatio import cli, settings
    from translatio.project import Project
    assert cli.main(["new", "--calibre", "7", "--format", "pdf", "--from", "en", "--to", "de"]) == 0
    (p,) = Project.list(settings.root())
    assert p.data["original"]["calibre_id"] == 7
    assert p.data["title"] == "Kingship in the Frankish Realm"
    with pytest.raises(SystemExit, match="no Calibre title 99"):
        cli.main(["new", "--calibre", "99"])
    with pytest.raises(SystemExit, match="not both"):
        cli.main(["new", "x.pdf", "--calibre", "7"])


def _master_in(lib):
    """Title 8 as Scriptor's release leaves it: the master, its sidecar in
    data/, and the PDF with the pages."""
    con = sqlite3.connect(lib / "metadata.db")
    con.executescript("""
        UPDATE books SET path = 'Ann Author/Twin A (8)' WHERE id = 8;
        INSERT INTO data VALUES (7, 8, 'MD', 'Twin - Ann Author');
    """)
    con.commit()
    con.close()
    folder = lib / "Ann Author" / "Twin A (8)"
    (folder / "data").mkdir(parents=True)
    (folder / "Twin - Ann Author.md").write_text("---\ntitle: Twin A\n---\n\n[p. 1]\n\nText.\n", encoding="utf-8")
    (folder / "data" / "Twin - Ann Author.md.pagination.json").write_text('{"pages": []}', encoding="utf-8")
    make_pdf(folder / "Twin - Ann Author.pdf")
    return folder


def test_a_scriptor_master_comes_first_with_its_sidecar_and_pdf(env, filed_library):
    from translatio import calibre
    folder = _master_in(filed_library)
    src = calibre.source(filed_library, 8)
    assert src.suffix == ".md"
    assert calibre.bundle(filed_library, 8, src) == [folder / "data" / "Twin - Ann Author.md.pagination.json",
                                                    folder / "Twin - Ann Author.pdf"]
    assert calibre.bundle(filed_library, 8, calibre.source(filed_library, 8, "pdf")) == []


def test_a_project_from_a_calibre_master_takes_the_bundle(client, env, filed_library):
    from translatio import settings
    from translatio.project import Project
    _master_in(filed_library)
    p = client.post("/api/projects/calibre", json={"id": 8}).json()
    assert p["original"]["file"].endswith(".md")
    assert p["original"]["pdf"] == "Twin - Ann Author.pdf"
    (proj,) = Project.list(settings.root())
    assert (proj.dir / "master" / "pagination.json").read_text(encoding="utf-8") == '{"pages": []}'


def test_the_terminal_takes_a_calibre_master_with_its_bundle(env, filed_library):
    from translatio import cli, settings
    from translatio.project import Project
    _master_in(filed_library)
    assert cli.main(["new", "--calibre", "8"]) == 0
    (p,) = Project.list(settings.root())
    assert p.data["original"]["file"].endswith(".md") and p.data["original"]["pdf"] == "Twin - Ann Author.pdf"
    assert (p.dir / "master" / "pagination.json").is_file()
