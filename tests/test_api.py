import json

from conftest import make_pdf, wait


def _new_project(client, env):
    pdf = make_pdf(env / "sample.pdf")
    r = client.post("/api/projects", files={"file": ("Sample Article.pdf", pdf.read_bytes(), "application/pdf")},
                    data={"meta": json.dumps({"source_lang": "en", "target_lang": "de"})})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_requests_from_elsewhere_are_refused(env):
    from fastapi.testclient import TestClient
    from translatio.app import app
    bare = TestClient(app)
    assert bare.post("/api/projects").status_code == 403
    assert bare.get("/api/projects", headers={"host": "evil.example"}).status_code == 403


def test_project_from_pdf_to_master_versions(client, env):
    pid = _new_project(client, env)
    proj = client.get(f"/api/projects/{pid}").json()
    assert proj["stages"]["intake"]["status"] == "open"
    assert proj["target_lang"] == "de"

    job = client.post(f"/api/projects/{pid}/scriptor").json()
    done = wait(client, job["id"])
    assert done["status"] == "done", done
    t = client.get(f"/api/projects/{pid}/text/master").json()
    assert "temple" in t["text"]
    assert t["versions"][0]["author"] == "scriptor"

    # an edit in Translatio, then held as a version
    edited = t["text"].replace("temple", "sanctuary")
    r = client.put(f"/api/projects/{pid}/text/master", json={"text": edited, "sha": t["sha"]})
    assert r.status_code == 200
    stale = client.put(f"/api/projects/{pid}/text/master", json={"text": edited, "sha": t["sha"]})
    assert stale.status_code == 409          # the sha moved on: no blind overwrite
    c = client.post(f"/api/projects/{pid}/text/master/commit", json={"label": "my fix"}).json()
    assert c["version"] == 2
    d = client.get(f"/api/projects/{pid}/text/master/diff", params={"a": 1, "b": "2"}).json()
    assert any("sanctuary" in h["new"] for h in d["hunks"])

    # a change made outside comes in as a version of its own
    from translatio import settings
    work = settings.root() / pid / "master" / "current.md"
    work.write_text(edited.replace("builders", "masons"), encoding="utf-8")
    t2 = client.get(f"/api/projects/{pid}/text/master").json()
    assert t2["external"] == 3 and t2["versions"][-1]["author"] == "external"

    # a note keeps its place
    i = t2["text"].index("masons")
    note = client.post(f"/api/projects/{pid}/notes",
                       json={"stage": "master", "text": "check", "start": i, "end": i + 6}).json()
    t3 = client.get(f"/api/projects/{pid}/text/master").json()
    placed = [n for n in t3["notes"] if n["id"] == note["id"]][0]
    assert t3["text"][placed["span"][0]:placed["span"][1]] == "masons"

    # pages, page image and layout
    info = client.get(f"/api/projects/{pid}/pages").json()
    assert info["count"] == 3
    png = client.get(f"/api/projects/{pid}/pages/1.png", params={"w": 400})
    assert png.headers["content-type"] == "image/png"
    lay = client.get(f"/api/projects/{pid}/layout").json()
    assert lay and all(0 <= x["y"] <= 1 for x in lay)

    # closing the stage holds the working copy; reopening marks later stages stale
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})
    s = client.get(f"/api/projects/{pid}").json()["stages"]
    assert s["master"]["status"] == "done" and s["preparation"]["status"] == "open"
    client.post(f"/api/projects/{pid}/stages/master/open")
    s = client.get(f"/api/projects/{pid}").json()["stages"]
    assert s["preparation"]["status"] == "stale"


def test_page_correction_with_guard(client, env, monkeypatch):
    pid = _new_project(client, env)
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    text = client.get(f"/api/projects/{pid}/text/master").json()["text"]
    from translatio import correction, models
    labels = correction.page_labels(text)
    assert labels

    calls = []

    def fake(provider, conf, model, system, parts, **kw):
        user = parts[-1]["text"]
        sec = user.split("\n", 1)[1].split("\n\nNOTES:")[0]
        calls.append(sec)
        if len(calls) == 2:      # the second page loses its page mark: refused
            sec = sec.replace("[p. ", "[page ")
        return models.Reply(json.dumps({"text": sec.replace("temple", "Temple"),
                                        "questions": [{"quote": "builders", "question": "Builders or masons?"}]}),
                            100, 50)

    monkeypatch.setattr(models, "complete", fake)
    est = client.post(f"/api/projects/{pid}/correction/estimate", json={"scope": "all"}).json()
    assert est["pages"] == len(labels) and est["tokens_in"] > 0
    job = client.post(f"/api/projects/{pid}/correction", json={"scope": "all"}).json()
    res = wait(client, job["id"])
    assert res["status"] == "done", res
    out = res["result"]
    assert len(out["failures"]) == 1 and "marks" in out["failures"][0]["reason"]
    review = client.get(f"/api/projects/{pid}/proposals/{out['proposal']}").json()
    assert not review["stale"] and review["hunks"]
    first = [review["hunks"][0]["id"]]
    applied = client.post(f"/api/projects/{pid}/proposals/{out['proposal']}/apply", json={"accept": first}).json()
    assert applied["accepted"] == 1
    t = client.get(f"/api/projects/{pid}/text/master").json()
    assert t["text"].count("Temple") == 1
    assert any(n["kind"] == "question" for n in t["notes"])


def test_a_new_scriptor_run_holds_unsaved_edits_first(client, env):
    pid = _new_project(client, env)
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    t = client.get(f"/api/projects/{pid}/text/master").json()
    edited = t["text"].replace("temple", "sanctuary")
    client.put(f"/api/projects/{pid}/text/master", json={"text": edited, "sha": t["sha"]})

    done = wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    assert done["result"]["held"] == 2 and done["result"]["version"] == 3
    vs = client.get(f"/api/projects/{pid}/text/master").json()["versions"]
    assert [v["author"] for v in vs] == ["scriptor", "human", "scriptor"]
    assert "sanctuary" in client.get(f"/api/projects/{pid}/text/master/versions/2").json()["text"]


