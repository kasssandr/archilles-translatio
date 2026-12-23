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


def test_diff_keeps_paragraphs_together_when_one_is_split():
    # a paragraph split in two must not pair each old paragraph with the next new one
    first = "Unlike Augustine, the pope was not faced with a civic community split by conflict; he prayed that it might not profess one thing in words and another in actions.36 The congregations had little doubt."
    second = "The attack on the Lupercalia is not so much an attack on remnants of paganism as on traditions of urban living.37 It marks the end of a partnership."
    third = "The different fate of the Lupercalia in the Byzantine world reveals a parting of ways."
    a = f"{first}\n\n{second}\n\n{third}\n"
    b = (first.replace("he prayed", "he prayed\n\n> that").replace("actions.36", "actions. [^355]")
         + "\n\n" + second.replace("living.37", "living. [^356]") + "\n\n" + third + "\n")
    hunks = diffing.diff(a, b)
    assert [(h["old"].strip(), h["new"].strip()) for h in hunks] == [
        ("", "> that"), ("actions.36", "actions. [^355]"), ("living.37", "living. [^356]")]
    assert diffing.apply(a, hunks, {h["id"] for h in hunks}) == b


def test_diff_does_not_anchor_on_a_line_that_moved():
    # a page mark renumbered whose old number returns further on must not draw
    # the comparison away from the long stretch of paragraphs that agree
    paras = [f"Paragraph {n} says something of its own, word {n * 7}." for n in range(30)]
    a = "\n\n".join(["[p. 12]", *paras]) + "\n"
    changed = list(paras)
    changed[3] = changed[3].replace("something", "anything")
    b = "\n\n".join(["[p. 6]", *changed[:20], "[p. 12]", *changed[20:]]) + "\n"
    hunks = diffing.diff(a, b)
    assert [(h["old"].strip(), h["new"].strip()) for h in hunks] == [
        ("12]", "6]"), ("something", "anything"), ("", "[p. 12]")]
    assert diffing.apply(a, hunks, {h["id"] for h in hunks}) == b
    assert diffing.apply(a, hunks, {hunks[0]["id"], hunks[2]["id"]}) == b.replace("anything", "something")


def test_diff_of_long_stretches_is_anchored_and_exact():
    import random
    rnd = random.Random(7)
    words = [f"w{n}" for n in range(3000)] + ["the", "of", "and"] * 400
    paras = [" ".join(rnd.choice(words) for _ in range(60)) for _ in range(120)]
    a = "\n\n".join(paras) + "\n"
    changed = [p.replace(" of ", " off ", 1) for p in paras]   # one stretch, beyond SMALL
    changed.insert(40, "A paragraph added.")
    b = "\n\n".join(changed) + "\n"
    hunks = diffing.diff(a, b)
    assert diffing.apply(a, hunks, {h["id"] for h in hunks}) == b
    assert all(len(h["old"]) < 40 for h in hunks)
    assert diffing.apply(a, hunks, set()) == a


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
    from translatio.preparation import _merge_same_form
    names = [{"id": "a", "variants": ["Rabban Johanan b. Zakkai"], "form": "Rabban Jochanan ben Sakkai"},
             {"id": "b", "variants": ["R. Johanan b. Zakkai"], "form": "Jochanan ben Sakkai"},
             {"id": "c", "variants": ["Mongols"], "form": "Mongolen"}]
    out = _merge_same_form(names)
    assert [(n["variants"], n["form"]) for n in out] == [
        (["Rabban Johanan b. Zakkai", "R. Johanan b. Zakkai"], "Jochanan ben Sakkai"), (["Mongols"], "Mongolen")]


