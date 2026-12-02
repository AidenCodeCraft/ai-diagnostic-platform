"""用户对回答的反馈记录（有帮助 / 无帮助反馈）。

设计要点：
- 一张表承载两类数据，质量统计才能在同一口径下做趋势对比：
  `kind='helpful'` 是用户点了「有帮助」；`kind='not_helpful'` 是点了
  「无帮助」并提交了反馈内容（类型 + 可选文本）。
- 反馈类型用 `type_code` 存储、`type_label` 留快照：枚举后续新增或改名
  都不会让历史数据变成无法解释的孤儿值。
- 「无帮助」反馈进入内容审核队列（`status='pending'`），审核通过时记录
  用户所选的知识库路径（`knowledge_parent_id` / `knowledge_path_label`）。
- 提问与回答内容在提交时快照一份：会话被软删除或消息被编辑重发后，
  审核页与统计页仍然拿得到当时的上下文。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text

from app.database.base import Base

# 反馈类别
KIND_HELPFUL = "helpful"
KIND_NOT_HELPFUL = "not_helpful"

# 内容审核状态（仅「无帮助」反馈流转）
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
FEEDBACK_STATUSES = (STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED)

STATUS_LABELS: Dict[str, str] = {
    STATUS_PENDING: "待审核",
    STATUS_APPROVED: "已通过",
    STATUS_REJECTED: "已驳回",
}

# 反馈类型注册表 —— 新增类型只需在这里追加一行（前端从接口拉取，无需改前端）
FEEDBACK_TYPES: List[Dict[str, Any]] = [
    {"code": "not_helpful", "label": "没有帮助", "order": 10, "enabled": True},
    {"code": "device_type_wrong", "label": "设备类型错误", "order": 20, "enabled": True},
    {"code": "keyword_wrong", "label": "关键字错误", "order": 30, "enabled": True},
    {"code": "analysis_wrong", "label": "分析错误", "order": 40, "enabled": True},
    {"code": "other", "label": "其他", "order": 50, "enabled": True},
]

# 兜底类型：提交了未注册的 code 时归入「其他」，不让脏数据打断写入
FALLBACK_TYPE_CODE = "other"
FALLBACK_TYPE_LABEL = "其他"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def feedback_types() -> List[Dict[str, Any]]:
    """返回启用中的反馈类型（按 order 升序，供前后端共用）。"""
    items = [dict(t) for t in FEEDBACK_TYPES if t.get("enabled", True)]
    return sorted(items, key=lambda t: int(t.get("order") or 0))


def feedback_type_codes() -> List[str]:
    return [str(t["code"]) for t in feedback_types()]


def feedback_type_label(code: Optional[str]) -> str:
    """code → 展示名；未知 code 回退为「其他」。"""
    for item in FEEDBACK_TYPES:
        if item["code"] == code:
            return str(item["label"])
    return FALLBACK_TYPE_LABEL


def normalize_feedback_type(code: Optional[str]) -> str:
    """把外部传入的类型归一为已注册的 code（未知值落「其他」）。"""
    if code in feedback_type_codes():
        return str(code)
    return FALLBACK_TYPE_CODE


class AnswerFeedback(Base):
    __tablename__ = "answer_feedbacks"

    id = Column(Integer, primary_key=True)
    session_id = Column(
        Integer, ForeignKey("chat_sessions.id"), nullable=True, index=True
    )
    message_id = Column(Integer, ForeignKey("chat_messages.id"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    # helpful / not_helpful
    kind = Column(String(20), nullable=False, default=KIND_NOT_HELPFUL, index=True)

    # 反馈类型（仅 not_helpful 有值）：code 用于聚合，label 留历史快照
    type_code = Column(String(40), nullable=True, index=True)
    type_label = Column(String(50), nullable=True)

    # 用户填写的说明文本（非必填）
    content = Column(Text, nullable=True)

    # 上下文快照：审核与统计都靠它，不依赖会话是否还在
    question = Column(Text, nullable=True)
    answer_excerpt = Column(Text, nullable=True)

    # 审核状态（helpful 恒为 approved，不进入审核队列）
    status = Column(String(20), nullable=False, default=STATUS_PENDING, index=True)
    reject_reason = Column(Text, nullable=True)

    # 审核通过时选择的知识库路径，以及最终落库生成的知识条目
    knowledge_parent_id = Column(Integer, nullable=True)
    knowledge_path_label = Column(String(500), nullable=True)
    knowledge_doc_id = Column(Integer, nullable=True)

    reviewed_by = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=_utcnow, index=True)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


__all__ = [
    "AnswerFeedback",
    "FEEDBACK_TYPES",
    "FEEDBACK_STATUSES",
    "STATUS_LABELS",
    "KIND_HELPFUL",
    "KIND_NOT_HELPFUL",
    "STATUS_PENDING",
    "STATUS_APPROVED",
    "STATUS_REJECTED",
    "FALLBACK_TYPE_CODE",
    "FALLBACK_TYPE_LABEL",
    "feedback_types",
    "feedback_type_codes",
    "feedback_type_label",
    "normalize_feedback_type",
]