def test_the_interface_is_revalidated_on_every_load(client):
    for path in ("/", "/static/app.js", "/static/editor.js"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_preparation_stage_passages_names_and_briefing(client, env, monkeypatch):
    from translatio import models
    pid = _new_project(client, env)
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    t = client.get(f"/api/projects/{pid}/text/master").json()
    text = t["text"].replace("old temple", "old temple (templum Domini) of Johanan", 1)
    client.put(f"/api/projects/{pid}/text/master", json={"text": text, "sha": t["sha"]})
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})

    # the first version: Scriptor's translation profile of the closed master
    v = client.post(f"/api/projects/{pid}/preparation/prepare").json()["version"]
    assert v == 1
    tpl = client.get(f"/api/projects/{pid}/text/preparation").json()
    assert "templum Domini" in tpl["text"] and tpl["versions"][0]["master"] == 2

    def fake(provider, conf, model, system, parts, **kw):
        assert "into German" in system or "German" in system
        body = parts[-1]["text"]
        out = {"passages": [], "names": []}
        if "templum Domini" in body:
            out["passages"].append({"quote": "templum Domini", "lang": "la", "translation": "Tempel des Herrn"})
            out["passages"].append({"quote": "not in the text", "lang": "la", "translation": "x"})
            out["names"] += [{"name": "Johanan", "form": "Jochanan", "kind": "person"},
                             {"name": "R. Johanan", "form": "Rabbi Jochanan", "kind": "person"},
                             {"name": "Mongols", "form": "Mongolen", "kind": "people"}]
        if system.startswith("You are given names"):
            listing = json.loads(body)
            # groups the spellings of Johanan, leaves Mongols out: it must stay
            out = {"groups": [{"ids": [e["id"] for e in listing if "Johanan" in e["variants"][0]],
                               "form": "Jochanan", "kind": "person"}]}
        return models.Reply(json.dumps(out), 100, 20)

    monkeypatch.setattr(models, "complete", fake)
    est = client.post(f"/api/projects/{pid}/preparation/scan/estimate").json()
    assert est["chunks"] >= 1 and est["tokens_in"] > 0
    done = wait(client, client.post(f"/api/projects/{pid}/preparation/scan").json()["id"])
    assert done["status"] == "done", done.get("error")
    assert done["result"]["passages"] == 1 and done["result"]["names"] == 3
    plan = client.get(f"/api/projects/{pid}/preparation/plan").json()
    assert plan["label"] == "Übers." and plan["passages"][0]["lang"] == "la"
    assert [(n["variants"], n["form"]) for n in plan["names"]] == [
        (["Johanan", "R. Johanan"], "Jochanan"), (["Mongols"], "Mongolen")]

    # apply: protected, translation beside it, briefing with the name
    r = client.post(f"/api/projects/{pid}/preparation/apply").json()
    assert r["version"] and r["applied"] == 1
    tpl = client.get(f"/api/projects/{pid}/text/preparation").json()["text"]
    assert "<dnt>templum Domini</dnt> <dnt>[Übers.: Tempel des Herrn]</dnt>" in tpl
    brief = client.get(f"/api/projects/{pid}/preparation/briefing").json()["text"]
    assert "Johanan / R. Johanan -> Jochanan" in brief and "Target language: German" in brief
    assert "[Übers.: …]" in brief and "never put that label in front of it" in brief

    # Latin off: the passage stays protected, the translation goes; repeatable
    plan["third"]["langs"] = {"la": False}
    client.put(f"/api/projects/{pid}/preparation/plan", json=plan)
    client.post(f"/api/projects/{pid}/preparation/apply")
    tpl = client.get(f"/api/projects/{pid}/text/preparation").json()["text"]
    assert "<dnt>templum Domini</dnt>" in tpl and "Tempel des Herrn" not in tpl
    # no translation beside a passage: the briefing names none, nor its label
    brief = client.get(f"/api/projects/{pid}/preparation/briefing").json()["text"]
    assert "6. A passage in a third language is protected with <dnt>. Keep it" in brief and "Übers." not in brief
    # an exception for this passage brings it back
    plan["passages"][0]["override"] = True
    client.put(f"/api/projects/{pid}/preparation/plan", json=plan)
    client.post(f"/api/projects/{pid}/preparation/apply")
    tpl = client.get(f"/api/projects/{pid}/text/preparation").json()["text"]
    assert tpl.count("[Übers.: Tempel des Herrn]") == 1

    # closing the stage writes the briefing into the project
    client.post(f"/api/projects/{pid}/stages/preparation/close", json={"next": "translation"})
    from translatio import settings
    assert "Jochanan" in (settings.root() / pid / "preparation" / "briefing.md").read_text(encoding="utf-8")


def test_info_tells_whether_the_server_runs_old_code(client, monkeypatch):
    from translatio import app as appmod
    assert client.get("/api/info").json()["stale"] is False
    monkeypatch.setattr(appmod, "_STARTED_WITH", appmod._STARTED_WITH - 10)
    assert client.get("/api/info").json()["stale"] is True


