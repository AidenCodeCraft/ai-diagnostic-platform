"""用户侧知识候选 API：从自己的收藏 / 诊断任务 / 回答提交候选、查看自己的候选。

- 全部接口显式 ``Depends(require_auth)``：归属只来自 JWT 的 user_id。
- 候选初始 pending，不代表已入库或可检索；只有管理员审核通过后才生成知识文档。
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

router = APIRouter(prefix="/workspace/knowledge-candidates", tags=["knowledge-candidates"])


def _http(exc: CandidateError, db: Session) -> HTTPException:
    try:
        db.rollback()
    except Exception:  # noqa: BLE001
        pass
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("", status_code=201)
def submit_knowledge_candidate(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """从自己拥有的来源提交知识候选（服务端校验归属并复制正文快照）。"""
    try:
        return KnowledgeCandidateService(db).submit(user_id, body)
    except CandidateError as exc:
        raise _http(exc, db) from exc


@router.get("/mine")
def list_my_knowledge_candidates(
    status: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """当前用户提交的知识候选（分页，含审核状态与知识文档/索引状态）。"""
    try:
        return KnowledgeCandidateService(db).list_mine(
            user_id, status=status, page=page, page_size=page_size,
        )
    except CandidateError as exc:
        raise _http(exc, db) from exc
