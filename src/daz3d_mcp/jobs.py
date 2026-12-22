from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from daz3d_mcp.errors import DazToolError
from daz3d_mcp.paths import config_dir
from daz3d_mcp.state_files import read_json_object, remove_file, write_json_atomic
from daz3d_mcp.transport import DazError

RUNNING = "running"
STOPPING = "stopping"
STOPPED = "stopped"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"
ABANDONED = "abandoned"

LIVE_STATES = (RUNNING, STOPPING)
HEARTBEAT_SECONDS = 5.0
STALE_AFTER_SECONDS = 60.0
KEEP_JOBS = 50
LOCK_NAME = "active.lock"
BUSY_CODE = "render_job_running"
BUSY_HINT = ("Wait for it, follow it with render_job_status, or call render_job_stop to stop it after the image "
             "in progress.")

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
STOPS_JOB = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)

JobData = dict[str, object]


class JobBusyError(DazToolError):
    def __init__(self, tool: str, job: JobData) -> None:
        self.job = job
        message = (f"{tool} cannot run now: render job {job.get('id')} ({job.get('tool')}) is driving the camera "
                   f"and the scene in Daz Studio ({job.get('done', 0)} of {job.get('total', '?')} done).")
        super().__init__(DazError(BUSY_CODE, message, BUSY_HINT, summary(job)))


def _now() -> float:
    return time.time()


def _stamp(seconds: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(seconds))


class RenderJob:
    def __init__(self, store: JobStore, data: JobData) -> None:
        self.store = store
        self.data = data
        self.lock = threading.Lock()
        self.halt = threading.Event()
        self.beat: threading.Thread | None = None

    @property
    def id(self) -> str:
        return str(self.data["id"])

    def _save(self) -> None:
        self.data["heartbeat"] = self.store.clock()
        write_json_atomic(self.store.path(self.id), self.data)

    def update(self, **fields: object) -> None:
        with self.lock:
            self.data.update(fields)
            self._save()

    def stop_requested(self) -> bool:
        if not self.store.stop_path(self.id).exists():
            return False
        if self.data.get("status") == RUNNING:
            self.update(status=STOPPING)
        return True

    def finish(self, status: str, **fields: object) -> None:
        self.halt.set()
        with self.lock:
            self.data.update(fields)
            self.data["status"] = status
            self.data["finished"] = _stamp(self.store.clock())
            self._save()
        self.store.release(self)

    def _heartbeat(self) -> None:
        while not self.halt.wait(self.store.heartbeat_seconds):
            with self.lock:
                if self.data.get("status") in LIVE_STATES:
                    self._save()

    def start_heartbeat(self) -> None:
        self.beat = threading.Thread(target=self._heartbeat, name=f"job-{self.id}", daemon=True)
        self.beat.start()