def _to_preparation(client, env):
    pid = _new_project(client, env)
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})
    client.post(f"/api/projects/{pid}/preparation/prepare")
    t = client.get(f"/api/projects/{pid}/text/preparation").json()
    front = t["text"][:t["text"].index("---\n", 4) + 4]
    body = ("\n[p. 11]\n\n# The temple\n\nThe old temple stood by the harbour.[^1] Its builders came from afar.\n\n"
            "The market lay beside the theatre, as <dnt>Strabo, Geography</dnt> tells.\n\n"
            "The senate met in the basilica.[^2]\n\n[p. 12]\n\nThe aqueduct crossed the river.\n\n"
            "The garden lay beside the aqueduct, see p. 30.\n\n[^1]: On the harbour see Smith.\n\n"
            "[^2]: The basilica was new.\n")
    client.put(f"/api/projects/{pid}/text/preparation", json={"text": front + body, "sha": t["sha"]})
    client.post(f"/api/projects/{pid}/stages/preparation/close", json={"next": "translation"})
    return pid


def test_translation_run_guards_resume_and_findings(client, env, monkeypatch):
    from translatio import models, translate
    pid = _to_preparation(client, env)
    src = client.get(f"/api/projects/{pid}/text/preparation").json()["text"]
    _, pars = translate.split(src)
    assert client.get(f"/api/projects/{pid}/translation/status").json()["run"] is None
    est = client.post(f"/api/projects/{pid}/translation/estimate").json()
    assert est["paragraphs"] > 0 and est["batches"] >= 1

    calls = {"n": 0}

    def fake(provider, conf, model, system, parts, **kw):
        assert "===PARAGRAPH_BREAK===" in system and "German" in system
        calls["n"] += 1
        if calls["n"] == 2:
            raise models.QuotaError("HTTP 429, quota used up")
        batch = translate.SPLIT.split(parts[-1]["text"])
        out = []
        for p in batch:
            t = p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p
            if "[^1]" in p and not p.startswith("[^1]:"):
                t += "\n[^1]: an invented note"            # must be dropped
            out.append(t + " (see [p. 999])")               # an invented page mark
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 10, 10)

    monkeypatch.setattr(models, "complete", fake)
    monkeypatch.setattr(translate, "BATCH", 3)
    done = wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    assert done["status"] == "done" and done["result"]["stopped"] == "quota" and done["result"]["left"] > 0
    st = client.get(f"/api/projects/{pid}/translation/status").json()["run"]
    assert 0 < st["done"] < st["total"]
    # an incomplete run is not taken without the person's word
    assert client.post(f"/api/projects/{pid}/translation/assemble", json={}).status_code == 400

    # continue: only what is open is sent
    done = wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    assert done["result"]["left"] == 0 and done["result"]["version"] == 1
    tr = client.get(f"/api/projects/{pid}/text/translation").json()
    text = tr["text"]
    assert "<dnt>" not in text and "[p. 999]" not in text and "p. 999" in text
    assert "an invented note" not in text
    assert text.count("DE ") == sum(1 for p in pars if translate._todo(p))
    assert not [f for f in tr["findings"] if f["code"].startswith("tr_")]
    # a note reference lost by hand is found against the source text
    i = text.index("[^1]")
    r = client.put(f"/api/projects/{pid}/text/translation", json={"text": text[:i] + text[i + 4:], "sha": tr["sha"]}).json()
    assert any(f["code"] == "tr_notes" for f in r["findings"])
    # a page mark set by hand on a line of its own is no paragraph: the
    # paragraphs stay paired, and the lost note is still found
    j = text.index("DE ")
    hand = text[:i] + text[i + 4:]
    hand = hand[:j] + "[p. 467]\n\n" + hand[j:]
    r = client.put(f"/api/projects/{pid}/text/translation", json={"text": hand, "sha": r["sha"]}).json()
    codes = [f["code"] for f in r["findings"]]
    assert "tr_count" not in codes and "tr_notes" in codes


def test_a_wrong_paragraph_count_halves_the_batch(client, env, monkeypatch):
    from translatio import models, translate
    pid = _to_preparation(client, env)
    seen = []

    def fake(provider, conf, model, system, parts, **kw):
        batch = translate.SPLIT.split(parts[-1]["text"])
        seen.append(len(batch))
        if len(batch) > 1:
            return models.Reply("DE everything at once", 1, 1)   # one paragraph for many
        return models.Reply("DE " + batch[0], 1, 1)

    monkeypatch.setattr(models, "complete", fake)
    done = wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    assert done["result"]["left"] == 0
    # halved, not paragraph by paragraph: fewer requests than paragraphs
    n = seen[0]
    assert n > 1 and seen[1] == n // 2 and seen[-1] == 1 and len(seen) < 2 * n
    assert "everything at once" not in client.get(f"/api/projects/{pid}/text/translation").json()["text"]


def test_a_paragraph_that_is_no_translation_is_not_taken(client, env, monkeypatch):
    """The count is right, but one paragraph is the model's reasoning: the
    batch is halved like a wrong count, and the paragraph, still no
    translation alone, stays open for the run to be continued."""
    from translatio import models, translate
    pid = _to_preparation(client, env)
    seen, kws = [], []

    def fake(provider, conf, model, system, parts, **kw):
        kws.append(kw)
        batch = translate.SPLIT.split(parts[-1]["text"])
        seen.append(len(batch))
        out = ["Wait, rule 3 says the user wants this kept." if "harbour" in p and not p.startswith("[^")
               else "DE " + p for p in batch]
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 1, 1)

    monkeypatch.setattr(models, "complete", fake)
    job_id = client.post(f"/api/projects/{pid}/translation/run").json()["id"]
    done = wait(client, job_id)
    assert all(k.get("thinking") == "low" for k in kws)
    # the progress bar's events: from nothing to all but the one left open
    from translatio import jobs
    bar = [e for e in jobs.get(job_id).events if e["message"] == "progress"]
    total = bar[0]["total"]
    assert bar[0]["done"] == 0 and bar[0]["unit"] == "paragraphs"
    assert [e["done"] for e in bar] == sorted(e["done"] for e in bar)
    assert bar[-1] == {**bar[-1], "done": total - 1, "failed": 1, "total": total}
    assert done["result"]["left"] == 1 and done["result"]["version"] is None
    assert seen[0] > 1 and 1 in seen and len(seen) < 2 * seen[0]
    from translatio import settings
    from translatio.project import Project
    run = translate.load_run(Project(settings.root() / pid))
    failed = [x for x in run["segments"] if x["status"] == "failed"]
    assert len(failed) == 1 and "harbour" in failed[0]["src"] and "tr_reasoning" in failed[0]["error"]
    assert not any("Wait" in (x["out"] or "") for x in run["segments"])


