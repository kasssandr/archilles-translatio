import json

from conftest import make_pdf, wait


def _new_project(client, env, name="Sample Article.pdf"):
    pdf = make_pdf(env / "sample.pdf")
    r = client.post("/api/projects", files={"file": (name, pdf.read_bytes(), "application/pdf")},
                    data={"meta": json.dumps({"source_lang": "en", "target_lang": "de"})})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _in_preparation(client, env, extra, name="Sample Article.pdf"):
    """A project in stage 3 whose source text carries ``extra`` in its first paragraph."""
    pid = _new_project(client, env, name)
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    t = client.get(f"/api/projects/{pid}/text/master").json()
    client.put(f"/api/projects/{pid}/text/master",
               json={"text": t["text"].replace("old temple", f"old temple {extra}", 1), "sha": t["sha"]})
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})
    client.post(f"/api/projects/{pid}/preparation/prepare")
    return pid


def test_seed_sets_only_what_occurs_and_leaves_a_project_decision(env):
    from translatio import glossary
    g = glossary.create("Judaica", "de", [
        {"variants": ["Johanan b. Zakkai", "Yohanan ben Zakkai"], "form": "Jochanan ben Sakkai", "kind": "person"},
        {"variants": ["Jotapata"], "form": "Jodfat", "kind": "place"},
        {"variants": ["Sanhedrin"], "form": "Sanhedrin", "kind": "term"},
    ])
    text = ("Yohanan ben Zakkai left the city. <dnt>Jotapata and Its Siege, 1990</dnt>\n\n"
            "The Sanhedrin met.")
    plan = {"names": [{"id": "a1", "variants": ["Sanhedrin"], "form": "Hoher Rat", "kind": "term",
                       "keep": True, "edited": True}]}
    assert glossary.seed(plan, text, [g["id"]]) == 1
    by_form = {n["form"]: n for n in plan["names"]}
    # found by one spelling; only the spellings in the text go into the plan
    assert by_form["Jochanan ben Sakkai"]["variants"] == ["Yohanan ben Zakkai"]
    assert by_form["Jochanan ben Sakkai"]["edited"] and by_form["Jochanan ben Sakkai"]["glossary"] == g["id"]
    # a name only inside a protected title is not the text's name
    assert "Jodfat" not in by_form
    # the person decided otherwise in this project: that stays, linked to the entry
    assert by_form["Hoher Rat"]["glossary"] == g["id"]
    # repeatable
    assert glossary.seed(plan, text, [g["id"]]) == 0 and len(plan["names"]) == 2

    # harvest: the project's other form is a change, not ticked silently anywhere
    items = glossary.harvest(plan, g["id"])
    assert [(i["action"], i["form"], i.get("old_form")) for i in items] == [("change", "Hoher Rat", "Sanhedrin")]


def test_adopt_adds_new_names_and_spellings(env):
    from translatio import glossary
    g = glossary.create("Antike", "de")
    plan = {"names": [
        {"id": "n1", "variants": ["Josephus Flavius"], "form": "Flavius Josephus", "kind": "person", "keep": True},
        {"id": "n2", "variants": ["Mongols"], "form": "Mongolen", "kind": "people", "keep": False},
    ]}
    assert [i["name"] for i in glossary.harvest(plan, g["id"])] == ["n1"]
    assert glossary.adopt(plan, g["id"], ["n1", "n2"], "Ein Aufsatz") == {"new": 1, "change": 0, "variants": 0}
    e = glossary.load(g["id"])["entries"]
    assert len(e) == 1 and e[0]["form"] == "Flavius Josephus" and e[0]["project"] == "Ein Aufsatz"
    assert plan["names"][0]["entry"] == e[0]["id"]

    plan["names"][0]["variants"].append("Josephus")
    assert glossary.harvest(plan, g["id"])[0]["action"] == "variants"
    assert glossary.adopt(plan, g["id"], ["n1"]) == {"new": 0, "change": 0, "variants": 1}
    assert glossary.load(g["id"])["entries"][0]["variants"] == ["Josephus Flavius", "Josephus"]
    assert glossary.harvest(plan, g["id"]) == []


def test_csv_round_trip_and_deepl_export(env):
    from translatio import glossary
    g = glossary.create("Antike", "de", [
        {"variants": ["Johanan b. Zakkai", "R. Johanan"], "form": "Jochanan ben Sakkai", "kind": "person",
         "note": "Form nach Stemberger"}])
    csv_text = glossary.export_csv(g["id"])
    assert "Johanan b. Zakkai | R. Johanan" in csv_text
    back = glossary.parse_csv(csv_text)
    assert back[0]["variants"] == ["Johanan b. Zakkai", "R. Johanan"] and back[0]["note"] == "Form nach Stemberger"
    assert glossary.export_deepl(g["id"]) == "Johanan b. Zakkai\tJochanan ben Sakkai\nR. Johanan\tJochanan ben Sakkai\n"
    # two plain columns with semicolons, as a spreadsheet saves them
    assert glossary.import_csv(g["id"], "Jotapata;Jodfat\nR. Johanan;Rabbi Jochanan\n") == {"added": 1, "joined": 0}
    entries = glossary.load(g["id"])["entries"]
    assert entries[0]["form"] == "Jochanan ben Sakkai"            # an import changes no form
    assert entries[1]["form"] == "Jodfat"


