"""移动现场交接的运维维护任务（内部试点，冻结新增能力）。

只物理删除「已过期 / 已领取 / 已撤销」且自终态时间起超过保留期的记录；
不改变一次性领取码、领取、撤销的任何安全语义。任务参数与日志均不含码、
摘要、OCR 或元数据，仅包含数量与交接 ID。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from app.database import session as session_module
from app.services.chat.mobile_handoff_service import (
    DEFAULT_CLEANUP_BATCH_SIZE,
    cleanup_terminal_handoffs,
)
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name="maintenance.mobile_handoff_cleanup",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
)
def mobile_handoff_cleanup(
    self,
    retention_seconds: Optional[int] = None,
    batch_size: int = DEFAULT_CLEANUP_BATCH_SIZE,
) -> Dict[str, Any]:
    """由 Celery Beat 每小时投递；运维也可用 ``celery call`` 手动触发一次。"""
    db = session_module.create_session()
    try:
        result = cleanup_terminal_handoffs(
            db,
            retention_seconds=retention_seconds,
            batch_size=batch_size,
        )
        logger.info("[mobile-handoff] 定时清理任务完成 deleted=%d", result["deleted"])
        return result
    except Exception as exc:  # 数据库短暂不可用等：有界重试，不记录敏感 payload
        db.rollback()
        logger.warning(
            "[mobile-handoff] 定时清理失败 error=%s retry=%s",
            type(exc).__name__,
            getattr(self.request, "retries", 0),
        )
        raise self.retry(exc=exc)
    finally:
        db.close()