def _translated(client, env, monkeypatch):
    from translatio import models, translate
    pid = _to_preparation(client, env)

    def fake(provider, conf, model, system, parts, **kw):
        batch = translate.SPLIT.split(parts[-1]["text"])
        out = [p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p for p in batch]
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 10, 10)

    monkeypatch.setattr(models, "complete", fake)
    wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    return pid


def test_the_translation_keeps_a_blank_line_after_the_header(client, env, monkeypatch):
    pid = _translated(client, env, monkeypatch)
    text = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    assert "---\n\n[p. 11]" in text


def test_parallel_view_paragraphs_one_to_one(client, env, monkeypatch):
    from translatio import translate
    pid = _translated(client, env, monkeypatch)
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()
    _, pars = translate.split(client.get(f"/api/projects/{pid}/text/translation").json()["text"])
    assert len(view["paragraphs"]) == len(pars) and not view["outdated"]
    first = next(x for x in view["paragraphs"] if "harbour" in x["src"] and not x["src"].startswith("[^"))
    assert "[^1]" in first["src"] and first["plain"] == "The old temple stood by the harbour. Its builders came from afar."
    assert [x for x in view["paragraphs"] if x["marks_only"]][0]["src"] == "[p. 11]"
    strabo = next(x for x in view["paragraphs"] if "Strabo" in x["src"])
    assert "<dnt>" not in strabo["plain"]


def test_a_slip_of_the_source_text_is_corrected_beside_the_translation(client, env, monkeypatch):
    pid = _translated(client, env, monkeypatch)
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()["paragraphs"]
    i = next(k for k, x in enumerate(view) if x["src"].startswith("The senate"))
    fixed = view[i]["src"].replace("The senate", "The Senate", 1)
    before = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    n = len(client.get(f"/api/projects/{pid}/text/preparation").json()["versions"])

    r = client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/source", json={"text": fixed}).json()
    assert r["src"] == fixed and r["plain"] == "The Senate met in the basilica." and r["upstream"] >= 1
    # into the source text, as a version of its own; the translation untouched
    prep = client.get(f"/api/projects/{pid}/text/preparation").json()
    assert fixed in prep["text"] and len(prep["versions"]) == n + 1
    assert prep["versions"][-1]["label"] == f"paragraph {i + 1} corrected beside the translation"
    assert client.get(f"/api/projects/{pid}/text/translation").json()["text"] == before
    # the run follows: nothing to translate anew
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()
    assert not view["outdated"] and view["paragraphs"][i]["src"] == fixed
    st = client.get(f"/api/projects/{pid}/translation/status").json()["run"]
    assert not st["outdated"] and st["changed"] == 0
    # the same text again holds nothing; a blank line is refused
    assert client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/source", json={"text": fixed}).json()["version"] is None
    bad = client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/source", json={"text": "The Senate met.\n\nIn the basilica."})
    assert bad.status_code == 400 and "stage 3" in bad.json()["detail"]
    # and the correction is offered for the master
    prop = client.post(f"/api/projects/{pid}/upstream").json()["proposal"]
    assert any("Senate" in hk["new"] for hk in client.get(f"/api/projects/{pid}/proposals/{prop}").json()["hunks"])


def _verses_translated(client, env, monkeypatch):
    """A source text with verses and a note of two paragraphs, translated; the
    translation then joins both by line breaks."""
    from translatio import models, translate
    pid = _new_project(client, env)
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})
    client.post(f"/api/projects/{pid}/preparation/prepare")
    t = client.get(f"/api/projects/{pid}/text/preparation").json()
    front = t["text"][:t["text"].index("---\n", 4) + 4]
    body = ("\n[p. 11]\n\n# The temple\n\nThe old temple stood by the harbour.[^1]\n\nArma virumque cano\n\n"
            "Troiae qui primus ab oris\n\nThe senate met in the basilica.\n\n[^1]: On the harbour see Smith.\n\n"
            "    And on its builders, Jones.\n")
    client.put(f"/api/projects/{pid}/text/preparation", json={"text": front + body, "sha": t["sha"]})
    client.post(f"/api/projects/{pid}/stages/preparation/close", json={"next": "translation"})

    def fake(provider, conf, model, system, parts, **kw):
        batch = translate.SPLIT.split(parts[-1]["text"])
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join("DE " + x for x in batch), 10, 10)

    monkeypatch.setattr(models, "complete", fake)
    wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    t = client.get(f"/api/projects/{pid}/text/translation").json()
    front = t["text"][:t["text"].index("---\n", 4) + 4]
    joined = ("\n[p. 11]\n\n# Der Tempel\n\nDer alte Tempel stand am Hafen.[^1]\n\nWaffen sing ich\\\n"
              "und den Mann von Troja\n\nDer Senat tagte in der Basilika.\n\n[^1]: Zum Hafen siehe Smith.\\\n"
              "Und zu seinen Erbauern Jones.\n")
    client.put(f"/api/projects/{pid}/text/translation", json={"text": front + joined, "sha": t["sha"]})
    return pid