class JobStore:
    def __init__(self, root: Path | None = None, clock: Callable[[], float] = _now,
                 heartbeat_seconds: float = HEARTBEAT_SECONDS,
                 stale_after: float = STALE_AFTER_SECONDS) -> None:
        self.root = root
        self.clock = clock
        self.heartbeat_seconds = heartbeat_seconds
        self.stale_after = stale_after

    @property
    def folder(self) -> Path:
        return self.root or config_dir() / "jobs"

    def path(self, job_id: str) -> Path:
        return self.folder / f"{job_id}.json"

    def stop_path(self, job_id: str) -> Path:
        return self.folder / f"{job_id}.stop"

    @property
    def lock_path(self) -> Path:
        return self.folder / LOCK_NAME

    def new_id(self, tool: str) -> str:
        prefix = "anim" if tool == "render_animation" else "shots" if tool == "render_shots" else "job"
        return f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"

    def _valid_id(self, job_id: str) -> bool:
        return bool(job_id) and all(c.isalnum() or c in "-_" for c in job_id)

    def read(self, job_id: str) -> JobData | None:
        if not self._valid_id(job_id):
            return None
        data = read_json_object(self.path(job_id))
        if data is None:
            return None
        return self._with_liveness(data)

    def _with_liveness(self, data: JobData) -> JobData:
        out = dict(data)
        beat = out.get("heartbeat")
        if out.get("status") in LIVE_STATES and isinstance(beat, (int, float)):
            age = self.clock() - float(beat)
            out["heartbeat_age_seconds"] = round(age, 1)
            if age > self.stale_after:
                out["status"] = ABANDONED
                out["note"] = ("The MCP server that ran this job stopped answering (closed or crashed) before "
                               "it finished. Call the same render tool again with this out_dir to continue.")
        if out.get("status") in LIVE_STATES and self.stop_path(str(out.get("id"))).exists():
            out["stop_requested"] = True
        return out

    def all(self) -> list[JobData]:
        if not self.folder.is_dir():
            return []
        jobs = []
        for path in self.folder.glob("*.json"):
            data = read_json_object(path)
            if data is not None and data.get("id"):
                jobs.append(self._with_liveness(data))
        jobs.sort(key=lambda d: float(d.get("created_at") or 0), reverse=True)
        return jobs

    def live(self) -> JobData | None:
        for job in self.all():
            if job.get("status") in LIVE_STATES:
                return job
        return None

    def ensure_idle(self, tool: str) -> None:
        job = self.live()
        if job is not None:
            raise JobBusyError(tool, job)

    def _take_lock(self, job_id: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                holder = self.lock_path.read_text(encoding="utf-8").strip() if self.lock_path.exists() else ""
                job = self.read(holder) if holder else None
                if job is not None and job.get("status") in LIVE_STATES:
                    raise JobBusyError("This render", job)
                remove_file(self.lock_path)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(job_id)
            return
        raise ToolError("Could not take the render job lock in " + self.folder.as_posix() + "; try again.")

    def release(self, job: RenderJob) -> None:
        try:
            holder = self.lock_path.read_text(encoding="utf-8").strip()
        except OSError:
            holder = ""
        if holder == job.id:
            remove_file(self.lock_path)
        remove_file(self.stop_path(job.id))

    def start(self, tool: str, folder: Path, total: int, details: JobData | None = None) -> RenderJob:
        self.ensure_idle(tool)
        job_id = self.new_id(tool)
        self._take_lock(job_id)
        now = self.clock()
        data: JobData = {
            "id": job_id, "tool": tool, "status": RUNNING, "folder": folder.as_posix(), "total": total, "done": 0,
            "rendered": 0, "current": None, "created_at": now, "started": _stamp(now),
            "owner": {"pid": os.getpid(), "host": socket.gethostname()},
        }
        if details:
            data.update(details)
        job = RenderJob(self, data)
        try:
            job.update()
        except OSError:
            self.release(job)
            raise
        job.start_heartbeat()
        self.prune()
        return job

    @contextmanager
    def running(self, tool: str, folder: Path, total: int, details: JobData | None = None) -> Iterator[RenderJob]:
        job = self.start(tool, folder, total, details)
        try:
            yield job
        except BaseException as exc:
            if job.data.get("status") in LIVE_STATES:
                cancelled = not isinstance(exc, Exception)
                job.finish(CANCELLED if cancelled else FAILED, error=str(exc)[:2000] or type(exc).__name__)
            raise
        else:
            if job.data.get("status") in LIVE_STATES:
                job.finish(DONE)

    def request_stop(self, job_id: str | None) -> JobData:
        job = self.read(job_id) if job_id else self.live()
        if job is None:
            if job_id:
                raise ToolError(f"No render job {job_id}. render_job_status lists the recent ones.")
            return {"stopping": None, "note": "No render job is running."}
        if job.get("status") not in LIVE_STATES:
            return {"stopping": None, "job": summary(job),
                    "note": f"Render job {job.get('id')} is not running ({job.get('status')})."}
        self.folder.mkdir(parents=True, exist_ok=True)
        self.stop_path(str(job["id"])).write_text(_stamp(self.clock()), encoding="utf-8")
        job = dict(job, status=STOPPING, stop_requested=True)
        return {"stopping": job["id"], "job": summary(job),
                "note": "The job stops after the image it is rendering now; the render in progress is not cut "
                        "short. Images already made stay in its folder, and the same call with that out_dir "
                        "resumes it."}

    def prune(self) -> None:
        finished = [j for j in self.all() if j.get("status") not in LIVE_STATES]
        for job in finished[KEEP_JOBS:]:
            remove_file(self.path(str(job["id"])))
            remove_file(self.stop_path(str(job["id"])))


SUMMARY_KEYS = ("id", "tool", "status", "folder", "done", "total", "rendered", "current", "started", "finished",
                "stop_requested", "error", "note", "heartbeat_age_seconds")


def summary(job: JobData) -> JobData:
    return {k: job[k] for k in SUMMARY_KEYS if k in job and job[k] is not None}


def register(mcp: FastMCP, store: JobStore) -> None:

    @mcp.tool(annotations=READ_ONLY)
    def render_job_status(
        job_id: Annotated[str | None, Field(description="Job id from a render's progress or result. Omit to "
                                                        "list recent jobs.")] = None,
        limit: Annotated[int, Field(ge=1, le=50, description="Jobs to list without job_id.")] = 10,
    ) -> dict:
        """Reports render_animation, render_shots and render_sprites jobs, also ones started by another agent
        or client: status (running, stopping, stopped, done, failed, cancelled, abandoned), images done of the
        total, the frame, beat or sprite in progress and the output folder."""
        if job_id:
            job = store.read(job_id)
            if job is None:
                raise ToolError(f"No render job {job_id}. Call render_job_status without job_id to list them.")
            return job
        jobs = store.all()
        live = next((j for j in jobs if j.get("status") in LIVE_STATES), None)
        return {"running": summary(live) if live else None, "jobs": [summary(j) for j in jobs[:limit]]}

    @mcp.tool(annotations=STOPS_JOB)
    def render_job_stop(
        job_id: Annotated[str | None, Field(description="Job to stop; omit for the one running now.")] = None,
    ) -> dict:
        """Asks a running render_animation, render_shots or render_sprites job to stop once the image in
        progress is finished (an Iray render already running is not cut short). Works from any client. The
        images made so far stay, and calling the same tool with the same out_dir resumes."""
        return store.request_stop(job_id)
