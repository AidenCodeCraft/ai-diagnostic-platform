"""知识库运营洞察与批量操作 API。

- 读取（GET /admin/knowledge/ops）：``require_module_access("ops")``。该接口是后台
  运营洞察（聚合负反馈、跨平台零命中问题原文），不是面向所有登录用户的知识库
  原文读取接口，因此按 ``ops.read`` 细粒度权限保护（admin / developer 默认通过，
  普通账号需单独加授）。
- 批量写（POST /admin/knowledge/batch）：``require_admin_user``（仅 admin / developer），
  写入 AdminAuditLog（action="knowledge.batch_ops"）。

路由由 ``app/api/router.py`` 统一注册，本模块不直接修改汇总路由。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_admin_user, require_module_access
from app.models import User
from app.services.knowledge.knowledge_ops_service import KnowledgeOpsService

router = APIRouter(prefix="/admin/knowledge", tags=["admin-knowledge-ops"])


class KnowledgeBatchBody(BaseModel):
    ids: List[int]
    action: str
    category: Optional[str] = None


@router.get("/ops")
def get_knowledge_ops(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    q: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    sort: str = Query("updated_desc"),
    parent_id: Optional[int] = Query(None, ge=0),
    days: int = Query(30, ge=0, le=365),
    _auth: int = Depends(require_module_access("ops")),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """知识库运营列表。

    - 默认返回 active + archived 全部状态（含 doc_type='folder' 文件夹，指标计 0）；
      ``status`` 传值时精确过滤。
    - ``sort`` 白名单：updated_desc/updated_asc/cited_desc/cited_asc/
      negative_desc/negative_asc/title_asc。
    - ``parent_id`` 精确过滤直接子文档（0 表示根级 parent_id IS NULL）。
    - ``days`` 控制零命中问题窗口（默认 30，0=全量，上限 365）。
    - ``summary`` 为全量文档摘要；``items/total`` 是过滤+排序+分页后的结果。
    """

    try:
        return KnowledgeOpsService(db).list_ops(
            page=page,
            page_size=page_size,
            q=q,
            category=category,
            status=status,
            sort=sort,
            parent_id=parent_id,
            days=days,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/batch")
def batch_knowledge_ops(
    body: KnowledgeBatchBody,
    request: Request,
    operator: User = Depends(require_admin_user),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """批量置顶/取消置顶/归档/启用/改分类/标记验证。

    body: ``{"ids": [int], "action": "pin"|"unpin"|"archive"|"activate"|
    "set_category"|"verify", "category": str?}``。
    不存在的 id 计入 ``skipped``；响应 ``items`` 为
    ``[{id,status,is_pinned,category}]``。
    """

    try:
        return KnowledgeOpsService(db).batch(
            ids=body.ids,
            action=body.action,
            category=body.category,
            operator=operator,
            request=request,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


__all__ = ["router", "KnowledgeBatchBody"]