def test_verses_and_a_note_joined_in_the_translation_are_joined_in_the_source_text(client, env, monkeypatch):
    from translatio import translate
    pid = _verses_translated(client, env, monkeypatch)
    before = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()["paragraphs"]
    assert len([x for x in view if not x["marks_only"]]) == 7

    got = client.get(f"/api/projects/{pid}/translation/structure").json()
    assert (got["source"], got["translation"], got["unclear"]) == (7, 5, [])
    assert [(c["kind"], c["at"], len(c["src"])) for c in got["changes"]] == [("join", 4, 2), ("join", 7, 2)]
    assert got["changes"][0]["tr"] == ["Waffen sing ich\\\nund den Mann von Troja"]
    # what changed meanwhile is not taken
    assert client.post(f"/api/projects/{pid}/translation/structure", json={"sig": "old"}).status_code == 409

    r = client.post(f"/api/projects/{pid}/translation/structure", json={"sig": got["sig"]}).json()
    assert r["version"] and (r["joined"], r["split"]) == (2, 0)
    src = client.get(f"/api/projects/{pid}/text/preparation").json()["text"]
    assert "Arma virumque cano\\\nTroiae qui primus ab oris\n" in src
    assert "[^1]: On the harbour see Smith.\\\nAnd on its builders, Jones.\n" in src
    # the translation untouched; the two pair again, and nothing is to be translated anew
    assert client.get(f"/api/projects/{pid}/text/translation").json()["text"] == before
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()
    assert not view["outdated"] and len([x for x in view["paragraphs"] if not x["marks_only"]]) == 5
    st = client.get(f"/api/projects/{pid}/translation/status").json()["run"]
    assert not st["outdated"] and st["changed"] == 0
    assert client.get(f"/api/projects/{pid}/translation/structure").json()["changes"] == []
    assert not [f for f in translate.findings(_proj(env, pid), before) if f["code"] == "tr_count"]
    # and the master is offered the joined lines
    prop = client.post(f"/api/projects/{pid}/upstream").json()["proposal"]
    assert any("cano\\\nTroiae" in hk["new"] for hk in client.get(f"/api/projects/{pid}/proposals/{prop}").json()["hunks"])


def _proj(env, pid):
    from translatio.project import Project
    return Project(env / "projects" / pid)


def test_one_paragraph_anew_with_a_remark_and_another_model(client, env, monkeypatch):
    from translatio import models, settings
    pid = _translated(client, env, monkeypatch)
    settings.save({"providers": {"anthropic": {"api_key": "k"}}})
    seen = {}

    def fake(provider, conf, model, system, parts, **kw):
        seen.update(provider=provider, model=model, system=system, text=parts[-1]["text"])
        return models.Reply("Der Senat versammelte sich in der Basilika.[^2]", 7, 9)

    monkeypatch.setattr(models, "complete", fake)
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()["paragraphs"]
    i = next(k for k, x in enumerate(view) if x["src"].startswith("The senate"))
    est = client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/estimate",
                      json={"note": "less stiff", "provider": "anthropic", "model": "claude-x"}).json()
    assert est["model"] == "claude-x" and est["tokens_in"] > 0
    before = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    r = client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/translate",
                    json={"note": "less stiff", "current": "DE The senate met", "provider": "anthropic",
                          "model": "claude-x"}).json()
    assert r["text"] == "Der Senat versammelte sich in der Basilika.[^2]" and r["issues"] == []
    assert seen["provider"] == "anthropic" and seen["model"] == "claude-x"
    assert "less stiff" in seen["system"] and "DE The senate met" in seen["system"]
    assert seen["text"].startswith("The senate met")
    # a proposal only: the text is untouched until the person takes it
    assert client.get(f"/api/projects/{pid}/text/translation").json()["text"] == before

    def quota(*a, **kw):
        raise models.QuotaError("HTTP 429: per day")
    monkeypatch.setattr(models, "complete", quota)
    assert client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/translate", json={}).status_code == 429


def test_paste_puts_the_marks_back(client, env, monkeypatch):
    pid = _translated(client, env, monkeypatch)
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()["paragraphs"]
    i = next(k for k, x in enumerate(view) if x["src"].startswith("The old temple"))
    r = client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/paste",
                    json={"text": "Der alte Tempel stand am Hafen. Seine Erbauer kamen von weit her."}).json()
    assert r["text"] == "Der alte Tempel stand am Hafen.[^1] Seine Erbauer kamen von weit her."
    assert r["placed"] == 1 and r["issues"] == []
    d = next(k for k, x in enumerate(view) if x["src"].startswith("[^1]:"))
    r = client.post(f"/api/projects/{pid}/translation/paragraphs/{d}/paste", json={"text": "Zum Hafen siehe Smith."}).json()
    assert r["text"] == "[^1]: Zum Hafen siehe Smith." and r["issues"] == []


