from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging
import threading
from typing import TYPE_CHECKING
from collections.abc import Callable

if TYPE_CHECKING:
    from app.services.console_app_service import ConsoleAppService
    from app.services.terminal_service import TerminalService
    from app.services.conversation_service import ConversationService

from sqlmodel import Session

from app.db.session import engine
from app.core.runtime.control import get_runtime_control
from app.services.alert_service import get_alert_service
from app.db.repositories.scheduler import ACTIVE_JOB_STATUSES, SchedulerRepository
from app.services.scheduled_run_service import ScheduledRunInterrupted, ScheduledRunService

logger = logging.getLogger(__name__)


class SchedulerService:
    def __init__(self, *, console_service: ConsoleAppService, terminal_service: TerminalService,
                 conversation_factory: Callable[[], ConversationService]) -> None:
        self._console_service = console_service
        self._terminal_service = terminal_service
        self._conversation_factory = conversation_factory
        self._running = False
        self._task: asyncio.Task | None = None
        limits = get_runtime_control().limits
        self._capacity = asyncio.Semaphore(limits.max_scheduler_jobs)
        self._leases = SchedulerRepository(limits.scheduler_lease_seconds)
        self._runs = ScheduledRunService(self, self._leases)
        self._job_tasks: set[asyncio.Task] = set()

    def start_loop(self) -> None:
        if self._running:
            return
        self._leases.interrupt_expired(recover=True)
        self._running = True
        self._task = asyncio.create_task(self._scheduler_loop())
        logger.info("Scheduler background loop started.")

    async def stop_loop(self) -> None:
        self._running = False
        tasks = list(self._job_tasks)
        if self._task:
            tasks.append(self._task)
            self._task = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("Scheduler background loop stopped.")

    async def _scheduler_loop(self) -> None:
        await asyncio.sleep(5)
        while self._running:
            try:
                await self._check_and_run_jobs()
            except Exception as exc:
                logger.exception("Error in scheduler loop tick: %s", exc)
            await asyncio.sleep(10)

    async def _check_and_run_jobs(self) -> None:
        await asyncio.to_thread(self._leases.interrupt_expired)
        jobs = await asyncio.to_thread(self._leases.list_enabled)
        now = datetime.now(UTC)
        for job in jobs:
            last_run = job.last_run_at
            if last_run is not None and last_run.tzinfo is None:
                last_run = last_run.replace(tzinfo=UTC)
            due = last_run is None or (now - last_run).total_seconds() >= job.interval_seconds
            if due and job.id is not None:
                self.submit_job(job.id)

    def submit_job(self, job_id: int) -> bool:
        owner = self._leases.claim(job_id)
        if owner is None:
            return False
        task = asyncio.create_task(self._run_claimed_job(job_id, owner))
        self._job_tasks.add(task)
        task.add_done_callback(self._job_tasks.discard)
        return True

    async def _renew_lease(self, job_id: int, owner: str, cancelled: threading.Event) -> None:
        # This heartbeat also covers queue time and human approval pauses.
        interval = min(10.0, self._leases.lease_seconds / 3)
        try:
            while True:
                await asyncio.sleep(interval)
                if not await asyncio.to_thread(self._leases.renew, job_id, owner):
                    cancelled.set()
                    await self._cancel_run(job_id, owner)
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            cancelled.set()
            logger.exception("Scheduler heartbeat failed job_id=%s", job_id)
            await self._cancel_run(job_id, owner)

    async def _cancel_run(self, job_id: int, owner: str) -> None:
        try:
            await asyncio.to_thread(self._runs.cancel, job_id, owner)
        except Exception:
            logger.exception("Failed to cancel scheduled runtime job_id=%s", job_id)

    async def _run_claimed_job(self, job_id: int, owner: str) -> None:
        cancelled = threading.Event()
        heartbeat = asyncio.create_task(self._renew_lease(job_id, owner, cancelled))
        worker = asyncio.create_task(self._start_claimed_job(job_id, owner, cancelled))
        status, error = "interrupted", ""
        try:
            status = await asyncio.shield(worker)
            if cancelled.is_set() or not await asyncio.to_thread(self._leases.renew, job_id, owner):
                raise ScheduledRunInterrupted("Scheduled execution lost ownership")
            previous_status = None
            while status in ACTIVE_JOB_STATUSES:
                if cancelled.is_set() or not await asyncio.to_thread(self._leases.set_status, job_id, owner, status):
                    raise ScheduledRunInterrupted("Scheduled execution lost ownership")
                if status != previous_status:
                    await asyncio.to_thread(self._runs.report, job_id, status)
                    previous_status = status
                # Waiting runs release worker capacity while keeping their durable ownership.
                await asyncio.sleep(min(2.0, self._leases.lease_seconds / 3))
                status = await asyncio.to_thread(self._runs.refresh, job_id)
            await asyncio.to_thread(self._runs.report, job_id, status)
            get_runtime_control().metrics.increment("scheduler_runs")
        except asyncio.CancelledError:
            error = "Scheduler stopped. Verify the previous run before enabling this job."
            status = "interrupted"
            cancelled.set()
            await self._cancel_run(job_id, owner)
            # asyncio cancellation cannot stop a worker thread. Keep ownership until it exits.
            await asyncio.gather(worker, return_exceptions=True)
            raise
        except Exception as exc:
            status = "interrupted"
            error = str(exc)
            cancelled.set()
            await self._cancel_run(job_id, owner)
            get_runtime_control().metrics.increment("scheduler_failures")
            logger.exception("Scheduled job failed job_id=%s", job_id)
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            await asyncio.to_thread(self._leases.finish, job_id, owner, status=status, error=error)

    async def _start_claimed_job(self, job_id: int, owner: str, cancelled: threading.Event) -> str:
        while not cancelled.is_set():
            try:
                await asyncio.wait_for(self._capacity.acquire(), timeout=0.1)
                break
            except TimeoutError:
                continue
        else:
            raise ScheduledRunInterrupted("Scheduled execution cancelled while queued")
        try:
            if cancelled.is_set():
                raise ScheduledRunInterrupted("Scheduled execution cancelled while queued")
            return await asyncio.to_thread(self._run_claimed_job_sync, job_id, owner, cancelled)
        finally:
            self._capacity.release()

    def _run_claimed_job_sync(self, job_id: int, owner: str, cancelled: threading.Event) -> str:
        if not self._leases.mark_running(job_id, owner):
            raise ScheduledRunInterrupted("Scheduled execution no longer owns a live lease")
        return self._runs.start(job_id, owner, cancelled)

    def inspect_asset(self, asset_id: int, prompt: str, name: str, job_id: int | None = None, progress=None) -> dict:
        """Run one explicitly scoped inspection through the normal approval pipeline."""
        from app.services.operation_progress import OperationCancelled
        runtime_id = None
        conversation_id = None
        stream = None
        reported_runtime = None
        try:
            with Session(engine) as session:
                model = self._console_service.resolve_model_config(session, None)
                service = self._conversation_factory()
                conversation = service.create_conversation(model.model_name, asset_id=asset_id, can_reuse=lambda _: False)
                conversation_id = conversation.id
                service.append_events(conversation_id, [{"id": f"inspection-{conversation_id}", "kind": "user", "text": prompt}], async_title_generation=False)
                stream = self._console_service.stream_run(session=session, prompt=prompt, asset_id=asset_id,
                                                         conversation_id=conversation_id, terminal_service=self._terminal_service)
                for event in stream:
                    runtime_id = runtime_id or event.get("runtimeId")
                    if progress:
                        if runtime_id != reported_runtime:
                            progress.report(item={"assetId": asset_id, "assetName": name, "status": "running", "message": "巡检中", "conversationId": conversation_id, "runtimeId": runtime_id})
                            reported_runtime = runtime_id
                        progress.checkpoint()
                runtime = self._console_service.runtime_manager.get_runtime(runtime_id) if runtime_id else None
                state = runtime.state if runtime else None
                phase = state.phase if state else "failed"
                status = {"completed": "completed", "approving": "waiting_approval", "waiting_terminal_approval": "waiting_approval", "waiting_user_input": "waiting_input"}.get(phase, "failed")
                summary = (state.summary or state.error_message or "") if state else "未返回有效运行结果。"
                if status == "completed" and "[ALERT" in summary:
                    status = "warning"
                if status == "warning" and runtime_id:
                    get_alert_service().report_inspection_warning(
                        session, asset_id=asset_id, message=summary, job_id=job_id,
                        runtime_id=runtime_id, conversation_id=conversation_id,
                    )
                elif status != "completed":
                    get_alert_service().create_alert(session, asset_id=asset_id, title=f"组织巡检：{name}",
                        message=summary or "请打开设备任务处理审批或补充信息。", severity="warning", job_id=job_id,
                        runtime_id=runtime_id, conversation_id=conversation_id)
                return {"assetId": asset_id, "status": status, "message": summary or ("巡检完成" if status == "completed" else "等待人工处理"), "conversationId": conversation_id, "runtimeId": runtime_id}
        except OperationCancelled:
            if runtime_id:
                self._console_service.runtime_manager.cancel(
                    runtime_id, reason="Organization inspection cancelled", terminal_service=self._terminal_service,
                )
            return {"assetId": asset_id, "status": "cancelled", "message": "已取消", "conversationId": conversation_id, "runtimeId": runtime_id}
        except Exception as exc:
            return {"assetId": asset_id, "status": "failed", "message": str(exc), "conversationId": conversation_id, "runtimeId": runtime_id}
        finally:
            if stream is not None:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()
