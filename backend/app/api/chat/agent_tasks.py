"""Agent task query API."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database import session as session_module
from app.models import User
from app.services import AgentTaskService


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(
    prefix="/agents/tasks",
    tags=["agent-tasks"],
    dependencies=[Depends(get_current_user)],
)


@router.get("")
def list_tasks(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """List agent tasks with optional filtering and pagination."""
    owner_id = None if current_user.role in {"admin", "developer"} else current_user.id
    return AgentTaskService(db).list_tasks(
        page=page, page_size=page_size, status=status, owner_id=owner_id,
    )


@router.get("/{task_id}")
def get_task(
    task_id: str,
    db: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get a single agent task by task_id."""
    try:
        owner_id = None if current_user.role in {"admin", "developer"} else current_user.id
        return AgentTaskService(db).get_task(task_id, owner_id=owner_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{task_id}", status_code=204)
def delete_task(
    task_id: str,
    db: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
):
    """Delete an agent task record."""
    try:
        owner_id = None if current_user.role in {"admin", "developer"} else current_user.id
        AgentTaskService(db).delete_task(task_id, owner_id=owner_id)
        return Response(status_code=204)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
