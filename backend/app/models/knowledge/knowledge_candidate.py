"""知识候选（用户收藏 / 诊断任务 / 优秀回答 → 人工审核后入库）。

独立新表：不向既有表补列，由 ``Base.metadata.create_all()`` 创建。

- 提交时服务端按认证用户与真实来源校验归属并读取正文快照（``content``
  等列），不信任客户端正文；来源之后被编辑/删除不影响快照。
- 初始 ``pending``：**不**写入 ``knowledge_documents``，也不进入任何检索。
- 管理员 ``approve`` 时才在事务里创建真实 ``KnowledgeDocument`` 并登记
  ``knowledge_doc_id``；``reject`` 不创建文档。两者都留存审核人/时间/备注。
- ``pending_dedupe_key`` 仅在待审期间非空（唯一约束防并发重复提交），
  审核终态后清空以允许对同一来源再次提交。
"""

from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)

from app.database.base import Base

SOURCE_TYPE_FAVORITE = "favorite"
SOURCE_TYPE_TASK = "task"
SOURCE_TYPE_ANSWER = "answer"
CANDIDATE_SOURCE_TYPES = (
    SOURCE_TYPE_FAVORITE,
    SOURCE_TYPE_TASK,
    SOURCE_TYPE_ANSWER,
)

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
CANDIDATE_STATUSES = (STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED)
CANDIDATE_STATUS_LABELS = {
    STATUS_PENDING: "待审核",
    STATUS_APPROVED: "已通过",
    STATUS_REJECTED: "已驳回",
}


class KnowledgeCandidate(Base):
    __tablename__ = "knowledge_candidates"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    source_type = Column(String(20), nullable=False)
    source_id = Column(Integer, nullable=False)
    title = Column(String(200), nullable=False)
    content = Column(Text, nullable=False)
    question = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default=STATUS_PENDING, index=True)

    pending_dedupe_key = Column(String(255), nullable=True, unique=True)
    knowledge_doc_id = Column(
        Integer,
        ForeignKey("knowledge_documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    review_note = Column(Text, nullable=True)

    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
