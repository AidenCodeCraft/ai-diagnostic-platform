from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_auth
from app.database import session as session_module
from app.schemas import AnalysisResponse, AnalysisListResponse
from app.services import AnalysisTaskService
from app.services.knowledge import ModelConfigurationError


class BatchAnalysisRequest(BaseModel):
    log_ids: List[int] = Field(..., min_length=1, max_length=100)
    model: Optional[str] = None
    user_query: Optional[str] = Field(default=None, max_length=2000)


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(prefix="/analyses", tags=["analyses"])


# ------------------------------------------------------------------
# Create / Run
# ------------------------------------------------------------------


@router.post("", response_model=AnalysisResponse, status_code=201)
def create_analysis(
    log_id: int = Query(...),
    model: Optional[str] = Query(default=None),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Any:
    """Create a new analysis task."""
    try:
        return AnalysisTaskService(db).create_analysis(
            log_id, model=model, user_id=user_id,
        )
    except ModelConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/run", response_model=Dict[str, Any])
def run_analysis(
    log_id: int = Query(...),
    model: Optional[str] = Query(default=None),
    user_query: Optional[str] = Query(default=None, max_length=2000),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """Create and execute an analysis task for the given log.

    user_query: 用户的问题描述，用于引导 RAG 检索和 AI 分析方向。
    """
    try:
        return AnalysisTaskService(db).run_analysis(
            log_id=log_id, model=model, user_query=user_query, user_id=user_id,
        )
    except ModelConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=f"日志文件不存在: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"分析失败: {str(exc)[:200]}") from exc


@router.post("/async", response_model=Dict[str, Any])
def run_analysis_async(
    log_id: int = Query(...),
    model: Optional[str] = Query(default=None),
    user_query: Optional[str] = Query(default=None, max_length=2000),
    request_id: Optional[str] = Query(default=None, max_length=64),
    session_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """异步执行分析：立即返回 pending，前端轮询 /analyses/{id} 获取状态。

    request_id: 客户端幂等键，重复提交（超时重试/刷新恢复）返回同一任务。
    session_id: 会话 id，用于把日志绑定到会话，刷新后可恢复分析。
    """
    try:
        return AnalysisTaskService(db).run_analysis_async(
            log_id=log_id, model=model, user_query=user_query,
            request_id=request_id, session_id=session_id, user_id=user_id,
        )
    except ModelConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"分析任务创建失败: {str(exc)[:200]}") from exc


@router.post("/batch", response_model=Dict[str, Any])
def run_batch_analysis(
    body: BatchAnalysisRequest,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """批量异步分析：逐条创建任务并立即返回 pending 列表。"""
    return AnalysisTaskService(db).run_batch_async(
        body.log_ids, model=body.model, user_query=body.user_query, user_id=user_id,
    )


# ------------------------------------------------------------------
# Queries
# ------------------------------------------------------------------


@router.get("", response_model=AnalysisListResponse)
def list_analyses(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """List analysis tasks with optional status filter and pagination."""
    return AnalysisTaskService(db).list_analyses(
        page=page,
        page_size=page_size,
        status=status,
        user_id=user_id,
    )


@router.post("/{analysis_id}/retry", response_model=Dict[str, Any])
def retry_analysis(
    analysis_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """重试失败/已完成的分析任务（后台重新执行）。"""
    try:
        return AnalysisTaskService(db).retry_analysis(analysis_id, user_id=user_id)
    except ModelConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        if "not found" in str(exc):
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{analysis_id}", response_model=AnalysisResponse)
def get_analysis(
    analysis_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Any:
    """Get a single analysis task by ID."""
    try:
        return AnalysisTaskService(db).get_analysis(analysis_id, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{analysis_id}/result", response_model=Dict[str, Any])
def get_analysis_result(
    analysis_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """Get the full result of an analysis task."""
    try:
        return AnalysisTaskService(db).get_result(analysis_id, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ------------------------------------------------------------------
# Delete
# ------------------------------------------------------------------


@router.delete("/{analysis_id}", status_code=204)
def delete_analysis(
    analysis_id: int,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
):
    """Delete an analysis task."""
    try:
        AnalysisTaskService(db).delete_analysis(analysis_id, user_id=user_id)
        return Response(status_code=204)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
