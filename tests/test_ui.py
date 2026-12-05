"""The interface in a real browser engine: Chromium and WebKit (Safari's engine).

Skipped where Playwright or its browsers are not installed; CI installs them.
"""

import json
import os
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
