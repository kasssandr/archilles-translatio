"""Claude's help: Claude Code called from the interface, its changes to a
stage's text offered as a proposal, the conversation taken on in a terminal
and back."""

import json
import sys
from pathlib import Path

import pytest

from conftest import wait

FAKE = Path(__file__).parent / "fake_claude.py"


@pytest.fixture()
def claude(env, monkeypatch):
    from translatio import assist
    from translatio import settings
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(env / "claude"))
    settings.save({"assist": {"claude": {"command": str(FAKE)}}})
    return assist


def _project(client):
    pid = client.post("/api/projects", files={"file": ("a.md", b"# A\n\nText.\n\nMore text.\n", "text/markdown")}).json()["id"]
    assert wait(client, client.post(f"/api/projects/{pid}/scriptor").json()["id"])["status"] == "done"
    return pid


def _turn(client, pid, message, session=None, selection=None, stage="master"):
    job = client.post(f"/api/projects/{pid}/assist",
                      json={"stage": stage, "message": message, "session": session, "selection": selection}).json()
    return wait(client, job["id"])


def _calls(env, pid):
    from translatio import settings
    path = settings.root() / pid / "assist" / "fake_calls.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_a_turn_offers_claudes_changes_as_a_proposal(client, env, claude):
    from translatio import settings
    pid = _project(client)
    before = client.get(f"/api/projects/{pid}/text/master").json()
    end = _turn(client, pid, "CORRECT the first paragraph",
                selection={"from": 5, "to": 10, "quote": "Text.", "page": None})
    assert end["status"] == "done", end
    r = end["result"]
    assert r["proposal"] and r["changes"] == 1 and r["answer"].startswith("Done")

    # the text itself is untouched until the person takes the proposal
    assert client.get(f"/api/projects/{pid}/text/master").json()["text"] == before["text"]
    call = _calls(env, pid)[0]
    assert "--session-id" in call["args"] and "--permission-mode" in call["args"]
    assert call["prompt"].startswith("<translatio>") and "assist/draft-master.md" in call["prompt"]
    assert "«Text.»" in call["prompt"] and call["prompt"].rstrip().endswith("CORRECT the first paragraph")
    assert (settings.root() / pid / "CLAUDE.md").read_text(encoding="utf-8").startswith("# This folder is a Translatio project")

    state = client.get(f"/api/projects/{pid}/assist?stage=master").json()
    assert [p["id"] for p in state["proposals"]] == [r["proposal"]] and len(state["sessions"]) == 1
    # the conversation as shown: the person's words without the situation, Claude's answer, its steps
    msgs = client.get(f"/api/projects/{pid}/assist/sessions/{r['session']}").json()["messages"]
    assert msgs[0] == {"role": "user", "text": "CORRECT the first paragraph", "at": msgs[0]["at"]}
    assert [m["role"] for m in msgs[1:]] == ["tool", "agent"]

    review = client.get(f"/api/projects/{pid}/proposals/{r['proposal']}").json()
    assert review["author"] == "claude" and not review["stale"] and len(review["hunks"]) == 1
    applied = client.post(f"/api/projects/{pid}/proposals/{r['proposal']}/apply", json={"accept": None}).json()
    assert applied["accepted"] == 1 and applied["version"]
    text = client.get(f"/api/projects/{pid}/text/master").json()
    assert "Text, corrected." in text["text"] and text["versions"][-1]["author"] == "claude"
    assert client.get(f"/api/projects/{pid}/assist?stage=master").json()["proposals"] == []


def test_a_second_turn_goes_on_from_the_open_proposal(client, env, claude):
    pid = _project(client)
    first = _turn(client, pid, "CORRECT it")["result"]
    second = _turn(client, pid, "and MORE", session=first["session"])["result"]
    assert "--resume" in _calls(env, pid)[1]["args"]
    assert second["session"] == first["session"] and second["changes"] == 2
    # one proposal holds both turns; the first is settled by it
    state = client.get(f"/api/projects/{pid}/assist?stage=master").json()
    assert [p["id"] for p in state["proposals"]] == [second["proposal"]]
    # and the person may take a part of it
    hunks = client.get(f"/api/projects/{pid}/proposals/{second['proposal']}").json()["hunks"]
    pick = [h["id"] for h in hunks if "more" in h["new"]]
    client.post(f"/api/projects/{pid}/proposals/{second['proposal']}/apply", json={"accept": pick})
    text = client.get(f"/api/projects/{pid}/text/master").json()["text"]
    assert "# A, more" in text and "Text, corrected." not in text


def _a_terminal(m, assist):
    """A terminal program, where the machine has none (a server without a
    desktop). On a Mac the command stands inside a script, so the tests read
    what is opened as one line."""
    which = assist.shutil.which
    m.setattr(assist.shutil, "which",
              lambda name, *a, **k: f"/usr/bin/{name}" if name == "x-terminal-emulator" else which(name, *a, **k))


