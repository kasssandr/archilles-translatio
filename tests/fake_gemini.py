"""A stand-in for the Gemini CLI run headless with ``--output-format
stream-json``: its events, its session file under GEMINI_CLI_HOME, the
limit of model turns (LIMIT) and a failure (FAIL)."""

import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _fake_agent import edit, emit, start  # noqa: E402

args, prompt, folder = start()
sid = args[args.index("--resume") + 1] if "--resume" in args else str(uuid.uuid4())
chats = Path(os.environ["GEMINI_CLI_HOME"]) / ".gemini" / "tmp" / folder.name / "chats"
chats.mkdir(parents=True, exist_ok=True)
record = chats / f"session-2026-12-15T10-00-{sid[:8]}.jsonl"   # as the CLI 0.74 keeps it: a line per change
lines = [] if record.is_file() else [
    {"sessionId": sid, "startTime": "2026-12-15T10:00:00Z", "kind": "main"},
    {"id": "ctx", "timestamp": "2026-12-15T10:00:00Z", "type": "user",
     "content": [{"text": "<session_context>\nThis is the Gemini CLI."}]}]
# on going on, the CLI writes earlier messages again, the model's thinking among the parts
lines += [] if not record.is_file() else [{"$patch": {"updates": [
    {"id": "ctx", "content": [{"text": "THINKING about it", "thought": True}, {"text": "<session_context>"}]}]}}]
lines += [{"id": f"u{len(prompt)}", "timestamp": "2026-12-15T10:00:01Z", "type": "user", "content": [{"text": prompt}]},
          {"$set": {"lastUpdated": "2026-12-15T10:00:01Z"}}]


def keep(*more):
    with record.open("a", encoding="utf-8") as f:
        for x in [*lines, *more]:
            f.write(json.dumps(x) + "\n")


emit({"type": "init", "session_id": sid, "model": "auto"},
     {"type": "message", "role": "user", "content": prompt})
if "FAIL" in prompt:
    emit({"type": "error", "severity": "error", "message": "API Error: no quota"},
         {"type": "result", "status": "error", "error": {"type": "unknown", "message": ""}})
    keep()
    sys.exit(1)
changed = edit(prompt, folder)
answer = f"Done: {', '.join(changed) or 'nothing changed'}."
step = {"id": f"g{len(prompt)}", "timestamp": "2026-12-15T10:00:04Z", "type": "gemini", "content": ""}
call = [{"id": "c1", "name": "replace", "args": {"file_path": str(folder / "assist" / "draft-master.md")}}]
keep(step, {**step, "toolCalls": call}, {**step, "toolCalls": call},       # the step, written again as it grows
     {"id": f"r{len(prompt)}", "timestamp": "2026-12-15T10:00:04Z", "type": "user",
      "content": [{"functionResponse": {"id": "c1", "name": "replace"}}]},
     {"id": f"a{len(prompt)}", "timestamp": "2026-12-15T10:00:05Z", "type": "gemini", "content": answer})
emit({"type": "message", "role": "assistant", "content": "Let me ", "delta": True},
     {"type": "message", "role": "assistant", "content": "look.", "delta": True},
     {"type": "tool_use", "tool_name": "replace", "tool_id": "c1",
      "parameters": {"file_path": str(folder / "assist" / "draft-master.md")}},
     {"type": "tool_result", "tool_id": "c1", "status": "success"},
     {"type": "message", "role": "assistant", "content": answer, "delta": True})
if "LIMIT" in prompt:
    emit({"type": "result", "status": "error", "error": {"type": "FatalTurnLimitedError",
                                                         "message": "Reached max session turns"}})
    sys.exit(53)
emit({"type": "result", "status": "success", "stats": {"total_tokens": 30, "input_tokens": 20, "output_tokens": 10,
                                                       "models": {"gemini-router": {"output_tokens": 1},
                                                                  "gemini-main": {"output_tokens": 9}}}})