def test_a_project_from_before_the_preparation_stage_is_moved_on(tmp_path):
    """Stage 3 was called "template" until 2026-12: an old project opens with
    the present names, its folder, notes and translation run included."""
    import json

    from translatio.project import Project

    d = tmp_path / "old"
    (d / "template").mkdir(parents=True)
    (d / "template" / "v001.md").write_text("Text.", encoding="utf-8")
    (d / "translation").mkdir()
    (d / "translation" / "run.json").write_text(json.dumps({"template": 1, "template_sha": "x"}),
                                                encoding="utf-8")
    (d / "translation" / "v001.json").write_text(
        json.dumps({"n": 1, "label": "translation of template v001", "template": 1}), encoding="utf-8")
    (d / "notes.json").write_text(json.dumps([{"id": "a", "stage": "template"},
                                              {"id": "b", "stage": "master", "kind": "question",
                                               "source": "gemini-3.8-flash"}]), encoding="utf-8")
    (d / "source").mkdir()
    (d / "source" / "a.pdf").write_bytes(b"%PDF")
    (d / "output").mkdir()
    (d / "output" / "order.json").write_text(json.dumps({"settings": ["reference", "synopsis"]}),
                                             encoding="utf-8")
    stages = {s: {"status": "done", "closed_version": 1}
              for s in ("intake", "master", "template", "translation", "output")}
    (d / "project.json").write_text(json.dumps(
        {"id": "old", "title": "a", "source": {"file": "a.pdf", "ref": "file:a.pdf"},
         "stages": stages, "working": {"template": {"sha": "y"}}}), encoding="utf-8")

    p = Project(d)
    assert list(p.data["stages"]) == ["intake", "master", "preparation", "translation", "production"]
    # the original, kept as "source" then
    assert p.data["original"]["file"] == "a.pdf" and "source" not in p.data
    assert p.original_path == d / "original" / "a.pdf" and p.original_path.is_file()
    # stage 5's folder, and an order saved under the settings' old names
    from translatio import production
    assert not (d / "output").exists()
    assert production.order(p)["settings"] == ["page_for_page", "parallel"]
    assert p.data["working"] == {"preparation": {"sha": "y"}}
    assert (d / "preparation" / "v001.md").is_file() and not (d / "template").exists()
    assert [n["stage"] for n in p.notes()] == ["preparation", "master"]
    # who asked a question, its "source" then
    assert p.notes()[1]["author"] == "gemini-3.8-flash" and "source" not in p.notes()[1]
    assert json.loads((d / "translation" / "run.json").read_text(encoding="utf-8")) == \
        {"preparation": 1, "preparation_sha": "x"}
    v = json.loads((d / "translation" / "v001.json").read_text(encoding="utf-8"))
    assert v["preparation"] == 1 and v["label"] == "translation of source text v001"
    # opened again, nothing more happens
    assert Project(d).data["stages"] == p.data["stages"]
    assert json.loads((d / "project.json").read_text(encoding="utf-8"))["stages"] == p.data["stages"]


def test_production_finds_the_translations_title_and_completes_its_header(env):
    from translatio import production
    from translatio.project import Project
    text = ('---\ntitle: “If You Are Not the King”: Prophecies\nauthor:\n    - "[[Idan Breier]]"\n'
            'year: 2019\n---\n\n[p. 1]\n\n## *religions*\n\n# „Wenn du nicht der *König* bist“: '
            'Prophezeiungen[^1]\n\nText.\n')
    assert production.guess_title(text) == "„Wenn du nicht der König bist“: Prophezeiungen"
    assert production.guess_title("---\nx: 1\n---\n\n" + "Ein Absatz.\n\n" * 7 + "# Kapitel\n") == ""
    p = Project.create(env, "Breier - 2019.pdf", b"%PDF", meta={"author": "Idan Breier", "year": "2020",
                                                               "source_lang": "en", "target_lang": "de"})
    out = production.prepared(p, text, production.guess_title(text))
    head = out.split("\n---\n", 1)[0]
    assert 'title: "„Wenn du nicht der König bist“: Prophezeiungen"' in head
    assert 'original_title: "“If You Are Not the King”: Prophecies"' in head
    assert '    - "[[Idan Breier]]"' in head and head.count("author") == 1
    assert "year: 2019" in head and "2020" not in head         # the header's own value stays
    assert 'language: "de"' in head and 'original_language: "en"' in head
    assert out.endswith("[p. 1]\n\n## *religions*\n\n# „Wenn du nicht der *König* bist“: Prophezeiungen[^1]\n\nText.\n")
    assert production._safe("„Wenn du nicht der König bist, wirst du es schließlich sein . . .“: Östliche") == \
        "Wenn du nicht der König bist, wirst du es schließlich sein"
    assert production._surname("Gelzer, Matthias & Seager, Robin") == "Gelzer"


