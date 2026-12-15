"""The agents that can help in a stage: command-line coding agents run on this
machine, in the project's folder, under the person's own login.

Translatio asks of an agent only what the help needs, so one adapter per agent
is short: how it is started (a first turn, a turn going on from an earlier
one, the turn taken on in a terminal), the file it reads the folder's rules
from, the events it streams while it works (its session, its words, its steps,
the end), and where it keeps its own record of a conversation, which the
interface shows, the turns held in a terminal included.

    claude   Claude Code   CLAUDE.md   a limit per turn in dollars (``--max-budget-usd``)
    gemini   Gemini CLI    GEMINI.md   a limit of model turns (``model.maxSessionTurns``)
    codex    Codex CLI     AGENTS.md   no limit of its own

What the agent changes in a stage's text, and how it becomes a proposal, is
the same for all (``assist``).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from translatio import settings

CONTEXT = re.compile(r"<translatio>.*?</translatio>\s*", re.S)


def tool_line(name: str, inp, folder: Path | None = None) -> str:
    """One step of an agent's in a line: the tool and what it was given, the
    project's folder left out, which every step names."""
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except ValueError:
            inp = {"command": inp}
    inp = inp if isinstance(inp, dict) else {}
    path = inp.get("file_path") or inp.get("path") or inp.get("absolute_path")
    what = (path or inp.get("command") or inp.get("cmd") or inp.get("pattern") or inp.get("url")
            or inp.get("query") or inp.get("description") or "")
    if isinstance(what, list):
        what = " ".join(map(str, what))
    what = " ".join(str(what).split())
    if folder is not None:
        for form in {str(folder), str(folder).replace("\\", "/")}:
            what = re.sub(r'^cd "?' + re.escape(form) + r'"?\s*(&&|;)\s*', "", what)
            what = what.replace(form + "\\", "").replace(form + "/", "").replace(form, ".")
    if path:
        what = what.replace("\\", "/")           # a path in the folder, written one way
    return f"{name} {what[:160]}".strip()


def _user_text(text: str) -> str:
    return CONTEXT.sub("", text or "").strip()


class Turn:
    """What one turn came to, the same for every agent."""

    def __init__(self):
        self.session = ""           # the agent's own id of the conversation
        self.model = ""
        self.answer = ""
        self.ended = False          # the agent said it was done, well or not
        self.error = ""             # the agent's own report of a failure
        self.limit = False          # stopped at the limit set for a turn
        self.cost_usd = None
        self.tokens = None
        self.held: list[str] = []   # words that came in pieces, not yet passed on
        self.warning = ""           # the last warning the agent gave while it went on


class Agent:
    id = ""
    name = ""                       # as the interface names the agent
    program = ""                    # as the agent's program is called
    binary = ""                     # its command on the PATH
    guide = ""                      # the file in the folder it reads its rules from
    modes: tuple[str, ...] = ()     # how freely it may act, the first the default
    defaults: dict = {}

    def conf(self) -> dict:
        return {**self.defaults, **((settings.load().get("assist") or {}).get(self.id) or {})}

    def command(self) -> list[str] | None:
        """How the agent is started: the command set in the settings, else its
        program on the PATH; ``None`` where there is none."""
        cmd = (self.conf().get("command") or "").strip().strip('"')
        if not cmd:
            found = shutil.which(self.binary)
            return [found] if found else None
        if cmd.lower().endswith(".py"):
            return [sys.executable, cmd]
        found = shutil.which(cmd) or (cmd if Path(cmd).is_file() else None)
        return [found] if found else None

    def mode(self, conf: dict) -> str:
        m = conf.get("mode")
        return m if m in self.modes else self.modes[0]

    # what each agent does its own way
    def args(self, cmd: list[str], conf: dict, session: str | None, new_id: str, effort: str) -> list[str]:
        raise NotImplementedError

    def resume(self, cmd: list[str], session: str) -> list[str]:
        raise NotImplementedError

    def prepare(self, folder: Path, conf: dict) -> dict:
        """Made ready in the folder before a turn; the environment to add."""
        return {}

    def read(self, ev: dict, turn: Turn, folder: Path):
        """One event of the stream: yields ("text", words) and ("tool", line)."""
        raise NotImplementedError

    def finish(self, turn: Turn):
        """What is still held back when the stream ends."""
        return ()

    def messages(self, session: str, folder: Path) -> list[dict]:
        raise NotImplementedError


# ----- Claude Code -----------------------------------------------------------

