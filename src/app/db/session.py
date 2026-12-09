from collections.abc import Generator
from pathlib import Path

from sqlalchemy import event, inspect, text
from sqlmodel import Session, SQLModel, create_engine

from app.shared.config import APP_DIR, DB_PATH
from app.db.migrations import CURRENT_SCHEMA_VERSION, apply_reliability_migration, create_pre_migration_backup, existing_schema_version, record_schema_version
from app.utils.secure_storage import ensure_private_directory, ensure_private_file


ensure_private_directory(APP_DIR)
engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 30},
    pool_pre_ping=True,
)


@event.listens_for(engine, "connect")
def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()

def init_db() -> None:
    current_version, has_existing_schema = existing_schema_version()
    if current_version > CURRENT_SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema v{current_version} is newer than supported v{CURRENT_SCHEMA_VERSION}"
        )
    if has_existing_schema and current_version < CURRENT_SCHEMA_VERSION:
        create_pre_migration_backup(current_version, CURRENT_SCHEMA_VERSION)
    SQLModel.metadata.create_all(engine)
    _ensure_asset_columns()
    _ensure_proxy_columns()
    _ensure_model_usage_columns()
    _ensure_scheduler_columns()
    with engine.begin() as connection:
        columns = {column[1] for column in connection.exec_driver_sql("PRAGMA table_info(scheduled_jobs)")}
        for name, definition in (("instance_id", "INTEGER"), ("organization", "VARCHAR")):
            if name not in columns:
                connection.execute(text(f"ALTER TABLE scheduled_jobs ADD COLUMN {name} {definition}"))
    _ensure_runtime_columns()
    _ensure_jumpserver_columns()
    with engine.begin() as connection:
        columns = {column[1] for column in connection.exec_driver_sql("PRAGMA table_info(network_topology_snapshots)")}
        for name, definition in (("instance_id", "INTEGER"), ("organization", "VARCHAR")):
            if name not in columns:
                connection.execute(text(f"ALTER TABLE network_topology_snapshots ADD COLUMN {name} {definition}"))
    _ensure_audit_columns()
    if current_version < 6:
        apply_reliability_migration(engine)
    record_schema_version(engine, CURRENT_SCHEMA_VERSION)
    for sqlite_path in (DB_PATH, Path(f"{DB_PATH}-wal"), Path(f"{DB_PATH}-shm")):
        ensure_private_file(sqlite_path)


def _ensure_asset_columns() -> None:
    inspector = inspect(engine)
    if "assets" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("assets")}
    with engine.begin() as connection:
        if "proxy_asset_id" not in existing:
            connection.execute(text("ALTER TABLE assets ADD COLUMN proxy_asset_id INTEGER"))


def _ensure_proxy_columns() -> None:
    with engine.begin() as connection:
        for table in ("assets", "asset_groups"):
            existing = {column[1] for column in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
            definitions = {
                "proxy_type": "VARCHAR NOT NULL DEFAULT 'inherit'" if table == "assets" else "VARCHAR NOT NULL DEFAULT 'none'",
                "proxy_host": "VARCHAR NOT NULL DEFAULT ''",
                "proxy_port": "INTEGER NOT NULL DEFAULT 0",
                "proxy_username": "VARCHAR NOT NULL DEFAULT ''",
                "proxy_password_encrypted": "VARCHAR NOT NULL DEFAULT ''",
            }
            for name, definition in definitions.items():
                if name not in existing:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))