def test_bibliography_and_index_stay_in_the_original(client, env, monkeypatch):
    from translatio import models, translate
    pid = _new_project(client, env)
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})
    client.post(f"/api/projects/{pid}/preparation/prepare")
    t = client.get(f"/api/projects/{pid}/text/preparation").json()
    front = t["text"][:t["text"].index("---\n", 4) + 4]
    body = ("\n[p. 11]\n\n# The temple\n\nThe old temple stood by the harbour.[^1]\n\n"
            "[region: bibliography]\n\n# Works cited\n\nSmith, J., The Harbour (London 1990).\n\n"
            "[region: index]\n\n# Index\n\nharbour, 11\n\n[^1]: On the harbour see Smith.\n")
    client.put(f"/api/projects/{pid}/text/preparation", json={"text": front + body, "sha": t["sha"]})
    client.post(f"/api/projects/{pid}/stages/preparation/close", json={"next": "translation"})
    est = client.post(f"/api/projects/{pid}/translation/estimate").json()
    assert est["paragraphs"] == 3 and est["original"] == 4
    sent = []

    def fake(provider, conf, model, system, parts, **kw):
        batch = translate.SPLIT.split(parts[-1]["text"])
        sent.extend(batch)
        out = [p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p for p in batch]
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 10, 10)

    monkeypatch.setattr(models, "complete", fake)
    done = wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    assert done["result"]["left"] == 0 and done["result"]["version"]
    # the note at the end, after the index, is translated all the same
    assert sent == ["# The temple", "The old temple stood by the harbour.[^1]", "[^1]: On the harbour see Smith."]
    text = client.get(f"/api/projects/{pid}/text/translation").json()
    assert "# Works cited\n\nSmith, J., The Harbour (London 1990).\n\n[region: index]\n\n# Index\n\nharbour, 11" in text["text"]
    assert "[^1]: DE On the harbour" in text["text"]
    assert not [f for f in text["findings"] if f["level"] == "error"]
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()["paragraphs"]
    assert [x["src"] for x in view if x["original"]] == ["# Works cited", "Smith, J., The Harbour (London 1990).",
                                                         "# Index", "harbour, 11"]


def test_a_changed_source_text_translates_only_what_changed(client, env, monkeypatch):
    from translatio import models, translate
    pid = _translated(client, env, monkeypatch)
    # an edit by hand in the translation survives
    tr = client.get(f"/api/projects/{pid}/text/translation").json()
    edited = tr["text"].replace("DE The aqueduct crossed the river.", "Der Aquädukt überquerte den Fluss.")
    client.put(f"/api/projects/{pid}/text/translation", json={"text": edited, "sha": tr["sha"]})
    # the source text changes in one paragraph
    client.post(f"/api/projects/{pid}/stages/preparation/open")
    t = client.get(f"/api/projects/{pid}/text/preparation").json()
    client.put(f"/api/projects/{pid}/text/preparation",
               json={"text": t["text"].replace("The senate met in the basilica.", "The senate met in the curia."), "sha": t["sha"]})
    client.post(f"/api/projects/{pid}/stages/preparation/close", json={"next": "translation"})
    st = client.get(f"/api/projects/{pid}/translation/status").json()["run"]
    assert st["outdated"] and st["changed"] == 1
    assert client.post(f"/api/projects/{pid}/translation/estimate").json()["paragraphs"] == 1
    sent = []

    def fake(provider, conf, model, system, parts, **kw):
        sent.append(parts[-1]["text"])
        return models.Reply("Der Senat tagte in der Kurie.[^2]", 1, 1)

    monkeypatch.setattr(models, "complete", fake)
    done = wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    assert done["result"]["left"] == 0 and sent == ["The senate met in the curia.[^2]"]
    text = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    assert "Der Senat tagte in der Kurie.[^2]" in text and "Der Aquädukt überquerte den Fluss." in text
    assert "basilica.[^2]" not in text.split("[^1]:")[0]
    assert not client.get(f"/api/projects/{pid}/translation/paragraphs").json()["outdated"]


def test_an_epub_goes_the_same_way_without_page_images(client, env, monkeypatch):
    from test_readers import make_epub
    from translatio import models, translate
    ch = ('<h1>The Temple</h1><p><span epub:type="pagebreak" title="5"/>The old temple stood by the harbour.'
          '<a epub:type="noteref" href="#n1">1</a> Its builders came from afar.</p>'
          '<aside epub:type="footnote" id="n1"><p>On the harbour see Smith.</p></aside>')
    path = make_epub(env / "book.epub", {"ch.xhtml": ch}, title="The Temple Book", creator="Ann Author")
    r = client.post("/api/projects", files={"file": ("book.epub", path.read_bytes(), "application/epub+zip")},
                    data={"meta": json.dumps({"target_lang": "de"})})
    assert r.status_code == 200, r.text
    p = r.json()
    pid = p["id"]
    assert p["title"] == "The Temple Book" and p["author"] == "Ann Author" and p["source_lang"] == "en"
    assert client.get(f"/api/projects/{pid}/pages").json()["count"] == 0
    assert client.get(f"/api/projects/{pid}/pages/1.png").status_code == 404
    done = wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    assert done["status"] == "done", done
    t = client.get(f"/api/projects/{pid}/text/master").json()
    assert t["versions"][0]["author"] == "translatio"
    assert "[p. 5]" in t["text"] and "harbour. [^1] Its" in t["text"] and "[^1]: On the harbour see Smith." in t["text"]
    assert not [f for f in t["findings"] if f["level"] == "error"]
    assert client.get(f"/api/projects/{pid}/layout").json() == []
    assert client.post(f"/api/projects/{pid}/correction/estimate", json={"scope": "all"}).status_code == 400

    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})
    client.post(f"/api/projects/{pid}/preparation/prepare")
    client.post(f"/api/projects/{pid}/stages/preparation/close", json={"next": "translation"})

    def fake(provider, conf, model, system, parts, **kw):
        batch = translate.SPLIT.split(parts[-1]["text"])
        out = [p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p for p in batch]
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 1, 1)

    monkeypatch.setattr(models, "complete", fake)
    done = wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    assert done["result"]["left"] == 0
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()["paragraphs"]
    assert any("harbour" in x["src"] for x in view)


def test_a_file_translatio_cannot_read_is_refused(client, env):
    r = client.post("/api/projects", files={"file": ("x.odt", b"x", "application/octet-stream")}, data={"meta": "{}"})
    assert r.status_code == 415


