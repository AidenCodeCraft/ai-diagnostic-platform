"""手机现场采集 → 电脑继续：一次性交接草稿。

仅新增 ``mobile_handoffs`` 表（项目以 ``Base.metadata.create_all`` 建表，不改已有表）。
草稿只保存标题、摘要/OCR 与已有材料 ID / 元数据引用，不复制原始图片或日志文件。
一次性领取码只保存 PBKDF2-HMAC-SHA256 哈希（随机盐），明文仅在创建响应中返回一次。
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)

from app.database.base import Base

# 交接单对外 id 的随机熵（token_urlsafe(18) → 24 个 URL 安全字符，144 bit）。
HANDOFF_ID_BYTES = 18


def utcnow_naive() -> datetime:
    """数据库统一存 naive UTC，避免 SQLite / PostgreSQL 的时区比较差异。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_handoff_id() -> str:
    return secrets.token_urlsafe(HANDOFF_ID_BYTES)


class MobileHandoff(Base):
    __tablename__ = "mobile_handoffs"

    # 高熵随机字符串主键（不可枚举），同时作为领取/撤销路径中的 id。
    id = Column(String(48), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    title = Column(String(200), nullable=False)
    input_type = Column(String(32), nullable=False, default="chat")
    device_model = Column(String(100), nullable=True)
    scene = Column(String(200), nullable=True)
    summary = Column(Text, nullable=True)
    ocr_text = Column(Text, nullable=True)

    # 材料只存引用 ID（对应 chat_images / logs / analyses 的 id）；不复制文件。
    image_ids = Column(JSON, nullable=False, default=list)
    log_ids = Column(JSON, nullable=False, default=list)
    analysis_ids = Column(JSON, nullable=False, default=list)
    metadata_json = Column(JSON, nullable=True)

    # 一次性领取码只存慢哈希；failed_attempts 用于限次防暴力。
    code_hash = Column(String(255), nullable=False)
    failed_attempts = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, nullable=False, default=utcnow_naive)
    updated_at = Column(
        DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive
    )
    expires_at = Column(DateTime, nullable=False)
    claimed_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index(
            "ix_mobile_handoffs_owner_receivable",
            "user_id",
            "claimed_at",
            "revoked_at",
            "expires_at",
        ),
    )


__all__ = ["MobileHandoff", "new_handoff_id", "utcnow_naive"]
