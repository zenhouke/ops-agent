from __future__ import annotations

import json
from datetime import datetime

from fastapi import Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session

from app.db.session import get_session
from app.services.alert_service import get_alert_service


class AlertStatusUpdate(BaseModel):
    status: str


class AlertView(BaseModel):
    id: int
    job_id: int | None = None
    asset_id: int
    runtime_id: str | None = None
    conversation_id: str | None = None
    severity: str
    title: str
    message: str
    status: str
    is_read: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


def list_alerts(status: str | None = None, limit: int = Query(default=50, ge=1, le=500),
                session: Session = Depends(get_session)) -> list[AlertView]:
    return [AlertView.model_validate(alert) for alert in
            get_alert_service().list_alerts(session, status=status, limit=limit)]


def update_alert_status(alert_id: int, payload: AlertStatusUpdate,
                        session: Session = Depends(get_session)) -> AlertView:
    try:
        alert = get_alert_service().update_alert_status(session, alert_id, payload.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return AlertView.model_validate(alert)


def mark_alert_read(alert_id: int, session: Session = Depends(get_session)) -> AlertView:
    alert = get_alert_service().mark_read(session, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return AlertView.model_validate(alert)


async def stream_alerts() -> StreamingResponse:
    async def events():
        async for event in get_alert_service().subscribe():
            yield f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
    })
