"""Workflow engine: a durable state machine stored in the ``tasks`` table.

Why not a workflow framework? State lives in the business database (one source of truth,
visible in the UI), it survives restarts, human approval is just a status, and it runs
natively on Windows Server. Workers claim ``queued`` tasks with a conditional UPDATE, which
is safe for several workers and (on PostgreSQL) several processes.
"""

from __future__ import annotations

import asyncio
import logging
import traceback

from kbe_platform.interface import Services
from kbe_shared import progress
from kbe_shared.models import Requirement, Task, TraceEvent, utcnow
from sqlalchemy import select, update

from . import harness
from .actions import STAGE_NAMES
from .failures import Blocker
from .stages import STAGES, StageContext, Transition

log = logging.getLogger("kbe.workflow")

# A stage interrupted this many times in a row (service killed / restarted while it ran) is not retried again:
# it may be what brings the service down, and a designer should look at it.
MAX_INTERRUPTIONS = 3


class WorkflowEngine:
    def __init__(self, svc: Services):
        self.svc = svc
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()
        self._sem = asyncio.Semaphore(svc.settings.worker_concurrency)
        self._loop_task: asyncio.Task | None = None
        self._requeue_task: asyncio.Task | None = None
        self._running: set[asyncio.Task] = set()
        self._cancelling: set[int] = set()  # task ids the user stopped while they ran
        svc.hub.listeners.append(self.on_node_ready)

    async def start(self) -> None:
        await self.recover()
        self._loop_task = asyncio.create_task(self._loop(), name="kbe-workflow")
        self._requeue_task = asyncio.create_task(self._requeue_loop(), name="kbe-requeue")

    async def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        for t in (self._loop_task, self._requeue_task):
            if t:
                t.cancel()
        for t in list(self._running):
            t.cancel()
        await asyncio.gather(*[t for t in (self._loop_task, self._requeue_task, *self._running) if t], return_exceptions=True)

    def wake(self) -> None:
        self._wake.set()

    async def recover(self) -> None:
        """Tasks left 'running' by a crash/restart go back to the queue, unless the same stage keeps being
        interrupted (then they stop with a reason instead of looping)."""
        async with self.svc.sm() as s:
            tasks = (await s.execute(select(Task).where(Task.status == "running"))).scalars().all()
            for task in tasks:
                ctx = dict(task.context or {})
                prev = ctx.get("interrupted") or {}
                n = prev.get("count", 0) + 1 if prev.get("stage") == task.stage else 1
                ctx["interrupted"] = {"stage": task.stage, "count": n}
                if n >= MAX_INTERRUPTIONS:
                    blocker = Blocker(
                        "interrupted",
                        f"{task.stage} 阶段连续 {n} 次在运行中被中断（服务重启或崩溃）",
                        "请查看服务日志和任务追踪，确认原因后点“重试”",
                    )
                    ctx["blocker"] = blocker.to_dict() | {"stage": task.stage}
                    task.status, task.message = "needs_human", blocker.message()
                else:
                    task.status, task.message = "queued", f"服务重启，{task.stage} 阶段重新运行"
                task.context = ctx
                task.updated_at = utcnow()
                s.add(
                    TraceEvent(
                        task_id=task.id,
                        stage=task.stage,
                        kind="info",
                        name="recovered",
                        ok=n < MAX_INTERRUPTIONS,
                        output=ctx["interrupted"],
                    )
                )
            await s.commit()

    def cancel_running(self, task_id: int) -> bool:
        """Stop a task whose stage is running in this process. False if it is not running here."""
        for t in self._running:
            if t.get_name() == f"kbe-task-{task_id}" and not t.done():
                self._cancelling.add(task_id)
                t.cancel()
                return True
        return False

    async def _mark_cancelled(self, task_id: int) -> None:
        async with self.svc.sm() as s:
            task = await s.get(Task, task_id)
            if task is None:
                return
            note = "；CATIA 中已经开始运行的宏不会被中断，需要等它结束或在 CATIA 中处理" if task.stage == "execute" else ""
            task.status, task.message = "cancelled", f"已在 {task.stage} 阶段运行中停止{note}"
            task.updated_at = utcnow()
            s.add(TraceEvent(task_id=task_id, stage=task.stage, kind="info", name="cancelled", ok=True, output=task.message))
            await s.commit()

    async def on_node_ready(self, user_id: int) -> None:
        async with self.svc.sm() as s:
            res = await s.execute(
                update(Task)
                .where(Task.owner_id == user_id, Task.status == "waiting_node")
                .values(status="queued", updated_at=utcnow())
            )
            await s.commit()
        if res.rowcount:
            self.wake()

    async def _requeue_loop(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(self.svc.settings.requeue_interval_s)
            users = {c.user_id for c in self.svc.hub.conns.values() if c.mcp.ready.is_set() and not c.lock.locked()}
            for uid in users:
                await self.on_node_ready(uid)

    async def _claim(self) -> int | None:
        async with self.svc.sm() as s:
            ids = (
                (await s.execute(select(Task.id).where(Task.status == "queued").order_by(Task.updated_at).limit(10)))
                .scalars()
                .all()
            )
            for tid in ids:
                res = await s.execute(
                    update(Task).where(Task.id == tid, Task.status == "queued").values(status="running", updated_at=utcnow())
                )
                await s.commit()
                if res.rowcount == 1:
                    return tid
        return None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            await self._sem.acquire()
            try:
                tid = await self._claim()
            except Exception:  # noqa: BLE001
                log.exception("claim failed")
                tid = None
            if tid is None:
                self._sem.release()
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), self.svc.settings.poll_interval_s)
                except TimeoutError:
                    pass
                continue
            t = asyncio.create_task(self._run_guarded(tid), name=f"kbe-task-{tid}")
            self._running.add(t)
            t.add_done_callback(self._running.discard)

    async def _run_guarded(self, task_id: int) -> None:
        try:
            await self.run_stage(task_id)
        except asyncio.CancelledError:
            if task_id not in self._cancelling:
                raise  # shutdown: the task stays 'running' and recover() requeues it on the next start
            await self._mark_cancelled(task_id)
        finally:
            self._cancelling.discard(task_id)
            self._sem.release()

    async def run_stage(self, task_id: int) -> Transition | None:
        """Run the current stage of one task and persist the transition."""
        async with self.svc.sm() as s:
            task = await s.get(Task, task_id)
            if task is None:
                return None
            req = await s.get(Requirement, task.requirement_id)
            handler = STAGES.get(task.stage)
            stage = task.stage
            ctx = StageContext(self.svc, s, task, req)
            noted = len((task.context or {}).get("journal") or [])
            if handler is None:
                tr = Transition(stage, "failed", f"阶段 {stage} 不能自动执行")
            else:
                try:
                    with progress.running(task_id):
                        await ctx.load_modules()
                        tr = await handler(ctx)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    log.exception("task %s stage %s failed", task_id, stage)
                    events = list(ctx.events)
                    await s.rollback()
                    task = await s.get(Task, task_id)
                    ctx.task = task
                    ctx.events = events
                    await ctx.trace(
                        {
                            "kind": "error",
                            "name": stage,
                            "ok": False,
                            "output": {"error": str(exc), "traceback": traceback.format_exc()[-4000:]},
                        }
                    )
                    tr = Transition(stage, "failed", f"{stage} 阶段出错：{str(exc) or repr(exc)}")
            journal = (task.context or {}).get("journal") or []
            if tr.status == "failed":
                harness.record(task, stage, "problem", tr.message)
            elif len(journal) == noted and tr.message and not (journal and harness.same_title(journal[-1], tr.message)):
                harness.record(task, stage, "action", tr.message)  # stages without entries of their own
            elif len(journal) == noted and not tr.message and tr.stage != stage:
                harness.record(task, stage, "result", f"{STAGE_NAMES.get(stage, stage)}完成")
            await ctx.trace(
                {
                    "kind": "info",
                    "name": "transition",
                    "output": {"from": stage, "to": tr.stage, "status": tr.status, "message": tr.message},
                }
            )
            ctx.flush_events()
            if "interrupted" in (task.context or {}):  # the stage completed: the interruption streak is over
                task.context = {k: v for k, v in task.context.items() if k != "interrupted"}
            task.stage = tr.stage
            task.status = tr.status
            task.message = tr.message
            task.updated_at = utcnow()
            if tr.status in ("done", "needs_human", "failed"):
                try:  # usage feedback: credit the knowledge this task retrieved
                    await self.svc.kb.record_feedback(s, task, tr.status == "done")
                except Exception:  # noqa: BLE001 - feedback must never break the workflow
                    log.exception("knowledge feedback for task %s failed", task_id)
            await s.commit()
        if tr.status == "queued":
            self.wake()
        return tr
