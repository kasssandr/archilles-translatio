"""A stand-in for the Antigravity CLI (``agy``) with stream input and output:
its events, its record under its home (FAKE_AGY_HOME, for the test), a
failure (FAIL) and a turn stopped at its time (SLOW)."""

import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _fake_agent import edit, emit, start  # noqa: E402

args, given, folder = start()
prompt = json.loads(given)["message"]["content"]          # one message of the stream input
cid = args[args.index("--conversation") + 1] if "--conversation" in args else str(uuid.uuid4())
logs = Path(os.environ["FAKE_AGY_HOME"]) / "brain" / cid / ".system_generated" / "logs"
logs.mkdir(parents=True, exist_ok=True)
draft = folder / "assist" / "draft-master.md"


def step(i, kind, state, **more):
    return {"event": "step_update", "step_update": {"conversation_id": cid, "step_index": i, "state": state,
                                                    "step_type": kind, **more}}


def result(status, **more):
    return {"event": "result", "result": {"conversation_id": cid, "status": status, "num_turns": 1,
                                          "usage": {"input_tokens": 20, "output_tokens": 10, "total_tokens": 30}, **more}}


record = [{"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-16T10:00:00Z",
           "content": f"<USER_REQUEST>\n{prompt}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe time.\n</ADDITIONAL_METADATA>"}]
emit({"event": "init", "conversation_id": cid, "init": {"cwd": str(folder), "permission_mode": "request-review"}},
     step(0, "user_input", "DONE"))
if "FAIL" in prompt or "SLOW" in prompt:
    emit(result("ERROR", response="", error="quota exhausted") if "FAIL" in prompt else
         result("ERROR", response="", error="print timeout after 20m", finished_reason="print_timeout"))
    sys.exit(3)
changed = edit(prompt, folder)
answer = f"Done in [draft-master.md](file:///{draft.as_posix()}): {', '.join(changed) or 'nothing changed'}."
params = {"Path": str(draft)}
emit(step(1, "agent_response", "DONE", usage={}),
     step(2, "tool", "ACTIVE", tool_name="edit_file", tool_info={"name": "edit_file", "parameters": params}),
     step(2, "tool", "DONE", tool_name="edit_file", tool_info={"name": "edit_file", "parameters": params}),
     step(3, "agent_response", "ACTIVE", text_delta=answer[:9]),
     step(3, "agent_response", "ACTIVE", text_delta=answer[9:]),
     step(3, "agent_response", "DONE", text_delta="\n"),
     result("SUCCESS", response=answer + "\n"))
record += [{"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-16T10:00:01Z", "model": "gemini-fake-high",
            "tool_calls": [{"name": "edit_file", "args": {k: json.dumps(v) for k, v in params.items()}}]},
           {"step_index": 2, "type": "GENERIC", "created_at": "2026-12-16T10:00:02Z", "content": "Made 1 replacement"},
           {"step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-12-16T10:00:03Z", "model": "gemini-fake-high",
            "content": answer}]
with (logs / "transcript.jsonl").open("a", encoding="utf-8") as f:
    for x in record:
        f.write(json.dumps(x) + "\n")