class Claude(Agent):
    id, name, program, binary, guide = "claude", "Claude", "Claude Code", "claude", "CLAUDE.md"
    modes = ("auto", "acceptEdits", "bypassPermissions")
    defaults = {"command": "", "mode": "auto", "model": "", "max_budget_usd": 5}

    @staticmethod
    def budget(conf: dict) -> float:
        """The most one turn may cost, in the dollars Claude Code reckons as if
        the API were paid (under a subscription a measure, not a bill); 0: none."""
        try:
            return max(float(conf.get("max_budget_usd") or 0), 0.0)
        except (TypeError, ValueError):
            return 0.0

    def args(self, cmd, conf, session, new_id, effort):
        args = [*cmd, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", self.mode(conf),
                *(["--resume", session] if session else ["--session-id", new_id])]
        if conf.get("model"):
            args += ["--model", conf["model"]]
        # the rule on effort is in CLAUDE.md as well; here it weighs as much as Claude Code's own
        args += ["--append-system-prompt", effort]
        if self.budget(conf):
            args += ["--max-budget-usd", f"{self.budget(conf):g}"]
        return args

    def resume(self, cmd, session):
        return [*cmd, "--resume", session]

    def read(self, ev, turn, folder):
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            turn.model = ev.get("model") or turn.model
            turn.session = ev.get("session_id") or turn.session
        elif kind == "assistant":
            for b in (ev.get("message") or {}).get("content") or []:
                if b.get("type") == "text" and b.get("text", "").strip():
                    yield "text", b["text"].strip()
                elif b.get("type") == "tool_use":
                    yield "tool", tool_line(b.get("name", ""), b.get("input"), folder)
        elif kind == "result":
            turn.ended = True
            turn.answer = ev.get("result") or ""
            turn.cost_usd = ev.get("total_cost_usd")
            turn.limit = ev.get("subtype") == "error_max_budget_usd"
            if ev.get("is_error") and not turn.limit:
                turn.error = turn.answer or "; ".join(ev.get("errors") or []) or "error"

    @staticmethod
    def _home() -> Path:
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")

    def transcript(self, session: str) -> Path | None:
        root = self._home() / "projects"
        found = sorted(root.glob(f"*/{session}.jsonl"), key=lambda p: p.stat().st_mtime) if root.is_dir() else []
        return found[-1] if found else None

    def messages(self, session, folder):
        path = self.transcript(session)
        if path is None:
            return []
        out: list[dict] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
                continue
            content = (d.get("message") or {}).get("content")
            at = d.get("timestamp")
            if d["type"] == "user":
                texts = [content] if isinstance(content, str) else [
                    b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
                for text in texts:
                    if not text or text.lstrip().startswith(("<local-command", "<command-", "<system-reminder")):
                        continue
                    if shown := _user_text(text):
                        out.append({"role": "user", "text": shown, "at": at})
            else:
                for b in content or []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text" and b.get("text", "").strip():
                        out.append({"role": "agent", "text": b["text"].strip(), "at": at})
                    elif b.get("type") == "tool_use":
                        out.append({"role": "tool", "text": tool_line(b.get("name", ""), b.get("input"), folder), "at": at})
        return out


# ----- Gemini CLI ------------------------------------------------------------

class Gemini(Agent):
    id, name, program, binary, guide = "gemini", "Gemini", "Gemini CLI", "gemini", "GEMINI.md"
    modes = ("auto_edit", "yolo")
    # ``auth``: "key" runs the CLI on the Gemini API key of Translatio's own
    # settings (where there is one); "login" on the CLI's own sign-in. Google
    # no longer serves the CLI on a personal Google login: it sends people to
    # Antigravity. A key from AI Studio, or a Google Cloud project, still works.
    defaults = {"command": "", "mode": "auto_edit", "model": "", "max_turns": 60, "auth": "key"}

    def args(self, cmd, conf, session, new_id, effort):
        # the prompt comes on stdin, which makes the run a headless one
        args = [*cmd, "--output-format", "stream-json", "--approval-mode", self.mode(conf)]
        if conf.get("model"):
            args += ["--model", conf["model"]]
        if session:
            args += ["--resume", session]
        return args

    def resume(self, cmd, session):
        return [*cmd, "--resume", session]

    def prepare(self, folder, conf):
        """The limit of model turns, in the folder's own settings for the Gemini
        CLI, which a run in a trusted folder reads."""
        path = folder / ".gemini" / "settings.json"
        try:
            turns = int(conf.get("max_turns") or 0)
        except (TypeError, ValueError):
            turns = 0
        if turns > 0:
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"model": {"maxSessionTurns": turns}}, indent=1), encoding="utf-8")
        elif path.is_file():
            path.unlink()
        # A headless run in a folder not trusted falls back to asking for every
        # step, and asks no one. The folder is the project's, made by Translatio
        # and handed to the agent for this turn: it is trusted for the turn.
        env = {"GEMINI_CLI_TRUST_WORKSPACE": "true"}
        key = self.key(conf)
        if key:          # for this run only; the CLI's own settings stay as they are
            env.update(GEMINI_CLI_AUTH_OVERRIDE="gemini-api-key", GEMINI_API_KEY=key)
        return env

    @staticmethod
    def key(conf: dict) -> str:
        if conf.get("auth", "key") != "key":
            return ""
        return ((settings.load().get("providers") or {}).get("gemini") or {}).get("api_key") or ""

    def read(self, ev, turn, folder):
        kind = ev.get("type")
        if kind == "init":
            turn.session = ev.get("session_id") or turn.session
            turn.model = ev.get("model") or turn.model
        elif kind == "message" and ev.get("role") == "assistant":
            turn.held.append(ev.get("content") or "")    # in pieces; said whole before the next step
        elif kind == "tool_use":
            yield from self._said(turn)
            yield "tool", tool_line(ev.get("tool_name", ""), ev.get("parameters"), folder)
        elif kind == "error":                    # a warning or an error the run goes on after
            yield from self._said(turn)
            turn.warning = ev.get("message") or ""
            yield "tool", f"⚠ {turn.warning[:200]}"
        elif kind == "result":
            yield from self._said(turn)
            turn.ended = True
            stats = ev.get("stats") or {}
            turn.tokens = {k: stats[k] for k in ("input_tokens", "output_tokens", "total_tokens", "cached", "input")
                           if k in stats} or None
            # the stream's start names only "auto"; which model did the work is
            # told at the end: the one that wrote most (a router writes little)
            models = stats.get("models") or {}
            if models:
                turn.model = max(models, key=lambda m: (models[m] or {}).get("output_tokens") or 0)
            if ev.get("status") != "success":
                err = ev.get("error") or {}
                turn.limit = err.get("type") == "FatalTurnLimitedError"
                if not turn.limit:
                    turn.error = err.get("message") or turn.warning or "error"

    @staticmethod
    def _said(turn: Turn):
        text = "".join(turn.held).strip()
        turn.held.clear()
        if text:
            turn.answer = text
            yield "text", text

    def finish(self, turn):
        return self._said(turn)

    @staticmethod
    def _home() -> Path:
        return Path(os.environ.get("GEMINI_CLI_HOME") or Path.home()) / ".gemini"

    def transcript(self, session: str) -> Path | None:
        root = self._home() / "tmp"
        if not root.is_dir() or not session:
            return None
        found = [p for p in root.glob(f"*/chats/session-*{session[:8]}*") if p.suffix in (".json", ".jsonl")]
        for path in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True):
            records = self._records(path)
            if records and records[0].get("sessionId") == session:
                return path
        return None

    @staticmethod
    def _records(path: Path) -> list[dict]:
        """The session file as a list: its head first, then the messages. An
        older CLI keeps one JSON document; a newer one a line per change, a
        message written again as it grows (the last one holds)."""
        text = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix == ".json":
            try:
                data = json.loads(text)
            except ValueError:
                return []
            return [{k: v for k, v in data.items() if k != "messages"}, *(data.get("messages") or [])]
        head, order, by_id = None, [], {}
        for line in text.splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or "$set" in d or "$patch" in d:
                continue        # bookkeeping, and the content again with the model's thinking
            if head is None and "sessionId" in d:
                head = d
            elif d.get("id"):
                if d["id"] not in by_id:
                    order.append(d["id"])
                by_id[d["id"]] = d
        return [head or {}, *(by_id[i] for i in order)]

    def messages(self, session, folder):
        path = self.transcript(session)
        if path is None:
            return []
        out: list[dict] = []

        def text_of(content) -> str:
            if isinstance(content, str):
                return content
            # the model's thinking, where it stands among the parts, is not shown
            return "".join(p.get("text", "") for p in content or [] if isinstance(p, dict) and not p.get("thought"))

        for m in self._records(path)[1:]:
            at = m.get("timestamp")
            if m.get("type") == "user":
                said = text_of(m.get("content"))
                if said.lstrip().startswith("<session_context>"):
                    continue                    # what the CLI tells the model of itself
                if shown := _user_text(said):
                    out.append({"role": "user", "text": shown, "at": at})
            elif m.get("type") == "gemini":
                # as the stream gives them: what it says, then the steps it takes
                if said := text_of(m.get("content")).strip():
                    out.append({"role": "agent", "text": said, "at": at})
                for call in m.get("toolCalls") or []:
                    out.append({"role": "tool", "text": tool_line(call.get("name", ""), call.get("args"), folder), "at": at})
        return out


