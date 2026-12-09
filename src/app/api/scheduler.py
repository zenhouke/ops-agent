from fastapi import APIRouter

from app.api.handlers.scheduler import (
    ScheduledJobCreate, ScheduledJobUpdate, ScheduledJobView,
    create_job, delete_job, get_job, list_jobs, trigger_job, update_job,
)

router = APIRouter()
router.add_api_route("/api/scheduler/jobs", list_jobs, methods=["GET"], response_model=list[ScheduledJobView])
router.add_api_route("/api/scheduler/jobs/{job_id}", get_job, methods=["GET"], response_model=ScheduledJobView)
router.add_api_route("/api/scheduler/jobs", create_job, methods=["POST"], response_model=ScheduledJobView, status_code=201)
router.add_api_route("/api/scheduler/jobs/{job_id}", update_job, methods=["PUT"], response_model=ScheduledJobView)
router.add_api_route("/api/scheduler/jobs/{job_id}", delete_job, methods=["DELETE"], status_code=204)
router.add_api_route("/api/scheduler/jobs/{job_id}/trigger", trigger_job, methods=["POST"])

__all__ = ["router", "ScheduledJobCreate", "ScheduledJobUpdate", "ScheduledJobView",
           "create_job", "delete_job", "get_job", "list_jobs", "trigger_job", "update_job"]
