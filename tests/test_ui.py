"""The interface in a real browser engine: Chromium and WebKit (Safari's engine).

Skipped where Playwright or its browsers are not installed; CI installs them.
"""

import contextlib
import json
import os
import re
import socket
import threading
import time

import pytest

pw_api = pytest.importorskip("playwright.sync_api")

from conftest import make_pdf, wait  # noqa: E402

ENGINES = [e for e in os.environ.get("TRANSLATIO_UI_ENGINES", "chromium webkit").split()]


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def server(env, monkeypatch):
    import uvicorn
    from translatio import models

    def fake(provider, conf, model, system, parts, **kw):
        sec = parts[-1]["text"].split("\n", 1)[1].split("\n\nNOTES:")[0]
        return models.Reply(json.dumps({"text": sec.replace("temple", "Temple"),
                                        "questions": [{"quote": "builders", "question": "Builders or masons?"}]}), 10, 5)

    monkeypatch.setattr(models, "complete", fake)
    port = _port()
    srv = uvicorn.Server(uvicorn.Config("translatio.app:app", host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(50):
        if srv.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    th.join(5)


@pytest.mark.parametrize("engine", ENGINES)
def test_review_note_and_proposal(server, client, env, engine):
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": "{}"}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:  # browser not installed here
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")
        assert page.locator(".pages figure").count() == 3

        # a note on the word "temple"
        page.evaluate("""() => {
            const v = document.querySelector('.editor-wrap').cmEditorView;
            const i = v.state.doc.toString().indexOf('temple');
            v.dispatch({selection: {anchor: i, head: i + 6}});
        }""")
        page.get_by_role("button", name="Note", exact=True).click()
        page.locator(".modal textarea").fill("Capitalise?")
        page.get_by_role("button", name="Save", exact=True).click()
        page.wait_for_selector(".item.note")
        assert page.locator(".cm-content .n-note").count() >= 1

        # the note taken up again: its text stands in the dialog, the cursor at its end
        page.locator(".item.note").get_by_role("button", name="Edit", exact=True).click()
        again = page.locator(".modal textarea")
        assert again.input_value() == "Capitalise?"
        page.wait_for_function("() => document.querySelector('.modal textarea').selectionStart === 11")
        page.keyboard.type(" And elsewhere?")
        page.keyboard.press("Escape")               # given up: nothing changes
        assert "And elsewhere?" not in page.locator(".item.note").inner_text()
        page.locator(".item.note").get_by_role("button", name="Edit", exact=True).click()
        again.fill("Capitalise?\n\nSee the title page.")
        again.press("ControlOrMeta+Enter")
        page.wait_for_function("() => document.querySelector('.item.note')?.innerText.includes('See the title page.')")
        kept = client.get(f"/api/projects/{pid}/text/master").json()
        assert [(n["text"], n["status"], n["anchor"]["quote"]) for n in kept["notes"]] == [
            ("Capitalise?\n\nSee the title page.", "open", "temple")]

        # page correction on all pages, accept the proposal
        page.get_by_role("button", name="Page correction", exact=True).click()
        page.get_by_role("button", name="All pages", exact=True).click()
        page.get_by_role("button", name="Start", exact=True).click()
        page.wait_for_selector(".hunk", timeout=30000)
        page.get_by_role("button", name="Accept selected", exact=True).click()
        page.wait_for_selector(".modal-back[hidden]", state="attached")
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('Temple')")
        page.locator(".tabs button").nth(1).click()
        page.wait_for_selector(".item.question")
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_type_of_the_text_is_set_and_kept_per_book(server, client, env, engine):
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": "{}"}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    metrics = """() => {
        const c = document.querySelector('.cm-content'), line = c.querySelector('.cm-line:not(.t-gap):not(.t-front)'),
              gap = c.querySelector('.cm-line.t-gap'), edge = document.querySelector('.text-edge');
        return { fs: parseFloat(getComputedStyle(c).fontSize), lh: parseFloat(getComputedStyle(line).lineHeight),
                 gap: gap.getBoundingClientRect().height, w: c.getBoundingClientRect().width,
                 right: c.getBoundingClientRect().right, edge: edge.getBoundingClientRect().left + 4 }; }"""
    # The edge is placed in the next frame, and a headless browser may give
    # none for most of a second after the text comes: wait for it to sit.
    edge_placed = """() => { const e = document.querySelector('.text-edge'), c = document.querySelector('.cm-content');
        return !!e.style.left && Math.abs(e.getBoundingClientRect().left + 4 - c.getBoundingClientRect().right) < 3; }"""

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1500, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en'); localStorage.setItem('translatio.side','false')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content .t-gap")
        page.wait_for_function(edge_placed)
        m = page.evaluate(metrics)
        assert m["fs"] == 15 and abs(m["gap"] - m["lh"]) < 1.5          # standard: a blank line is a full line
        assert abs(m["edge"] - m["right"]) < 3                         # the edge sits at the text's right edge

        page.get_by_role("button", name="Type: size, leading, paragraph gap, width of the text").click()
        box = page.locator(".type-box")
        box.locator("input").nth(0).fill("18")
        box.locator("input").nth(1).fill("2")
        box.locator("input").nth(2).fill("0.25")
        page.wait_for_function("() => parseFloat(getComputedStyle(document.querySelector('.cm-content')).fontSize) === 18")
        page.wait_for_timeout(200)
        page.wait_for_function(edge_placed)
        m = page.evaluate(metrics)
        assert m["lh"] == 36 and abs(m["gap"] - 9) < 1.5
        page.mouse.click(5, 880)                                         # a click elsewhere closes the box
        assert box.is_hidden()

        # the edge drawn in: the text narrows to where it is let go
        start = m["edge"]
        page.mouse.move(start, 400); page.mouse.down(); page.mouse.move(start - 150, 400, steps=6); page.mouse.up()
        page.wait_for_timeout(200)
        m2 = page.evaluate(metrics)
        assert abs((m["w"] - m2["w"]) - 150) < 6 and abs(m2["edge"] - m2["right"]) < 3

        # kept for this book: back after a reload
        page.reload(); page.wait_for_selector(".cm-content .t-gap"); page.wait_for_timeout(200)
        m3 = page.evaluate(metrics)
        assert m3["fs"] == 18 and abs(m3["w"] - m2["w"]) < 2
        # a double-click on the edge gives the standard width back
        page.locator(".text-edge").dblclick(); page.wait_for_timeout(200)
        assert abs(page.evaluate(metrics)["w"] - m["w"]) < 2

        # no gap: the first-line indent of a book comes with it, not after a heading
        t = client.get(f"/api/projects/{pid}/text/master").json()
        front = t["text"][:t["text"].index("---\n", 4) + 4]
        body = ("\n[p. 11]\n\n# The temple\n\n*By an author*\n\nSecond paragraph.\n\n[p. 12]\n\nThird paragraph.\n\n"
                "- a list item\n\n## Next\n\nFirst under the next heading.\n\n[^1]: A note.\n")
        client.put(f"/api/projects/{pid}/text/master", json={"text": front + body, "sha": t["sha"]})
        page.reload(); page.wait_for_selector(".cm-content .t-gap")
        page.get_by_role("button", name="Type: size, leading, paragraph gap, width of the text").click()
        page.locator(".type-box input").nth(2).fill("0")
        assert page.locator(".type-box input").nth(3).input_value() == "1"
        page.wait_for_timeout(200)
        indents = page.evaluate("""() => [...document.querySelectorAll('.cm-content .cm-line')]
            .filter((l) => l.textContent.trim()).map((l) => [l.textContent.trim().slice(0, 12), getComputedStyle(l).textIndent])""")
        indented = [txt for txt, ind in indents if ind != "0px"]
        assert indented == ["Second parag", "Third paragr"], indents
        assert dict(indents)["Second parag"] == "18px"                 # 1 em of 18 px

        # the browser's spelling check: off, then on for this book
        attr = "() => document.querySelector('.cm-content').getAttribute('spellcheck')"
        assert page.evaluate(attr) == "false"
        page.locator(".type-box .spell input").check()
        page.wait_for_function(f"() => ({attr})() === 'true'")
        page.reload(); page.wait_for_selector(".cm-content")
        assert page.evaluate(attr) == "true"
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_typing_zoom_divider_and_hiding(server, client, env, engine):
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": "{}"}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")

        # typing straight into the text is saved
        page.locator(".cm-content").click()
        page.evaluate("""() => { const v = document.querySelector('.editor-wrap').cmEditorView;
                                 v.dispatch({selection: {anchor: v.state.doc.length}}); }""")
        page.keyboard.type(" Typed by hand.")
        page.wait_for_function("() => document.querySelector('.middle .pane-head').innerText.includes('saved')"
                               " && !document.querySelector('.middle .pane-head').innerText.includes('unsaved')")
        assert client.get(f"/api/projects/{pid}/text/master").json()["text"].rstrip().endswith("Typed by hand.")

        # bold and italics by keyboard, a page mark by keyboard
        page.evaluate("""() => { const v = document.querySelector('.editor-wrap').cmEditorView;
            const i = v.state.doc.toString().indexOf('temple');
            v.dispatch({selection: {anchor: i, head: i + 6}}); v.focus(); }""")
        doc_of = lambda: page.evaluate("() => document.querySelector('.editor-wrap').cmEditorView.state.doc.toString()")
        page.keyboard.press("ControlOrMeta+b")
        assert " **temple** " in doc_of()
        assert page.locator(".cm-content .t-b").count() >= 1
        page.keyboard.press("ControlOrMeta+i")
        assert " ***temple*** " in doc_of()
        page.keyboard.press("ControlOrMeta+b")  # bold off, italics stay
        assert " *temple* " in doc_of()
        page.keyboard.press("ControlOrMeta+i")  # italics off
        assert " temple " in doc_of()
        marks = doc_of().count("[p. ")
        page.evaluate("""() => { const v = document.querySelector('.editor-wrap').cmEditorView;
            const i = v.state.doc.toString().indexOf('builders') + 8; v.dispatch({selection: {anchor: i}}); }""")
        page.keyboard.press("ControlOrMeta+Alt+p")
        assert doc_of().count("[p. ") == marks + 1
        assert "builders [p. " in doc_of()

        # a note on the selection by keyboard, saved by keyboard
        page.evaluate("""() => { const v = document.querySelector('.editor-wrap').cmEditorView;
            const i = v.state.doc.toString().indexOf('aqueduct');
            v.dispatch({selection: {anchor: i, head: i + 8}}); v.focus(); }""")
        page.keyboard.press("ControlOrMeta+Alt+m")
        page.wait_for_selector(".modal textarea")
        page.keyboard.type("Spelling?")
        page.keyboard.press("ControlOrMeta+Enter")
        page.wait_for_selector(".item.note")
        assert "Spelling?" in page.locator(".side-body").inner_text()

        # zoom: typed, in steps of 5 %, and independent of the divider
        fig = page.locator(".pages figure").first
        w0 = fig.bounding_box()["width"]
        page.locator(".zoom-input").fill("135")
        page.locator(".zoom-input").press("Enter")
        w135 = fig.bounding_box()["width"]
        assert abs(w135 - 420 * 96 / 72 * 1.35) < 3   # the sample page is 420 pt wide
        page.get_by_role("button", name="Zoom in 5 % (Ctrl + wheel)").click()
        assert page.locator(".zoom-input").input_value() == "140"
        page.get_by_role("button", name="Zoom out 5 % (Ctrl + wheel)").click()

        left0 = page.locator(".pane.left").bounding_box()["width"]
        sp = page.locator(".splitter").bounding_box()
        page.mouse.move(sp["x"] + 3, sp["y"] + 200)
        page.mouse.down()
        page.mouse.move(sp["x"] - 200, sp["y"] + 200, steps=5)
        page.mouse.up()
        assert page.locator(".pane.left").bounding_box()["width"] < left0 - 150
        assert abs(fig.bounding_box()["width"] - w135) < 1
        page.get_by_role("button", name="Fit", exact=True).click()
        assert fig.bounding_box()["width"] < w135 - 100
        assert w0 > 0

        # the PDF hides and comes back; the choice survives a reload
        page.locator(".pane.left .pane-head button").first.click()
        assert not page.locator(".pane.left").is_visible()
        page.reload()
        page.wait_for_selector(".cm-content")
        assert not page.locator(".pane.left").is_visible()
        page.locator(".show-pdf").click()
        assert page.locator(".pane.left").is_visible()

        # the side panel folds and comes back
        page.locator(".tabs .fold").click()
        assert not page.locator(".pane.side").is_visible()
        page.locator(".show-side").click()
        assert page.locator(".pane.side").is_visible()
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_preparation_stage(server, client, env, engine, monkeypatch):
    from translatio import models
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": json.dumps({"source_lang": "en", "target_lang": "de"})}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    t = client.get(f"/api/projects/{pid}/text/master").json()
    client.put(f"/api/projects/{pid}/text/master",
               json={"text": t["text"].replace("old temple", "old temple (templum Domini)", 1), "sha": t["sha"]})
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})

    def fake(provider, conf, model, system, parts, **kw):
        out = {"passages": [], "names": []}
        if "templum Domini" in parts[-1]["text"]:
            out = {"passages": [{"quote": "templum Domini", "lang": "la", "translation": "Tempel des Herrn"}],
                   "names": [{"name": "Vespasian", "form": "Vespasian", "kind": "person"},
                             {"name": "aqueduct", "form": "Aquädukt", "kind": "other"}]}
        return models.Reply(json.dumps(out), 10, 5)

    monkeypatch.setattr(models, "complete", fake)
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/preparation")
        page.get_by_role("button", name="Make the source text").click()
        page.wait_for_selector(".cm-content")
        page.get_by_role("button", name="Find passages and names …").click()
        page.get_by_role("button", name="Start", exact=True).click()
        page.wait_for_selector(".passage")
        assert "templum Domini" in page.locator(".passage .quote").first.inner_text()
        assert page.locator(".name-group").count() == 1     # same form: not listed
        assert page.locator(".stale-banner").count() == 0
        page.get_by_role("button", name="Apply to the source text").click()
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('[Übers.: Tempel des Herrn]')")
        # Latin off: the translation leaves the source text again
        page.locator(".prep label.check.indent input").uncheck()
        page.get_by_role("button", name="Apply to the source text").click()
        page.wait_for_function("() => !document.querySelector('.cm-content').innerText.includes('Tempel des Herrn')")
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_corrections_in_the_source_text_are_carried_into_the_master(server, client, env, engine):
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": json.dumps({"source_lang": "en", "target_lang": "de"})}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})
    client.post(f"/api/projects/{pid}/preparation/prepare")
    t = client.get(f"/api/projects/{pid}/text/preparation").json()
    fixed = t["text"].replace("old temple", "ancient temple", 1).replace("its builders", "its builders (masons)", 1)
    client.put(f"/api/projects/{pid}/text/preparation", json={"text": fixed, "sha": t["sha"]})

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/preparation")
        page.wait_for_selector(".cm-content")
        # the master's number in the stage bar leads to the review
        badge = page.locator(".stagebar .up-badge")
        assert badge.inner_text() == "2"
        badge.click()
        page.wait_for_selector(".modal .hunk")
        assert page.locator(".modal h2").inner_text() == "Corrections from the source text"
        assert page.locator(".modal .hunk").count() == 2
        assert page.get_by_role("button", name="Discard", exact=True).count() == 0
        page.locator(".modal .hunk", has_text="masons").locator("input").uncheck()
        page.get_by_role("button", name="Accept selected", exact=True).click()
        page.wait_for_selector(".modal-back[hidden]", state="attached")
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('ancient temple')")
        assert "#/p/" in page.url and page.url.endswith("/master")
        page.wait_for_selector(".stagebar .up-badge", state="detached")
        assert page.locator(".up-hint").is_hidden()
        assert "masons" not in page.locator(".cm-content").inner_text()
        # the place left out stays out, also after a reload
        page.reload()
        page.wait_for_selector(".cm-content")
        assert page.locator(".stagebar .up-badge").count() == 0
        browser.close()
        assert errors == []
    assert client.get(f"/api/projects/{pid}").json()["upstream"] == 0


@pytest.mark.parametrize("engine", ENGINES)
def test_glossary_from_stage_three_to_the_settings(server, client, env, engine, monkeypatch):
    from translatio import models
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": json.dumps({"source_lang": "en", "target_lang": "de"})}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    client.post(f"/api/projects/{pid}/stages/master/close", json={"next": "preparation"})
    client.post(f"/api/projects/{pid}/preparation/prepare")

    def fake(provider, conf, model, system, parts, **kw):
        if system.startswith("You are given names"):
            listing = json.loads(parts[-1]["text"])
            return models.Reply(json.dumps({"groups": [{"ids": [e["id"]], "form": e["form"]} for e in listing]}), 1, 1)
        found = "aqueduct" in parts[-1]["text"]
        return models.Reply(json.dumps({"passages": [], "names": [{"name": "aqueduct", "form": "Aquädukt", "kind": "other"}] if found else []}), 10, 5)

    monkeypatch.setattr(models, "complete", fake)
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/preparation")
        page.wait_for_selector(".cm-content")
        page.get_by_role("button", name="Find passages and names …").click()
        page.get_by_role("button", name="Start", exact=True).click()
        page.wait_for_selector(".name-group")
        # into a new glossary
        page.get_by_role("button", name="Into the glossary …").click()
        page.wait_for_selector(".adopt-item")
        page.get_by_placeholder("Name of the new glossary (e.g. the field)").fill("Roman building")
        page.get_by_role("button", name="Take into the glossary").click()
        page.wait_for_selector(".gl-mark")                   # the name is now the glossary's
        assert page.locator(".prep label.check", has_text="Roman building").locator("input").is_checked()
        # closing the stage asks first; nothing is left to take
        page.get_by_role("button", name="Close…", exact=True).click()
        page.wait_for_selector("text=The glossary knows all of this project's names.")
        page.get_by_role("button", name="Not now").click()
        page.wait_for_selector("text=Next stage")
        page.keyboard.press("Escape")
        # the settings list it and edit it
        page.goto(f"{server}/#/settings")
        page.wait_for_selector(".gl-row")
        assert "Roman building" in page.locator(".gl-row").inner_text()
        page.get_by_role("button", name="Edit", exact=True).click()
        assert page.locator(".gl-entries .gl-entry input").first.input_value() == "Aquädukt"
        page.locator(".gl-entries .gl-entry input").nth(2).fill("usual German form")
        page.get_by_role("button", name="Save").last.click()
        page.wait_for_selector(".gl-edit", state="detached")
        browser.close()
        assert errors == []
    from translatio import glossary
    g = glossary.load(glossary.list_all()[0]["id"])
    assert g["entries"][0]["note"] == "usual German form" and g["entries"][0]["variants"] == ["aqueduct"]


@pytest.mark.parametrize("engine", ENGINES)
def test_translation_stage(server, client, env, engine, monkeypatch):
    from translatio import models, translate
    from test_api import _to_preparation
    pid = _to_preparation(client, env)

    def fake(provider, conf, model, system, parts, **kw):
        batch = translate.SPLIT.split(parts[-1]["text"])
        out = [p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p for p in batch]
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 10, 10)

    monkeypatch.setattr(models, "complete", fake)
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/translation")
        # the way through the Archillator: the source text and its briefing to download
        page.get_by_role("button", name="Translate in the Archillator…").click()
        links = page.locator(".archillator a[download]")
        links.first.wait_for()
        assert links.count() == 2
        with page.expect_download() as dl:
            links.nth(1).click()
        assert dl.value.suggested_filename.endswith(".translate.briefing.txt")
        page.get_by_role("button", name="Close").click()
        page.get_by_role("button", name="Start the translation …").click()
        page.get_by_role("button", name="Start", exact=True).click()
        # the progress bar over the job's log, full at the end
        page.wait_for_function("() => document.querySelector('#drawer-progress .progress-percent').textContent === '100 %'")
        text = page.locator("#drawer-progress .progress-text").text_content()
        assert " of " in text and text.endswith("paragraphs") and "left open" not in text
        assert "Batch 1 of" in page.locator("#drawer-log").text_content()
        page.wait_for_selector(".cm-content")
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('DE The old temple')")
        assert "<dnt>" not in page.locator(".cm-content").inner_text()
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_parallel_view_paste_and_translate_anew(server, client, env, engine, monkeypatch):
    from translatio import models, translate
    from test_api import _to_preparation
    pid = _to_preparation(client, env)

    def fake(provider, conf, model, system, parts, **kw):
        if "Their remark" in system:
            return models.Reply("Der Senat versammelte sich in der Basilika.[^2]", 1, 1)
        batch = translate.SPLIT.split(parts[-1]["text"])
        out = [p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p for p in batch]
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 10, 10)

    monkeypatch.setattr(models, "complete", fake)
    wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    n = len(client.get(f"/api/projects/{pid}/translation/paragraphs").json()["paragraphs"])
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/translation")
        page.wait_for_selector(".parallel .parallel-par")
        assert "null" not in page.locator(".middle .pane-head").inner_text()
        assert page.locator(".parallel-par").count() == n
        assert page.locator(".parallel").is_visible() and not page.locator(".pages").is_visible()
        assert page.locator(".parallel-par sup.s-ref").count() >= 2

        # paste a version from elsewhere: the note reference comes back
        old = page.locator(".parallel-par", has_text="The old temple stood")
        old.hover()
        old.get_by_role("button", name="Paste a translation made elsewhere").click()
        page.locator(".modal textarea").fill("Der alte Tempel stand am Hafen. Seine Erbauer kamen von weit her.")
        page.get_by_role("button", name="Take it").click()
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('am Hafen.[^1] Seine Erbauer')")

        # one paragraph anew, with a remark
        sen = page.locator(".parallel-par", has_text="The senate met")
        sen.hover()
        sen.get_by_role("button", name="Translate this paragraph anew").click()
        page.locator(".modal textarea").first.fill("less stiff")
        page.wait_for_selector(".modal p.small.muted >> text=One request")
        page.get_by_role("button", name="Translate", exact=True).click()
        page.get_by_role("button", name="Take it").click()
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('versammelte sich in der Basilika')")
        assert "DE The senate met" not in page.locator(".cm-content").inner_text()

        # the left pane switches to the page images and back
        page.locator(".seg button", has_text="PDF").click()
        assert page.locator(".pages").is_visible() and not page.locator(".parallel").is_visible()
        page.locator(".seg button", has_text="Source text").click()
        assert page.locator(".parallel").is_visible()
        page.wait_for_timeout(1600)       # autosave
        browser.close()
        assert errors == []
    text = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    assert "am Hafen.[^1] Seine Erbauer" in text and "versammelte sich in der Basilika.[^2]" in text


@pytest.mark.parametrize("engine", ENGINES)
def test_a_slip_of_the_source_text_is_corrected_in_the_parallel_view(server, client, env, engine, monkeypatch):
    from test_api import _translated
    pid = _translated(client, env, monkeypatch)
    before = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/translation")
        page.wait_for_selector(".parallel .parallel-par")
        sen = page.locator(".parallel-par", has_text="The senate met")

        # Esc leaves it as it was
        sen.locator(".parallel-text").dblclick()
        page.locator(".parallel-edit").press("Escape")
        assert page.locator(".parallel-edit").count() == 0 and "The senate met" in sen.inner_text()

        # the pencil, then Ctrl+Enter: into the source text, the translation untouched
        sen.hover()
        sen.get_by_role("button", name=re.compile("^Correct the source text here")).click()
        box = page.locator(".parallel-edit")
        assert box.input_value() == "The senate met in the basilica.[^2]"
        box.fill("The Senate met in the new basilica.[^2]")
        box.press("Control+Enter")
        page.wait_for_selector(".parallel-edit", state="detached")
        assert "The Senate met in the new basilica." in sen.inner_text()
        page.locator(".toast", has_text="Paragraph").wait_for()
        now = client.get(f"/api/projects/{pid}").json()["upstream"]
        page.wait_for_function(f"() => document.querySelector('.stagebar .up-badge')?.textContent === '{now}'")
        assert page.locator(".parallel-hint", has_text="changed").count() == 0

        # a blank line would make two paragraphs: refused before it is sent
        sen.locator(".parallel-text").dblclick()
        page.locator(".parallel-edit").fill("The Senate met.\n\nIn the basilica.[^2]")
        page.get_by_role("button", name="Save", exact=True).click()
        page.locator(".toast", has_text="stage 3").wait_for()
        assert page.locator(".parallel-edit").count() == 1
        browser.close()
        assert errors == []
    assert client.get(f"/api/projects/{pid}/text/translation").json()["text"] == before
    assert "The Senate met in the new basilica.[^2]" in client.get(f"/api/projects/{pid}/text/preparation").json()["text"]
    prop = client.post(f"/api/projects/{pid}/upstream").json()["proposal"]
    assert any("new basilica" in hk["new"] for hk in client.get(f"/api/projects/{pid}/proposals/{prop}").json()["hunks"])


@pytest.mark.parametrize("engine", ENGINES)
def test_verses_joined_in_the_translation_are_taken_into_the_source_text(server, client, env, engine, monkeypatch):
    from test_api import _verses_translated
    pid = _verses_translated(client, env, monkeypatch)
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/translation")
        page.wait_for_selector(".parallel .parallel-par")
        assert page.locator(".parallel.locked").count() == 1
        page.locator(".parallel-hint .count").get_by_role("button", name="Check the structure").click()
        page.wait_for_selector(".modal .hunk")
        assert page.locator(".modal h2").inner_text() == "Structure from the translation"
        assert page.locator(".modal .hunk").count() == 2
        assert "2 paragraphs joined into one" in page.locator(".modal .hunk").first.inner_text()
        page.get_by_role("button", name="Accept selected", exact=True).click()
        page.locator(".toast", has_text="2 places taken into the source text").wait_for()
        # the view anew: the paragraphs pair again
        page.wait_for_selector(".parallel:not(.locked) .parallel-par")
        assert page.locator(".parallel-hint .count").count() == 0
        assert page.locator(".parallel-par:not(.marks-only)").count() == 5
        assert "Troiae qui primus ab oris" in page.locator(".parallel-par", has_text="Arma virumque").inner_text()
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_a_note_is_read_at_its_reference(server, client, env, engine, monkeypatch):
    from test_api import _translated
    pid = _translated(client, env, monkeypatch)
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        # the source text's paragraphs come late, as from a slow computer: the view
        # stands whole once its text does, and does not move under the pointer
        page.add_init_script("""(() => {
            const send = window.fetch;
            window.fetch = async (url, opts) => {
                const r = await send(url, opts);
                if (/translation\\/(paragraphs|status)$/.test(url)) await new Promise((ok) => setTimeout(ok, 250));
                return r;
            };
        })()""")
        page.goto(f"{server}/#/p/{pid}/translation")
        page.wait_for_selector(".cm-content")
        assert page.get_by_role("button", name="Footnotes", exact=True).count() == 1
        head = "() => document.querySelector('.editor-wrap').cmEditorView.state.selection.main.head"
        at = lambda s: page.evaluate(f"(s) => document.querySelector('.editor-wrap').cmEditorView.state.doc.toString().indexOf(s)", s)

        # over a reference its note; Ctrl+click to the note and from its number back
        ref = page.locator(".cm-content .t-ref").first
        ref.hover()
        tip = page.locator(".t-fn-tip")
        tip.wait_for()
        assert "Footnote 1 · Ctrl+click: to the footnote" in tip.inner_text() and "DE On the harbour see Smith." in tip.inner_text()
        ref.click(modifiers=["ControlOrMeta"])
        page.wait_for_function(f"() => ({head})() === {at('[^1]: DE On the harbour')}")
        page.locator(".cm-content .t-defnum").first.click(modifiers=["ControlOrMeta"])
        page.wait_for_function(f"() => ({head})() === {at('[^1] Its builders')}")

        # the notes below their paragraphs, the definitions dimmed
        page.get_by_role("button", name="Footnotes", exact=True).click()
        blocks = page.locator(".t-fn-block")
        blocks.first.wait_for()
        assert blocks.count() == 2 and "1DE On the harbour see Smith." in blocks.first.inner_text().replace("\n", "")
        assert page.locator(".cm-line.t-dim").count() >= 2
        # a click on its number goes to its definition
        blocks.nth(1).locator(".t-fn-num").click()
        page.wait_for_function(f"() => ({head})() === {at('[^2]: DE The basilica')}")
        # a click on its text edits it there; each change is in the definition at once
        text = "() => document.querySelector('.editor-wrap').cmEditorView.state.doc.toString()"
        before = page.evaluate(text)
        blocks.first.locator(".t-fn-text").click()
        edit = page.locator(".t-fn-edit")
        edit.wait_for()
        assert edit.input_value() == "DE On the harbour see Smith."
        edit.press("ControlOrMeta+End")
        page.keyboard.type(" And Jones.")
        assert page.evaluate(text) == before.replace("see Smith.", "see Smith. And Jones.")
        page.wait_for_timeout(600)          # the notes are not made anew under the hand
        assert edit.evaluate("(e) => e === document.activeElement")
        page.keyboard.press("Enter")        # a new line: a backslash before it
        page.keyboard.type("[^2]: no definition")
        assert "And Jones.\\\n    [^2]: no definition\n" in page.evaluate(text)
        # changed elsewhere meanwhile: that text shows, and is not written over
        page.evaluate("""() => {
            const v = document.querySelector('.editor-wrap').cmEditorView, i = v.state.doc.toString().indexOf('see Smith');
            v.dispatch({changes: {from: i, to: i + 9, insert: 'see Miller'}});
        }""")
        assert edit.input_value() == "DE On the harbour see Miller. And Jones.\\\n[^2]: no definition"
        page.keyboard.press("Escape")
        edit.wait_for(state="detached")
        assert "see Miller. And Jones.\n[^2]: no definition" in blocks.first.locator(".t-fn-text").inner_text()
        # a further paragraph is indented in the master
        blocks.first.locator(".t-fn-text").click()
        edit.fill("One.\n\nTwo.")
        assert "[^1]: One.\n\n    Two.\n" in page.evaluate(text)
        blocks.nth(1).locator(".t-fn-text").click()      # another note: the first closes
        page.wait_for_function("() => document.querySelectorAll('.t-fn-edit').length === 1")
        assert edit.input_value().startswith("DE The basilica")
        page.keyboard.press("Escape")
        # they follow the text: a changed note, a reference without one
        page.evaluate("""() => {
            const v = document.querySelector('.editor-wrap').cmEditorView, d = v.state.doc.toString();
            const i = d.indexOf('was new'), j = d.indexOf('came from afar.');
            v.dispatch({changes: [{from: i, to: i + 7, insert: 'was quite new'}, {from: j + 15, insert: '[^9]'}]});
        }""")
        page.wait_for_function("() => [...document.querySelectorAll('.t-fn-block')].some((b) => b.innerText.includes('quite new'))")
        assert page.locator(".t-fn-missing", has_text="no definition of this footnote").count() == 1
        # kept on through a reload, and off again
        page.reload()
        page.wait_for_selector(".t-fn-block")
        assert "on" in page.get_by_role("button", name="Footnotes", exact=True).get_attribute("class")
        page.get_by_role("button", name="Footnotes", exact=True).click()
        page.wait_for_selector(".t-fn-block", state="detached")
        assert page.locator(".cm-line.t-dim").count() == 0
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_a_comparison_version_beside_the_working_copy(server, client, env, engine, monkeypatch):
    from translatio import models, translate
    from test_api import _to_preparation
    pid = _to_preparation(client, env)

    def fake(provider, conf, model, system, parts, **kw):
        batch = translate.SPLIT.split(parts[-1]["text"])
        out = [p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p for p in batch]
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 10, 10)

    monkeypatch.setattr(models, "complete", fake)
    wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    # a second version by hand, one paragraph changed
    d = client.get(f"/api/projects/{pid}/text/translation").json()
    assert "DE The senate met" in d["text"]
    r = client.put(f"/api/projects/{pid}/text/translation",
                   json={"text": d["text"].replace("DE The senate met", "Der Senat tagte"), "sha": d["sha"]})
    assert r.status_code == 200
    client.post(f"/api/projects/{pid}/text/translation/commit", json={"label": "by hand"})
    versions = client.get(f"/api/projects/{pid}/text/translation").json()["versions"]
    first, last = versions[0]["n"], versions[-1]["n"]
    assert first != last

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/translation")
        page.wait_for_selector(".parallel .parallel-par")
        assert not page.locator(".cmp").is_visible() and page.locator(".side").is_visible()

        # open it: three columns, the side panel folded, the newest version shown
        page.get_by_role("button", name="Compare", exact=True).click()
        page.wait_for_selector(".cmp-box .cmp-par")
        assert page.locator(".cmp").is_visible() and not page.locator(".side").is_visible()
        assert page.locator(".parallel").is_visible()
        assert page.locator(".cmp-select").input_value() == str(last)
        assert page.locator(".cmp-select option").count() == len(versions)
        page.wait_for_selector(".cmp-hint >> text=reads as the working copy")

        # the first version, chosen in the list: only the changed paragraph stands out
        page.locator(".cmp-select").select_option(str(first))
        page.wait_for_selector(".cmp-par:not(.same) >> text=DE The senate met")
        assert page.locator(".cmp-par:not(.same):not(.marks-only)").count() == 1
        assert page.locator(".cmp-hint").is_hidden()

        # taken over into the working copy; the paragraph then reads as there
        par = page.locator(".cmp-par", has_text="DE The senate met")
        par.hover()
        par.get_by_role("button", name="Take this paragraph into the working copy").click()
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('DE The senate met')")
        assert "Der Senat tagte" not in page.locator(".cm-content").inner_text()
        page.wait_for_selector(".cmp-hint >> text=reads as the working copy")

        # the choice is kept: closed and opened again after a reload, it is still there
        page.wait_for_timeout(1600)       # autosave
        page.reload()
        page.wait_for_selector(".cmp-box .cmp-par")
        assert page.locator(".cmp-select").input_value() == str(first)
        page.get_by_role("button", name="Close the comparison version").click()
        assert not page.locator(".cmp").is_visible() and page.locator(".side").is_visible()
        browser.close()
        assert errors == []
    text = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    assert "DE The senate met" in text and "Der Senat tagte" not in text


@pytest.mark.parametrize("engine", ENGINES)
def test_the_comparison_version_pairs_by_marks_across_a_split_paragraph(server, client, env, engine, monkeypatch):
    from translatio import models, translate
    from test_api import _to_preparation
    pid = _to_preparation(client, env)

    def fake(provider, conf, model, system, parts, **kw):
        batch = translate.SPLIT.split(parts[-1]["text"])
        out = [p.replace(": ", ": DE ", 1) if p.startswith("[^") else "DE " + p for p in batch]
        return models.Reply("\n\n===PARAGRAPH_BREAK===\n\n".join(out), 10, 10)

    monkeypatch.setattr(models, "complete", fake)
    wait(client, client.post(f"/api/projects/{pid}/translation/run").json()["id"])
    # the working copy: one paragraph split in two, another changed
    d = client.get(f"/api/projects/{pid}/text/translation").json()
    first = d["versions"][-1]["n"]
    split = d["text"].replace("[^1] Its builders", "[^1]\n\nIts builders", 1).replace("DE The senate met", "Der Senat tagte")
    assert split.count("\n\n") == d["text"].count("\n\n") + 1
    # a second version with one paragraph more still, to show the hint coming back
    more = split.replace("theatre, as", "theatre,\n\nas", 1)
    assert more != split
    assert client.put(f"/api/projects/{pid}/text/translation", json={"text": more, "sha": d["sha"]}).status_code == 200
    client.post(f"/api/projects/{pid}/text/translation/commit", json={"label": "more"})
    d = client.get(f"/api/projects/{pid}/text/translation").json()
    assert client.put(f"/api/projects/{pid}/text/translation", json={"text": split, "sha": d["sha"]}).status_code == 200

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script(f"localStorage.setItem('translatio.lang','en');"
                             f"localStorage.setItem('translatio.compare.{pid}', JSON.stringify({{on: true, n: {first}}}))")
        page.goto(f"{server}/#/p/{pid}/translation")
        page.wait_for_selector(".cmp-box .cmp-par")
        # one more paragraph in the working copy, yet the rest is paired
        page.wait_for_selector(".cmp-hint >> text=0 paragraphs here and 1 in the working copy have no partner")
        assert page.locator(".cmp-par.unpaired").count() == 0
        assert page.locator(".cmp-box.locked").count() == 0
        # the paragraph beside the split is paired loosely: no taking over
        whole = page.locator(".cmp-par", has_text="DE The old temple stood")
        assert "loose" in whole.get_attribute("class")
        whole.hover()
        assert whole.get_by_role("button", name="Take this paragraph into the working copy").is_hidden()
        # a firm pair further on is taken over as before
        sen = page.locator(".cmp-par", has_text="DE The senate met")
        assert "loose" not in sen.get_attribute("class") and "same" not in sen.get_attribute("class")
        sen.hover()
        sen.get_by_role("button", name="Take this paragraph into the working copy").click()
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('DE The senate met')")
        assert "Der Senat tagte" not in page.locator(".cm-content").inner_text()
        assert "same" in sen.get_attribute("class")
        # the hint, once read, is closed, and stays closed after a reload while the numbers stay
        page.locator(".cmp-hint").get_by_role("button", name="Close the hint; it comes back when the numbers change").click()
        assert page.locator(".cmp-hint").is_hidden()
        page.wait_for_timeout(1600)       # autosave
        page.reload()
        page.wait_for_selector(".cmp-box .cmp-par")
        assert page.locator(".cmp-hint").is_hidden()
        # another version: other numbers, the hint is back
        page.locator(".cmp-select").select_option(index=0)
        page.wait_for_selector(".cmp-hint >> text=2 paragraphs here and 1 in the working copy have no partner")
        browser.close()
        assert errors == []
    text = client.get(f"/api/projects/{pid}/text/translation").json()["text"]
    assert "DE The senate met" in text and "[^1]\n\nIts builders" in text


@pytest.mark.parametrize("engine", ENGINES)
def test_an_epub_master_without_page_images(server, client, env, engine):
    from test_readers import make_epub
    path = make_epub(env / "book.epub", {"ch.xhtml": "<h1>Title</h1><p>The old temple stood by the harbour.</p>"})
    pid = client.post("/api/projects", files={"file": ("book.epub", path.read_bytes())}, data={"meta": "{}"}).json()["id"]
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.get_by_role("button", name="Read the file").click()
        page.wait_for_function("() => document.querySelector('.cm-content') && document.querySelector('.cm-content').innerText.includes('old temple')")
        assert not page.locator(".pane.left").is_visible()
        assert page.get_by_role("button", name="Page correction").count() == 0
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_a_note_of_several_lines_and_paragraphs_is_shown_as_a_note(server, client, env, engine):
    """The lines a note runs on over, after a backslash and in a further
    paragraph indented after a blank line, are the note's, not running text."""
    md = ("---\ntitle: T\n---\n\nRunning text [^1].\n\nMore running text.\n\n"
          "[^1]: Homicide point ne seras\\\nDe fait ni de consentement.\n\n    A further paragraph.\n\n"
          "Body again.\n").encode("utf-8")
    pid = client.post("/api/projects", files={"file": ("notes.md", md)}, data={"meta": "{}"}).json()["id"]
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.get_by_role("button", name="Read the file").click()
        page.wait_for_function("() => document.querySelector('.cm-content') && document.querySelector('.cm-content').innerText.includes('Body again')")
        classes = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.cm-line')]
            .filter((l) => l.innerText.trim()).map((l) => [l.innerText.trim(), l.className]))""")
        note = [k for k in classes if k.startswith(("Homicide", "[^1]", "De fait", "A further"))]
        assert len(note) == 3 and all("t-def" in classes[k] and "t-par" not in classes[k] for k in note)
        assert "t-def" not in classes["More running text."] and "t-def" not in classes["Body again."]
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_production_stage(server, client, env, engine, monkeypatch):
    from test_api import _translated
    pid = _translated(client, env, monkeypatch)
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','de')")
        page.goto(f"{server}/#/p/{pid}/production")
        title = page.locator(".production .form input:not([type=checkbox])").first
        title.fill("Der Tempel")
        title.press("Tab")
        page.wait_for_selector("ul.files li:has-text('Der Tempel (Neuumbruch).pdf')")
        page.get_by_label("EPUB").check()
        page.wait_for_selector("ul.files li:has-text('Der Tempel.epub')")
        assert page.get_by_label("Synopse").is_enabled()
        page.get_by_role("button", name="Dateien erzeugen").click()
        page.wait_for_selector("a:has-text('Der Tempel.epub')", timeout=120000)
        assert page.locator("a:has-text('Der Tempel (Neuumbruch).pdf')").count() == 1
        if shot := os.environ.get("TRANSLATIO_SHOT"):
            page.screenshot(path=shot, full_page=True)
        browser.close()
        assert errors == []
    assert (env / "projects" / "Output" / "Der Tempel.epub").is_file()


@pytest.mark.parametrize("engine", ENGINES[:1])
def test_a_bundle_without_translation_in_the_interface(server, env, engine):
    """A bundle dropped as three files: the intake shows its PDF and
    pagination, the translation stage drops out, and production sets the
    master page for page."""
    from test_untranslated import _bundle
    from fastapi.testclient import TestClient
    from translatio.app import app
    b = _bundle(TestClient(app, headers={"X-Translatio": "1"}), env)
    with pw_api.sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang', 'de')")
        page.goto(server + "/#/")
        page.set_input_files("input[type=file]", [str(b / "Sample Article.md"), str(b / "Sample Article.md.pagination.json"),
                                                   str(b / "Sample Article.pdf")])
        page.wait_for_url("**/intake")
        page.get_by_text("PDF mit den Seiten").wait_for()
        assert page.get_by_text("Sample Article.pdf").count() and page.get_by_text("vorhanden").count()
        assert page.get_by_text("Es wird nicht übersetzt").count()
        assert "skipped" in page.locator(".stagebar a", has_text="Übersetzung").get_attribute("class")
        pid = page.url.split("/p/")[1].split("/")[0]
        c = TestClient(app, headers={"X-Translatio": "1"})
        wait(c, c.post(f"/api/projects/{pid}/scriptor").json()["id"])
        c.post(f"/api/projects/{pid}/stages/intake/close", json={"next": "master"})
        page.goto(server + f"/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")
        page.locator("button.primary", has_text="abschließen").first.click()
        assert page.locator(".modal select").input_value() == "production"
        page.get_by_text("Abschließen und weiter").click()
        page.wait_for_url("**/production")
        page.get_by_text("Gesetzt wird: Master, Fassung").wait_for()
        assert page.locator("label.check", has_text="Seitengetreu").locator("input").is_enabled()
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize("engine", ENGINES)
def test_work_note_and_colophon_note(server, client, env, engine):
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": json.dumps({"source_lang": "en"})}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    client.post(f"/api/projects/{pid}/stages/intake/close", json={"next": "master"})
    client.post(f"/api/projects/{pid}/stages/master/close", json={})
    shots = os.environ.get("TRANSLATIO_SHOTS")

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:  # browser not installed here
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','de')")
        page.goto(f"{server}/#/p/{pid}/production")
        page.wait_for_selector(".production textarea")

        # the work note, from the top bar
        page.locator("#note-btn").click()
        page.locator(".modal textarea").fill("Noten 12–14 fehlen noch.\nS. 7 prüfen.")
        if shots:
            page.screenshot(path=f"{shots}/work-note-dialog.png")
        page.get_by_role("button", name="Speichern", exact=True).click()
        page.wait_for_selector("#note-btn.filled")
        assert client.get(f"/api/projects/{pid}").json()["work_note"] == "Noten 12–14 fehlen noch.\nS. 7 prüfen."

        # the colophon note, in the order
        page.locator(".production textarea").fill("Übersetzer: Alfred von Reumont\nTitel: *Heimkehr*")
        page.locator(".production textarea").blur()
        page.wait_for_function(f"() => fetch('/api/projects/{pid}/production', {{headers: {{'X-Translatio': '1'}}}})"
                               ".then(r => r.json()).then(s => s.order.colophon_note.startsWith('Übersetzer'))")
        if shots:
            page.screenshot(path=f"{shots}/production-note.png")

        # the list shows the work note's first line
        page.goto(f"{server}/#/")
        page.wait_for_selector(".project-row .work-note")
        assert "Noten 12–14 fehlen noch." in page.locator(".project-row .work-note").inner_text()
        if shots:
            page.screenshot(path=f"{shots}/projects.png")
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_claudes_help_beside_the_editor(server, client, env, engine, monkeypatch):
    import sys
    from pathlib import Path
    from translatio import assist
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(env / "claude"))
    from translatio import settings
    settings.save({"assist": {"claude": {"command": str(Path(__file__).parent / "fake_claude.py")}}})
    pid = client.post("/api/projects", files={"file": ("a.md", b"# A\n\nText.\n\nMore text.\n", "text/markdown")}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")
        page.evaluate("""() => {
            const v = document.querySelector('.editor-wrap').cmEditorView;
            const i = v.state.doc.toString().indexOf('Text.');
            v.dispatch({selection: {anchor: i, head: i + 5}});
        }""")
        page.locator("#assist-btn").click()
        page.wait_for_selector(".assist textarea")
        assert "5 characters" in page.locator(".assist .a-input").inner_text()
        page.locator(".assist textarea").fill("CORRECT this")
        page.locator(".assist").get_by_role("button", name="Send", exact=True).click()
        page.wait_for_selector(".assist .a-proposal", timeout=30000)
        assert "Done" in page.locator(".assist .a-agent").last.inner_text()
        page.locator(".assist").get_by_role("button", name="Review…", exact=True).click()
        page.wait_for_selector(".modal .hunk")
        assert page.locator(".modal .hunk").count() == 1
        page.locator(".modal").get_by_role("button", name="Accept all", exact=True).click()
        page.wait_for_function("() => document.querySelector('.cm-content').innerText.includes('Text, corrected.')")
        page.wait_for_function("() => !document.querySelector('.assist .a-proposal')")
        # the panel stays open on the next stage, with its own conversations
        page.goto(f"{server}/#/p/{pid}/preparation")
        page.wait_for_function("() => document.querySelector('.assist header').innerText.includes('Preparation')")
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_the_agent_for_new_conversations_is_chosen_in_the_settings(server, client, env, engine, monkeypatch):
    from pathlib import Path
    from translatio import settings
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(env / "claude"))
    monkeypatch.setenv("GEMINI_CLI_HOME", str(env / "gemini-home"))
    here = Path(__file__).parent
    settings.save({"assist": {"claude": {"command": str(here / "fake_claude.py")},
                              "gemini": {"command": str(here / "fake_gemini.py")}}})
    pid = client.post("/api/projects", files={"file": ("a.md", b"# A\n\nText.\n\nMore text.\n", "text/markdown")}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/settings")
        sel = page.locator("select:has(option[value='codex'])")
        sel.select_option("gemini")
        assert page.get_by_text("Limit per turn (model turns)").is_visible()
        assert not page.get_by_text("Limit per turn ($)").is_visible()
        page.get_by_role("button", name="Save", exact=True).click()
        page.wait_for_timeout(300)
        assert settings.load()["assist"]["agent"] == "gemini"

        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")
        assert page.locator("#assist-btn").inner_text() == "✦ Gemini"
        page.locator("#assist-btn").click()
        page.locator(".assist textarea").fill("CORRECT this")
        page.locator(".assist").get_by_role("button", name="Send", exact=True).click()
        page.wait_for_selector(".assist .a-proposal", timeout=30000)
        assert "Gemini's proposal: one change" in page.locator(".assist .a-proposal").inner_text()
        assert "Done" in page.locator(".assist .a-agent").last.inner_text()
        page.locator(".assist").get_by_role("button", name="Review…", exact=True).click()
        page.wait_for_selector(".modal .hunk")
        assert "Gemini's proposal" in page.locator(".modal h2").inner_text()
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_project_list_sorted_and_searched(server, client, env, engine):
    import os
    from translatio import settings
    for i, (name, author) in enumerate((("Zeta.md", "Anna Bauer"), ("Alpha.md", "Carl Adler"), ("Mitte.md", ""))):
        pid = client.post("/api/projects", files={"file": (name, b"# T\n\nText.\n", "text/markdown")},
                          data={"meta": json.dumps({"author": author})}).json()["id"]
        for f in (settings.root() / pid).glob("*.json*"):   # worked on one after the other
            os.utime(f, (time.time() + 60 * i, time.time() + 60 * i))

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:  # browser not installed here
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(server)
        page.wait_for_selector(".project-row")
        titles = lambda: page.locator(".project-row .title").all_inner_texts()
        assert titles()[0] == "Mitte"                       # last worked on first

        page.select_option(".project-tools select", "title")
        assert titles() == ["Alpha", "Mitte", "Zeta"]
        page.select_option(".project-tools select", "author")
        assert titles() == ["Alpha", "Zeta", "Mitte"]       # Adler, Bauer, none last

        page.fill(".project-search", "bau")
        assert titles() == ["Zeta"]
        page.fill(".project-search", "nobody")
        assert page.locator(".projects .empty").count() == 1

        page.reload()                                       # the order is kept
        page.wait_for_selector(".project-row")
        assert page.locator(".project-tools select").input_value() == "author"
        assert not errors
        browser.close()


@pytest.mark.parametrize("engine", ENGINES)
def test_last_position_and_bookmarks(server, client, env, engine):
    pdf = make_pdf(env / "s.pdf", pages=8)
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": "{}"}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    top = "() => document.querySelector('.editor-wrap').cmEditorView.scrollDOM.scrollTop"

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:  # browser not installed here
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 500})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")
        assert page.evaluate(top) == 0

        # scrolled down, the cursor put there: kept two seconds later
        page.evaluate("""() => {
            const v = document.querySelector('.editor-wrap').cmEditorView;
            const i = v.state.doc.toString().indexOf('On page 6');
            v.dispatch({selection: {anchor: i}, scrollIntoView: true}); v.focus();
        }""")
        page.wait_for_function(f"({top})() > 100")
        want = client.get(f"/api/projects/{pid}/text/master").json()["text"].index("On page 6")
        for _ in range(50):
            last = client.get(f"/api/projects/{pid}/text/master").json()["last"]
            if last and last["cursor"] == want:
                break
            time.sleep(0.1)
        assert last and last["cursor"] == want

        # a bookmark at the cursor, by the keys
        page.keyboard.press("ControlOrMeta+Alt+b")
        page.wait_for_selector(".item.bookmark")
        assert page.locator(".cm-content .bubble.bookmark").count() == 1
        page.locator(".item.bookmark input").fill("Here")
        page.locator(".item.bookmark input").press("Enter")

        # opened anew: back at the place, the cursor where it was
        page.reload()
        page.wait_for_selector(".cm-content")
        page.wait_for_function(f"({top})() > 100")
        assert page.evaluate("() => document.querySelector('.editor-wrap').cmEditorView.state.selection.main.head") == want
        page.get_by_role("button", name="Bookmarks").click()
        assert page.locator(".item.bookmark input").input_value() == "Here"
        browser.close()
        assert errors == []


@pytest.mark.parametrize("engine", ENGINES)
def test_hand_work_is_kept_when_leaving_and_asked_before_deleting(server, client, env, engine):
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": "{}"}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    text = client.get(f"/api/projects/{pid}/text/master").json()["text"]
    i = text.index("temple")
    client.post(f"/api/projects/{pid}/notes", json={"stage": "master", "text": "Keep me", "start": i, "end": i + 6})

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:  # browser not installed here
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")

        # the change from one text to another counts characters as the server does
        got = page.evaluate("""async () => {
            const { changeOf } = await import('/static/app.js');
            return [changeOf('𝔊od and 𝔐an', '𝔊od or 𝔐an'), changeOf('a𝔊b', 'a𝔐b'), changeOf('abc', 'abc')];
        }""")
        assert got == [{"start": 4, "end": 7, "insert": "or"}, {"start": 1, "end": 2, "insert": "𝔐"},
                       {"start": 3, "end": 3, "insert": ""}]

        # deleting a note asks first; "Cancel" keeps it
        page.get_by_role("button", name=re.compile(r"^Notes\b")).click()      # the tab, not "Footnotes"
        page.wait_for_selector(".item.note")
        page.locator(".item.note").get_by_role("button", name="Delete").click()
        page.wait_for_selector(".modal-back:not([hidden])")
        page.locator(".modal").get_by_role("button", name="Cancel").click()
        assert len(client.get(f"/api/projects/{pid}/text/master").json()["notes"]) == 1
        page.locator(".item.note").get_by_role("button", name="Delete").click()
        page.locator(".modal").get_by_role("button", name="Delete").click()
        page.wait_for_selector(".item.note", state="detached")
        assert client.get(f"/api/projects/{pid}/text/master").json()["notes"] == []

        # typed and left at once, before the save would have come: the edit is kept
        page.evaluate("""() => {
            const v = document.querySelector('.editor-wrap').cmEditorView;
            const i = v.state.doc.toString().indexOf('temple');
            v.dispatch({changes: {from: i, insert: 'weathered '}});
        }""")
        page.goto(f"{server}/api/info")
        for _ in range(50):
            if "weathered temple" in client.get(f"/api/projects/{pid}/text/master").json()["text"]:
                break
            time.sleep(0.1)
        assert "weathered temple" in client.get(f"/api/projects/{pid}/text/master").json()["text"]
        browser.close()
        assert errors == []


@contextlib.contextmanager
def _noted_master(server, client, env, engine):
    """The master of a small project with one note, its notes shown: the page,
    the project's path, and helpers to type and to read both texts."""
    pdf = make_pdf(env / "s.pdf")
    pid = client.post("/api/projects", files={"file": ("Sample.pdf", pdf.read_bytes())},
                      data={"meta": "{}"}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    path = f"/api/projects/{pid}"
    i = client.get(f"{path}/text/master").json()["text"].index("temple")
    client.post(f"{path}/notes", json={"stage": "master", "text": "Keep me", "start": i, "end": i + 6})
    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:  # browser not installed here
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")
        page.get_by_role("button", name=re.compile(r"^Notes\b")).click()      # the tab, not "Footnotes"
        page.wait_for_selector(".item.note")
        yield page, path
        browser.close()
        assert errors == []


# typed before a word, then a click on "Done" in the same moment: the page does both
TYPE = """([before, words, done]) => {
    const v = document.querySelector('.editor-wrap').cmEditorView, i = v.state.doc.toString().indexOf(before);
    v.dispatch({changes: {from: i, insert: words}});
    if (done) [...document.querySelectorAll('.item.note button')].find((b) => b.textContent === 'Done').click();
}"""
SHOWN = "() => document.querySelector('.editor-wrap').cmEditorView.state.doc.toString()"


def _saved_text(client, path, words):
    """The text the server holds, once it has the words; else as it is after five seconds."""
    for _ in range(50):
        text = client.get(f"{path}/text/master").json()["text"]
        if words in text:
            break
        time.sleep(0.1)
    return text


@pytest.mark.parametrize("engine", ENGINES)
def test_what_was_just_typed_survives_a_click_on_a_note(server, client, env, engine):
    with _noted_master(server, client, env, engine) as (page, path):
        page.evaluate(TYPE, ["temple", "weathered ", True])
        page.wait_for_selector(".item.note.closed")
        assert "weathered temple" in page.evaluate(SHOWN)
        assert "weathered temple" in _saved_text(client, path, "weathered temple")
        assert client.get(f"{path}/text/master").json()["notes"][0]["status"] == "done"


@pytest.mark.parametrize("engine", ENGINES)
def test_a_save_during_a_slow_reload_is_not_undone(server, client, env, engine):
    with _noted_master(server, client, env, engine) as (page, path):
        # the text asked for arrives only after the save of what was typed since
        page.evaluate("""() => {
            const send = window.fetch; let slow = true;
            window.fetch = async (url, opts) => {
                const r = await send(url, opts);
                if (slow && /\\/text\\/master$/.test(url) && (opts?.method || 'GET') === 'GET') {
                    slow = false; await new Promise((ok) => setTimeout(ok, 2500)); window.late = true;
                }
                return r;
            };
        }""")
        page.evaluate(TYPE, ["temple", "weathered ", True])
        page.wait_for_function("() => window.late")
        page.wait_for_selector(".item.note.closed")
        assert "weathered temple" in page.evaluate(SHOWN)
        assert "weathered temple" in _saved_text(client, path, "weathered temple")


@pytest.mark.parametrize("engine", ENGINES)
def test_an_edit_after_a_reload_lands_where_it_was_made(server, client, env, engine):
    with _noted_master(server, client, env, engine) as (page, path):
        # changed elsewhere, and taken in when the window comes to the front
        cur = client.get(f"{path}/text/master").json()
        new = cur["text"].replace("The first paragraph", "The very first and longest paragraph")
        client.put(f"{path}/text/master", json={"text": new, "sha": cur["sha"]})
        page.evaluate("() => window.dispatchEvent(new Event('focus'))")
        page.wait_for_function(f"() => ({SHOWN})().includes('longest')")
        # typed and left at once: only the change is sent
        page.evaluate(TYPE, ["temple", "weathered ", False])
        page.evaluate("() => window.dispatchEvent(new Event('pagehide'))")
        assert _saved_text(client, path, "weathered") == new.replace("temple", "weathered temple", 1)


@pytest.mark.parametrize("engine", ENGINES)
def test_what_was_typed_into_a_text_changed_elsewhere_is_held(server, client, env, engine):
    with _noted_master(server, client, env, engine) as (page, path):
        cur = client.get(f"{path}/text/master").json()
        client.put(f"{path}/text/master", json={"text": cur["text"].replace("temple", "pantheon", 1), "sha": cur["sha"]})
        page.evaluate(TYPE, ["temple", "weathered ", True])
        page.wait_for_function(f"() => ({SHOWN})().includes('pantheon')")
        kept = client.get(f"{path}/text/master").json()["versions"][-1]
        assert kept["label"] == "kept from a refused save"
        held = client.get(f"{path}/text/master/versions/{kept['n']}")
        assert held.status_code == 200 and "weathered temple" in held.text


@pytest.mark.parametrize("engine", ENGINES)
def test_an_agents_work_behind_a_changed_text_is_shown_to_carry_over(server, client, env, engine, monkeypatch):
    from pathlib import Path
    from translatio import proposals, settings
    from translatio.project import Project, sha
    # the panel shows an agent's work only where the agent is found: not left to
    # whether a real Claude is installed (it is not on CI)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(env / "claude"))
    settings.save({"assist": {"claude": {"command": str(Path(__file__).parent / "fake_claude.py")}}})
    pid = client.post("/api/projects", files={"file": ("a.md", b"# A\n\nText.\n\nMore text.\n", "text/markdown")}).json()["id"]
    wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])
    p = Project(settings.root() / pid)
    start = p.working_text("master")
    proposals.save(p, "master", sha(start), start.replace("More text.", "More text, by the agent."),
                   author="claude", label="Claude", session="s1", base_text=start)
    cur = client.get(f"/api/projects/{pid}/text/master").json()
    client.put(f"/api/projects/{pid}/text/master", json={"text": cur["text"] + "\nAdded.\n", "sha": cur["sha"]})

    with pw_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except Exception as e:
            pytest.skip(f"{engine} not available: {e}")
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('translatio.lang','en')")
        page.goto(f"{server}/#/p/{pid}/master")
        page.wait_for_selector(".cm-content")
        page.locator("#assist-btn").click()
        page.wait_for_selector(".assist .a-proposal")
        assert "no longer fits" in page.locator(".assist .a-proposal").inner_text()
        page.locator(".assist").get_by_role("button", name="Review…", exact=True).click()
        page.wait_for_selector(".modal .hunk")
        # what the agent changed, against the text it started from; to copy, not to apply
        assert page.locator(".modal .hunk").count() == 1 and "by the agent" in page.locator(".modal .hunk ins").inner_text()
        assert page.locator(".modal input[type=checkbox]").count() == 0
        assert page.locator(".modal").get_by_role("button", name="Accept all").count() == 0
        assert page.locator(".modal").get_by_role("button", name="Copy Claude's whole text").count() == 1
        page.locator(".modal").get_by_role("button", name="Close", exact=True).click()
        browser.close()
        assert errors == []