def test_production_says_where_the_original_appeared_and_that_it_is_translated(env):
    import json
    from translatio import production
    from translatio.project import Project
    assert production.published_in("Religions 10 (2019), 785") == {"journal": "Religions 10 (2019), 785"}
    assert production.published_in("Berlin: Weidmann 1915") == {"place": "Berlin", "publisher": "Weidmann 1915"}
    assert production.published_in("in: Festschrift für A. B., Bonn 1990, 1–20") == {
        "journal": "Festschrift für A. B., Bonn 1990, 1–20"}
    assert production.published_in("Zeitschrift für die Geschichte der Juden: 2") == {
        "journal": "Zeitschrift für die Geschichte der Juden: 2"}
    p = Project.create(env, "a.pdf", b"%PDF", meta={"source_lang": "en", "target_lang": "de"})
    p.update_meta({"published_in": "Religions 10 (2019), 785"})
    assert p.summary()["published_in"] == "Religions 10 (2019), 785"
    (p.dir / "translation").mkdir()
    (p.dir / "translation" / "run.json").write_text(json.dumps({"model": "m-1", "segments": [
        {"alternatives": [{"model": "m-2", "out": "Der zweite Absatz."}, {"model": "m-3", "out": "Verworfen."}]}]}),
        encoding="utf-8")
    head = production.prepared(p, "---\ntitle: T\n---\n\nDer zweite Absatz.\n", "T").split("\n---\n")[0]
    assert 'journal: "Religions 10 (2019), 785"' in head
    assert 'translated_with: "Translatio, m-1, m-2"' in head
    p.update_meta({"target_lang": "en"})
    assert "translated_with" not in production.prepared(p, "---\ntitle: T\n---\n\nX\n", "T")


def test_a_protected_passage_is_checked_by_its_words_not_its_tags():
    from translatio import translate
    src = "As <dnt>Strabo, Geography</dnt> tells.[^1]"
    assert translate.issues(src, "Wie <dnt>Strabo, Geography</dnt> berichtet.[^1]") == []
    assert translate.issues(src, "Wie Strabo,\nGeography berichtet.[^1]") == []      # tags taken out
    found = translate.issues(src, "Wie <dnt>Strabon, Geographie</dnt> berichtet.[^1]")
    assert found == [{"code": "tr_dnt", "params": {"passages": "Strabo, Geography"}}]
    assert translate.issues(src, "Wie ÜStrabo, Geography berichtet.[^1]")[0]["code"] == "tr_dnt"  # not inside a word
    assert "Keep <dnt> and </dnt>" in translate.RULES


def test_a_reference_before_a_colon_is_a_reference_and_spacing_follows_the_spec():
    """German sets no space before a colon: "widerrufen können [^43]: hier".
    That reference was taken for a definition and reported missing."""
    from translatio import checks, correction, translate
    src = "qui toujours peuvent la révoquer [^43] : ici c’est Thucydide [^44]."
    out = "die sie jederzeit widerrufen können [^43]: hier ist es Thukydides [^44]."
    assert translate.issues(src, out) == []
    assert translate.issues("[^7]: Note [^8]: hier.", "[^7]: Anmerkung [^8]: hier.") == []
    assert translate.NOTE_REF.findall("[^7]: Note [^8]: hier.\n[^9] am Anfang.") == ["[^8]", "[^9]"]
    assert correction._marks("Text [^43]: hier [p. 5]") == ["[^43]", "[p. 5]"]
    # the spacing hint as spec §4.3 has it: a space before a reference, none
    # needed after an opening bracket, the text's own beside a quotation mark
    flagged = lambda s: [f["code"] for f in checks.check("---\nformat_version: 0.8.0\npagination: none\ntitle: T\n---\n\n"
                                                         + s + "\n\n[^1]: N.\n") if f["code"] == "note_ref_spacing"]
    assert flagged("Mot[^1] et suite.") == ["note_ref_spacing"]
    assert flagged("Mot [^1]: suite.") == flagged("Mot [^1]? Suite.") == flagged("(voir [^1]) et ([^1] x).") == []
    assert flagged("Il dit «[^1]» et « mot » [^1].") == []


