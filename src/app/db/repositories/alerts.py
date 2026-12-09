from __future__ import annotations

from datetime import datetime

from sqlalchemy import update
from sqlmodel import Session, col, select

from app.db.models import Alert


def list_alerts(session: Session, *, status: str | None, limit: int) -> list[Alert]:
    query = select(Alert)
    if status:
        query = query.where(Alert.status == status)
    return list(session.exec(query.order_by(col(Alert.created_at).desc()).limit(limit)).all())


def save_alert(session: Session, alert: Alert) -> None:
    session.add(alert)
    session.flush()


def update_alert(session: Session, alert_id: int, *, updated_at: datetime,
                 status: str | None = None, is_read: bool | None = None) -> Alert | None:
    # Update only the requested field so read acknowledgements cannot overwrite concurrent recovery.
    values: dict[str, object] = {"updated_at": updated_at}
    if status is not None:
        values["status"] = status
    if is_read is not None:
        values["is_read"] = is_read
    session.execute(update(Alert).where(col(Alert.id) == alert_id).values(**values))
    session.flush()
    alert = session.get(Alert, alert_id, populate_existing=True)
    return alert