def test_the_terminal_and_back(client, env, claude, monkeypatch):
    from translatio import settings
    pid = _project(client)
    sid = _turn(client, pid, "look at it")["result"]["session"]
    opened = []
    with monkeypatch.context() as m:
        _a_terminal(m, claude)
        m.setattr(claude.subprocess, "Popen", lambda args, **kw: opened.append(" ".join(args)))
        r = client.post(f"/api/projects/{pid}/assist/sessions/{sid}/terminal").json()
    assert opened and "--resume" in opened[0] and sid in opened[0] and sid in r["command"]

    # in the terminal Claude changes the draft; back in the interface it is fetched
    draft = settings.root() / pid / "assist" / "draft-master.md"
    draft.write_text(draft.read_text(encoding="utf-8").replace("More text.", "More text, from the terminal."),
                     encoding="utf-8", newline="\n")
    assert client.get(f"/api/projects/{pid}/assist?stage=master").json()["draft"]["changed"]
    got = client.post(f"/api/projects/{pid}/assist/collect", json={"stage": "master"}).json()
    assert got["proposal"] and got["changes"] == 1
    assert not client.get(f"/api/projects/{pid}/assist?stage=master").json()["draft"]["changed"]


def test_a_draft_changed_in_the_terminal_is_kept_for_the_next_turn(client, env, claude, monkeypatch):
    from translatio import settings
    pid = _project(client)
    sid = _turn(client, pid, "look at it")["result"]["session"]
    with monkeypatch.context() as m:
        m.setattr(claude.subprocess, "Popen", lambda args, **kw: None)
        client.post(f"/api/projects/{pid}/assist/sessions/{sid}/terminal")
    draft = settings.root() / pid / "assist" / "draft-master.md"
    draft.write_text(draft.read_text(encoding="utf-8").replace("More text.", "More text, terminal."),
                     encoding="utf-8", newline="\n")
    r = _turn(client, pid, "CORRECT too", session=sid)["result"]
    assert r["changes"] == 2


def test_a_draft_behind_a_changed_text_is_kept_to_be_carried_over_by_hand(client, env, claude, monkeypatch):
    from translatio import settings
    pid = _project(client)
    sid = _turn(client, pid, "look at it")["result"]["session"]
    with monkeypatch.context() as m:
        m.setattr(claude.subprocess, "Popen", lambda args, **kw: None)
        client.post(f"/api/projects/{pid}/assist/sessions/{sid}/terminal")
    draft = settings.root() / pid / "assist" / "draft-master.md"
    started = draft.read_text(encoding="utf-8")
    draft.write_text(started.replace("More text.", "More text, by the agent."), encoding="utf-8", newline="\n")
    cur = client.get(f"/api/projects/{pid}/text/master").json()
    client.put(f"/api/projects/{pid}/text/master", json={"text": cur["text"] + "\nAdded.\n", "sha": cur["sha"]})
    assert client.get(f"/api/projects/{pid}/assist?stage=master").json()["draft"]["stale"]

    got = client.post(f"/api/projects/{pid}/assist/collect", json={"stage": "master"}).json()

    # kept, though it no longer fits: what the agent changed, against the text it started from
    assert got["proposal"] and got["stale"] and got["changes"] == 1
    review = client.get(f"/api/projects/{pid}/proposals/{got['proposal']}").json()
    assert review["stale"] and review["base_text"] == started and "by the agent" in review["text"]
    assert len(review["hunks"]) == 1 and "by the agent" in review["hunks"][0]["new"]
    assert client.post(f"/api/projects/{pid}/proposals/{got['proposal']}/apply", json={"accept": None}).status_code == 409
    # the next turn in the conversation leaves it where it is
    _turn(client, pid, "CORRECT it", session=sid)
    open_ = [p["id"] for p in client.get(f"/api/projects/{pid}/assist?stage=master").json()["proposals"]]
    assert got["proposal"] in open_ and len(open_) == 2


def test_claude_asks_before_large_work_and_stops_at_the_limit(client, env, claude):
    from translatio import settings
    pid = _project(client)
    r = _turn(client, pid, "CORRECT and BUDGET")["result"]
    call = _calls(env, pid)[0]["args"]
    rule = call[call.index("--append-system-prompt") + 1]
    assert "ask first" in rule and rule in (settings.root() / pid / "CLAUDE.md").read_text(encoding="utf-8")
    assert call[call.index("--max-budget-usd") + 1] == "5"
    # stopped at the limit: no error, and what was changed so far is offered
    assert r["limit_reached"] == {"agent": "claude", "usd": 5} and not r["error"] and r["proposal"] and r["changes"] == 1

    settings.save({"assist": {"claude": {"max_budget_usd": 0}}})
    _turn(client, pid, "a question", session=r["session"])
    assert "--max-budget-usd" not in _calls(env, pid)[1]["args"]


def test_claude_code_failing_is_reported(client, env, claude):
    pid = _project(client)
    end = _turn(client, pid, "FAIL now")
    assert end["status"] == "failed" and "something went wrong" in end["error"]


def test_a_stage_without_text_has_no_draft(client, env, claude):
    pid = _project(client)
    r = _turn(client, pid, "CORRECT the order", stage="production")["result"]
    assert "proposal" not in r
    assert "no text" not in _calls(env, pid)[0]["prompt"]


def test_without_claude_code(client, env, monkeypatch):
    from translatio import settings
    settings.save({"assist": {"claude": {"command": str(env / "nowhere" / "claude.exe")}}})
    pid = client.post("/api/projects", files={"file": ("a.md", b"# A\n", "text/markdown")}).json()["id"]
    assert client.get("/api/assist").json()["available"] is False
    assert client.post(f"/api/projects/{pid}/assist", json={"stage": "master", "message": "hi"}).status_code == 400