# ----- Codex CLI -------------------------------------------------------------

class Codex(Agent):
    id, name, program, binary, guide = "codex", "Codex", "Codex CLI", "codex", "AGENTS.md"
    modes = ("workspace-write", "danger-full-access")
    defaults = {"command": "", "mode": "workspace-write", "model": ""}

    def args(self, cmd, conf, session, new_id, effort):
        args = [*cmd, "exec"]
        if session:
            args += ["resume", session]
        args += ["--json", "--skip-git-repo-check", "--sandbox", self.mode(conf)]
        if conf.get("model"):
            args += ["--model", conf["model"]]
        return args + ["-"]                          # the prompt on stdin

    def resume(self, cmd, session):
        return [*cmd, "resume", session]

    def read(self, ev, turn, folder):
        kind = ev.get("type")
        if kind == "thread.started":
            turn.session = ev.get("thread_id") or turn.session
        elif kind == "item.completed":
            item = ev.get("item") or {}
            t = item.get("type")
            if t == "agent_message" and (item.get("text") or "").strip():
                turn.answer = item["text"].strip()
                yield "text", turn.answer
            elif t == "command_execution":
                yield "tool", tool_line("shell", {"command": item.get("command")}, folder)
            elif t == "file_change":
                for ch in item.get("changes") or []:
                    yield "tool", tool_line(f"edit ({ch.get('kind', '')})".replace(" ()", ""), {"path": ch.get("path")}, folder)
            elif t == "mcp_tool_call":
                yield "tool", tool_line(f"{item.get('server', '')}.{item.get('tool', '')}", item.get("arguments"), folder)
            elif t == "web_search":
                yield "tool", tool_line("web_search", {"query": item.get("query")}, folder)
        elif kind == "turn.completed":
            turn.ended = True
            turn.tokens = ev.get("usage")
        elif kind == "turn.failed":
            turn.ended = True
            turn.error = (ev.get("error") or {}).get("message") or "error"

    @staticmethod
    def _home() -> Path:
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")

    def transcript(self, session: str) -> Path | None:
        root = self._home() / "sessions"
        found = sorted(root.rglob(f"rollout-*{session}.jsonl"), key=lambda p: p.stat().st_mtime) \
            if root.is_dir() and session else []
        return found[-1] if found else None

    def messages(self, session, folder):
        path = self.transcript(session)
        if path is None:
            return []
        out: list[dict] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            p, at = d.get("payload") or {}, d.get("timestamp")
            if d.get("type") == "event_msg" and p.get("type") == "user_message":
                if shown := _user_text(p.get("message")):
                    out.append({"role": "user", "text": shown, "at": at})
            elif d.get("type") == "event_msg" and p.get("type") == "agent_message":
                if (p.get("message") or "").strip():
                    out.append({"role": "agent", "text": p["message"].strip(), "at": at})
            elif d.get("type") == "response_item" and p.get("type") in ("function_call", "custom_tool_call"):
                out.append({"role": "tool", "text": tool_line(p.get("name", ""), p.get("arguments") or p.get("input"), folder),
                            "at": at})
        return out


AGENTS: dict[str, Agent] = {a.id: a for a in (Claude(), Gemini(), Codex())}
DEFAULT = "claude"


def chosen() -> Agent:
    """The agent the settings name for new conversations."""
    return AGENTS.get((settings.load().get("assist") or {}).get("agent") or DEFAULT, AGENTS[DEFAULT])


def get(agent_id: str | None) -> Agent:
    return AGENTS.get(agent_id or DEFAULT, AGENTS[DEFAULT])


def info() -> dict:
    """What the interface shows: the agent chosen, and each one found or not."""
    me = chosen()
    every = {}
    for a in AGENTS.values():
        cmd = a.command()
        every[a.id] = {"name": a.name, "program": a.program, "available": cmd is not None,
                       "command": cmd[-1] if cmd else None, "modes": list(a.modes)}
    return {"agent": me.id, "name": me.name, "program": me.program, **{k: every[me.id][k] for k in ("available", "command")},
            "agents": every}