def test_a_bracket_after_a_reference_is_a_leftover_only_where_it_closes_nothing():
    """A note printed as "5)" can leave its bracket behind the reference; a
    bracket that closes one opened in the paragraph is text."""
    from translatio import checks
    head = "---\nformat_version: 0.8.0\npagination: none\ntitle: T\n---\n\n"
    reported = lambda s: [f["code"] for f in checks.check(head + s + "\n\n[^1]: N.\n")
                          if f["code"] == "note_ref_bracket"]
    assert reported("La démocratie (à laquelle elle reproche le péché originel [^1]). Suite.") == []
    assert reported("Un mot [^1]) et la suite.") == ["note_ref_bracket"]
    assert reported("(voir plus haut) puis un mot [^1]) et la suite.") == ["note_ref_bracket"]
    assert reported("Une parenthèse (ouverte\n\net un autre paragraphe [^1]) ici.") == ["note_ref_bracket"]


def test_a_note_keeps_its_line_breaks_and_its_further_paragraph_its_indent():
    """A backslash at the end of a line breaks it in a note or a verse; a model
    that drops one is reported. A note's further paragraph, indented after a
    blank line, keeps its indent, or Scriptor would read it as body text."""
    from translatio import translate
    src = "[^7]: Le commandement : « Homicide point ne seras\\\nDe fait ni de consentement. »\\\nLe second alinéa."
    kept = "[^7]: Das Gebot: „Du sollst nicht töten\\\nmit Tat noch mit Zustimmung.“\\\nDer zweite Absatz."
    assert translate.issues(src, kept) == []
    lost = "[^7]: Das Gebot: „Du sollst nicht töten mit Tat noch mit Zustimmung.“ Der zweite Absatz."
    assert translate.issues(src, lost) == [{"code": "tr_breaks", "params": {"source": "2", "now": "0"}}]
    assert translate.issues("Ein Vers  \nzwei.", "A verse\\\ntwo.") == []        # two blanks break as well
    assert "backslash" in translate.RULES

    further = "    Second paragraph of the note [^3]."
    out, _ = translate.clean(further, "Zweiter Absatz der Note [^3].")
    assert out == "    Zweiter Absatz der Note [^3]."
    assert translate.clean("Body text.", "  Fließtext.")[0] == "Fließtext."     # nothing indented where the source is not
    text, placed = translate.restore_marks(further, "Zweiter Absatz der Note [^3].")
    assert (text, placed) == ("    Zweiter Absatz der Note [^3].", 0)
    # a lost break alone does not set the marks anew
    assert translate.restore_marks(src, lost) == (lost, 0)


def test_a_page_mark_set_by_hand_is_taken_into_the_pagination(tmp_path):
    """Partner: the flaps and blank pages i-ix, set by hand in the front
    matter, unknown to the pagination and printed as text in the setting."""
    import json
    from translatio import pages

    side = tmp_path / "pagination.json"
    side.write_text(json.dumps({"version": 1, "profile": {}, "segments": [], "rejected": [], "pages": [
        {"pos": 3, "label": None, "source": "computed", "confidence": 0.0},
        {"pos": 5, "label": "v", "source": "printed", "confidence": 1.0},
        {"pos": 6, "label": "1", "source": "printed", "confidence": 1.0}]}), encoding="utf-8")
    text = "[p. i]\n\nKlappe.\n\n[p. ii]\n\n[p. iii]\n\nTitel.\n\n[p. iv]\n\n[p. v]\n\nVorwort.\n\n[p. 1]\n\nText.\n"
    assert checks.check(text, side) and any(f["code"] == "page_unknown" for f in checks.check(text, side))
    # counted back from v, the next mark it knows: iii is two pages before it
    assert pages.adopt_label(side, text, "iii") == 3
    assert pages.adopt_label(side, text, "i") == 1
    entries = json.loads(side.read_text(encoding="utf-8"))["pages"]
    assert [(e["pos"], e["label"]) for e in entries] == [(1, "i"), (3, "iii"), (5, "v"), (6, "1")]
    assert [f["params"]["label"] for f in checks.check(text, side) if f["code"] == "page_unknown"] == ["ii", "iv"]
    # a mark no known mark places is not written
    assert pages.adopt_label(side, "[p. x]\n\nAllein.\n", "x") is None


