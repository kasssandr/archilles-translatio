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
