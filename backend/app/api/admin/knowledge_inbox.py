"""管理员统一知识收件箱 API（只读聚合，不改变原有审核 / 入库逻辑）。

- 路由组挂载 ``require_module_access("quality")``：GET 需要 quality.read；
  admin / developer 默认通过，engineer / user 未显式授权时返回 403。
- 列表统一返回知识候选与人工审核的负向反馈；通过 / 驳回 / 索引重试仍调用
  各自现有接口，本模块不提供会复制业务规则的写入口。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db_session
from app.services.knowledge.knowledge_inbox_service import (
    KnowledgeInboxError,
    KnowledgeInboxService,
)

router = APIRouter(
    prefix="/admin/knowledge-inbox",
    tags=["admin-knowledge-inbox"],
)


@router.get("")
def list_knowledge_inbox(
    status: Optional[str] = Query(default=None),
    item_type: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """统一收件箱列表（created_at 倒序；全局 counts 不随筛选变化）。"""
    try:
        return KnowledgeInboxService(db).list_items(
            status=status,
            item_type=item_type,
            page=page,
            page_size=page_size,
        )
    except KnowledgeInboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

