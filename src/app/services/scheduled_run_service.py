from __future__ import annotations

import re
import threading
from typing import TYPE_CHECKING

from sqlmodel import Session

from app.db.models import ScheduledJob
from app.db.repositories.scheduler import SchedulerRepository
from app.db.session import engine
from app.services.alert_service import get_alert_service

if TYPE_CHECKING:
    from app.services.scheduler_service import SchedulerService


class ScheduledRunInterrupted(RuntimeError):
    pass


class ScheduledRunService:
    """Associate a scheduled invocation with its real runtime until it reaches a terminal phase."""

    def __init__(self, scheduler: SchedulerService, repository: SchedulerRepository) -> None:
        self._scheduler = scheduler
        self._repository = repository

    def start(self, job_id: int, owner: str, cancelled: threading.Event) -> str:
        job = self._repository.get(job_id)
        if job is None or not job.enabled:
            return "skipped"
        self._checkpoint(job_id, owner, cancelled)
        if job.instance_id is not None:
            from app.services.operations_service import get_operations_service
            operation = get_operations_service().start("inspection", {
                "instanceId": job.instance_id, "organization": job.organization,
                "prompt": job.prompt, "scheduledJobId": job.id,
            })
            if not self._repository.associate(job_id, owner, operation_id=operation["id"]):
                get_operations_service().cancel(operation["id"])
                raise ScheduledRunInterrupted("Lost ownership while starting organization inspection")
            return "resuming"

        scheduler = self._scheduler
        with Session(engine) as session:
            model = scheduler._console_service.resolve_model_config(session, None)
            conversations = scheduler._conversation_factory()
            conversation = conversations.create_conversation(
                selected_model=model.model_name, asset_id=job.asset_id, can_reuse=lambda _: False,
            )
            if not self._repository.associate(job_id, owner, conversation_id=conversation.id):
                raise ScheduledRunInterrupted("Lost ownership before starting inspection")
            conversations.append_events(conversation.id, [{
                "id": f"scheduler-user-{job_id}-{conversation.id}", "kind": "user", "text": job.prompt,
            }], async_title_generation=False)
            self._checkpoint(job_id, owner, cancelled)
            stream = scheduler._console_service.stream_run(
                session=session, prompt=job.prompt, asset_id=job.asset_id,
                conversation_id=conversation.id, terminal_service=scheduler._terminal_service,
            )
            try:
                runtime_id = None
                for event in stream:
                    incoming_runtime_id = event.get("runtimeId")
                    if incoming_runtime_id and runtime_id is None:
                        runtime_id = incoming_runtime_id
                        associated = self._repository.associate(job_id, owner, runtime_id=runtime_id)
                    else:
                        associated = True
                    if not associated and runtime_id is not None:
                        scheduler._console_service.runtime_manager.cancel(
                            runtime_id, reason="Scheduled execution lost ownership",
                            terminal_service=scheduler._terminal_service,
                        )
                        raise ScheduledRunInterrupted("Lost ownership while starting runtime")
                    if cancelled.is_set():
                        raise ScheduledRunInterrupted("Scheduled execution cancelled")
            finally:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()
        return self.refresh(job_id)

    def _checkpoint(self, job_id: int, owner: str, cancelled: threading.Event) -> None:
        if cancelled.is_set() or not self._repository.renew(job_id, owner):
            raise ScheduledRunInterrupted("Scheduled execution cancelled or lost ownership")

    def refresh(self, job_id: int) -> str:
        job = self._repository.get(job_id)
        if job is None:
            raise ScheduledRunInterrupted("Scheduled job was removed")
        if job.operation_id:
            from app.services.operations_service import get_operations_service
            operation = next((row for row in get_operations_service().list()
                              if row["id"] == job.operation_id), None)
            if operation is None:
                raise ScheduledRunInterrupted("Organization inspection is unavailable")
            if operation["status"] in {"queued", "running", "cancelling"}:
                return "resuming"
            statuses = {item["status"] for item in operation["items"]}
            for pending in ("waiting_approval", "waiting_input", "resuming"):
                if pending in statuses:
                    return pending
            return "succeeded" if operation["status"] == "completed" else "failed"
        if not job.runtime_id:
            raise ScheduledRunInterrupted("Inspection did not report a runtime")
        try:
            snapshot = self._scheduler._console_service.runtime_manager.get_snapshot(job.runtime_id)
        except ValueError as exc:
            raise ScheduledRunInterrupted("Inspection runtime is unavailable") from exc
        phase = snapshot.get("status")
        if phase in {"approving", "waiting_terminal_approval"}:
            return "waiting_approval"
        if phase == "waiting_user_input":
            return "waiting_input"
        if phase == "executing":
            return "resuming"
        if phase == "completed":
            return "succeeded"
        if phase == "failed":
            return "failed"
        raise ScheduledRunInterrupted(f"Unknown runtime phase: {phase}")

    def report(self, job_id: int, status: str) -> None:
        job = self._repository.get(job_id)
        if job is None or job.operation_id:
            return
        summary = ""
        if job.runtime_id:
            snapshot = self._scheduler._console_service.runtime_manager.get_snapshot(job.runtime_id)
            summary = str(snapshot.get("summary") or snapshot.get("error_message") or "")
        with Session(engine) as session:
            alerts = get_alert_service()
            if status in {"waiting_approval", "waiting_input"}:
                alerts.create_alert(session, asset_id=job.asset_id, title=f"等待人工处理：定时任务 - {job.name}",
                                    message="请打开设备任务完成审批或补充信息。", severity="critical",
                                    job_id=job.id, runtime_id=job.runtime_id, conversation_id=job.conversation_id)
            elif status == "failed":
                alerts.create_alert(session, asset_id=job.asset_id, title=f"巡检失败：{job.name}",
                                    message=summary or "定时巡检任务执行失败。", job_id=job.id,
                                    runtime_id=job.runtime_id, conversation_id=job.conversation_id)
            elif status == "succeeded":
                matches = re.findall(r"\[ALERT:\s*(.*?)\]\s*(.*)", summary, re.IGNORECASE)
                if not matches and any(marker in summary.lower() for marker in ("[alert]", "异常", "warning", "error")):
                    matches = [(f"巡检告警：{job.name}", summary)]
                for title, message in matches:
                    alerts.create_alert(session, asset_id=job.asset_id, title=title.strip() or f"巡检告警：{job.name}",
                                        message=message.strip(), job_id=job.id, runtime_id=job.runtime_id,
                                        conversation_id=job.conversation_id)

    def cancel(self, job_id: int, owner: str) -> None:
        job = self._repository.get(job_id)
        if job is None or job.lease_owner != owner:
            return
        if job.operation_id:
            from app.services.operations_service import get_operations_service
            operation = get_operations_service().cancel(job.operation_id)
            runtime_ids = {item["runtimeId"] for item in operation["items"] if item.get("runtimeId")}
        else:
            runtime_ids = {job.runtime_id} if job.runtime_id else set()
        for runtime_id in runtime_ids:
            runtime = self._scheduler._console_service.runtime_manager.get_runtime(runtime_id)
            if runtime is not None:
                self._scheduler._console_service.runtime_manager.cancel(
                    runtime_id, reason="Scheduled execution interrupted",
                    terminal_service=self._scheduler._terminal_service,
                )
