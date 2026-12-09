from translatio.checks import check, typography


def codes(text, lang=""):
    return [(f["code"], f["params"]) for f in typography(text, 0, lang)]


def test_letters_of_another_script_inside_a_word():
    # a Greek Alpha and a Cyrillic o, invisible to the eye
    found = codes("Der Αpostel und die Kirche von Rоm. Ein ἀνθρωπος bleibt.")
    assert ("mixed_script", {"word": "Αpostel", "chars": "Α"}) in found
    assert ("mixed_script", {"word": "Rоm", "chars": "о"}) in found
    assert len([c for c, _ in found if c == "mixed_script"]) == 2      # pure Greek is no error
    f = typography("Der Αpostel", 0)[0]
    assert f["level"] == "error" and (f["start"], f["end"]) == (4, 11)


def test_digits_ligatures_and_invisible_characters():
    found = codes("Im Kapite1 steht l9l2 und H2O, aber 2nd, 19th, 8vo und 1912 sind gut. Die Oﬃzin­schrift.")
    words = [p["word"] for c, p in found if c == "digit_in_word"]
    assert words == ["Kapite1", "l9l2", "H2O"]
    odd = [p["uni"] for c, p in found if c == "odd_char"]
    assert odd == ["U+FB03", "U+00AD"]
    assert typography("Ein � Zeichen")[0]["level"] == "error"


def test_hyphens_left_from_line_ends_but_not_ein_und_aus():
    found = codes("Die Ver- waltung und die Ein- und Ausfuhr, the pre- and post-war years.")
    assert [p["text"] for c, p in found if c == "hyphen_rest"] == ["Ver- waltung"]


def test_spaces_missing_before_and_doubled():
    found = codes("Das Ende.Neuer Satz, z.B. hier und i.e. dort , dann  weiter ; fertig.")
    assert ("space_missing", {"mark": "."}) in found
    assert len([c for c, _ in found if c == "space_missing"]) == 1     # not z.B. or i.e.
    assert [p["mark"] for c, p in found if c == "space_before"] == [",", ";"]
    assert ("double_space", {}) in found
    # French sets a space before ; : ! ?
    assert codes("Il dit : non ; jamais !", "fr") == []


def test_partners_within_a_paragraph():
    text = ("Ein (offener Satz. Und „ein Zitat ohne Ende.\n\n"
            "Hier ist (alles) „gut“ und »auch« so.\n\n"
            "1) eine Liste\n2) mit Nummern\n\n"
            "English “quote” and [p. 12] a mark and a note[^3] are fine.")
    found = codes(text)
    assert [p["char"] for c, p in found if c == "unpaired"] == ["(", "„“"]


def test_straight_quotes_and_hyphened_ranges_only_where_the_text_is_typographic():
    plain = 'He said "yes" on pp. 12-15.'
    assert codes(plain) == []                                         # a text that sets them so throughout
    mixed = 'Er sagte „ja“ und „nein“ und "vielleicht" (S. 12–15, 21–23, 30–34, aber S. 17-19; 1914-1918).'
    found = codes(mixed)
    assert len([c for c, _ in found if c == "quote_straight"]) == 2
    assert [p["text"] for c, p in found if c == "range_hyphen"] == ["17-19", "1914-1918"]


def test_marks_urls_and_front_matter_are_no_prose():
    text = ("---\nformat_version: 0.8.0\ntitle: Ein  Titel\npagination: x\nlanguage: de\n---\n\n"
            "[p. 12-13] Siehe https://example.org/a.b?c=1,2 und den Text.[^1]\n\n[^1]: Eine Note.\n")
    assert [f for f in check(text) if f["code"] in ("double_space", "space_missing", "range_hyphen", "space_before")] == []


def test_a_habit_stands_once_and_ranges_only_as_a_minority():
    many = " ".join(f"Wort{i}a" for i in range(50))                   # 50 digits inside words
    found = [f for f in typography(many) if f["code"] == "digit_in_word"]
    assert len(found) == 1 and found[0]["params"]["more"] == "49"
    # a text setting hyphens in its ranges throughout is left alone
    assert codes("S. 12-15, 17-19 und 20–22.") == []
    assert [p["text"] for c, p in codes("S. 12–15, 17–19 und 20-22.") if c == "range_hyphen"] == ["20-22"]
    # spaced dots of an omission are no stray space
    assert codes("nobilitate . . . . non modo") == []
