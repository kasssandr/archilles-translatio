"""Long runs (Scriptor, page correction, later translation) as background jobs.

A job runs in a thread, writes progress events, and can be asked to stop;
the interface follows its events as a server-sent stream.
"""

from __future__ import annotations

import threading
import traceback
import uuid
from typing import Callable

from translatio.project import now


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, kind: str, project_id: str):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.project_id = project_id
        self.status = "running"
        self.events: list[dict] = []
        self.result: dict | None = None
        self.error: str | None = None
        self.started = now()
        self._cancel = threading.Event()
        self.cond = threading.Condition()

    def emit(self, message: str, **data) -> None:
        with self.cond:
            self.events.append({"i": len(self.events), "at": now(), "message": message, **data})
            self.cond.notify_all()

    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def public(self) -> dict:
        return {"id": self.id, "kind": self.kind, "project": self.project_id, "status": self.status,
                "started": self.started, "result": self.result, "error": self.error,
                "events": len(self.events)}


_jobs: dict[str, Job] = {}


def start(kind: str, project_id: str, fn: Callable[[Job], dict | None]) -> Job:
    for j in _jobs.values():
        if j.project_id == project_id and j.status == "running":
            raise RuntimeError(f"a {j.kind} job is running for this project")
    job = Job(kind, project_id)
    _jobs[job.id] = job

    def run():
        try:
            job.result = fn(job) or {}
            job.status = "done"
        except Cancelled:
            job.status = "cancelled"
        except Exception as e:  # reported to the interface, not swallowed
            job.status = "failed"
            job.error = f"{type(e).__name__}: {e}"
            job.emit("error", detail=traceback.format_exc(limit=4))
        with job.cond:
            job.cond.notify_all()

    threading.Thread(target=run, daemon=True, name=f"job-{kind}-{job.id}").start()
    return job


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)


def for_project(project_id: str) -> list[Job]:
    return [j for j in _jobs.values() if j.project_id == project_id]
