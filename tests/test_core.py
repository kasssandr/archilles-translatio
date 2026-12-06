from translatio import anchors, checks, diffing


def test_anchor_survives_a_change_elsewhere():
    text = "[p. 1]\n\nAlpha beta gamma.\n\n[p. 2]\n\nDelta beta epsilon. Beta again.\n"
    i = text.index("beta", text.index("[p. 2]"))
    a = anchors.make(text, i, i + 4)
    assert a == {"page": "2", "quote": "beta", "occ": 0}
    changed = text.replace("Alpha", "Alpha and omega")
    s, e = anchors.resolve(changed, a)
    assert changed[s:e] == "beta" and s > changed.index("[p. 2]")


def test_anchor_orphaned_when_words_are_gone():
    text = "[p. 1]\n\nAlpha beta.\n"
    a = anchors.make(text, 9, 14)
    assert anchors.resolve("[p. 1]\n\nGamma.\n", a) is None


def test_diff_and_apply_one_by_one():
    a = "One two three.\nFour five six.\nSeven.\n"
    b = "One too three.\nFour five six.\nSeven eight.\n"
    hunks = diffing.diff(a, b)
    assert len(hunks) == 2
    assert diffing.apply(a, hunks, {h["id"] for h in hunks}) == b
    only_first = diffing.apply(a, hunks, {hunks[0]["id"]})
    assert only_first == "One too three.\nFour five six.\nSeven.\n"


def test_diff_whole_paragraphs_added():
    a = "A.\nB.\n"
    b = "A.\nNew.\nB.\n"
    hunks = diffing.diff(a, b)
    assert diffing.apply(a, hunks, {0}) == b


def test_checks_find_note_and_page_trouble():
    text = ("---\nformat_version: 0.7.0\npagination: x\ntitle: T\n---\n\n[p. 3]\n\nText [^1] and [^3] more.\n\n"
            "[p. 5]\n\n*open italics\n\n[^1]: One.\n[^2]: Two.\n")
    codes = {f["code"] for f in checks.check(text)}
    assert {"note_ref_order", "note_def_orphan", "note_ref_undefined", "page_gap", "italic_open"} <= codes
    for f in checks.check(text):
        assert 0 <= f["start"] < f["end"] <= len(text) + 1


def test_clean_master_has_no_errors():
    text = ("---\nformat_version: 0.7.0\npagination: x\ntitle: T\n---\n\n[p. 1]\n\nText [^1] and *it*.\n\n"
            "[p. 2]\n\nMore [^2] text.\n\n[^1]: One.\n[^2]: Two.\n")
    assert [f for f in checks.check(text) if f["level"] == "error"] == []


def test_bold_and_lists_are_no_open_italics():
    from translatio import checks
    text = ("---\ntitle: T\n---\n\n[p. 1]\n\nA **bold** and *italic* and ***both*** word.\n\n"
            "* a list item\n\nAn **open bold.\n")
    codes = [f["code"] for f in checks.check(text, None)]
    assert codes.count("bold_open") == 1
    assert "italic_open" not in codes
