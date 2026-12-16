"""What the stand-ins for the agents share: the call recorded, the draft
changed when asked to (CORRECT, MORE), a failure on FAIL."""

import json
import os
import sys
from pathlib import Path


def start() -> tuple[list[str], str, Path]:
    args = sys.argv[1:]
    prompt = sys.stdin.buffer.read().decode("utf-8")  # as Translatio writes it
    folder = Path.cwd()
    (folder / "assist").mkdir(exist_ok=True)
    with (folder / "assist" / "fake_calls.jsonl").open("a", encoding="utf-8") as f:
        env = {k: v for k, v in os.environ.items() if k.startswith(("GEMINI_", "CODEX_", "CLAUDE_"))}
        f.write(json.dumps({"args": args, "prompt": prompt, "env": env}) + "\n")
    return args, prompt, folder


def edit(prompt: str, folder: Path) -> list[str]:
    changed = []
    for draft in sorted((folder / "assist").glob("draft-*.md")):
        text = draft.read_text(encoding="utf-8")
        if "CORRECT" in prompt and "Text." in text:
            text = text.replace("Text.", "Text, corrected.", 1)
            changed.append(draft.name)
        if "MORE" in prompt and "# A" in text:
            text = text.replace("# A", "# A, more", 1)
            changed.append(draft.name)
        draft.write_text(text, encoding="utf-8", newline="\n")
    return changed


def emit(*events) -> None:
    for ev in events:
        print(json.dumps(ev), flush=True)
