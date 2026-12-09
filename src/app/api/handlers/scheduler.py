from __future__ import annotations

from datetime import datetime

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel
from sqlmodel import Session

from app.db.session import get_session
from app.composition import get_scheduler_service
from app.services.scheduler_job_service import ScheduledJobConflict, SchedulerJobService

class ScheduledJobCreate(BaseModel):
    name: str
    asset_id: int = 0
    instance_id: int | None = None
    organization: str | None = None
    prompt: str
    interval_seconds: int = 3600
    enabled: bool = True


class ScheduledJobUpdate(BaseModel):
    name: str | None = None
    asset_id: int | None = None
    instance_id: int | None = None
    organization: str | None = None
    prompt: str | None = None
    interval_seconds: int | None = None
    enabled: bool | None = None


class ScheduledJobView(BaseModel):
    instance_id: int | None = None
    organization: str | None = None
    id: int
    name: str
    asset_id: int
    prompt: str
    interval_seconds: int
    enabled: bool
    last_run_at: datetime | None = None
    run_status: str = "idle"
    runtime_id: str | None = None
    conversation_id: str | None = None
    operation_id: str | None = None
    last_finished_at: datetime | None = None
    last_error: str = ""
    created_at: datetime
    updated_at: datetime


    model_config = {"from_attributes": True}


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ScheduledJobConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def list_jobs(session: Session = Depends(get_session)) -> list[ScheduledJobView]:
    return [ScheduledJobView.model_validate(job) for job in SchedulerJobService().list(session)]


def get_job(job_id: int, session: Session = Depends(get_session)) -> ScheduledJobView:
    try:
        return ScheduledJobView.model_validate(SchedulerJobService().get(session, job_id))
    except LookupError as exc:
        raise _map_error(exc) from exc


def create_job(payload: ScheduledJobCreate, session: Session = Depends(get_session)) -> ScheduledJobView:
    try:
        return ScheduledJobView.model_validate(SchedulerJobService().create(session, payload.model_dump()))
    except (LookupError, ValueError) as exc:
        session.rollback()
        raise _map_error(exc) from exc


def update_job(job_id: int, payload: ScheduledJobUpdate,
               session: Session = Depends(get_session)) -> ScheduledJobView:
    try:
        return ScheduledJobView.model_validate(SchedulerJobService().update(
            session, job_id, payload.model_dump(exclude_unset=True),
        ))
    except (LookupError, ValueError) as exc:
        session.rollback()
        raise _map_error(exc) from exc


def delete_job(job_id: int, session: Session = Depends(get_session)) -> Response:
    try:
        SchedulerJobService().delete(session, job_id)
    except (LookupError, ValueError) as exc:
        session.rollback()
        raise _map_error(exc) from exc
    return Response(status_code=204)


async def trigger_job(job_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    try:
        job = SchedulerJobService().get(session, job_id)
    except LookupError as exc:
        raise _map_error(exc) from exc
    if not job.enabled or not get_scheduler_service().submit_job(job_id):
        raise HTTPException(status_code=409, detail="Job is disabled, queued, running or waiting for human input")
    return {"status": "triggered"}
