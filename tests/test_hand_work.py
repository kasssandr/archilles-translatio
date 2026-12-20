"""Hand edits are not lost: neither to a change made outside Translatio nor to
a save refused because the text changed meanwhile."""

import json

import pytest

from conftest import make_pdf

HEAD = "---\ntitle: The Original\n---\n\n[p. 1]\n\n"


@pytest.fixture()
def project(env):
    from translatio.project import Project
    p = Project.create(env, "a.pdf", b"%PDF", meta={"source_lang": "en", "target_lang": "de"})
    p.add_version("master", HEAD + "One.\n", author="scriptor")
    return p


def _texts(p, stage="master"):
    return [p.read_version(stage, v["n"]) for v in p.versions(stage)]


# ----- a change made outside --------------------------------------------------

def test_a_change_made_outside_holds_the_hand_edits_it_replaces_first(project):
    p = project
    p.save_working("master", HEAD + "One, by hand.\n")          # typed, not held
    p.working_path("master").write_text(HEAD + "One, from outside.\n", encoding="utf-8")

    n = p.check_external("master")

    vs = p.versions("master")
    assert n == 3 and [v["author"] for v in vs] == ["scriptor", "human", "external"]
    assert vs[1]["label"] == "before a change outside Translatio"
    assert _texts(p)[1:] == [HEAD + "One, by hand.\n", HEAD + "One, from outside.\n"]
    assert p.working_text("master") == HEAD + "One, from outside.\n"


def test_a_change_made_outside_holds_nothing_twice(project):
    p = project
    p.save_working("master", HEAD + "One, by hand.\n")
    p.commit_working("master", "held")                          # the hand edits are in v2
    p.working_path("master").write_text(HEAD + "One, from outside.\n", encoding="utf-8")

    assert p.check_external("master") == 3
    assert [v["author"] for v in p.versions("master")] == ["scriptor", "human", "external"]


def test_a_project_from_before_the_last_written_copy_takes_a_change_as_before(project):
    p = project
    p.save_working("master", HEAD + "One, by hand.\n")
    (p.dir / "master" / "current.md.last").unlink()
    p.working_path("master").write_text(HEAD + "One, from outside.\n", encoding="utf-8")

    assert p.check_external("master") == 2
    assert [v["author"] for v in p.versions("master")] == ["scriptor", "external"]


# ----- a refused save ---------------------------------------------------------

def test_a_refused_save_is_held_as_a_version_and_the_working_copy_kept(project):
    from translatio.project import SaveConflict
    p = project
    base = p.data["working"]["master"]["sha"]
    p.save_working("master", HEAD + "One, window one.\n", base)

    with pytest.raises(SaveConflict) as refused:
        p.save_working("master", HEAD + "One, window two.\n", base)

    n = refused.value.rescued
    assert n == 2 and p.versions("master")[-1]["label"] == "kept from a refused save"
    assert p.read_version("master", n) == HEAD + "One, window two.\n"
    assert p.working_text("master") == HEAD + "One, window one.\n"
    # what the editor shows now is held by the next hold, not lost to the refused text
    assert p.commit_working("master") == 3
    assert p.read_version("master", 3) == HEAD + "One, window one.\n"


def test_a_refused_save_with_nothing_new_holds_nothing(project):
    from translatio.project import SaveConflict
    p = project
    base = p.data["working"]["master"]["sha"]
    p.save_working("master", HEAD + "One, saved.\n", base)

    for text in (HEAD + "One, saved.\n", HEAD + "One.\n"):      # the working copy, a version
        with pytest.raises(SaveConflict) as refused:
            p.save_working("master", text, base)
        assert refused.value.rescued is None
    assert len(p.versions("master")) == 1


def test_a_refused_save_in_a_closed_stage_changes_nothing_that_follows(project):
    from translatio import preparation
    from translatio.project import SaveConflict
    p = project
    p.close_stage("master")
    preparation.prepare(p)
    seen = p.save_working("master", HEAD + "One, corrected.\n")  # what the other window saw
    p.save_working("master", HEAD + "One.\n")                    # and taken back

    with pytest.raises(SaveConflict):
        p.save_working("master", HEAD + "One, other window.\n", seen)

    assert not p.amended("master") and not preparation.master_moved(p)
    assert p.taken_version("master") == 1
    # reopened and closed again with the same text: still the same master
    p.open_stage("master")
    p.close_stage("master")
    assert p.stage("master")["closed_version"] == 3 and not preparation.master_moved(p)


def test_the_editor_learns_which_version_holds_its_refused_text(client, env):
    pdf = make_pdf(env / "sample.pdf")
    r = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes(), "application/pdf")},
                    data={"meta": json.dumps({"source_lang": "en", "target_lang": "de"})})
    pid = r.json()["id"]
    from translatio import settings
    from translatio.project import Project
    p = Project(settings.root() / pid)
    p.add_version("master", HEAD + "One.\n", author="scriptor")
    t = client.get(f"/api/projects/{pid}/text/master").json()

    assert client.put(f"/api/projects/{pid}/text/master",
                      json={"text": HEAD + "One, here.\n", "sha": t["sha"]}).status_code == 200
    stale = client.put(f"/api/projects/{pid}/text/master", json={"text": HEAD + "One, there.\n", "sha": t["sha"]})

    assert stale.status_code == 409 and stale.json()["rescued"] == 2
    after = client.get(f"/api/projects/{pid}/text/master").json()
    assert after["text"] == HEAD + "One, here.\n"
    assert after["versions"][-1]["label"] == "kept from a refused save"
