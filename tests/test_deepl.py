from translatio import deepl


def test_marks_emphasis_and_protected_passages_go_as_tags_and_come_back():
    src = "## The *old* temple"
    xml, saved = deepl.to_xml(src)
    assert xml == "The <i>old</i> temple" and deepl.from_xml("Der <i>alte</i> Tempel", saved) == "## Der *alte* Tempel"

    src = "Strabo says <dnt>τὸ ἱερόν</dnt> & more [p. 12] than **this**.[^3]"
    xml, saved = deepl.to_xml(src)
    assert xml == 'Strabo says <dnt>τὸ ἱερόν</dnt> &amp; more <x i="0"/> than <b>this</b>.<x i="1"/>'
    back = 'Strabo sagt <dnt>τὸ ἱερόν</dnt> &amp; mehr <x i="0"/> als <b>dies</b>.<x i="1"/>'
    assert deepl.from_xml(back, saved) == "Strabo sagt <dnt>τὸ ἱερόν</dnt> & mehr [p. 12] als **dies**.[^3]"


def test_a_reference_before_a_colon_goes_as_a_tag_too():
    xml, saved = deepl.to_xml("widerrufen [^43]: hier, und [^44].")
    assert xml == 'widerrufen <x i="0"/>: hier, und <x i="1"/>.'
    assert deepl.from_xml('revoked <x i="0"/>: here, and <x i="1"/>.', saved) == "revoked[^43]: here, and[^44]."


def test_a_note_definition_keeps_its_marker_in_front():
    xml, saved = deepl.to_xml("[^2]: See *Annales* 3.")
    assert xml == "See <i>Annales</i> 3."
    assert deepl.from_xml("Siehe <i>Annales</i> 3.", saved) == "[^2]: Siehe *Annales* 3."


def test_codes_and_address():
    assert deepl.target_code("de") == "DE" and deepl.target_code("en") == "EN-GB"
    assert deepl.source_code("") is None and deepl.source_code("en") == "EN"
    assert deepl.base_url("k:fx") == "https://api-free.deepl.com" and deepl.base_url("k") == "https://api.deepl.com"