def _ensure_model_usage_columns() -> None:
    inspector = inspect(engine)
    if "model_usages" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("model_usages")}
    statements = {
        "runtime_id": "ALTER TABLE model_usages ADD COLUMN runtime_id VARCHAR NOT NULL DEFAULT ''",
        "conversation_id": "ALTER TABLE model_usages ADD COLUMN conversation_id VARCHAR NOT NULL DEFAULT ''",
        "input_tokens": "ALTER TABLE model_usages ADD COLUMN input_tokens INTEGER NOT NULL DEFAULT 0",
        "output_tokens": "ALTER TABLE model_usages ADD COLUMN output_tokens INTEGER NOT NULL DEFAULT 0",
        "cache_creation_input_tokens": "ALTER TABLE model_usages ADD COLUMN cache_creation_input_tokens INTEGER NOT NULL DEFAULT 0",
        "cache_read_input_tokens": "ALTER TABLE model_usages ADD COLUMN cache_read_input_tokens INTEGER NOT NULL DEFAULT 0",
        "total_tokens": "ALTER TABLE model_usages ADD COLUMN total_tokens INTEGER NOT NULL DEFAULT 0",
        "call_kind": "ALTER TABLE model_usages ADD COLUMN call_kind VARCHAR NOT NULL DEFAULT 'agent'",
    }
    with engine.begin() as connection:
        if "task_id" in existing:
            nullable = next((column.get("nullable", True) for column in inspector.get_columns("model_usages") if column["name"] == "task_id"), True)
            if nullable is False:
                connection.execute(text("ALTER TABLE model_usages RENAME TO model_usages_legacy"))
                SQLModel.metadata.create_all(engine)
                connection.execute(text("""
                    INSERT INTO model_usages (
                        task_id, model_config_id, provider, model_name, base_url_snapshot,
                        temperature_snapshot, max_tokens_snapshot, created_at
                    )
                    SELECT task_id, model_config_id, provider, model_name, base_url_snapshot,
                        temperature_snapshot, max_tokens_snapshot, created_at
                    FROM model_usages_legacy
                """))
                connection.execute(text("DROP TABLE model_usages_legacy"))
                return
        for column_name, statement in statements.items():
            if column_name not in existing:
                connection.execute(text(statement))


def _ensure_scheduler_columns() -> None:
    inspector = inspect(engine)
    if "scheduled_jobs" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("scheduled_jobs")}
    statements = {
        "run_status": "ALTER TABLE scheduled_jobs ADD COLUMN run_status VARCHAR NOT NULL DEFAULT 'idle'",
        "lease_owner": "ALTER TABLE scheduled_jobs ADD COLUMN lease_owner VARCHAR NOT NULL DEFAULT ''",
        "lease_expires_at": "ALTER TABLE scheduled_jobs ADD COLUMN lease_expires_at DATETIME",
        "last_finished_at": "ALTER TABLE scheduled_jobs ADD COLUMN last_finished_at DATETIME",
        "last_error": "ALTER TABLE scheduled_jobs ADD COLUMN last_error VARCHAR NOT NULL DEFAULT ''",
    }
    with engine.begin() as connection:
        for column_name, statement in statements.items():
            if column_name not in existing:
                connection.execute(text(statement))


def _ensure_runtime_columns() -> None:
    inspector = inspect(engine)
    if "agent_runtimes" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("agent_runtimes")}
    statements = {
        "owner_instance_id": (
            "ALTER TABLE agent_runtimes "
            "ADD COLUMN owner_instance_id VARCHAR NOT NULL DEFAULT ''"
        ),
        "lease_expires_at": (
            "ALTER TABLE agent_runtimes ADD COLUMN lease_expires_at DATETIME"
        ),
    }
    with engine.begin() as connection:
        for column_name, statement in statements.items():
            if column_name not in existing:
                connection.execute(text(statement))
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_agent_runtimes_owner_instance_id "
            "ON agent_runtimes (owner_instance_id)"
        ))
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_agent_runtimes_lease_expires_at "
            "ON agent_runtimes (lease_expires_at)"
        ))


def _ensure_jumpserver_columns() -> None:
    inspector = inspect(engine)
    if "jumpserver_instances" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("jumpserver_instances")}
    with engine.begin() as connection:
        binding_columns = {column["name"] for column in inspector.get_columns("jumpserver_asset_bindings")}
        for name in ("org_id", "org_name"):
            if name not in binding_columns:
                connection.execute(text(f"ALTER TABLE jumpserver_asset_bindings ADD COLUMN {name} VARCHAR NOT NULL DEFAULT ''"))
        if "auth_mode" not in existing:
            connection.execute(text(
                "ALTER TABLE jumpserver_instances "
                "ADD COLUMN auth_mode VARCHAR NOT NULL DEFAULT 'access_key'"
            ))


def _ensure_audit_columns() -> None:
    inspector = inspect(engine)
    if "audit_logs" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("audit_logs")}
    with engine.begin() as connection:
        if "previous_hash" not in existing:
            connection.execute(text("ALTER TABLE audit_logs ADD COLUMN previous_hash VARCHAR NOT NULL DEFAULT ''"))
        if "entry_hash" not in existing:
            connection.execute(text("ALTER TABLE audit_logs ADD COLUMN entry_hash VARCHAR NOT NULL DEFAULT ''"))


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session
