"""管理员知识候选审核 API：分页查看 pending/all，批准入库或驳回。

- 路由组挂载 ``require_module_access("quality")``（GET=read，POST=create；
  admin/developer 默认全通，普通账号需显式授权）。
- 审核接口显式 ``Depends(require_auth)`` 取审核人身份，不信任请求体。
- approve 才创建真实 KnowledgeDocument 并登记索引状态；reject 只改状态。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_auth
from app.services.knowledge.knowledge_candidate_service import (
    CandidateError,
    KnowledgeCandidateService,
)

router = APIRouter(prefix="/admin/knowledge-candidates", tags=["admin-knowledge-candidates"])


def _http(exc: CandidateError, db: Session) -> HTTPException:
    try:
        db.rollback()
    except Exception:  # noqa: BLE001
        pass
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get("")
def list_knowledge_candidates(
    status: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """知识候选审核列表（status 缺省返回全部；倒序分页）。"""
    try:
        return KnowledgeCandidateService(db).list_for_admin(
            status=status, page=page, page_size=page_size,
        )
    except CandidateError as exc:
        raise _http(exc, db) from exc


@router.post("/{candidate_id}/review")
def review_knowledge_candidate(
    candidate_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    reviewer_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """审核候选：body={decision: "approve"|"reject", note?}。"""
    payload = body if isinstance(body, dict) else {}
    try:
        return KnowledgeCandidateService(db).review(
            candidate_id,
            payload.get("decision"),
            note=payload.get("note"),
            reviewer_id=reviewer_id,
        )
    except CandidateError as exc:
        raise _http(exc, db) from exc
