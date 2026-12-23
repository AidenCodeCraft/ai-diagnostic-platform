"""API Key management."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database import session as session_module
from app.models import User
from app.services import ApiKeyService


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(
    prefix="/api-keys",
    tags=["api-keys"],
    dependencies=[Depends(get_current_user)],
)


@router.post("", status_code=201)
def create_key(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
):
    user_id = body.get("user_id")
    name = body.get("name")
    if user_id is not None and user_id != current_user.id:
        raise HTTPException(status_code=403, detail="只能管理当前账号的 API Key")
    return ApiKeyService(db).create(current_user.id, name)


@router.get("")
def list_keys(
    user_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
):
    if user_id is not None and user_id != current_user.id:
        raise HTTPException(status_code=403, detail="只能查看当前账号的 API Key")
    return ApiKeyService(db).list(current_user.id)


@router.delete("/{key_id}", status_code=204)
def revoke_key(
    key_id: int,
    db: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
):
    try:
        ApiKeyService(db).revoke(key_id, user_id=current_user.id)
        return Response(status_code=204)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
