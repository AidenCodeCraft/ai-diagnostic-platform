"""Client log batch ingestion endpoint.

Accepts batches of frontend client-side logs (ERROR/WARN) and persists them
for monitoring, debugging, and audit purposes.
"""

import math
import threading
import time
from collections import deque
from typing import Deque, Dict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.database import session as session_module
from app.models import ClientLogEntry, User
from app.schemas import ClientLogBatchRequest


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(prefix="/client-logs", tags=["client-logs"])

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: Dict[int, Deque[float]] = {}


def _enforce_rate_limit(user_id: int) -> None:
    """按已认证用户做进程内滑动窗口限流；多实例部署时应替换为共享存储。"""
    limit = max(1, int(settings.CLIENT_LOG_RATE_LIMIT_PER_MIN))
    window = 60.0
    now = time.monotonic()
    with _RATE_LOCK:
        bucket = _RATE_BUCKETS.setdefault(int(user_id), deque())
        while bucket and bucket[0] <= now - window:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, math.ceil(bucket[0] + window - now))
            raise HTTPException(
                status_code=429,
                detail=f"日志上报过于频繁，请稍后重试（每分钟最多 {limit} 次）",
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)


@router.post("/batch", status_code=201)
def ingest_client_logs(
    body: ClientLogBatchRequest,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
):
    """Ingest a batch of client-side log entries.

    Accepts up to 200 log entries per request.  Each entry is validated
    and persisted individually for durability.
    """
    _enforce_rate_limit(user.id)

    models = []
    for entry in body.entries:
        model = ClientLogEntry(
            id=entry.id,
            timestamp=entry.timestamp,
            level=entry.level,
            category=entry.category,
            message=entry.message,
            context=entry.context,
            tags=entry.tags,
            user_id=user.id,
        )
        models.append(model)

    try:
        db.add_all(models)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to persist logs: {str(exc)}") from exc

    return {"accepted": len(models)}
