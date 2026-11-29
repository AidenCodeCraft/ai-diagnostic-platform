from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import require_auth
from app.database import session as session_module
from app.models import Log
from app.schemas import LogResponse, LogUpdate
from app.services import LogService
from app.services.diagnostics.chunked_upload import ChunkedUploadService
from app.services.diagnostics.log_service import LogUploadError


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(prefix="/logs", tags=["logs"])


# ------------------------------------------------------------------
# Upload
# ------------------------------------------------------------------


@router.post("/upload", response_model=LogResponse)
def upload_log(
    file: UploadFile = File(...),
    project_id: Optional[int] = Form(default=None),
    upload_user_id: Optional[int] = Form(default=None),
    device: Optional[str] = Form(default=None),
    version: Optional[str] = Form(default=None),
    description: Optional[str] = Form(default=None),
    request_id: Optional[str] = Form(default=None),
    db: Session = Depends(get_db_session),
) -> Log:
    """Upload a log file and persist the metadata in the database."""
    try:
        return LogService(db).upload_log(
            file=file,
            project_id=project_id,
            upload_user_id=upload_user_id,
            device=device,
            version=version,
            description=description,
            request_id=request_id,
        )
    except LogUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


class ChunkInitRequest(BaseModel):
    filename: str
    size: int
    project_id: Optional[int] = None
    upload_user_id: Optional[int] = None
    description: Optional[str] = None
    fingerprint: Optional[str] = None
    request_id: Optional[str] = None


def _chunk_error(exc: LogUploadError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/uploads/init")
def init_chunked_upload(
    body: ChunkInitRequest,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """初始化分片上传；同一 fingerprint 重复 init 返回已收到的块（断点续传）。"""
    try:
        return ChunkedUploadService(db).init(
            body.filename, body.size,
            project_id=body.project_id,
            upload_user_id=body.upload_user_id or user_id,
            description=body.description,
            fingerprint=body.fingerprint,
            request_id=body.request_id,
        )
    except LogUploadError as exc:
        raise _chunk_error(exc) from exc


@router.put("/uploads/{upload_id}/chunks/{index}")
async def put_chunk(
    upload_id: str,
    index: int,
    request: Request,
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        data = await request.body()
        return ChunkedUploadService(db).save_chunk(upload_id, index, data)
    except LogUploadError as exc:
        raise _chunk_error(exc) from exc


@router.get("/uploads/{upload_id}")
def chunked_upload_status(
    upload_id: str,
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return ChunkedUploadService(db).status(upload_id)
    except LogUploadError as exc:
        raise _chunk_error(exc) from exc


@router.post("/uploads/{upload_id}/complete", response_model=LogResponse)
def complete_chunked_upload(
    upload_id: str,
    db: Session = Depends(get_db_session),
) -> Log:
    try:
        return ChunkedUploadService(db).complete(upload_id)
    except LogUploadError as exc:
        raise _chunk_error(exc) from exc


# ------------------------------------------------------------------
# Queries
# ------------------------------------------------------------------


@router.get("", response_model=List[LogResponse])
def list_logs(
    project_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db_session),
) -> List[Log]:
    """List uploaded logs (optionally filtered by project)."""
    return LogService(db).list_logs(project_id=project_id)


@router.get("/pipeline/health")
def pipeline_health(
    window_hours: int = Query(24, ge=0, le=8760),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """预处理链 + 检索质量 + 向量库的运维快照（P3 观测）。

    只读数据库与本进程状态，不访问 broker；broker 挂了也应该能打开这个接口。
    window_hours=0 表示「全部时间」（不限时间窗）。
    """
    from app.services.diagnostics.pipeline_metrics import PipelineMetrics

    return PipelineMetrics(db).snapshot(window_hours=window_hours)


@router.get("/by-request/{request_id}", response_model=LogResponse)
def get_log_by_request(request_id: str, db: Session = Depends(get_db_session)) -> Log:
    """按客户端上传幂等键查日志：刷新恢复时用它在“上传成功但页面已丢失”后找回 log_id。"""
    log = LogService(db).get_log_by_request(request_id)
    if not log:
        raise HTTPException(status_code=404, detail="log not found for request_id")
    return log


@router.get("/{log_id}/ingest-status")
def ingest_status(log_id: int, db: Session = Depends(get_db_session)) -> Dict[str, Any]:
    """异步预处理链进度（P2）：按 stage 汇总 succeeded/failed/running。"""
    from app.worker.task_state import TaskStateStore

    return TaskStateStore(db).summary(log_id)


@router.get("/{log_id}", response_model=LogResponse)
def get_log(log_id: int, db: Session = Depends(get_db_session)) -> Log:
    """Retrieve a single log's metadata by ID."""
    log = LogService(db).get_log(log_id)
    if not log:
        raise HTTPException(status_code=404, detail="log not found")
    return log


# ------------------------------------------------------------------
# Update
# ------------------------------------------------------------------


@router.put("/{log_id}", response_model=LogResponse)
def update_log(
    log_id: int,
    body: LogUpdate,
    db: Session = Depends(get_db_session),
) -> Log:
    """Update log metadata or transition its status."""
    try:
        updates = body.model_dump(exclude_unset=True)
        return LogService(db).update_log(log_id, updates)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ------------------------------------------------------------------
# Delete
# ------------------------------------------------------------------


@router.delete("/{log_id}", status_code=204)
def delete_log(log_id: int, db: Session = Depends(get_db_session)):
    """Delete a log record and remove its file from storage."""
    try:
        LogService(db).delete_log(log_id)
        return Response(status_code=204)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
