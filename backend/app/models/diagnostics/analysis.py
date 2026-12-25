from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, ForeignKey, Index, Integer, String, Text

from app.database.base import Base


ANALYSIS_STATUS_TRANSITIONS = {
    "pending": {"running", "cancelled"},
    "running": {"completed", "failed", "cancelled"},
    "completed": {"running"},
    "failed": {"running"},
    "cancelled": {"pending"},
}


class Analysis(Base):
    __tablename__ = "analyses"

    id = Column(Integer, primary_key=True)
    log_id = Column(Integer, ForeignKey("logs.id"), nullable=False)
    status = Column(String(50), default="pending")
    result = Column(Text)
    confidence = Column(Float)
    summary = Column(Text)
    root_cause = Column(Text)
    next_steps = Column(Text)
    model = Column(String(100))
    error_message = Column(Text, nullable=True)
    # 后台尝试令牌：超时/重试/恢复会更换或清除，旧线程不得回写新状态
    run_token = Column(String(64), nullable=True)
    # 保留原始问题，重试时继续按同一问题进行诊断
    user_query = Column(Text, nullable=True)
    # 任务归属用户：列表/结果/重试/幂等键均按该用户隔离
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    # 客户端幂等键：同一次「上传→分析」重试时复用，避免创建重复任务
    request_id = Column(String(64), nullable=True, index=True)
    __table_args__ = (
        Index("uq_analyses_owner_request", "owner_id", "request_id", unique=True),
    )
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def can_transition_to(self, target_status: str) -> bool:
        allowed = ANALYSIS_STATUS_TRANSITIONS.get(self.status, set())  # type: ignore[arg-type]
        return target_status in allowed
