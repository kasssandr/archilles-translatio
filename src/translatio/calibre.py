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


def details(library: Path, book_id: int) -> dict:
    """What a citation of the title needs beyond title and author: its
    publisher, the year of its publication and its DOI, where Calibre knows
    them. Calibre's date for an unknown publication date is the year 101."""
    out: dict[str, str] = {}
    with closing(_connect(library)) as con:
        row = con.execute("SELECT pubdate FROM books WHERE id = ?", (int(book_id),)).fetchone()
        if row and row[0] and not str(row[0]).startswith("0101"):
            out["year"] = str(row[0])[:4]
        row = con.execute("SELECT p.name FROM books_publishers_link l JOIN publishers p "
                          "ON p.id = l.publisher WHERE l.book = ?", (int(book_id),)).fetchone()
        if row and row[0]:
            out["publisher"] = row[0]
        row = con.execute("SELECT val FROM identifiers WHERE book = ? AND lower(type) = 'doi'",
                          (int(book_id),)).fetchone()
        if row and row[0]:
            out["doi"] = row[0]
    return out


def book(library: Path, book_id: int) -> dict | None:
    """Title and authors of one Calibre id, or None."""
    with closing(_connect(library)) as con:
        found = _describe(con, [int(book_id)])
    return found[0] if found else None


# The order in which a title's formats are taken as a project's original when
# none is named: a Scriptor master (Markdown) first, as the work on it is
# done, and it brings its sidecar and the PDF with its pages (bundle); then a
# PDF, which brings its pages (the master stage shows them beside the text),
# then the formats that bring clean text, then Kindle by way of Calibre's own
# converter.
PREFERRED = ("MD", "MARKDOWN", "PDF", "EPUB", "DOCX", "TXT", "AZW3", "AZW", "MOBI")


def formats(library: Path, book_id: int) -> dict[str, Path]:
    """The files Calibre keeps for a title, by format (upper case), each with
    its path in the library. Only files that are there are named."""
    with closing(_connect(library)) as con:
        row = con.execute("SELECT path FROM books WHERE id = ?", (int(book_id),)).fetchone()
        if row is None:
            return {}
        folder = Path(library) / row[0]
        out = {}
        for fmt, name in con.execute("SELECT format, name FROM data WHERE book = ?", (int(book_id),)):
            path = folder / f"{name}.{fmt.lower()}"
            if path.is_file():
                out[fmt.upper()] = path
        return out


def source(library: Path, book_id: int, fmt: str | None = None) -> Path:
    """The file of a Calibre title a project begins from: the format asked
    for, or the first of PREFERRED the title has. Raises LookupError, with
    what the title holds, where there is none to take."""
    found = formats(library, book_id)
    if fmt:
        fmt = fmt.upper().lstrip(".")
        if fmt not in found:
            have = ", ".join(sorted(found)) or "no files"
            raise LookupError(f"Calibre title {book_id} has no {fmt} ({have})")
        return found[fmt]
    for want in PREFERRED:
        if want in found:
            return found[want]
    have = ", ".join(sorted(found)) or "no files"
    raise LookupError(f"Calibre title {book_id} has nothing Translatio reads ({have})")


def bundle(library: Path, book_id: int, src: Path) -> list[Path]:
    """What a Scriptor master taken from Calibre carries beside it: its
    pagination sidecar, which Scriptor's release puts in the title's
    ``data/`` folder (or beside the text), and the title's PDF with the
    pages. Nothing for an original that is no Markdown."""
    if src.suffix.lower() not in (".md", ".markdown"):
        return []
    side = src.name + ".pagination.json"
    out = [c for c in (src.parent / "data" / side, src.with_name(side)) if c.is_file()][:1]
    pdf = formats(library, book_id).get("PDF")
    return out + ([pdf] if pdf else [])
