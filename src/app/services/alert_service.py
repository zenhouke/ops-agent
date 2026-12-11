from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging
import threading
from typing import AsyncIterator

from sqlmodel import Session

from app.db.models import Alert
from app.db.repositories import alerts as repository

logger = logging.getLogger(__name__)


class AlertService:
    def __init__(self) -> None:
        self._listener_lock = threading.Lock()
        self._listeners: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict]]] = set()

    def create_alert(
        self,
        session: Session,
        *,
        asset_id: int,
        title: str,
        message: str,
        severity: str = "warning",
        job_id: int | None = None,
        runtime_id: str | None = None,
        conversation_id: str | None = None,
    ) -> Alert:
        alert = Alert(
            asset_id=asset_id,
            title=title,
            message=message,
            severity=severity,
            job_id=job_id,
            runtime_id=runtime_id,
            conversation_id=conversation_id,
            status="unread",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        repository.save_alert(session, alert)
        session.commit()
        session.refresh(alert)
        
        self.publish({"type": "new_alert", **self.event_payload(alert)})
        return alert

    def report_inspection_warning(
        self, session: Session, *, asset_id: int, message: str, runtime_id: str,
        job_id: int | None, conversation_id: str | None,
    ) -> Alert:
        title = "Organization inspection detected an anomaly"
        existing = repository.find_runtime_alert(session, runtime_id, asset_id, title)
        if existing is not None:
            return existing
        return self.create_alert(session, asset_id=asset_id, title=title, message=message,
                                 runtime_id=runtime_id, job_id=job_id, conversation_id=conversation_id)

    @staticmethod
    def event_payload(alert: Alert) -> dict:
        return {
            "id": alert.id, "jobId": alert.job_id, "assetId": alert.asset_id,
            "runtimeId": alert.runtime_id, "conversationId": alert.conversation_id,
            "severity": alert.severity, "title": alert.title, "message": alert.message,
            "status": alert.status, "isRead": alert.is_read,
            "createdAt": alert.created_at.isoformat(), "updatedAt": alert.updated_at.isoformat(),
        }

    def list_alerts(
        self,
        session: Session,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[Alert]:
        if not 1 <= limit <= 500:
            raise ValueError("Alert limit must be between 1 and 500")
        return repository.list_alerts(session, status=status, limit=limit)

    def update_alert_status(self, session: Session, alert_id: int, status: str) -> Alert | None:
        if status not in {"unread", "resolved", "ignored"}:
            raise ValueError("Invalid alert status")
        return self._update_alert(session, alert_id, status=status)

    def mark_read(self, session: Session, alert_id: int) -> Alert | None:
        return self._update_alert(session, alert_id, is_read=True)

    def _update_alert(self, session: Session, alert_id: int, *, status: str | None = None,
                      is_read: bool | None = None) -> Alert | None:
        try:
            alert = repository.update_alert(session, alert_id, updated_at=datetime.now(UTC),
                                            status=status, is_read=is_read)
            session.commit()
        except Exception:
            session.rollback()
            raise
        if alert is not None:
            session.refresh(alert)
            self.publish({"type": "alert_updated", **self.event_payload(alert)})
        return alert

    def publish(self, event: dict) -> None:
        with self._listener_lock:
            listeners = list(self._listeners)
        for loop, queue in listeners:
            def enqueue(target: asyncio.Queue[dict] = queue) -> None:
                try:
                    target.put_nowait(event)
                except asyncio.QueueFull:
                    # A dropped event requires a fresh snapshot on the client.
                    while not target.empty():
                        target.get_nowait()
                    target.put_nowait({"type": "resync"})
            try:
                loop.call_soon_threadsafe(enqueue)
            except RuntimeError:
                with self._listener_lock:
                    self._listeners.discard((loop, queue))

    async def subscribe(self) -> AsyncIterator[dict]:
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=100)
        listener = (asyncio.get_running_loop(), queue)
        with self._listener_lock:
            self._listeners.add(listener)
        try:
            # Subscribe before allowing a snapshot request, closing the initial list/stream gap.
            yield {"type": "ready"}
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    event = {"type": "heartbeat"}
                yield event
        finally:
            with self._listener_lock:
                self._listeners.discard(listener)


_alert_service: AlertService | None = None


def get_alert_service() -> AlertService:
    global _alert_service
    if _alert_service is None:
        _alert_service = AlertService()
    return _alert_service