def test_production_sets_the_translation_as_ordered(client, env, monkeypatch):
    import pymupdf
    pid = _translated(client, env, monkeypatch)
    assert client.get("/api/settings").json()["output_dir"].endswith("Output")
    s = client.get(f"/api/projects/{pid}/production?lang=de").json()
    assert s["ready"] and s["has_pages"] and s["enrichments"] == 0
    # The fake translation puts its mark before the heading too: no heading
    # opens the text, and the files are named by the intake's title.
    assert s["order"]["title"] == ""
    assert [i["name"] for i in s["plan"]] == ["Sample Article (Neuumbruch).pdf"]

    s = client.put(f"/api/projects/{pid}/production/order?lang=de", json={
        "texts": ["reading", "study"], "settings": ["reflow", "parallel", "bogus"],
        "files": ["md", "pdf", "epub", "docx"], "title": "Der Tempel"}).json()
    # Without enrichments both versions are one text, made once and not named.
    assert [i["name"] for i in s["plan"]] == [
        "Der Tempel.md", "Sample Article (Master).md", "Der Tempel (Neuumbruch).pdf",
        "Der Tempel (Synopse, Zusatzseiten).pdf", "Der Tempel.epub", "Der Tempel.docx"]

    job = wait(client, client.post(f"/api/projects/{pid}/production/run", json={"lang": "de"}).json()["id"])
    assert job["status"] == "done", job
    assert job["result"]["failed"] == [] and len(job["result"]["made"]) == 6
    s = client.get(f"/api/projects/{pid}/production?lang=de").json()
    assert all(m["exists"] and m["current"] for m in s["made"])

    out = env / "projects" / "Output"
    md = (out / "Der Tempel.md").read_text(encoding="utf-8")
    assert 'title: "Der Tempel"' in md and 'language: "de"' in md and 'original_language: "en"' in md
    assert "original_title:" in md and (out / "Der Tempel.md.pagination.json").is_file()
    assert "DE The old temple" not in (out / "Sample Article (Master).md").read_text(encoding="utf-8")
    pdf = pymupdf.open(out / "Der Tempel (Neuumbruch).pdf")
    assert "Der Tempel" in pdf[0].get_text()
    assert "Original: " in pdf[1].get_text() and "Der Tempel.md" in pdf[1].get_text()

    r = client.get(f"/api/projects/{pid}/production/file", params={"name": "Der Tempel (Neuumbruch).pdf"})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    assert r.headers["content-disposition"].startswith("inline")
    assert client.get(f"/api/projects/{pid}/production/file", params={"name": "../project.json"}).status_code == 404


def test_production_names_the_editions_where_the_text_is_enriched(client, env, monkeypatch):
    from translatio import production
    pid = _translated(client, env, monkeypatch)
    t = client.get(f"/api/projects/{pid}/text/translation").json()
    text = t["text"].replace("Its builders", "Its builders [Übers.: its masons]", 1)
    client.put(f"/api/projects/{pid}/text/translation", json={"text": text, "sha": t["sha"]})
    client.post(f"/api/projects/{pid}/text/translation/commit", json={"label": "enriched"})
    s = client.put(f"/api/projects/{pid}/production/order?lang=en", json={
        "texts": ["reading", "study"], "settings": ["page_for_page", "tablet"], "files": ["pdf", "epub"]}).json()
    assert s["enrichments"] == 1
    assert [i["name"] for i in s["plan"]] == [
        "Sample Article (reading edition, page for page).pdf", "Sample Article (reading edition, tablet).pdf",
        "Sample Article (study edition, page for page).pdf", "Sample Article (study edition, tablet).pdf",
        "Sample Article (reading edition).epub", "Sample Article (study edition).epub"]
    # An original that is no PDF has no pages to keep: only the reflow remains.
    monkeypatch.setattr(production, "has_pages", lambda p: False)
    s = client.put(f"/api/projects/{pid}/production/order?lang=en", json={"settings": ["page_for_page", "reflow"]}).json()
    assert [i["name"] for i in s["plan"] if i["kind"] == "pdf"] == [
        "Sample Article (reading edition, reflow).pdf", "Sample Article (study edition, reflow).pdf"]


def test_production_orders_an_indesign_document_as_the_reflow_is_set(client, env, monkeypatch):
    from pathlib import Path
    from translatio import production, settings
    from translatio.project import Project
    pid = _translated(client, env, monkeypatch)
    s = client.put(f"/api/projects/{pid}/production/order?lang=de", json={
        "files": ["idml"], "paper": "a4", "font": "gentium", "design": "plain"}).json()
    assert [i["name"] for i in s["plan"]] == ["Sample Article (A4-Arbeitsexemplar).idml"]
    item, o = s["plan"][0], s["order"]
    src = env / "x.md"
    src.write_text("# Sample\n\nText.\n", encoding="utf-8")
    cmd = production._command(item, src, Path("out.idml"), Project(settings.root() / pid), o)
    assert cmd[cmd.index("-m") + 2] == "idml"
    assert cmd[cmd.index("--paper") + 1] == "a4" and cmd[cmd.index("--font") + 1] == "gentium"
    assert cmd[cmd.index("--design") + 1] == "plain" and cmd[cmd.index("--enrichments") + 1] == "none"
    assert cmd[cmd.index("--marks") + 1] == "margin"


