from fastapi import APIRouter

from app.api.handlers.alerts import (
    AlertStatusUpdate, AlertView, list_alerts, mark_alert_read, stream_alerts, update_alert_status,
)

router = APIRouter()
router.add_api_route("/api/alerts", list_alerts, methods=["GET"], response_model=list[AlertView])
router.add_api_route("/api/alerts/{alert_id}/status", update_alert_status, methods=["PUT"], response_model=AlertView)
router.add_api_route("/api/alerts/{alert_id}/read", mark_alert_read, methods=["POST"], response_model=AlertView)
router.add_api_route("/api/alerts/sse", stream_alerts, methods=["GET"])

__all__ = ["router", "AlertStatusUpdate", "AlertView", "list_alerts", "update_alert_status", "mark_alert_read", "stream_alerts"]
