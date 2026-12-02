"""Admin token usage API — 账号维度 token 消耗与消耗位置分布。

只读接口，供后台管理「运行监控」的 Token 统计模块使用。
数据来自 `token_usage` 表（由 ChatService 在每次 LLM 调用后记账）。
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import session as session_module
from app.services.system.token_usage_service import TokenUsageService


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(prefix="/admin/token-usage", tags=["admin"])


@router.get("/summary", response_model=None)
def usage_summary(
    window_hours: int = Query(default=24, ge=0, le=8760),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """按时间窗统计 token 消耗。

    window_hours=0 表示「全部时间」（不限时间窗），与运行监控的时间选择器一致。
    """
    return TokenUsageService(db).summary(window_hours=window_hours)
