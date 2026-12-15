"""A stand-in for ``codex exec --json``: its events, its rollout file under
CODEX_HOME, and a failure (FAIL)."""

import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _fake_agent import edit, emit, start  # noqa: E402

args, prompt, folder = start()
tid = args[args.index("resume") + 1] if "resume" in args else str(uuid.uuid4())
day = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "12" / "15"
day.mkdir(parents=True, exist_ok=True)
record = day / f"rollout-2026-12-15T10-00-00-{tid}.jsonl"
lines = []
if not record.is_file():
    lines.append({"timestamp": "2026-12-15T10:00:00Z", "type": "session_meta", "payload": {"id": tid, "cwd": str(folder)}})
lines += [{"timestamp": "2026-12-15T10:00:01Z", "type": "response_item", "payload": {
              "type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context/>"}]}},
          {"timestamp": "2026-12-15T10:00:01Z", "type": "event_msg", "payload": {"type": "user_message", "message": prompt}}]
emit({"type": "thread.started", "thread_id": tid}, {"type": "turn.started"})
if "FAIL" in prompt:
    emit({"type": "error", "message": "Reconnecting... 1/5"},
         {"type": "turn.failed", "error": {"message": "You have no credits remaining."}})
    sys.exit(1)
changed = edit(prompt, folder)
answer = f"Done: {', '.join(changed) or 'nothing changed'}."
lines += [{"timestamp": "2026-12-15T10:00:03Z", "type": "response_item", "payload": {
              "type": "function_call", "name": "shell", "arguments": json.dumps({"command": ["cat", "assist/draft-master.md"]})}},
          {"timestamp": "2026-12-15T10:00:05Z", "type": "event_msg", "payload": {"type": "agent_message", "message": answer}}]
with record.open("a", encoding="utf-8") as f:
    for x in lines:
        f.write(json.dumps(x) + "\n")
emit({"type": "item.completed", "item": {"id": "i0", "type": "reasoning", "text": "thinking"}},
     {"type": "item.completed", "item": {"id": "i1", "type": "command_execution", "command": f'cd "{folder}" && cat assist/draft-master.md',
                                          "exit_code": 0, "status": "completed"}},
     {"type": "item.completed", "item": {"id": "i2", "type": "file_change",
                                          "changes": [{"path": str(folder / "assist" / "draft-master.md"), "kind": "update"}]}},
     {"type": "item.completed", "item": {"id": "i3", "type": "agent_message", "text": answer}},
     {"type": "turn.completed", "usage": {"input_tokens": 20, "cached_input_tokens": 0, "output_tokens": 10}})
