from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from app.db.models import ScheduledJob
from app.db.session import engine

ACTIVE_JOB_STATUSES = frozenset({"queued", "running", "waiting_approval", "waiting_input", "resuming"})


class SchedulerRepository:
    def __init__(self, lease_seconds: int, *, database: Engine | None = None) -> None:
        self.lease_seconds = lease_seconds
        self._engine = database if database is not None else engine

    def get(self, job_id: int) -> ScheduledJob | None:
        with Session(self._engine) as session:
            return session.get(ScheduledJob, job_id)

    def list_enabled(self) -> list[ScheduledJob]:
        with Session(self._engine) as session:
            return list(session.exec(select(ScheduledJob).where(ScheduledJob.enabled == True)).all())

    def claim(self, job_id: int) -> str | None:
        now = datetime.now(UTC)
        owner = str(uuid.uuid4())
        with self._engine.begin() as connection:
            result = connection.execute(text("""
                UPDATE scheduled_jobs
                SET lease_owner = :owner, lease_expires_at = :expires_at,
                    run_status = 'queued', last_run_at = :now, updated_at = :now,
                    last_error = '', runtime_id = NULL, conversation_id = NULL, operation_id = NULL
                WHERE id = :job_id AND enabled = 1
                  AND lease_owner = ''
                  AND run_status NOT IN ('queued', 'running', 'waiting_approval', 'waiting_input', 'resuming')
                  AND (lease_expires_at IS NULL OR lease_expires_at <= :now)
            """), {
                "owner": owner, "expires_at": now + timedelta(seconds=self.lease_seconds),
                "now": now, "job_id": job_id,
            })
        return owner if result.rowcount == 1 else None

    def mark_running(self, job_id: int, owner: str) -> bool:
        return self._update_owned(job_id, owner, {"run_status": "running"}, require_enabled=True)

    def renew(self, job_id: int, owner: str) -> bool:
        return self._update_owned(
            job_id, owner, {"lease_expires_at": datetime.now(UTC) + timedelta(seconds=self.lease_seconds)},
        )

    def associate(self, job_id: int, owner: str, *, conversation_id: str | None = None,
                  runtime_id: str | None = None, operation_id: str | None = None) -> bool:
        values: dict[str, object] = {}
        if conversation_id is not None:
            values["conversation_id"] = conversation_id
        if runtime_id is not None:
            values["runtime_id"] = runtime_id
        if operation_id is not None:
            values["operation_id"] = operation_id
        return self._update_owned(job_id, owner, values)

    def set_status(self, job_id: int, owner: str, status: str) -> bool:
        return self._update_owned(job_id, owner, {"run_status": status})

    def finish(self, job_id: int, owner: str, *, status: str, error: str = "") -> bool:
        now = datetime.now(UTC)
        with self._engine.begin() as connection:
            result = connection.execute(text("""
                UPDATE scheduled_jobs
                SET lease_owner = '', lease_expires_at = NULL, run_status = :status,
                    last_finished_at = :now, last_error = :error, updated_at = :now,
                    enabled = CASE WHEN :status = 'interrupted' THEN 0 ELSE enabled END
                WHERE id = :job_id AND lease_owner = :owner
                  AND (:status = 'interrupted' OR lease_expires_at > :now)
            """), {"status": status, "error": error[:2000], "now": now, "job_id": job_id, "owner": owner})
        return result.rowcount == 1

    def interrupt_expired(self, *, recover: bool = False) -> None:
        # Expiry cannot prove that a remote command stopped. Never replay such a run automatically.
        with self._engine.begin() as connection:
            connection.execute(text("""
                UPDATE scheduled_jobs
                SET run_status = 'interrupted', enabled = 0,
                    lease_owner = CASE WHEN :recover = 1 THEN '' ELSE lease_owner END,
                    lease_expires_at = NULL,
                    last_error = 'Execution ownership expired. Verify the previous run before enabling this job.',
                    last_finished_at = :now, updated_at = :now
                WHERE (run_status IN ('queued', 'running', 'waiting_approval', 'waiting_input', 'resuming')
                       OR (:recover = 1 AND lease_owner != ''))
                  AND (:recover = 1 OR lease_expires_at IS NULL OR lease_expires_at <= :now)
            """), {"now": datetime.now(UTC), "recover": recover})

    def _update_owned(self, job_id: int, owner: str, values: dict[str, object], *, require_enabled: bool = False) -> bool:
        values["updated_at"] = datetime.now(UTC)
        assignments = ", ".join(f"{key} = :{key}" for key in values)
        enabled_condition = " AND enabled = 1" if require_enabled else ""
        with self._engine.begin() as connection:
            result = connection.execute(text(
                f"UPDATE scheduled_jobs SET {assignments} "
                "WHERE id = :job_id AND lease_owner = :owner AND lease_expires_at > :now" + enabled_condition,
            ), {**values, "job_id": job_id, "owner": owner, "now": datetime.now(UTC)})
        return result.rowcount == 1


def lock_jobs(session: Session) -> None:
    session.execute(text("BEGIN IMMEDIATE"))


def get_job(session: Session, job_id: int) -> ScheduledJob | None:
    return session.get(ScheduledJob, job_id, populate_existing=True)


def list_jobs(session: Session) -> list[ScheduledJob]:
    from sqlmodel import col
    return list(session.exec(select(ScheduledJob).order_by(col(ScheduledJob.created_at).desc())).all())


def save_job(session: Session, job: ScheduledJob) -> None:
    session.add(job)
    session.flush()


def delete_job(session: Session, job: ScheduledJob) -> None:
    session.delete(job)
    session.flush()