def test_a_translation_from_the_archillator_comes_back_checked(client, env):
    from translatio import production, settings, translate
    from translatio.project import Project
    pid = _to_preparation(client, env)
    src = client.get(f"/api/projects/{pid}/text/preparation").json()["text"]
    front, pars = translate.split(src)

    # out: the source text and its briefing, named as Scriptor names the pair
    r = client.get(f"/api/projects/{pid}/preparation/export", params={"file": "source_text"})
    assert r.status_code == 200 and r.text == src
    assert "filename*=UTF-8''Sample%20Article.translate.md" in r.headers["content-disposition"]
    b = client.get(f"/api/projects/{pid}/preparation/export", params={"file": "briefing"})
    assert ".translate.briefing.txt" in b.headers["content-disposition"] and "Target language: German" in b.text

    def de(p):
        if not translate._todo(p):
            return p
        p = p.replace("<dnt>", "").replace("</dnt>", "")      # the Archillator takes the tags out
        return p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p
    header = front.replace("---\n", '---\nlanguage: de\ntranslated_with: "Archillator, gemini-3.8-flash"\n', 1)
    made = header + "\n" + "\n\n".join(de(p) for p in pars) + "\n"

    def take(text):
        return client.post(f"/api/projects/{pid}/translation/import", json={"name": "Sample_de.md", "text": text})

    # back in: only a complete translation of this source text
    r = take(header + "\n" + "\n\n".join(de(p) for p in pars[:-1]) + "\n")
    assert r.status_code == 400 and "paragraphs" in r.json()["detail"]
    r = take(made.replace("DE The aqueduct crossed the river.",
                          "[ERROR: overloaded]\n\nOriginal:\nThe aqueduct crossed the river."))
    assert r.status_code == 400 and "[ERROR" in r.json()["detail"]
    r = take(made.replace("[p. 12]", "[p. 13]"))
    assert r.status_code == 400 and "another" in r.json()["detail"]

    # taken, and checked as a run of stage 4 is: a protected passage translated is found
    r = take(made.replace("Strabo, Geography", "Strabon, Geographie"))
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1 and r.json()["issues"] == 1
    tr = client.get(f"/api/projects/{pid}/text/translation").json()
    assert tr["versions"][-1]["author"] == "archillator"
    assert [f["code"] for f in tr["findings"] if f["code"].startswith("tr_")] == ["tr_dnt"]
    assert tr["text"].startswith(front) and "DE The aqueduct" in tr["text"]
    # the colophon names the tool and the model the Archillator wrote
    head = production.prepared(Project(settings.root() / pid), tr["text"], "T").split("\n---\n")[0]
    assert 'translated_with: "Archillator, gemini-3.8-flash"' in head


def test_one_paragraph_anew_by_deepl(client, env, monkeypatch):
    from translatio import deepl, models, settings, translate
    pid = _translated(client, env, monkeypatch)
    settings.save({"providers": {"deepl": {"api_key": "abc:fx"}}})
    assert client.patch(f"/api/projects/{pid}", json={"source_lang": "en", "target_lang": "de"}).status_code == 200
    view = client.get(f"/api/projects/{pid}/translation/paragraphs").json()["paragraphs"]
    i = next(k for k, x in enumerate(view) if x["src"].startswith("The old temple"))
    src = view[i]["src"]
    calls, dropped = [], []

    def post(url, *, headers, payload, **kw):
        calls.append((url, headers, payload))
        if url.endswith("/v2/glossaries"):
            return {"glossary_id": "g1"}
        # DeepL gives the tags back where the words went
        xml = payload["text"][0]
        assert '<x i="0"/>' in xml and "[^" not in xml
        return {"translations": [{"text": 'Der alte Tempel stand am Hafen.<x i="0"/> Seine Erbauer kamen von weit her.',
                                  "billed_characters": 60}]}

    monkeypatch.setattr(models, "_post", post)
    monkeypatch.setattr(deepl, "_drop_glossary", lambda key, gid: dropped.append(gid))
    monkeypatch.setattr(translate, "_decided_names",
                        lambda p: [{"variants": ["harbour"], "form": "Hafen", "keep": True}])
    est = client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/estimate", json={"provider": "deepl"}).json()
    assert est["provider"] == "deepl" and est["chars"] > 0
    before = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    r = client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/translate", json={"provider": "deepl"}).json()
    assert r["text"] == "Der alte Tempel stand am Hafen.[^1] Seine Erbauer kamen von weit her."
    assert r["issues"] == [] and r["model"] == "DeepL" and r["glossary"] and r["placed"] == 0
    (gurl, gh, gp), (turl, th, tp) = calls
    assert gurl == "https://api-free.deepl.com/v2/glossaries" and gp["entries"] == "harbour\tHafen"
    assert th["Authorization"] == "DeepL-Auth-Key abc:fx"
    assert tp["source_lang"] == "EN" and tp["target_lang"] == "DE" and tp["glossary_id"] == "g1"
    assert tp["tag_handling"] == "xml" and tp["ignore_tags"] == ["dnt"] and tp["context"]
    assert dropped == ["g1"]
    assert client.get(f"/api/projects/{pid}/text/translation").json()["text"] == before

    def lost(url, *, headers, payload, **kw):       # DeepL dropped the tag: set by its place
        return {"translations": [{"text": "Der alte Tempel stand am Hafen. Seine Erbauer kamen von weit her."}]}
    monkeypatch.setattr(models, "_post", lost)
    monkeypatch.setattr(translate, "_decided_names", lambda p: [])
    r = client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/translate", json={"provider": "deepl"}).json()
    assert "[^1]" in r["text"] and r["placed"] == 1 and r["issues"] == []

    def used_up(url, *, headers, payload, **kw):
        raise models.ModelError("HTTP 456: Quota exceeded")
    monkeypatch.setattr(models, "_post", used_up)
    assert client.post(f"/api/projects/{pid}/translation/paragraphs/{i}/translate",
                       json={"provider": "deepl"}).status_code == 429


def test_a_project_says_when_it_was_last_worked_on(client, env):
    pid = _new_project(client, env)
    first = next(p for p in client.get("/api/projects").json() if p["id"] == pid)
    assert first["changed"] >= first["created"][:19]

    import os
    import time
    from translatio import settings
    record = settings.root() / pid / "project.json"
    later = time.time() + 3600
    os.utime(record, (later, later))
    again = next(p for p in client.get("/api/projects").json() if p["id"] == pid)
    assert again["changed"] > first["changed"]
