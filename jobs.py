"""
jobs.py — runs slow work in the background and tracks its progress.

Why: a web request should answer quickly. If "scan my 20,000 files" ran
inside the request, the interface would look frozen. Instead:

    1. The frontend asks to start a job  -> gets a job id immediately.
    2. The job runs in a background THREAD (a second line of work running
       at the same time as the server).
    3. The frontend asks "how is job X doing?" a few times per second
       (this is called polling) and updates a progress indicator.
"""

import threading
import time
import uuid
from dataclasses import dataclass, field

MAX_JOBS_KEPT = 20


class JobCancelled(Exception):
    """Raised inside a job's work when the user pressed Stop."""


@dataclass
class Job:
    id: str
    kind: str                     # "scan", "execute", "undo"
    status: str = "running"       # "running" | "done" | "error" | "cancelled"
    cancel_requested: bool = False
    phase: str = "starting"       # e.g. "scanning", "hashing"
    progress: int = 0             # files processed so far in this phase
    result: object = None         # whatever the work returned
    error: str = ""
    started: float = field(default_factory=time.time)
    finished: float | None = None


_jobs: dict[str, Job] = {}
# Two threads changing the same dict at the same moment can corrupt it.
# A Lock makes them take turns.
_lock = threading.Lock()


def start(kind: str, work) -> str:
    """Run `work(report)` in the background. Returns the new job's id.

    `work` receives a `report(phase, progress)` function it can call to
    publish its progress.
    """
    job = Job(id=uuid.uuid4().hex[:12], kind=kind)

    def report(phase: str, progress: int = 0):
        # Every progress report is also a chance to stop cleanly.
        if job.cancel_requested:
            raise JobCancelled()
        job.phase, job.progress = phase, progress

    def run():
        try:
            job.result = work(report)
            job.status = "done"
        except JobCancelled:
            job.status = "cancelled"
        except Exception as error:            # report ANY failure instead of dying silently
            job.error = str(error) or error.__class__.__name__
            job.status = "error"
        finally:
            job.finished = time.time()

    with _lock:
        _jobs[job.id] = job
        _forget_old_jobs()

    # daemon=True: the thread will not keep the app alive after the window closes.
    threading.Thread(target=run, daemon=True, name=f"job-{kind}-{job.id}").start()
    return job.id


def cancel(job_id: str) -> bool:
    """Ask a running job to stop. Only scans may be stopped: a move or an undo
    must finish (stopping halfway would leave files split between places)."""
    job = get(job_id)
    if job is None or job.status != "running" or job.kind != "scan":
        return False
    job.cancel_requested = True
    return True


def any_running(*kinds: str) -> bool:
    """Is a job of one of these kinds still running? (Used to allow one move at a time.)"""
    with _lock:
        return any(j.status == "running" and j.kind in kinds for j in _jobs.values())


def get(job_id: str) -> Job | None:
    with _lock:
        return _jobs.get(job_id)


def _forget_old_jobs():
    """Keep memory bounded: drop the oldest finished jobs beyond MAX_JOBS_KEPT."""
    finished = sorted((j for j in _jobs.values() if j.status != "running"), key=lambda j: j.started)
    while len(_jobs) > MAX_JOBS_KEPT and finished:
        del _jobs[finished.pop(0).id]
