"""Background knowledge-base jobs (embedding, enrichment, CHM import...) with progress for the UI.

In-process and in-memory: one job per type at a time; a restart forgets the job list, but every job
is resumable because it only processes what is still missing.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any

log = logging.getLogger("kbe.jobs")
Progress = Callable[[int, int], Awaitable[None]]


@dataclass
class Job:
    id: int
    type: str
    params: dict[str, Any]
    state: str = "running"  # running | done | failed
    done: int = 0
    total: int = 0
    message: str = ""
    result: Any = None
    started: float = field(default_factory=time.time)
    finished: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class JobManager:
    def __init__(self) -> None:
        self.jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self._tasks: set[asyncio.Task] = set()

    def running(self, type_: str) -> Job | None:
        return next((j for j in self.jobs.values() if j.type == type_ and j.state == "running"), None)

    def start(self, type_: str, params: dict[str, Any], fn: Callable[[Job, Progress], Awaitable[Any]]) -> Job:
        if self.running(type_):
            raise RuntimeError(f"a {type_} job is already running")
        job = Job(next(self._ids), type_, params)
        self.jobs[job.id] = job

        async def progress(done: int, total: int) -> None:
            job.done, job.total = done, total

        async def run() -> None:
            try:
                job.result = await fn(job, progress)
                job.state = "done"
            except asyncio.CancelledError:
                job.state, job.message = "failed", "cancelled"
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("job %s %s failed", job.id, type_)
                job.state, job.message = "failed", f"{exc}\n{traceback.format_exc()[-1500:]}"
            finally:
                job.finished = time.time()

        task = asyncio.create_task(run(), name=f"kb-job-{type_}-{job.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    def list(self) -> list[dict[str, Any]]:
        return [j.to_dict() for j in sorted(self.jobs.values(), key=lambda j: -j.id)[:30]]

    async def stop(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
