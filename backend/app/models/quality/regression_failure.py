"""黄金集回归失败样本及人工归因（失败归因工作台）。"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint

from app.database.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RegressionFailureCase(Base):
    __tablename__ = "regression_failure_cases"
    __table_args__ = (
        UniqueConstraint("run_id", "sample_id", "stage", name="uq_regression_failure_case"),
    )

    id = Column(Integer, primary_key=True)
    # RegressionRun.run_id（业务开放字段），非自增主键；跨版本可追溯。
    run_id = Column(String(128), nullable=False, index=True)
    sample_id = Column(Integer, nullable=True, index=True)
    stage = Column(String(32), nullable=False, default="unknown")
    question = Column(Text, nullable=True)
    expected = Column(Text, nullable=True)
    actual = Column(Text, nullable=True)
    trace_id = Column(Integer, ForeignKey("retrieval_traces.id"), nullable=True)
    model = Column(String(120), nullable=True)
    provider = Column(String(64), nullable=True)
    pipeline_version = Column(String(64), nullable=True)
    kb_version = Column(String(128), nullable=True)
    prompt_version = Column(String(64), nullable=True)
    hit_knowledge = Column(JSON, nullable=True)
    cause_code = Column(String(32), nullable=True, index=True)
    cause_note = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="open", index=True)
    assigned_to = Column(Integer, ForeignKey("users.id"), nullable=True)
    rerun_run_id = Column(String(128), nullable=True, index=True)
    created_by = Column(Integer, nullable=True)
    updated_by = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
