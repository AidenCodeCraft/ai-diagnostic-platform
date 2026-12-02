"""Admin knowledge review API — 自进化候选审核队列。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import session as session_module
from app.services.knowledge.profile_service import KnowledgeProfileService
from app.services.quality import GoldenSampleError, GoldenSampleService


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(prefix="/admin/knowledge/profiles", tags=["admin"])


@router.get("/drafts")
def list_drafts(db: Session = Depends(get_db_session)) -> Dict[str, Any]:
    """列出待审核的自进化候选（draft）。"""
    return {"items": KnowledgeProfileService(db).list_drafts_with_docs()}


@router.post("/{profile_id}/approve")
def approve(profile_id: int, db: Session = Depends(get_db_session)) -> Dict[str, Any]:
    """审核通过：候选转为正式知识条目并进入检索。

    上线即改变检索语料，因此同步把「期望命中该文档」的黄金样本标记为待复核：
    否则知识库改对了、回归反而变红，且没人知道是样本过期。
    黄金集侧的失败只记录日志，绝不阻断知识上线（度量不能反过来卡内容）。
    """
    try:
        profile = KnowledgeProfileService(db).approve(profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        GoldenSampleService(db).flag_documents_changed(
            [profile.doc_id],
            reason=f"知识条目上线（profile #{profile.id}）",
            actor_name="system:knowledge_review",
        )
    except GoldenSampleError:  # pragma: no cover - 非致命
        pass

    return KnowledgeProfileService.to_dict(profile)


@router.post("/{profile_id}/reject")
def reject(
    profile_id: int,
    payload: Optional[Dict[str, Any]] = Body(default=None),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """审核驳回：把候选与草稿条目置为 archived（软删除留痕）。

    驳回不物理删除：审核队列需要继续展示「已驳回」的记录，且归档状态
    天然退出检索与自进化去重，同一问题后续可以再次生成新候选。
    """
    reason = None
    if isinstance(payload, dict):
        reason = payload.get("reason") or payload.get("reject_reason")
    try:
        profile = KnowledgeProfileService(db).reject(profile_id, reason=reason)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "status": profile.status, "reject_reason": profile.reject_reason}
