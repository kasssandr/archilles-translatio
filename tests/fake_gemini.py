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
record = chats / f"session-2026-12-15T10-00-{sid[:8]}.json"
data = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else \
    {"sessionId": sid, "startTime": "2026-12-15T10:00:00Z", "messages": []}
data["messages"].append({"id": "u", "timestamp": "2026-12-15T10:00:01Z", "type": "user", "content": [{"text": prompt}]})
emit({"type": "init", "session_id": sid, "model": "gemini-fake"},
     {"type": "message", "role": "user", "content": prompt})
if "FAIL" in prompt:
    emit({"type": "result", "status": "error", "error": {"type": "unknown", "message": "API Error: no quota"}})
    record.write_text(json.dumps(data), encoding="utf-8")
    sys.exit(1)
changed = edit(prompt, folder)
answer = f"Done: {', '.join(changed) or 'nothing changed'}."
data["messages"].append({"id": "g", "timestamp": "2026-12-15T10:00:05Z", "type": "gemini", "content": answer,
                         "toolCalls": [{"id": "c1", "name": "replace", "args": {"file_path": str(folder / "assist" / "draft-master.md")}}]})
record.write_text(json.dumps(data), encoding="utf-8")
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
emit({"type": "result", "status": "success", "stats": {"total_tokens": 30, "input_tokens": 20, "output_tokens": 10}})
