"""Help by other agents than Claude Code: the Gemini CLI, the Antigravity CLI
and Codex, each read
through its own adapter, their changes offered the same way."""

import json
from pathlib import Path

import pytest

from conftest import wait
from test_assist import _calls, _project, _turn

HERE = Path(__file__).parent


@pytest.fixture()
def gemini(env, monkeypatch):
    from translatio import settings
    monkeypatch.setenv("GEMINI_CLI_HOME", str(env / "gemini-home"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)      # the machine's own, not the test's
    settings.save({"assist": {"agent": "gemini", "gemini": {"command": str(HERE / "fake_gemini.py")}}})


@pytest.fixture()
def codex(env, monkeypatch):
    from translatio import settings
    monkeypatch.setenv("CODEX_HOME", str(env / "codex-home"))
    settings.save({"assist": {"agent": "codex", "codex": {"command": str(HERE / "fake_codex.py")}}})


def test_gemini_turns_go_on_in_its_own_session(client, env, gemini):
    from translatio import settings
    pid = _project(client)
    first = _turn(client, pid, "CORRECT it")
    assert first["status"] == "done", first
    r = first["result"]
    assert r["agent"] == "gemini" and r["changes"] == 1 and r["answer"].startswith("Done")
    # the words that came in pieces are passed on whole, before the step they precede
    from translatio import jobs
    said = [(e["message"], e.get("text") or e.get("line")) for e in jobs.get(first["id"]).events
            if e["message"] in ("assist_text", "assist_tool")]
    assert said == [("assist_text", "Let me look."), ("assist_tool", "replace assist/draft-master.md"),
                    ("assist_text", "Done: draft-master.md.")]
    call = _calls(env, pid)[0]
    assert "--resume" not in call["args"] and call["args"][call["args"].index("--approval-mode") + 1] == "auto_edit"
    assert call["prompt"].startswith("<translatio>") and "GEMINI.md in this folder" in call["prompt"]
    folder = settings.root() / pid
    assert (folder / "GEMINI.md").read_text(encoding="utf-8").startswith("# This folder is a Translatio project")
    assert json.loads((folder / ".gemini" / "settings.json").read_text())["model"]["maxSessionTurns"] == 60
    # no key of Translatio's for Gemini: the CLI's own sign-in, and the folder trusted for the turn
    assert "GEMINI_CLI_AUTH_OVERRIDE" not in call["env"] and call["env"]["GEMINI_CLI_TRUST_WORKSPACE"] == "true"

    review = client.get(f"/api/projects/{pid}/proposals/{r['proposal']}").json()
    assert review["author"] == "gemini" and len(review["hunks"]) == 1
    assert review["model"] == "gemini-main"      # from the end of the stream, not the "auto" of its start

    # the next turn goes on in Gemini's own session, by its id
    session = next(s for s in client.get(f"/api/projects/{pid}/assist?stage=master").json()["sessions"])
    assert session["agent"] == "gemini" and session["native"] and session["native"] != session["id"]
    second = _turn(client, pid, "and MORE", session=r["session"])["result"]
    args = _calls(env, pid)[1]["args"]
    assert args[args.index("--resume") + 1] == session["native"] and second["changes"] == 2

    msgs = client.get(f"/api/projects/{pid}/assist/sessions/{r['session']}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "tool", "agent"] * 2
    assert not any("THINKING" in m["text"] or "session_context" in m["text"] for m in msgs)
    assert msgs[0]["text"] == "CORRECT it" and msgs[1]["text"] == "replace assist/draft-master.md"

    # in a terminal: Gemini's own session, resumed
    from translatio import assist
    from test_assist import _a_terminal
    opened = []
    with pytest.MonkeyPatch.context() as m:
        _a_terminal(m, assist)
        m.setattr(assist.subprocess, "Popen", lambda args, **kw: opened.append(" ".join(args)))
        t = client.post(f"/api/projects/{pid}/assist/sessions/{r['session']}/terminal").json()
    assert session["native"] in t["command"] and "--resume" in opened[0]


def test_gemini_runs_on_translatios_key(client, env, gemini):
    from translatio import settings
    settings.save({"providers": {"gemini": {"api_key": "AIza-test"}}})
    pid = _project(client)
    _turn(client, pid, "a question")
    e = _calls(env, pid)[0]["env"]
    assert e["GEMINI_API_KEY"] == "AIza-test" and e["GEMINI_CLI_AUTH_OVERRIDE"] == "gemini-api-key"
    settings.save({"assist": {"gemini": {"auth": "login"}}})
    _turn(client, pid, "another")
    assert "GEMINI_CLI_AUTH_OVERRIDE" not in _calls(env, pid)[1]["env"]


def test_an_older_gemini_session_file_is_read_too(env, monkeypatch, tmp_path):
    from translatio import agents
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path))
    chats = tmp_path / ".gemini" / "tmp" / "proj" / "chats"
    chats.mkdir(parents=True)
    sid = "1234abcd-0000-0000-0000-000000000000"
    (chats / "session-2026-12-15T10-00-1234abcd.json").write_text(json.dumps({"sessionId": sid, "messages": [
        {"type": "user", "content": [{"text": "<translatio>x</translatio>\n\nHello"}], "timestamp": "t"},
        {"type": "gemini", "content": "Hi.", "toolCalls": [{"name": "read_file", "args": {"file_path": "a.md"}}], "timestamp": "t"}]}))
    msgs = agents.AGENTS["gemini"].messages(sid, tmp_path / "proj")
    assert [(m["role"], m["text"]) for m in msgs] == [("user", "Hello"), ("agent", "Hi."), ("tool", "read_file a.md")]


