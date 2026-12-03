"""Admin 用户反馈 API —— 对话界面「无帮助」提交的反馈审核。

列表只承载用户反馈（`AnswerFeedback` 中 `kind=not_helpful` 的记录），
自进化候选（AI 蒸馏生成的待审剧本）已按产品决策下线，不再进入本列表。

审核通过前必须先过「目标知识条目类型」的格式校验：`/check` 用于前端
选完路径即刻预检，`/approve` 与 `/batch` 在服务端再校验一次，不符合
直接拒绝通过并回传问题清单。

注意路由顺序：`/batch/{action}` 等静态前缀必须声明在 `/{item_id}` 之前，
否则 `POST /batch/approve` 会被 `/{item_id}/approve` 抢先匹配成
item_id="batch"。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import require_admin_user
from app.database import session as session_module
from app.models import User
from app.services.chat.feedback_service import (
    FeedbackService,
    ReviewConflict,
    ReviewNotFound,
)


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(prefix="/admin/feedbacks", tags=["admin"])


# ----------------------------------------------------------------------
# 静态路径（必须在 /{item_id} 之前注册）
# ----------------------------------------------------------------------


@router.get("")
def list_review_items(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: Optional[str] = Query(default=None),
    type_code: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """用户反馈列表：按提交时间倒序分页。"""
    return FeedbackService(db).list_review_items(
        page=page,
        page_size=page_size,
        status=status,
        type_code=type_code,
        keyword=keyword,
    )


@router.get("/types")
def list_feedback_types() -> Dict[str, Any]:
    """反馈类型枚举（审核页的筛选与编辑下拉共用）。"""
    return {"items": FeedbackService.types()}


@router.get("/knowledge-paths")
def knowledge_paths(db: Session = Depends(get_db_session)) -> Dict[str, Any]:
    """知识库文件夹层级树，供「通过」时的路径选择器使用。"""
    return {"tree": FeedbackService(db).knowledge_paths()}


@router.get("/stats")
def feedback_stats(
    days: int = Query(default=30, ge=0, le=365),
    recent_page: int = Query(default=1, ge=1),
    recent_page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """质量统计：有帮助 / 无帮助的汇总、趋势、类型分布与分页的最近反馈。

    `days` 同时决定趋势粒度：0 = 全部（按月，最近 12 个月）、1 = 当天（按小时，
    固定 00:00~23:00 共 24 格）、3/7/30 = 按天。
    """
    return FeedbackService(db).stats(
        days=days,
        recent_page=recent_page,
        recent_page_size=recent_page_size,
    )


@router.post("/batch/{action}")
def batch_review(
    action: str,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_admin_user),
) -> Dict[str, Any]:
    """批量通过 / 驳回。

    body: { "ids": ["fb-1", "fb-2"], "parent_id": 3, "doc_type": "case",
            "path_label": "设备诊断 / USB", "reason": "..." }
    """
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action 必须为 approve / reject")
    ids: List[Any] = body.get("ids") or []
    item_ids = [str(i) for i in ids if str(i).strip()]
    if not item_ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    return FeedbackService(db).batch(
        action,
        item_ids,
        parent_id=body.get("parent_id"),
        doc_type=body.get("doc_type"),
        reason=body.get("reason"),
        reviewer_id=operator.id,
        path_label=body.get("path_label"),
    )


# ----------------------------------------------------------------------
# 单项操作
# ----------------------------------------------------------------------


@router.get("/{item_id}")
def get_review_item(
    item_id: str,
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return FeedbackService(db).get_item(item_id)
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="审核项不存在") from exc


@router.put("/{item_id}")
def update_review_item(
    item_id: str,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """编辑反馈内容（类型 / 用户提问 / 补充说明）。"""
    try:
        return FeedbackService(db).update_item(item_id, body or {})
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="审核项不存在") from exc


@router.post("/{item_id}/check")
def check_review_item(
    item_id: str,
    body: Optional[Dict[str, Any]] = None,
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """通过前预检：按目标路径的文件类型校验格式，不合规则不能通过。"""
    payload = body or {}
    try:
        return FeedbackService(db).check_approval(
            item_id,
            parent_id=payload.get("parent_id"),
            doc_type=payload.get("doc_type"),
        )
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="审核项不存在") from exc


@router.post("/{item_id}/approve")
def approve_review_item(
    item_id: str,
    body: Optional[Dict[str, Any]] = None,
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_admin_user),
) -> Dict[str, Any]:
    """审核通过：格式校验通过后写入所选知识库路径；不合规则拒绝。"""
    payload = body or {}
    try:
        result = FeedbackService(db).approve(
            item_id,
            parent_id=payload.get("parent_id"),
            doc_type=payload.get("doc_type"),
            reviewer_id=operator.id,
            path_label=payload.get("path_label"),
        )
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="审核项不存在") from exc
    except ReviewConflict as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not result.get("ok", True):
        # 格式不符：回传问题清单，前端据 errors 展示为什么不能通过
        raise HTTPException(status_code=422, detail=result)
    return result


@router.post("/{item_id}/reject")
def reject_review_item(
    item_id: str,
    body: Optional[Dict[str, Any]] = None,
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_admin_user),
) -> Dict[str, Any]:
    """驳回：反馈置为「已驳回」并记录原因，记录保留在列表中。"""
    payload = body or {}
    try:
        return FeedbackService(db).reject(
            item_id,
            reason=payload.get("reason"),
            reviewer_id=operator.id,
        )
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="审核项不存在") from exc
    except ReviewConflict as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
