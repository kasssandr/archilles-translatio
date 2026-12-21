"""Sources other than PDF: Markdown, text, DOCX, EPUB, Kindle."""

import zipfile

import pytest

from translatio import readers

XHTML = '<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>x</title></head><body>{}</body></html>'


def make_epub(path, files, *, nav=None, title="A Book", creator="Ann Author"):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        items = "".join(f'<item id="f{i}" href="{n}" media-type="application/xhtml+xml"/>' for i, n in enumerate(files))
        spine = "".join(f'<itemref idref="f{i}"/>' for i in range(len(files)))
        if nav:
            items += '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            z.writestr("OEBPS/nav.xhtml", XHTML.format(nav))
        z.writestr("OEBPS/content.opf", f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title><dc:creator>{creator}</dc:creator><dc:language>en</dc:language></metadata><manifest>{items}</manifest><spine>{spine}</spine></package>')
        for n, body in files.items():
            z.writestr(f"OEBPS/{n}", XHTML.format(body))
    return path


def test_epub3_notes_pages_headings_and_italics(tmp_path):
    ch1 = ('<h1>The <i>Temple</i></h1>'
           '<p><span epub:type="pagebreak" id="pg1" title="1"/>The old temple stood by the <em>harbour</em>.'
           '<a epub:type="noteref" href="#n1">1</a> Its builders came from afar.</p>'
           '<p>The market lay <b>beside</b> the theatre.<span epub:type="pagebreak" title="2"/> It was busy.</p>'
           '<aside epub:type="footnote" id="n1"><p>On the harbour see <i>Smith</i>.</p></aside>'
           '<aside epub:type="footnote" id="n9"><p>Never referred to.</p></aside>')
    path = make_epub(tmp_path / "b.epub", {"ch1.xhtml": ch1})
    md, info = readers.read(path, {})
    assert info["format"] == "epub" and info["pages"] and info["notes"] == 1
    assert "title: A Book" in md and "author: Ann Author" in md and "format_version:" in md
    body = md.split("---\n", 2)[2]
    assert "# The *Temple*" in body
    assert "[p. 1]\n\nThe old temple stood by the *harbour*. [^1] Its builders came from afar." in body
    assert "The market lay **beside** the theatre. [p. 2] It was busy." in body
    assert "[^1]: On the harbour see *Smith*." in body
    assert "Never referred to" not in body


def test_epub_notes_file_with_backlinks_and_page_list(tmp_path):
    # as Calibre and many publishers make them: plain links, a notes file, links back
    ch = ('<p id="p1">Text with a note.<sup id="r1"><a href="notes.xhtml#fn1">1</a></sup> More.</p>'
          '<p>Second.<sup id="r2"><a href="notes.xhtml#fn2">2</a></sup></p>')
    notes = ('<h2>Notes</h2><p id="fn1"><a href="ch.xhtml#r1">1</a> The first note.</p>'
             '<p id="fn2"><a href="ch.xhtml#r2">2.</a> The second note.</p>')
    nav = ('<nav epub:type="page-list"><ol><li><a href="ch.xhtml#p1">12</a></li></ol></nav>')
    path = make_epub(tmp_path / "c.epub", {"ch.xhtml": ch, "notes.xhtml": notes}, nav=nav)
    md, info = readers.read(path, {"title": "Given title"})
    body = md.split("---\n", 2)[2]
    assert "title: Given title" in md
    assert "[p. 12]\n\nText with a note. [^1] More." in body
    assert "Second. [^2]" in body
    assert body.rstrip().endswith("[^1]: The first note.\n\n[^2]: The second note.")
    assert "The first note" not in body.split("[^1]:")[0]


def test_protected_epub_is_refused(tmp_path):
    path = make_epub(tmp_path / "d.epub", {"ch.xhtml": "<p>x</p>"})
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("META-INF/encryption.xml", '<encryption><EncryptedData><EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/></EncryptedData></encryption>')
    with pytest.raises(readers.ReadError, match="copy-protected"):
        readers.read(path)


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def make_docx(path, body, footnotes="", styles=""):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document {W}><w:body>{body}</w:body></w:document>')
        if footnotes:
            z.writestr("word/footnotes.xml", f'<w:footnotes {W}><w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:t>---</w:t></w:r></w:p></w:footnote>{footnotes}</w:footnotes>')
        z.writestr("word/styles.xml", f'<w:styles {W}><w:style w:type="paragraph" w:styleId="berschrift1"><w:name w:val="heading 1"/></w:style>{styles}</w:styles>')
        z.writestr("docProps/core.xml", '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Word Title</dc:title><dc:creator>Wanda Writer</dc:creator></cp:coreProperties>')
    return path


def test_docx_headings_italics_and_footnotes(tmp_path):
    body = ('<w:p><w:pPr><w:pStyle w:val="berschrift1"/></w:pPr><w:r><w:t>Chapter One</w:t></w:r></w:p>'
            '<w:p><w:r><w:t xml:space="preserve">The </w:t></w:r><w:r><w:rPr><w:i/></w:rPr><w:t xml:space="preserve">templum </w:t></w:r>'
            '<w:r><w:rPr><w:i/></w:rPr><w:t>Domini</w:t></w:r><w:r><w:t xml:space="preserve"> stood.</w:t></w:r>'
            '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteReference w:id="1"/></w:r>'
            '<w:r><w:t xml:space="preserve"> Then </w:t></w:r><w:r><w:rPr><w:b/><w:i w:val="0"/></w:rPr><w:t>more</w:t></w:r><w:r><w:t>.</w:t></w:r></w:p>'
            '<w:p></w:p>')
    notes = ('<w:footnote w:id="1"><w:p><w:r><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> See </w:t></w:r>'
             '<w:r><w:rPr><w:i/></w:rPr><w:t>Annals</w:t></w:r><w:r><w:t>, 3.</w:t></w:r></w:p></w:footnote>')
    md, info = readers.read(make_docx(tmp_path / "a.docx", body, notes), {})
    body = md.split("---\n", 2)[2]
    assert "title: Word Title" in md and "author: Wanda Writer" in md and "pagination: none" in md
    assert body.startswith("\n# Chapter One\n\nThe *templum Domini* stood. [^1] Then **more**.")
    assert body.rstrip().endswith("[^1]: See *Annals*, 3.")
    assert info["notes"] == 1 and not info["pages"]


def test_markdown_and_text(tmp_path):
    md_path = tmp_path / "x.md"
    md_path.write_text("---\ntitle: Kept\n---\n\nA paragraph.[^1] Widerrufen[^2]: hier (see[^3]) and «[^4]».\n\n"
                       "[^1]: A note.\n[^2]: B.\n[^3]: C.\n[^4]: D.\n", encoding="utf-8")
    md, info = readers.read(md_path, {})
    assert md.startswith("---\ntitle: Kept\nformat_version:")
    # a reference stands apart from its word, as in Scriptor's masters, also before a
    # colon; close to an opening bracket and a quotation mark it stays as it is
    assert "A paragraph. [^1] Widerrufen [^2]: hier (see [^3]) and «[^4]»." in md
    assert "\n[^1]: A note.\n[^2]: B." in md
    txt = tmp_path / "y.txt"
    txt.write_bytes("First line\nof a paragraph.\n\nSecond paragraph — über.\r\n".encode("utf-8"))
    md, info = readers.read(txt, {"title": "T: a title"})
    assert 'title: "T: a title"' in md
    assert md.split("---\n", 2)[2].strip() == "First line of a paragraph.\n\nSecond paragraph — über."


def test_kindle_without_calibre_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(readers, "ebook_convert", lambda: None)
    p = tmp_path / "k.azw3"
    p.write_bytes(b"x")
    with pytest.raises(readers.ReadError, match="Calibre"):
        readers.read(p)


def test_unknown_format(tmp_path):
    with pytest.raises(readers.ReadError):
        readers.kind(tmp_path / "x.odt")
