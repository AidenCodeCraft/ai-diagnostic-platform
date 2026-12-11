"""版本溯源 — 回答「这一条轨迹/样本，是在哪套代码与知识库下产生的」。

为什么必须有这三个版本号：黄金集回归失败时，第一件要判断的事是「是代码退化了，
还是知识库被改了」。只记 pipeline_version 无法排除后者 —— 同一份代码配上改了章节
的知识库，recall 会变，而报告上看不出区别。

口径：
  - `pipeline_version`：检索/生成链路的版本，人工在 trace_service 里升级；
  - `kb_version`：知识库内容指纹，从 active 文档的 (id, updated_at) 排序后哈希。
    不存时间戳而存指纹，是因为跨机器比对时要的是「是不是同一套内容」；
  - `prompt_version`：诊断提示词版本，取 DiagnosticPrompt.VERSION。

指纹按进程缓存一段时间：回归跑一批样本时不该每次重新扫全表，但也不能永久缓存
（知识库随时会改）。60 秒足够覆盖一次批跑，又不会让「改完文档立刻重跑」读到旧值。
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from typing import Optional

from sqlalchemy.orm import Session

from app.models import KnowledgeDocument
from app.services.prompts.diagnostic_prompt import DiagnosticPrompt
from app.services.quality.trace_service import PIPELINE_VERSION

logger = logging.getLogger(__name__)

# 知识库指纹的进程内缓存时长（秒）
_KB_VERSION_TTL_SECONDS = 60

# 取摘要的文档状态：只有 active 的文档参与检索，draft/archived 改了不影响回答
_ACTIVE_STATUSES = ("active",)

_lock = threading.Lock()
_kb_cache: dict[str, object] = {"value": None, "at": 0.0}


def prompt_version() -> str:
    """诊断提示词版本（当前链路只用这一套提示词）。"""
    return str(getattr(DiagnosticPrompt, "VERSION", "") or "unknown")


def pipeline_version() -> str:
    return PIPELINE_VERSION


def compute_kb_version(db: Session) -> Optional[str]:
    """知识库内容指纹：active 文档的 id + updated_at 排序后取 sha256 前 16 位。

    为什么含 updated_at：同一篇文档被改写后 id 不变，只有更新时间会变；不含
    内容本身是为了避免每次都对几 MB 正文做哈希。
    """
    try:
        rows = (
            db.query(KnowledgeDocument.id, KnowledgeDocument.updated_at)
            .filter(KnowledgeDocument.status.in_(_ACTIVE_STATUSES))
            .order_by(KnowledgeDocument.id.asc())
            .all()
        )
    except Exception:  # noqa: BLE001 - 溯源字段缺失不该拖垮主流程
        logger.warning("[versions] kb fingerprint query failed", exc_info=True)
        return None

    if not rows:
        return None

    digest = hashlib.sha256()
    for doc_id, updated_at in rows:
        stamp = updated_at.isoformat() if hasattr(updated_at, "isoformat") else str(updated_at or "")
        digest.update(f"{doc_id}:{stamp};".encode("utf-8"))
    return f"kb-{digest.hexdigest()[:16]}"


def kb_version(db: Session, *, use_cache: bool = True) -> Optional[str]:
    """知识库版本（带进程内 TTL 缓存）。"""
    now = time.time()
    if use_cache:
        with _lock:
            cached = _kb_cache.get("value")
            cached_at = float(_kb_cache.get("at") or 0.0)
        if cached and (now - cached_at) < _KB_VERSION_TTL_SECONDS:
            return str(cached)

    value = compute_kb_version(db)
    if value:
        with _lock:
            _kb_cache["value"] = value
            _kb_cache["at"] = now
    return value


def reset_kb_version_cache() -> None:
    """知识文档增删改后主动失效（避免 60 秒内读到旧指纹）。"""
    with _lock:
        _kb_cache["value"] = None
        _kb_cache["at"] = 0.0


def version_stamp(db: Session) -> dict[str, Optional[str]]:
    """一次取齐三版本，供 trace 与样本落库共用。"""
    return {
        "pipeline_version": pipeline_version(),
        "kb_version": kb_version(db),
        "prompt_version": prompt_version(),
    }
