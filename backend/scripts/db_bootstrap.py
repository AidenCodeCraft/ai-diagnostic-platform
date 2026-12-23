"""Prepare and verify the database schema before the API process starts.

Pre-launch policy: ``app.models`` + SQLAlchemy ``Base.metadata`` is the single
source of truth. There are no historical migration files. ``create_all``
creates missing tables on a new database; it intentionally does not alter
existing tables, so a stale development database fails loudly instead of
running with missing columns. Recreate the development database after changing
a model until the project ships its first released schema.
"""

import sys

from sqlalchemy import inspect, text

import app.models  # noqa: F401 - register every mapper before reading metadata
from app.database.base import Base
from app.database.session import engine, init_db

_LOCK_ID = 72416328


def _schema_gaps(bind) -> list[str]:
    """Compare required tables and columns in ORM metadata with the database."""
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    gaps: list[str] = []
    for name, table in Base.metadata.tables.items():
        if name not in tables:
            gaps.append(f"missing table {name}")
            continue
        existing = {column["name"] for column in inspector.get_columns(name)}
        gaps.extend(
            f"missing column {name}.{column.name}"
            for column in table.columns
            if column.name not in existing
        )
    return gaps


def prepare_database() -> None:
    """Create all tables from ORM metadata and reject a stale schema."""
    init_db()
    with engine.connect() as conn:
        gaps = _schema_gaps(conn)
    if gaps:
        detail = "; ".join(gaps[:10])
        remainder = len(gaps) - 10
        if remainder > 0:
            detail += f"; ... and {remainder} more"
        raise RuntimeError(
            "Database schema does not match ORM metadata: "
            f"{detail}. Recreate the pre-launch development database after "
            "changing models (Alembic migrations are intentionally not used)."
        )


def main() -> int:
    if engine.dialect.name == "postgresql":
        with engine.connect() as lock_conn:
            lock_conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": _LOCK_ID})
            lock_conn.commit()
            try:
                prepare_database()
            finally:
                lock_conn.execute(
                    text("SELECT pg_advisory_unlock(:id)"), {"id": _LOCK_ID}
                )
                lock_conn.commit()
    else:
        prepare_database()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - startup must fail loudly
        print(f"Database bootstrap failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
