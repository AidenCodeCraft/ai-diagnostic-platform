"""回归门禁查询 API —— 让「上一次跑得怎么样」在后台可见，而不只在 CI 日志里。

写入口径（谁来记一条 run）由 `services/quality/regression_service.py` 统一，
路由层只做读取与手动触发，不重复判定逻辑。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db_session
from app.models import RegressionRun, User

router = APIRouter(prefix="/quality/regression-runs", tags=["quality"])


def _serialize(row: RegressionRun) -> Dict[str, Any]:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "commit_sha": row.commit_sha,
        "triggered_by": row.triggered_by,
        "golden_version": row.golden_version,
        "pipeline_version": row.pipeline_version,
        "kb_version": row.kb_version,
        "total_samples": row.total_samples,
        "passed": row.passed,
        "failed": row.failed,
        "metrics": row.metrics,
        "status": row.status,
        "failure_detail": row.failure_detail,
        "report_ref": row.report_ref,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
    }


@router.get("")
def list_runs(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    page: int = Query(default=1, ge=1),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    query = db.query(RegressionRun)
    if status:
        query = query.filter(RegressionRun.status == status)
    total = query.count()
    rows = (
        query.order_by(RegressionRun.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )
    return {"items": [_serialize(r) for r in rows], "total": total, "page": page, "page_size": limit}


@router.get("/gate")
def gate_summary(
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """门禁摘要：最近几次状态 + 连续失败数（CI 用它判断是否允许合入）。"""
    from app.services.quality.regression_service import DEFAULT_GATES, summarize_for_gate

    summary = summarize_for_gate(db)
    summary["gates"] = DEFAULT_GATES
    return summary


@router.get("/{run_id}")
def get_run(
    run_id: str,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    row = db.query(RegressionRun).filter(RegressionRun.run_id == run_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="回归记录不存在")
    return _serialize(row)
