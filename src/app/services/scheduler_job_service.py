from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlmodel import Session

from app.db.models import ScheduledJob
from app.db.repositories import scheduler as repository
from app.services.asset_service import get_asset_record


class ScheduledJobConflict(ValueError):
    pass


class SchedulerJobService:
    def list(self, session: Session) -> list[ScheduledJob]:
        return repository.list_jobs(session)

    def get(self, session: Session, job_id: int) -> ScheduledJob:
        job = repository.get_job(session, job_id)
        if job is None:
            raise LookupError("Job not found")
        return job

    def _validate(self, session: Session, job: ScheduledJob) -> None:
        if not job.name.strip() or not job.prompt.strip():
            raise ValueError("Job name and prompt are required")
        if job.interval_seconds < 60:
            raise ValueError("Interval must be at least 60 seconds")
        if (job.instance_id is None) != (job.organization is None):
            raise ValueError("请同时指定 SSH 实例和组织。")
        if job.instance_id is not None:
            from app.services.operations_service import get_operations_service
            get_operations_service().validate("inspection", {
                "instanceId": job.instance_id, "organization": job.organization, "prompt": job.prompt,
            })
        elif get_asset_record(session, job.asset_id) is None:
            raise LookupError("Asset not found")
        job.name = job.name.strip()
        job.prompt = job.prompt.strip()

    def create(self, session: Session, values: Mapping[str, Any]) -> ScheduledJob:
        job = ScheduledJob(**values)
        if job.instance_id is not None:
            job.asset_id = 0
        self._validate(session, job)
        repository.save_job(session, job)
        session.commit()
        session.refresh(job)
        return job

    def update(self, session: Session, job_id: int, values: Mapping[str, Any]) -> ScheduledJob:
        repository.lock_jobs(session)
        job = self.get(session, job_id)
        active = job.run_status in repository.ACTIVE_JOB_STATUSES or bool(job.lease_owner)
        if active and set(values) - {"enabled"}:
            raise ScheduledJobConflict("Job is active. Only scheduling can be enabled or disabled until the run finishes")
        # Disabling future scheduling retains ownership of the existing run and its approvals.
        for field, value in values.items():
            if value is not None or field in {"instance_id", "organization"}:
                setattr(job, field, value)
        if job.instance_id is not None:
            job.asset_id = 0
        self._validate(session, job)
        job.updated_at = datetime.now(UTC)
        repository.save_job(session, job)
        session.commit()
        session.refresh(job)
        return job

    def delete(self, session: Session, job_id: int) -> None:
        repository.lock_jobs(session)
        job = self.get(session, job_id)
        if job.run_status in repository.ACTIVE_JOB_STATUSES or job.lease_owner:
            raise ScheduledJobConflict("Job is active. Wait for the current run to finish before deleting it")
        repository.delete_job(session, job)
        session.commit()
