"""LLM token 消耗记账（谁、在哪个功能上、消耗了多少 token）。

设计要点：
- 一次 LLM 调用落一行，`scene` 记录「消耗位置」（对话 / 标题 / 摘要 / 分析 /
  检索增强 / 截图识别 ...），用于按功能维度做分布统计。
- `user_id` 记录账号归属，为空的记录表示系统后台任务（无法归属到具体账号）。
- `estimated=True` 表示服务商没有返回 usage，token 数由字符数估算——这类数据
  只能看趋势，不能当作账单依据。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String

from app.database.base import Base

# 消耗位置（scene）的展示名，前后端共用一套口径
SCENE_LABELS = {
    "chat": "对话问答（流式）",
    "chat_sync": "对话问答（非流式）",
    "title": "会话标题生成",
    "summary": "上下文摘要",
    "analysis": "日志诊断分析",
    "analysis_stream": "日志诊断分析（流式）",
    "rag": "检索增强问答",
    "function_calling": "工具调用 Agent",
    "supervisor": "多 Agent 调度",
    "proactive": "主动追问",
    "polish": "知识润色",
    "rerank": "检索重排",
    "distill": "知识蒸馏",
    "vision": "截图识别",
    "gate": "槽位闸门",
}

# 未知 scene 时回退展示为原始 key，避免统计口径被悄悄改写
SCENE_FALLBACK_LABEL = "其他"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TokenUsage(Base):
    __tablename__ = "token_usage"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    session_id = Column(Integer, ForeignKey("chat_sessions.id"), nullable=True, index=True)

    provider = Column(String(50), nullable=True)   # deepseek / openai / mock
    model = Column(String(120), nullable=True)
    scene = Column(String(40), nullable=False, default="chat", index=True)

    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    total_tokens = Column(Integer, nullable=False, default=0)
    cached_tokens = Column(Integer, nullable=True)  # 命中提示词缓存的输入 token

    estimated = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=_utcnow, index=True)


__all__ = ["TokenUsage", "SCENE_LABELS", "SCENE_FALLBACK_LABEL"]
