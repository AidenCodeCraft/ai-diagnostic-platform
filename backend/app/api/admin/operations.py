"""运营闭环看板 API。

读取权限与现有 ``/admin/stats`` 接口一致：``require_module_access("ops")``
（GET 按 ``ops.read`` 判权；admin / developer 默认通过，普通账号需单独授权）。
路由前缀 ``/admin/operations``，由 ``app/api/router.py`` 统一注册。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_module_access
from app.services.system.operations_service import OperationsService

router = APIRouter(prefix="/admin/operations", tags=["admin-operations"])


@router.get("/overview")
def get_operations_overview(
    days: int = Query(7, ge=0, le=365),
    model: Optional[str] = Query(None),
    _auth: int = Depends(require_module_access("ops")),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """运营闭环看板总览。

    - ``days``：UTC 自然日窗口 1..365；``0`` 表示全量。
    - ``model``：可选，精确（忽略大小写）过滤会话/回答/反馈/轨迹/Token 与模型列表；
      知识库存量与黄金集为全局口径。默认已排除 Mock 演示数据。
    """

    return OperationsService(db).overview(days=days, model=model)


@router.get("/models")
def get_operations_models(
    days: int = Query(30, ge=0, le=365),
    model: Optional[str] = Query(None),
    _auth: int = Depends(require_module_access("ops")),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """正式模型活动列表（可选辅助接口）。"""

    return OperationsService(db).models(days=days, model=model)
