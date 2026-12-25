"""用户工作区：个人收藏、诊断任务已读回执、历史任务表与回答结论卡。

迁移约定：本模块只新增表（``user_favorites`` / ``diagnostic_tasks`` /
``task_read_receipts`` / ``message_insights``），由 ``Base.metadata.create_all``
自动创建。收藏中的 ``session_id`` / ``message_id`` 仅作引用快照，不声明外键：
原会话或消息被删除后，用户仍可保留收藏记录。

诊断任务中心的真值来源是 ``analyses`` 表（后端 Analysis 生命周期）。
``diagnostic_tasks`` 仅保留用于兼容历史数据，不再写入也不再作为任务状态来源；
``task_read_receipts`` 只记录“用户已读某条 Analysis”，不改动已有表结构。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from app.database.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UserFavorite(Base):
    """用户收藏的一条回答（保存当时的标题、问题、正文与摘要快照）。"""

    __tablename__ = "user_favorites"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # 仅作来源引用，不建外键：删除会话/消息不应破坏收藏。
    session_id = Column(Integer, nullable=True)
    message_id = Column(Integer, nullable=True)
    title = Column(String(200), nullable=False)
    question = Column(Text, nullable=True)
    content = Column(Text, nullable=False)
    excerpt = Column(Text, nullable=True)
    tags = Column(JSON, default=list)
    device_model = Column(String(100), nullable=True)
    fault_code = Column(String(100), nullable=True)
    note = Column(Text, nullable=True)
    # 收藏时的来源快照元信息（创建时从原消息派生；无关联消息或历史数据时为空）。
    source_model = Column(String(120), nullable=True)
    # 与 chat_messages.versions 的下标一致（0 起）；无 versions 的普通消息记为 0。
    source_version = Column(Integer, nullable=True)
    source_created_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)


class DiagnosticTask(Base):
    """历史任务表（已废弃写入）：仅兼容旧数据，任务中心不再读取此表。"""

    __tablename__ = "diagnostic_tasks"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # 仅作来源引用，不建外键。
    session_id = Column(Integer, nullable=True)
    message_id = Column(Integer, nullable=True)
    title = Column(String(200), nullable=False)
    kind = Column(String(32), default="chat", nullable=False)
    status = Column(String(20), default="queued", nullable=False)
    progress = Column(Integer, default=0, nullable=False)
    stage = Column(String(100), nullable=True)
    error_message = Column(Text, nullable=True)
    result_summary = Column(Text, nullable=True)
    is_read = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)


class TaskReadReceipt(Base):
    """任务中心已读回执：每个用户对每条真实 Analysis 至多一条记录。"""

    __tablename__ = "task_read_receipts"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # 指向 analyses.id；不声明外键，Analysis 删除时由服务层清理回执。
    analysis_id = Column(Integer, nullable=False, index=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "analysis_id", name="uq_task_read_receipts_user_analysis"),
    )


class MessageInsight(Base):
    """长回答结论卡缓存：一条助手消息至多一条结论。"""

    __tablename__ = "message_insights"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(Integer, nullable=False, index=True)
    message_id = Column(Integer, nullable=False, unique=True, index=True)
    conclusion = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)