def test_an_edit_made_after_a_stage_was_closed_is_in_what_follows(env):
    from translatio import preparation, production
    from translatio.project import Project
    p = Project.create(env, "a.pdf", b"%PDF", meta={"source_lang": "en", "target_lang": "de"})
    p.add_version("master", "---\ntitle: The Original\n---\n\n[p. 1]\n\nOne.\n", author="scriptor")
    p.close_stage("master")
    preparation.prepare(p)
    p.add_version("translation", "---\ntitle: Das Original\n---\n\n[p. 1]\n\nEins.\n", author="model")
    p.close_stage("translation", "production")
    assert production.translation(p) == (1, "---\ntitle: Das Original\n---\n\n[p. 1]\n\nEins.\n")
    # corrected in the editor of the closed stage, saved but never closed again
    p.save_working("translation", "---\ntitle: Das Original\n---\n\n[p. 1]\n\nEins, berichtigt.\n")
    assert p.amended("translation")
    n, text = production.translation(p)
    assert n == 2 and "berichtigt" in text
    assert p.stage("translation") == {"status": "done", "closed_version": 2}
    assert not p.amended("translation") and production.translation(p)[0] == 2
    # the master too: the source text says it no longer follows it
    assert not preparation.master_moved(p)
    p.save_working("master", "---\ntitle: The Original\n---\n\n[p. 1]\n\nOne, corrected.\n")
    assert preparation.master_moved(p)
    assert p.taken_version("master") == 2 and preparation.master_moved(p)
    # an open stage gives what it was closed with, as before
    p.open_stage("translation")
    p.save_working("translation", "---\ntitle: Das Original\n---\n\n[p. 1]\n\nIm Werden.\n")
    assert production.translation(p)[0] == 2


def test_the_original_is_not_called_by_the_translations_title(env):
    from translatio import production
    from translatio.project import Project
    p = Project.create(env, "a.pdf", b"%PDF", meta={"title": "'Dignitas' and 'res publica'",
                                                   "source_lang": "en", "target_lang": "de"})
    p.add_version("master", "---\nformat_version: 0.7.0\n---\n\n[p. 1]\n\nOne.\n", author="scriptor")
    p.close_stage("master")
    text = "---\ntitle: \"Dignitas und res publica\"\n---\n\n[p. 1]\n\nEins.\n"
    head = production.prepared(p, text, "").split("\n---\n")[0]
    assert "original_title: \"'Dignitas' and 'res publica'\"" in head
    assert 'title: "Dignitas und res publica"' in head
    # a master that names the original in its header is the better witness
    p.add_version("master", "---\ntitle: Dignitas and Res Publica\n---\n\n[p. 1]\n\nOne.\n", author="human")
    p.close_stage("master")
    assert 'original_title: "Dignitas and Res Publica"' in production.prepared(p, text, "")


def test_what_came_back_may_be_no_translation():
    """Cut off, left in the source's script, or the model's reasoning: the
    paragraph count alone does not see it. A Hebrew text, unvocalised, runs
    shorter than its German."""
    from translatio import translate
    he = "הכוהן הגדול יצא לקראת אלכסנדר מוקדון ולבש את בגדי הכהונה. " * 6
    de = "Der Hohepriester ging Alexander dem Makedonen entgegen und legte die priesterlichen Gewänder an. " * 6
    assert translate.content_issues(he, de, "de") == []
    short = translate.content_issues(he, de[:150], "de")
    assert [x["code"] for x in short] == ["tr_short"] and int(short[0]["params"]["percent"]) < 90
    assert "tr_untranslated" in [x["code"] for x in translate.content_issues(he, he, "de")]
    assert translate.content_issues(he, he, "he") == []                          # into a language of that script
    assert [x["code"] for x in translate.content_issues(he, "Wait, rule 3 says the user wants...\n" + de, "de")] \
        == ["tr_reasoning"]
    # a short paragraph says little by its length; a protected passage stays as it is
    assert translate.content_issues("שלום", "Friede", "de") == []
    en = "The temple stood by the harbour, as the old writers tell. " * 5
    assert translate.content_issues(en, "Der Tempel stand am Hafen, wie die alten Autoren berichten. " * 5, "de") == []
    assert translate.content_issues(en, "Der Tempel.", "de")[0]["code"] == "tr_short"
    quoted = "<dnt>" + "ἐν τῷ νῦν καὶ ἀεί, " * 20 + "</dnt> " + "as he says."
    assert translate.content_issues(quoted, "ἐν τῷ νῦν καὶ ἀεί, " * 20 + " wie er sagt.", "de") == []


