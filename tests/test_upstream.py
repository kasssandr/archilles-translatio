"""Corrections for the master: what was corrected in the source text is
offered for the master, without what stage 3 adds to it."""

from translatio import preparation, proposals, upstream
from translatio.project import Project

MASTER = """---
title: The Original
---

[p. 1]

He wrote teh word, ita est, in the margin.[^1]

A verse

and its second line.

[^1]: See "On the Temple and its Builders" at https://example.org/temple.
"""


def _project(env):
    p = Project.create(env / "projects", "a.pdf", b"%PDF", meta={"source_lang": "en", "target_lang": "de"})
    p.add_version("master", MASTER, author="scriptor")
    p.close_stage("master")
    preparation.prepare(p)
    return p


def test_an_untouched_source_text_has_nothing_for_the_master(env):
    p = _project(env)
    assert "<dnt>" in p.working_text("preparation")
    assert upstream.count(p) == 0 and upstream.propose(p) is None


def test_the_source_texts_corrections_go_into_the_master_and_what_is_left_out_stays(env):
    p = _project(env)
    src = p.working_text("preparation")
    src = (src.replace("teh word", "the word")                          # a slip of the transcription
              .replace("A verse\n\nand", "A verse\\\nand")              # the verse in one paragraph
              .replace("ita est", "<dnt>ita est</dnt> <dnt>[Übers.: so ist es]</dnt>")  # stage 3's own
              .replace("in the margin.", "in the margin (gloss).")) # for the translator only
    p.save_working("preparation", src)
    assert upstream.count(p) == 3

    prop = upstream.propose(p)
    hunks = proposals.review(p, prop["id"])["hunks"]
    assert len(hunks) == 3 and not any("Übers." in hk["new"] or "dnt" in hk["new"] for hk in hunks)
    gloss = next(hk["id"] for hk in hunks if "gloss" in hk["new"])
    got = proposals.apply(p, prop["id"], [hk["id"] for hk in hunks if hk["id"] != gloss])
    assert got["accepted"] == 2 and got["of"] == 3

    master = p.working_text("master")
    assert "the word, ita est, in the margin.[^1]" in master and "A verse\\\nand its second line." in master
    assert "gloss" not in master and "<dnt>" not in master and "https://example.org/temple." in master
    assert p.versions("master")[-1]["label"] == "corrections from the source text, 2 of 3 changes"
    # the change left out is not offered again, and the master has moved by nothing new
    assert upstream.count(p) == 0 and upstream.propose(p) is None
    assert p.taken_version("master") == 2 and not preparation.master_moved(p)
    # changed once more, that place is offered again
    p.save_working("preparation", src.replace("(gloss)", "(a gloss)"))
    assert upstream.count(p) == 1


def test_a_change_of_the_master_itself_is_still_news_to_the_source_text(env):
    p = _project(env)
    p.save_working("preparation", p.working_text("preparation").replace("teh word", "the word"))
    p.save_working("master", MASTER.replace("teh word", "the word"))
    assert not preparation.master_moved(p)          # the same correction: nothing new
    p.save_working("master", MASTER.replace("teh word", "the word").replace("A verse", "A line"))
    assert preparation.master_moved(p)
    # a proposal made before the master changed is replaced by the next one
    first = upstream.propose(p)
    assert upstream.propose(p)["id"] != first["id"]
    assert proposals.load(p, first["id"])["status"] == "discarded"


def test_the_project_says_how_many_corrections_wait(client, env):
    p = _project(env)
    p.save_working("preparation", p.working_text("preparation").replace("teh word", "the word"))
    assert client.get(f"/api/projects/{p.data['id']}").json()["upstream"] == 1
    prop = client.post(f"/api/projects/{p.data['id']}/upstream").json()["proposal"]
    assert client.post(f"/api/projects/{p.data['id']}/proposals/{prop}/apply", json={"accept": None}).json()["accepted"] == 1
    assert client.get(f"/api/projects/{p.data['id']}").json()["upstream"] == 0
    assert client.post(f"/api/projects/{p.data['id']}/upstream").json() == {"proposal": None}
