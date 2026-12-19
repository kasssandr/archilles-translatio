"""The last position in a text and the bookmarks: kept in the project, found
again after the text changed, apart from the notes."""

TEXT = "# Title\n\n[p. 1]\n\nThe first paragraph of the article.\n\n[p. 2]\n\nThe second paragraph speaks of the temple.\n"


def _project(client):
    pid = client.post("/api/projects", files={"file": ("a.md", TEXT.encode(), "text/markdown")}).json()["id"]
    client.post(f"/api/projects/{pid}/stages/intake/close", json={"next": "master"})
    sha = client.get(f"/api/projects/{pid}/text/master").json()["sha"]
    client.put(f"/api/projects/{pid}/text/master", json={"text": TEXT, "sha": sha})
    return pid


def test_the_last_position_comes_back_and_follows_a_change(client, env):
    pid = _project(client)
    assert client.get(f"/api/projects/{pid}/text/master").json()["last"] is None
    at = TEXT.index("The second")
    r = client.put(f"/api/projects/{pid}/text/master/last", json={"pos": at, "cursor": at + 4})
    assert r.status_code == 200
    last = client.get(f"/api/projects/{pid}/text/master").json()["last"]
    assert last["pos"] == at and last["cursor"] == at + 4

    # text added above: the place moves with its words
    d = client.get(f"/api/projects/{pid}/text/master").json()
    new = TEXT.replace("of the article.", "of the article, now somewhat longer.")
    client.put(f"/api/projects/{pid}/text/master", json={"text": new, "sha": d["sha"]})
    last = client.get(f"/api/projects/{pid}/text/master").json()["last"]
    assert last["pos"] == new.index("The second") and last["cursor"] == last["pos"] + 4
    # another stage keeps a place of its own
    assert client.get(f"/api/projects/{pid}/text/preparation").json()["last"] is None


def test_bookmarks_are_set_named_found_again_and_deleted(client, env):
    pid = _project(client)
    at = TEXT.index("temple")
    b = client.post(f"/api/projects/{pid}/bookmarks", json={"stage": "master", "pos": at}).json()
    assert b["anchor"]["page"] == "2" and b["anchor"]["quote"].startswith("temple")
    client.post(f"/api/projects/{pid}/bookmarks", json={"stage": "master", "pos": TEXT.index("The first"), "label": "start"})
    assert client.patch(f"/api/projects/{pid}/bookmarks/{b['id']}", json={"label": "  Tempel  "}).json()["label"] == "Tempel"

    d = client.get(f"/api/projects/{pid}/text/master").json()
    assert [m["label"] for m in d["bookmarks"]] == ["start", "Tempel"]     # in the order of the text
    assert d["notes"] == []                                                # bookmarks are no notes

    new = "Added at the top.\n\n" + TEXT
    r = client.put(f"/api/projects/{pid}/text/master", json={"text": new, "sha": d["sha"]}).json()
    placed = {m["label"]: m for m in r["bookmarks"]}
    assert placed["Tempel"]["pos"] == new.index("temple") and placed["Tempel"]["found"]

    # the words gone: the bookmark stays, at its old offset, marked as not found
    gone = new.replace("speaks of the temple.", "is short.")
    r = client.put(f"/api/projects/{pid}/text/master", json={"text": gone, "sha": r["sha"]}).json()
    placed = {m["label"]: m for m in r["bookmarks"]}
    assert not placed["Tempel"]["found"] and 0 <= placed["Tempel"]["pos"] <= len(gone)

    client.delete(f"/api/projects/{pid}/bookmarks/{b['id']}")
    assert [m["label"] for m in client.get(f"/api/projects/{pid}/text/master").json()["bookmarks"]] == ["start"]
    assert client.patch(f"/api/projects/{pid}/bookmarks/{b['id']}", json={"label": "x"}).status_code == 409
