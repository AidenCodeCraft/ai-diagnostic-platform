"""用户侧回答反馈 API —— 类型注册表 + 提交反馈。

对话界面里：

- 点「有帮助」→ `POST /feedbacks` {kind: "helpful"}，直接计入质量统计。
- 点「无帮助」→ 弹框选类型（可选填文本）→ `POST /feedbacks`
  {kind: "not_helpful", type_code, content}，写入内容审核队列。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_auth
from app.models.chat.feedback import KIND_HELPFUL, KIND_NOT_HELPFUL
from app.services.chat.feedback_service import FeedbackService

router = APIRouter(prefix="/feedbacks", tags=["feedbacks"])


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

    return FeedbackService(db).submit(
        user_id=user_id,
        session_id=session_id,
        message_id=message_id,
        kind=kind,
        type_code=body.get("type_code"),
        content=body.get("content"),
    )
