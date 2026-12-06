import pytest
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


def test_a_daily_quota_is_not_waited_for(monkeypatch):
    import httpx
    from translatio import models
    calls = []
    body = {"error": {"code": 429, "message": "You exceeded your current quota. * Quota exceeded for metric: x, limit: 20, model: m, description: Generate content requests per day limit exceeded on Free Tier. See there.Please retry in 5h11m17.28s.",
                      "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                   "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
                                  {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "20s"}]}}

    def post(url, **kw):
        calls.append(url)
        return httpx.Response(429, json=body)

    monkeypatch.setattr(models.httpx, "post", post)
    monkeypatch.setattr(models.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("waited")))
    with pytest.raises(models.QuotaError) as e:
        models._post("https://x", headers={}, payload={})
    assert len(calls) == 1
    assert "per day" in str(e.value) and "limit 20" in str(e.value) and "retry in 5h11m" in str(e.value)


def test_spellings_with_and_without_a_title_become_one_name():
    from translatio.template import _merge_same_form
    names = [{"id": "a", "variants": ["Rabban Johanan b. Zakkai"], "form": "Rabban Jochanan ben Sakkai"},
             {"id": "b", "variants": ["R. Johanan b. Zakkai"], "form": "Jochanan ben Sakkai"},
             {"id": "c", "variants": ["Mongols"], "form": "Mongolen"}]
    out = _merge_same_form(names)
    assert [(n["variants"], n["form"]) for n in out] == [
        (["Rabban Johanan b. Zakkai", "R. Johanan b. Zakkai"], "Jochanan ben Sakkai"), (["Mongols"], "Mongolen")]