def test_a_thinking_model_is_asked_to_think_little_and_an_empty_answer_says_why(monkeypatch):
    import httpx
    from translatio import models
    sent = []

    def post(url, json=None, **kw):
        sent.append(json["generationConfig"])
        if "thinkingConfig" in json["generationConfig"] and len(sent) == 1 and "old" in url:
            return httpx.Response(400, json={"error": {"message": "Thinking level is not supported for this model."}})
        if "empty" in url:
            return httpx.Response(200, json={"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}],
                                             "usageMetadata": {"thoughtsTokenCount": 16000}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "Guten Morgen."}]}}],
                                         "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3}})

    monkeypatch.setattr(models.httpx, "post", post)
    r = models.complete("gemini", {"api_key": "k"}, "new", "S", [{"text": "x"}], thinking="low")
    assert r.text == "Guten Morgen." and sent[-1]["thinkingConfig"] == {"thinkingLevel": "low"}
    sent.clear()
    r = models.complete("gemini", {"api_key": "k"}, "old", "S", [{"text": "x"}], thinking="low")
    assert r.text == "Guten Morgen." and len(sent) == 2 and "thinkingConfig" not in sent[-1]
    models.complete("gemini", {"api_key": "k"}, "new", "S", [{"text": "x"}])
    assert "thinkingConfig" not in sent[-1]                                       # only when asked
    with pytest.raises(models.ModelError) as e:
        models.complete("gemini", {"api_key": "k"}, "empty", "S", [{"text": "x"}], thinking="low")
    assert "output limit" in str(e.value) and "16000 tokens" in str(e.value) and "thinking" in str(e.value)


def test_an_authors_own_translation_marked_as_one_stage_3_added_is_found():
    from translatio.translate import issues
    # Collini: a French quotation and his own translation, in brackets or a paragraph of its own
    src = "‘Mon drame sera d’être un mathématicien.’ [‘My tragedy will be to be a mathematician.’] [^559]"
    out = "„Mon drame sera d’être un mathématicien.“ [Übers.: „Meine Tragödie wird sein, ein Mathematiker zu sein.“] [^559]"
    assert [x["params"] for x in issues(src, out) if x["code"] == "tr_added"] == [{"label": "Übers."}]
    assert not [x for x in issues("> [Men are left with two religions.]", "> [Die Menschen haben zwei Religionen.]")
                if x["code"] == "tr_added"]
    assert [x["code"] for x in issues("> [Men are left with two religions.]",
                                      "> [Übers.: Die Menschen haben zwei Religionen.]")] == ["tr_added"]
    # one stage 3 set is no finding, kept or with its tags gone
    src = "the <dnt>templum Domini</dnt> <dnt>[Übers.: Tempel des Herrn]</dnt> stood"
    assert issues(src, "der templum Domini [Übers.: Tempel des Herrn] stand") == []


def test_joins_and_splits_by_line_breaks_are_told_and_prose_is_not():
    from translatio import structure as st
    a = ["Text one.[^1]", "Arma virumque cano", "Troiae qui primus", "ab oris", "[^1]: A note.",
         "    Its second paragraph.", "End [p. 12] here."]
    b = ["Text eins.[^1]", "Waffen sing ich\\\nund den Mann\\\nvon Troja", "[^1]: Eine Note.\\\nIhr zweiter Absatz.",
         "Ende [p. 12] hier."]
    assert st.compare(a, b) == ([("join", 1, 4, 1, 2), ("join", 4, 6, 2, 3)], [])
    assert st._joined(a[4:6]) == "[^1]: A note.\\\nIts second paragraph."
    assert st._joined(["Arma", "[p. 3]", "Troiae"]) == "Arma\\\n[p. 3] Troiae"
    # the other way round: split, a note's further paragraph indented
    assert st.compare(b, a) == ([("split", 1, 2, 1, 4), ("split", 2, 3, 4, 6)], [])
    assert st._split(b[2], a[4:6]) == ["[^1]: Eine Note.", "    Ihr zweiter Absatz."]
    # a paragraph of prose split without a line break is only told
    assert st.compare(["One. Two.", "Three."], ["Eins.", "Zwei.", "Drei."]) == ([], [0])
    # lines that agree in number but not in their marks are no join
    assert st.compare(["A.[^1]", "B."], ["A.\\\nB.[^2]"])[0] == []
