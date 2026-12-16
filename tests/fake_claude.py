"""A stand-in for ``claude -p --output-format stream-json``: enough of Claude
Code for the tests of Claude's help. It records how it was called, keeps a
transcript as Claude Code does, and changes the draft when asked to."""

import json
import os
import sys
import uuid
from pathlib import Path

args = sys.argv[1:]
prompt = sys.stdin.buffer.read().decode("utf-8")  # as Translatio writes it
sid = args[args.index("--session-id") + 1] if "--session-id" in args else args[args.index("--resume") + 1]
folder = Path.cwd()
(folder / "assist").mkdir(exist_ok=True)
with (folder / "assist" / "fake_calls.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps({"args": args, "prompt": prompt}) + "\n")

if "FAIL" in prompt:
    print("something went wrong", file=sys.stderr)
    sys.exit(1)

changed = []
for draft in sorted((folder / "assist").glob("draft-*.md")):
    text = draft.read_text(encoding="utf-8")
    if "CORRECT" in prompt and "Text." in text:
        draft.write_text(text.replace("Text.", "Text, corrected.", 1), encoding="utf-8", newline="\n")
        changed.append(draft.name)
    if "MORE" in prompt and "# A" in text:
        draft.write_text(text.replace("# A", "# A, more", 1), encoding="utf-8", newline="\n")
        changed.append(draft.name)

answer = f"Done: {', '.join(changed) or 'nothing changed'}."
record = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "fake" / f"{sid}.jsonl"
record.parent.mkdir(parents=True, exist_ok=True)
with record.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"type": "user", "message": {"role": "user", "content": prompt},
                        "timestamp": "2026-12-15T10:00:00Z"}) + "\n")
    f.write(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": "assist/draft-master.md"}},
        {"type": "text", "text": answer}]}, "timestamp": "2026-12-15T10:00:05Z"}) + "\n")

out = [
    {"type": "system", "subtype": "init", "session_id": sid, "model": "claude-fake"},
    {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": "assist/draft-master.md"}}]}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": answer}]}},
    {"type": "result", "subtype": "success", "is_error": False, "result": answer, "session_id": sid,
     "total_cost_usd": 0.01, "id": str(uuid.uuid4())},
]
if "BUDGET" in prompt:          # stopped by --max-budget-usd, as Claude Code does
    out[-1] = {"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "session_id": sid,
               "total_cost_usd": 5.2, "errors": ["Reached maximum budget"]}
for ev in out:
    print(json.dumps(ev), flush=True)
