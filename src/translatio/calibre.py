"""Which Calibre title a source file is, read from the Calibre library.

A browser hands over a file's name, never its folder, so the Calibre id in
the folder name does not arrive. Calibre names its files itself, though, and
records that name for every format; a file uploaded under the name Calibre
gave it can be found again by name and format. The library is opened
read-only and never written.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path


def _connect(library: Path) -> sqlite3.Connection:
    db = Path(library) / "metadata.db"
    if not db.is_file():
        raise FileNotFoundError(f"no Calibre library at {library}")
    return sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=10)


def _describe(con: sqlite3.Connection, ids: list[int]) -> list[dict]:
    out = []
    for book in ids:
        row = con.execute("SELECT title FROM books WHERE id = ?", (book,)).fetchone()
        if row is None:
            continue
        authors = [a for (a,) in con.execute(
            "SELECT a.name FROM books_authors_link l JOIN authors a ON a.id = l.author "
            "WHERE l.book = ? ORDER BY l.id", (book,))]
        out.append({"id": book, "title": row[0], "authors": " & ".join(authors)})
    return out


def candidates(library: Path, filename: str) -> list[dict]:
    """The Calibre titles that hold a file of this name and format."""
    name = Path(filename)
    with closing(_connect(library)) as con:
        ids = [b for (b,) in con.execute(
            "SELECT DISTINCT book FROM data WHERE name = ? AND upper(format) = ? ORDER BY book",
            (name.stem, name.suffix.lstrip(".").upper()))]
        return _describe(con, ids)


def book(library: Path, book_id: int) -> dict | None:
    """Title and authors of one Calibre id, or None."""
    with closing(_connect(library)) as con:
        found = _describe(con, [int(book_id)])
    return found[0] if found else None
