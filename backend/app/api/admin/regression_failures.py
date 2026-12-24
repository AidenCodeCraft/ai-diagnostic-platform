"""Admin 黄金集回归失败归因工作台 API（PM-N3）。

路由前缀 ``/admin/regression-failures``（完整路径 /api/v1/admin/regression-failures）。
全部端点要求 admin/developer 后台权限。业务逻辑全部在
``app.services.quality.regression_failure_service.RegressionFailureService``。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_admin_user
from app.models import User
from app.services.quality.regression_failure_service import (
    CAUSE_CODES,
    CAUSE_LABELS,
    CASE_STATUSES,
    STATUS_LABELS,
    FailureCaseError,
    RegressionFailureService,
)

router = APIRouter(prefix="/admin/regression-failures", tags=["regression-failures"])


def _handle(exc: FailureCaseError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("")
@router.get("/", include_in_schema=False)
def list_failure_cases(
    run_id: Optional[str] = Query(default=None, description="回归 run_id 过滤"),
    status: Optional[str] = Query(default=None, description="open/triaged/fixed/ignored"),
    cause_code: Optional[str] = Query(default=None, description="归因枚举过滤"),
    stage: Optional[str] = Query(default=None, description="retrieval/generation/unknown"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """列表；首次访问会自动从 RegressionRun.failure_detail 幂等回填 case。"""
    try:
        return RegressionFailureService(db).list(
            run_id=run_id, status=status, cause_code=cause_code, stage=stage,
            page=page, page_size=page_size,
        )
    except FailureCaseError as exc:
        raise _handle(exc) from exc


@router.get("/options")
def get_failure_options(
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """归因标签与状态枚举（前端下拉共用）。"""
    return {
        "cause_codes": [
            {"code": code, "label": CAUSE_LABELS.get(code, code)} for code in CAUSE_CODES
        ],
        "statuses": [
            {"code": code, "label": STATUS_LABELS.get(code, code)} for code in CASE_STATUSES
        ],
    }


@router.post("/rerun")
def rerun_failure_cases(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),
) -> Dict[str, Any]:
    """同步重跑选中的失败样本并回写结果。

    仅针对所选 case 关联的去重样本执行 ``DiagnosticChatAgent(mock)`` 的
    ``replay_mode="deterministic_conclusion_branch"`` 重放（规则分析 + 检索 +
    conclusion 分支），不生成 LLM 长回答。返回 ``executed=true``、最终
    ``status``（passed/failed）、新 RegressionRun 及回写后的 cases；单样本错误
    记录在 results/samples 的 error 中，不会伪造通过。
    """
    try:
        return RegressionFailureService(db).request_rerun(body.get("ids"), operator_id=user.id)
    except FailureCaseError as exc:
        raise _handle(exc) from exc


@router.get("/{case_id}")
def get_failure_case(
    case_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """详情：case + 原始样本 + RetrievalTrace + session.model + 回归 run。"""
    try:
        return RegressionFailureService(db).get(case_id)
    except FailureCaseError as exc:
        raise _handle(exc) from exc


@router.patch("/{case_id}")
def update_failure_case(
    case_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),
) -> Dict[str, Any]:
    """人工归因：{cause_code?, note?, assigned_to?, status?}。"""
    try:
        return RegressionFailureService(db).update(case_id, body, operator_id=user.id)
    except FailureCaseError as exc:
        raise _handle(exc) from exc