def test_a_glossary_carries_decisions_from_one_project_to_the_next(client, env, monkeypatch):
    from translatio import models

    def fake(provider, conf, model, system, parts, **kw):
        body = parts[-1]["text"]
        if system.startswith("You are given names"):
            listing = json.loads(body)
            return models.Reply(json.dumps({"groups": [{"ids": [e["id"]], "form": e["form"], "kind": e["kind"]}
                                                       for e in listing]}), 10, 5)
        out = {"passages": [], "names": []}
        if "Johanan" in body:
            # the model would spell it otherwise each time
            out["names"].append({"name": "Johanan", "form": "Johanan", "kind": "person"})
            out["names"].append({"name": "Johanan", "form": "Jochanan", "kind": "person"})
        if "Jotapata" in body:
            out["names"].append({"name": "Jotapata", "form": "Jotapata (Jodfat)", "kind": "place"})
        return models.Reply(json.dumps(out), 100, 20)

    monkeypatch.setattr(models, "complete", fake)

    # project one: decide, close, take into a new glossary
    one = _in_preparation(client, env, "of Johanan at Jotapata")
    assert wait(client, client.post(f"/api/projects/{one}/preparation/scan").json()["id"])["status"] == "done"
    plan = client.get(f"/api/projects/{one}/preparation/plan").json()
    for n in plan["names"]:
        n["form"] = {"Johanan": "Jochanan", "Jotapata": "Jodfat"}[n["variants"][0]]
        n["edited"] = True
    client.put(f"/api/projects/{one}/preparation/plan", json=plan)
    gid = client.post("/api/glossaries", json={"name": "Judäa", "tgt": "de"}).json()["id"]
    items = client.get(f"/api/projects/{one}/preparation/glossaries/{gid}/harvest").json()["items"]
    assert sorted(i["form"] for i in items) == ["Jochanan", "Jodfat"]
    r = client.post(f"/api/projects/{one}/preparation/glossaries/{gid}/adopt", json={"names": [i["name"] for i in items]})
    assert r.json() == {"new": 2, "change": 0, "variants": 0}
    assert client.get("/api/glossaries?tgt=de").json()[0]["entries"] == 2
    assert client.get("/api/glossaries?tgt=fr").json() == []

    # project two: the glossary sets the names before any search
    two = _in_preparation(client, env, "where Johanan taught", name="Second Article.pdf")
    r = client.put(f"/api/projects/{two}/preparation/glossaries", json={"ids": [gid]}).json()
    assert r["seeded"] == 1 and [(n["variants"], n["form"]) for n in r["plan"]["names"]] == [(["Johanan"], "Jochanan")]
    # the model's search does not change it
    assert wait(client, client.post(f"/api/projects/{two}/preparation/scan").json()["id"])["status"] == "done"
    plan = client.get(f"/api/projects/{two}/preparation/plan").json()
    assert plan["glossaries"] == [gid]
    assert [(n["variants"], n["form"]) for n in plan["names"]] == [(["Johanan"], "Jochanan")]
    brief = client.get(f"/api/projects/{two}/preparation/briefing").json()["text"]
    assert "Johanan -> Jochanan" in brief
    # nothing new for the glossary
    assert client.get(f"/api/projects/{two}/preparation/glossaries/{gid}/harvest").json()["items"] == []

    # export, then gone into the side folder
    assert "Jochanan" in client.get(f"/api/glossaries/{gid}/export?format=csv").text
    assert client.delete(f"/api/glossaries/{gid}").json() == {"ok": True}
    assert client.get(f"/api/glossaries/{gid}").status_code == 404
    from translatio import paths
    assert list((paths.config_dir() / "glossaries" / "deleted").glob(f"{gid}-*.json"))


def test_terms_get_their_own_rule_in_the_briefing(client, env):
    pid = _in_preparation(client, env, "")
    plan = client.get(f"/api/projects/{pid}/preparation/plan").json()
    plan["names"] = [{"id": "t1", "variants": ["covenant"], "form": "Bund", "kind": "term", "keep": True, "edited": True}]
    client.put(f"/api/projects/{pid}/preparation/plan", json=plan)
    brief = client.get(f"/api/projects/{pid}/preparation/briefing").json()["text"]
    assert "7. Render these technical terms" in brief and "covenant -> Bund" in brief
    assert "names in the form" not in brief


def test_a_name_not_in_its_decided_form_is_a_hint():
    from translatio.translate import name_issues
    names = [{"variants": ["Johanan"], "form": "Jochanan"}, {"variants": ["Mongols"], "form": "Mongolen"}]
    assert name_issues(names, "Johanan met the Mongols.", "Jochanan traf die Mongolen.") == []
    # an inflected form is found by its stem
    assert name_issues(names, "The Mongols came.", "Die Mongol en kamen.") == []
    assert name_issues(names, "Johanan taught.", "Johanan lehrte.") == [{"name": "Johanan", "form": "Jochanan"}]
    # inside a protected reference the printed spelling is right
    assert name_issues(names, "See <dnt>Johanan, Studies</dnt>.", "Siehe Johanan, Studies.") == []
