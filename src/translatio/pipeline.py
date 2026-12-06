"""The Scriptor run that gives the master its first version."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from translatio.jobs import Cancelled, Job
from translatio.project import Project


def scriptor_run(project: Project, job: Job) -> dict:
    runs = project.dir / "master" / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    n = len([d for d in runs.iterdir() if d.is_dir()]) + 1
    run = runs / f"run-{n:03d}"
    run.mkdir()
    out = run / "master.md"
    cmd = [sys.executable, "-m", "scriptor", "all", str(project.source_path), "--out", str(out)]
    job.emit("scriptor", line=" ".join(["scriptor", "all", project.source_path.name]))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", cwd=run)
    log = []
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        log.append(line)
        job.emit("scriptor", line=line)
        if job.cancelled:
            proc.kill()
            raise Cancelled()
    if proc.wait() != 0 or not out.exists():
        raise RuntimeError("Scriptor ended without a master:\n" + "\n".join(log[-12:]))
    (run / "log.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    side = run / "master.md.pagination.json"
    if side.exists():
        shutil.copyfile(side, project.dir / "master" / "pagination.json")
    for pages_dir in run.glob("*_pages"):           # Scriptor's intermediate page texts
        shutil.rmtree(pages_dir, ignore_errors=True)
    text = out.read_text(encoding="utf-8").replace("\r\n", "\n")
    # A new run replaces the working copy: what the person changed since the
    # last version is held first, so going back to it is one restore away.
    held = project.commit_working("master", label="before Scriptor run") if project.versions("master") else None
    v = project.add_version("master", text, author="scriptor", label="Scriptor run", run=run.name)
    with project.lock:
        if project.stage("master")["status"] == "todo":
            project.data["stages"]["master"]["status"] = "open"
            project.save()
    return {"version": v, "held": held}


def sidecar(project: Project) -> Path | None:
    p = project.dir / "master" / "pagination.json"
    return p if p.exists() else None
