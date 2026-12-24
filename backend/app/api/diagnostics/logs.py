from typing import Any, Dict, List, Optional
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import require_auth
from app.core.logging_config import get_logger
from app.database import session as session_module
from app.models import Log
from app.schemas import LogResponse, LogUpdate
from app.services import LogService
from app.services.diagnostics.chunked_upload import ChunkedUploadService
from app.services.diagnostics.log_service import LogUploadError

logger = get_logger(__name__)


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
    upload_user_id: Optional[int] = Form(default=None),
    device: Optional[str] = Form(default=None),
    version: Optional[str] = Form(default=None),
    description: Optional[str] = Form(default=None),
    request_id: Optional[str] = Form(default=None),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Log:
    """Upload a log file and persist the metadata in the database."""
    try:
        return LogService(db).upload_log(
            file=file,
            # 归属只认登录身份；保留表单字段仅兼容旧客户端，值被忽略。
            upload_user_id=user_id,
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
            # 分片任务的归属只能来自已认证身份，不能信任客户端表单。
            upload_user_id=user_id,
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
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    try:
        data = await request.body()
        return ChunkedUploadService(db).save_chunk(
            upload_id, index, data, user_id=user_id,
        )
    except LogUploadError as exc:
        raise _chunk_error(exc) from exc


@router.get("/uploads/{upload_id}")
def chunked_upload_status(
    upload_id: str,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    try:
        return ChunkedUploadService(db).status(upload_id, user_id=user_id)
    except LogUploadError as exc:
        raise _chunk_error(exc) from exc


@router.post("/uploads/{upload_id}/complete", response_model=LogResponse)
def complete_chunked_upload(
    upload_id: str,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Log:
    try:
        return ChunkedUploadService(db).complete(upload_id, user_id=user_id)
    except LogUploadError as exc:
        raise _chunk_error(exc) from exc


# ------------------------------------------------------------------
# Queries
# ------------------------------------------------------------------


@router.get("", response_model=List[LogResponse])
def list_logs(
    db: Session = Depends(get_db_session),
) -> List[Log]:
    """List uploaded logs."""
    return LogService(db).list_logs()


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


@router.get("/pipeline/failed-tasks")
def pipeline_failed_tasks(
    window_hours: int = Query(24, ge=0, le=8760),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """预处理链失败任务分页（运行监控「查看全部」下钻）。

    快照里只带最近 20 条，这里给出完整列表，避免运维以为失败就这 20 个。
    """
    from app.services.diagnostics.pipeline_metrics import PipelineMetrics

    return PipelineMetrics(db).failed_tasks(window_hours, page=page, page_size=page_size)


@router.get("/pipeline/questions")
def pipeline_questions(
    window_hours: int = Query(24, ge=0, le=8760),
    filter_kind: str = Query("all", description="all / zero_hit / 结论分支名"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """提问样本下钻（结论分支 / 零命中）。"""
    from app.services.diagnostics.pipeline_metrics import PipelineMetrics

    return PipelineMetrics(db).question_samples(
        window_hours, filter_kind=filter_kind, page=page, page_size=page_size,
    )


@router.get("/by-request/{request_id}", response_model=LogResponse)
def get_log_by_request(
    request_id: str,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Log:
    """按客户端上传幂等键查日志：刷新恢复时用它在“上传成功但页面已丢失”后找回 log_id。"""
    log = LogService(db).get_log_by_request(request_id, user_id=user_id)
    if not log:
        raise HTTPException(status_code=404, detail="log not found for request_id")
    return log


@router.post("/{log_id}/retry-ingest")
def retry_ingest(log_id: int, db: Session = Depends(get_db_session)) -> Dict[str, Any]:
    """重跑预处理链（失败任务下钻的直接动作）。

    把该日志所有未成功的 stage 任务重置为可认领状态（清 attempts 之外的
    状态位请求），再重新入队 `ingest_prepare`。幂等：已 succeeded 的 stage
    会被 claim 规则跳过，不会重复写入。
    """
    from app.models import Log
    from app.worker.task_state import STATUS_FAILED, STATUS_PENDING, STATUS_RUNNING, TaskStateStore
    from app.worker.tasks import enqueue_pipeline

    log = db.query(Log).filter(Log.id == log_id).first()
    if log is None:
        raise HTTPException(status_code=404, detail="log not found")

    store = TaskStateStore(db)
    reset = 0
    for task in store.list_tasks(log_id):
        # 只重置失败/卡住的任务；已成功的保持不动，避免重复解析
        if task.status in (STATUS_FAILED, STATUS_RUNNING):
            task.status = STATUS_PENDING
            task.error_message = None
            task.steps = "{}"  # 重跑即人工介入，允许重新给满次数
            task.updated_at = datetime.now(timezone.utc)
            reset += 1
    db.commit()

    try:
        info = enqueue_pipeline(log_id)
    except Exception as exc:  # noqa: BLE001 - broker 不可用时明确报错，不要假装成功
        logger.warning("retry-ingest enqueue failed for log %s: %s", log_id, exc)
        raise HTTPException(
            status_code=503,
            detail=f"入队失败：{exc}",
        ) from exc

    return {"ok": True, "log_id": log_id, "reset_tasks": reset, **info}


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
