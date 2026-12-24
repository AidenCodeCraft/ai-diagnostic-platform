"""用户工作区 API：个人收藏、诊断任务、结论卡、快捷动作与证据抽屉。

所有接口的 user_id 只来自 JWT（require_auth），请求体/查询参数不能指定归属；
跨用户访问统一按 404 处理，不泄露资源是否存在。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_auth
from app.services.chat.workspace_service import (
    WorkspaceError,
    WorkspaceService,
    _parse_bool_param,
    _parse_int_param,
)

router = APIRouter(prefix="/workspace", tags=["user-workspace"])


def _http(exc: WorkspaceError, db: Session) -> HTTPException:
    # 校验失败时服务层可能已开启事务；回滚不会影响已提交的其他数据。
    try:
        db.rollback()
    except Exception:
        pass
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


# ---------------------------------------------------------------------------
# A. 个人收藏
# ---------------------------------------------------------------------------


@router.get("/favorites")
def list_favorites(
    q: Optional[str] = Query(default=None),
    device_model: Optional[str] = Query(default=None),
    fault_code: Optional[str] = Query(default=None),
    limit: Optional[str] = Query(default=None),
    offset: Optional[str] = Query(default=None),
    page: Optional[str] = Query(default=None),
    page_size: Optional[str] = Query(default=None),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        limit_n = _parse_int_param(limit, "limit", 50, minimum=1, maximum=1000)
        offset_n = _parse_int_param(offset, "offset", 0, minimum=0)
        page_raw = (page or "").strip() or None
        page_size_raw = (page_size or "").strip() or None
        page_n = (
            _parse_int_param(page_raw, "page", 1, minimum=1)
            if page_raw is not None else None
        )
        page_size_n = (
            _parse_int_param(page_size_raw, "page_size", 50, minimum=1, maximum=100)
            if page_size_raw is not None else None
        )
        return WorkspaceService(db).list_favorites(
            user_id,
            q=q,
            device_model=device_model,
            fault_code=fault_code,
            limit=limit_n,
            offset=offset_n,
            page=page_n,
            page_size=page_size_n,
        )
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.post("/favorites", status_code=201)
def create_favorite(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).create_favorite(user_id, body)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.get("/favorites/{favorite_id}")
def get_favorite(
    favorite_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).get_favorite(favorite_id, user_id)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.get("/favorites/{favorite_id}/citation")
def get_favorite_citation(
    favorite_id: int,
    version: Optional[str] = Query(default=None),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    """引用收藏：默认引用收藏时的快照；version=latest 时引用原消息当前最新版本。"""

    try:
        return WorkspaceService(db).get_favorite_citation(
            favorite_id, user_id, version=version
        )
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.patch("/favorites/{favorite_id}")
def update_favorite(
    favorite_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).update_favorite(favorite_id, user_id, body)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.delete("/favorites/{favorite_id}", status_code=204)
def delete_favorite(
    favorite_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        WorkspaceService(db).delete_favorite(favorite_id, user_id)
        return Response(status_code=204)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


# ---------------------------------------------------------------------------
# B. 诊断任务中心
# ---------------------------------------------------------------------------


@router.get("/tasks")
def list_tasks(
    status: Optional[str] = Query(default=None),
    unread: Optional[str] = Query(default=None),
    limit: Optional[str] = Query(default=None),
    offset: Optional[str] = Query(default=None),
    page: Optional[str] = Query(default=None),
    page_size: Optional[str] = Query(default=None),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        unread_bool = _parse_bool_param(unread, "unread")
        limit_n = _parse_int_param(limit, "limit", 100, minimum=1, maximum=1000)
        offset_n = _parse_int_param(offset, "offset", 0, minimum=0)
        page_raw = (page or "").strip() or None
        page_size_raw = (page_size or "").strip() or None
        page_n = (
            _parse_int_param(page_raw, "page", 1, minimum=1)
            if page_raw is not None else None
        )
        page_size_n = (
            _parse_int_param(page_size_raw, "page_size", 100, minimum=1, maximum=100)
            if page_size_raw is not None else None
        )
        return WorkspaceService(db).list_tasks(
            user_id,
            status=status,
            unread=unread_bool,
            limit=limit_n,
            offset=offset_n,
            page=page_n,
            page_size=page_size_n,
        )
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.post("/tasks", status_code=201)
def create_task(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).create_task(user_id, body)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.get("/tasks/{task_id}")
def get_task(
    task_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).get_task(task_id, user_id)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.patch("/tasks/{task_id}")
def update_task(
    task_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).update_task(task_id, user_id, body)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.post("/tasks/{task_id}/retry")
def retry_task(
    task_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).retry_task(task_id, user_id)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.post("/tasks/{task_id}/cancel")
def cancel_task(
    task_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).cancel_task(task_id, user_id)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(
    task_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        WorkspaceService(db).delete_task(task_id, user_id)
        return Response(status_code=204)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


# ---------------------------------------------------------------------------
# C. 长回答结论卡
# ---------------------------------------------------------------------------


@router.get("/sessions/{session_id}/messages/{message_id}/conclusion")
def get_conclusion(
    session_id: int,
    message_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).get_conclusion(session_id, message_id, user_id)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


@router.post("/sessions/{session_id}/messages/{message_id}/conclusion")
def regenerate_conclusion(
    session_id: int,
    message_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).regenerate_conclusion(session_id, message_id, user_id)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


# ---------------------------------------------------------------------------
# D. 回答后快捷动作（只读，返回待前端确认的草稿）
# ---------------------------------------------------------------------------


@router.post("/sessions/{session_id}/messages/{message_id}/actions")
def quick_action(
    session_id: int,
    message_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).quick_action(
            session_id,
            message_id,
            user_id,
            action=body.get("action"),
            question=body.get("question"),
        )
    except WorkspaceError as exc:
        raise _http(exc, db) from exc


# ---------------------------------------------------------------------------
# E. 证据抽屉
# ---------------------------------------------------------------------------


@router.get("/sessions/{session_id}/messages/{message_id}/evidence")
def get_evidence(
    session_id: int,
    message_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    try:
        return WorkspaceService(db).get_evidence(session_id, message_id, user_id)
    except WorkspaceError as exc:
        raise _http(exc, db) from exc
