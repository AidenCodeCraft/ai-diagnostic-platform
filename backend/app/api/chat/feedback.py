"""用户侧回答反馈 API —— 类型注册表 + 提交反馈。

对话界面里：

- 点「有帮助」→ `POST /feedbacks` {kind: "helpful"}，直接计入质量统计。
- 点「无帮助」→ 弹框选类型（可选填文本）→ `POST /feedbacks`
  {kind: "not_helpful", type_code, content}，写入用户反馈列表。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_auth
from app.core.logging_config import get_logger
from app.models.chat.feedback import KIND_HELPFUL, KIND_NOT_HELPFUL
from app.services.chat.feedback_service import FeedbackService

logger = get_logger(__name__)

router = APIRouter(prefix="/feedbacks", tags=["feedbacks"])

# PostgreSQL INTEGER 的上限；超出必然被数据库拒绝（NumericValueOutOfRange）
_INT32_MAX = 2_147_483_647


@router.get("/types")
def list_feedback_types() -> Dict[str, Any]:
    """反馈类型枚举（可扩展：后端注册表新增类型后前端自动带上）。"""
    return {"items": FeedbackService.types()}


@router.post("")
def submit_feedback(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    """提交回答反馈。

    body:
      - kind: "helpful" | "not_helpful"（缺省按 not_helpful）
      - session_id / message_id: 关联的会话与消息
      - type_code: 反馈类型 code（not_helpful 时使用，未知 code 归「其他」）
      - content: 用户填写的说明（非必填）
    """
    kind = str(body.get("kind") or KIND_NOT_HELPFUL).strip()
    if kind not in (KIND_HELPFUL, KIND_NOT_HELPFUL):
        raise HTTPException(
            status_code=400,
            detail="kind 必须为 helpful / not_helpful",
        )

    session_id = body.get("session_id")
    message_id = body.get("message_id")
    try:
        session_id = int(session_id) if session_id is not None else None
        message_id = int(message_id) if message_id is not None else None
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail="session_id / message_id 必须为整数",
        ) from exc

    # message_id 必须是数据库里的消息主键（PostgreSQL INTEGER，32 位）。
    # 前端早期会把 `Date.now()` 生成的毫秒时间戳当 id 传上来（13 位），
    # 直接 INSERT 会触发 `NumericValueOutOfRange` 变成 500；这里统一兜成
    # 「未关联消息」，让反馈照常入库，由服务层再挡一次（双保险）。
    if message_id is not None and not (0 < message_id <= _INT32_MAX):
        logger.warning(
            "feedback: message_id out of int32 range, ignored (message_id=%s)", message_id,
        )
        message_id = None

    return FeedbackService(db).submit(
        user_id=user_id,
        session_id=session_id,
        message_id=message_id,
        kind=kind,
        type_code=body.get("type_code"),
        content=body.get("content"),
    )
