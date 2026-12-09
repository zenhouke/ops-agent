"""Compatibility import for the scheduler's persistence adapter."""
from app.db.repositories.scheduler import SchedulerRepository as SchedulerLeaseStore

__all__ = ["SchedulerLeaseStore"]
