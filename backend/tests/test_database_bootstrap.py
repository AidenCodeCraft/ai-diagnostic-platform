import pytest
import sqlalchemy as sa

from app.database import session as db_session
from app.database.base import Base
from scripts import db_bootstrap


def _patch_engine(monkeypatch, target_engine):
    monkeypatch.setattr(db_session, "engine", target_engine)
    monkeypatch.setattr(db_bootstrap, "engine", target_engine)


def test_bootstrap_creates_exact_orm_schema_and_is_idempotent(tmp_path, monkeypatch):
    target_engine = sa.create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    _patch_engine(monkeypatch, target_engine)

    db_bootstrap.prepare_database()
    db_bootstrap.prepare_database()

    inspector = sa.inspect(target_engine)
    actual_tables = set(inspector.get_table_names())
    assert actual_tables == set(Base.metadata.tables)
    assert "alembic_version" not in actual_tables
    assert "_schema_bootstrap" not in actual_tables
    for name, table in Base.metadata.tables.items():
        actual_columns = {column["name"] for column in inspector.get_columns(name)}
        assert actual_columns == {column.name for column in table.columns}


def test_bootstrap_rejects_stale_table_instead_of_silently_running(tmp_path, monkeypatch):
    target_engine = sa.create_engine(f"sqlite:///{tmp_path / 'stale.db'}")
    with target_engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
    _patch_engine(monkeypatch, target_engine)

    with pytest.raises(RuntimeError, match=r"Database schema does not match ORM metadata.*users\."):
        db_bootstrap.prepare_database()