def test_gemini_stopped_at_its_limit_and_failing(client, env, gemini):
    pid = _project(client)
    r = _turn(client, pid, "CORRECT and LIMIT")["result"]
    assert r["limit_reached"] == {"agent": "gemini", "turns": 60} and not r["error"] and r["changes"] == 1
    end = _turn(client, pid, "FAIL", session=r["session"])
    assert end["status"] == "done" and end["result"]["error"] and "no quota" in end["result"]["error_text"]


@pytest.fixture()
def antigravity(env, monkeypatch):
    from translatio import agents, settings
    home = env / "agy-home"
    monkeypatch.setenv("FAKE_AGY_HOME", str(home))
    monkeypatch.setattr(agents.Antigravity, "_home", staticmethod(lambda: home))
    settings.save({"assist": {"agent": "antigravity", "antigravity": {"command": str(HERE / "fake_agy.py")}}})


def test_antigravity_turns_and_its_record(client, env, antigravity):
    from translatio import jobs, settings
    pid = _project(client)
    first = _turn(client, pid, "CORRECT it")
    r = first["result"]
    assert r["agent"] == "antigravity" and r["changes"] == 1 and not r["error"]
    # the file it links to is named, not linked; the words come whole; a step is told once
    assert r["answer"] == "Done in draft-master.md: draft-master.md."
    said = [(e["message"], e.get("text") or e.get("line")) for e in jobs.get(first["id"]).events
            if e["message"] in ("assist_text", "assist_tool")]
    assert said == [("assist_tool", "edit_file assist/draft-master.md"), ("assist_text", r["answer"])]
    call = _calls(env, pid)[0]
    a = call["args"]
    assert a[a.index("--input-format") + 1] == "stream-json" and a[a.index("--mode") + 1] == "auto"
    assert a[a.index("--print-timeout") + 1] == "20m" and "--conversation" not in a
    sent = json.loads(call["prompt"])
    assert sent["event"] == "user" and sent["message"]["content"].startswith("<translatio>")
    assert (settings.root() / pid / "AGENTS.md").is_file()
    review = client.get(f"/api/projects/{pid}/proposals/{r['proposal']}").json()
    assert review["author"] == "antigravity" and review["model"] == "gemini-fake-high"

    session = client.get(f"/api/projects/{pid}/assist?stage=master").json()["sessions"][0]
    second = _turn(client, pid, "and MORE", session=r["session"])["result"]
    a = _calls(env, pid)[1]["args"]
    assert a[a.index("--conversation") + 1] == session["native"] and second["changes"] == 2

    msgs = client.get(f"/api/projects/{pid}/assist/sessions/{r['session']}").json()["messages"]
    assert [(m["role"], m["text"]) for m in msgs[:3]] == [
        ("user", "CORRECT it"), ("tool", "edit_file assist/draft-master.md"), ("agent", r["answer"])]
    assert [m["role"] for m in msgs] == ["user", "tool", "agent"] * 2

    slow = _turn(client, pid, "SLOW", session=r["session"])["result"]
    assert slow["limit_reached"] == {"agent": "antigravity", "minutes": 20} and not slow["error"]
    end = _turn(client, pid, "FAIL", session=r["session"])["result"]
    assert end["error"] and "quota" in end["error_text"]


def test_codex_turns_and_its_record(client, env, codex):
    pid = _project(client)
    r = _turn(client, pid, "CORRECT it")["result"]
    assert r["agent"] == "codex" and r["changes"] == 1 and not r["error"]
    call = _calls(env, pid)[0]["args"]
    assert call[:1] == ["exec"] and "--json" in call and call[-1] == "-"
    assert call[call.index("--sandbox") + 1] == "workspace-write"
    from translatio import settings
    assert (settings.root() / pid / "AGENTS.md").is_file()

    session = client.get(f"/api/projects/{pid}/assist?stage=master").json()["sessions"][0]
    second = _turn(client, pid, "and MORE", session=r["session"])["result"]
    args = _calls(env, pid)[1]["args"]
    assert args[:3] == ["exec", "resume", session["native"]] and second["changes"] == 2

    msgs = client.get(f"/api/projects/{pid}/assist/sessions/{r['session']}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "tool", "agent"] * 2 and msgs[0]["text"] == "CORRECT it"
    assert msgs[1]["text"] == "shell cat assist/draft-master.md"

    end = _turn(client, pid, "FAIL", session=r["session"])
    assert end["status"] == "done" and end["result"]["error"] and "credits" in end["result"]["error_text"]


def test_a_conversation_stays_with_its_agent(client, env, gemini, monkeypatch):
    from translatio import settings
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(env / "claude"))
    pid = _project(client)
    r = _turn(client, pid, "CORRECT it")["result"]
    settings.save({"assist": {"agent": "claude", "claude": {"command": str(HERE / "fake_claude.py")}}})
    again = _turn(client, pid, "and MORE", session=r["session"])["result"]
    assert again["agent"] == "gemini"
    fresh = _turn(client, pid, "a question")["result"]
    assert fresh["agent"] == "claude"
    info = client.get("/api/assist").json()
    assert info["agent"] == "claude" and info["agents"]["gemini"]["available"]


def test_the_settings_of_claudes_help_carry_over(env):
    from translatio import paths, settings
    p = paths.config_dir() / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"assist": {"command": "C:/bin/claude.exe", "permission_mode": "acceptEdits",
                                        "model": "sonnet", "max_budget_usd": 3}}), encoding="utf-8")
    a = settings.load()["assist"]
    assert a["agent"] == "claude" and "command" not in a
    assert a["claude"] == {"command": "C:/bin/claude.exe", "mode": "acceptEdits", "model": "sonnet", "max_budget_usd": 3}
    assert a["gemini"]["mode"] == "auto_edit"
