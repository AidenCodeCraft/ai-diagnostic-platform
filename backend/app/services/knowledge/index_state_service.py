"""知识文档索引状态 — 持久化「审核通过/入库 ≠ 已可被检索」。

产品语义：
- 审核通过只代表内容写入知识库（知识草稿/active）；能否被检索由本表状态决定。
- ``pending``：已入队/尝试中；``indexed``：索引建立成功；``failed``：索引失败，
  保留脱敏后的错误摘要，可重试。
- ``MILVUS_ENABLED=false`` 时不构建独立向量索引：关键词/章节检索直接基于数据库
  中已规范化的内容，因此入库成功即 ``indexed``（不虚报向量索引，也不误报失败）。
- ``MILVUS_ENABLED=true`` 时同步调用现有 ``DocumentIndexer.index_document`` 路径，
  失败/零分块一律记 ``failed`` 并写明原因（不再被吞成「已索引」）。

每次尝试前先把 ``pending`` 提交落库（即使进程中途退出也不会停留在一个假的
``indexed`` 上）；尝试结束后再提交 ``indexed`` / ``failed``。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models.knowledge.knowledge import (
    INDEX_STATE_FAILED,
    INDEX_STATE_INDEXED,
    INDEX_STATE_PENDING,
    INDEX_STATE_VALUES,
    KnowledgeDocument,
    KnowledgeIndexState,
)

logger = get_logger(__name__)

ERROR_MAX_LEN = 500

# 脱敏：URL 内嵌凭证、Bearer token、password/token/secret/api_key 等键值
_CRED_URL_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^\s/@:]+):([^\s/@]+)@")
_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|access[_-]?key|authorization|credentials?)"
    r"(['\"]?\s*[=:]\s*)(Bearer\s+\S+|['\"][^'\"]*['\"]|[^\s,;'\"]+)"
)


class KnowledgeIndexFailed(RuntimeError):
    """索引步骤已执行但没有成功写入（零分块等）。"""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def sanitize_index_error(exc: Any) -> str:
    """把索引异常整理成可持久化、可展示的脱敏摘要。"""
    if isinstance(exc, BaseException):
        raw = str(exc).strip()
        if raw:
            name = type(exc).__name__
            text = raw if raw.startswith(f"{name}:") else f"{name}: {raw}"
        else:
            text = type(exc).__name__
    else:
        text = str(exc or "").strip()

    text = _CRED_URL_RE.sub(r"\1***:***@", text)
    text = _BEARER_RE.sub(r"\1 ***", text)
    text = _SECRET_KV_RE.sub(r"\1\2***", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > ERROR_MAX_LEN:
        text = text[: ERROR_MAX_LEN - 1] + "…"
    return text or "未知索引错误"


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


class KnowledgeIndexStateService:
    """知识文档索引状态的读写、尝试执行、重试与待办/失败查询。"""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------

    def get(self, doc_id: int) -> Optional[KnowledgeIndexState]:
        return (
            self.db.query(KnowledgeIndexState)
            .filter(KnowledgeIndexState.doc_id == int(doc_id))
            .first()
        )

    def flat_fields(self, row: Optional[KnowledgeIndexState]) -> Dict[str, Any]:
        """统一的扁平字段（文档 API / 审核通过 / 重试响应共用）。"""
        if row is None:
            return {
                "index_state": None,
                "index_error": None,
                "index_attempts": 0,
                "index_updated_at": None,
            }
        return {
            "index_state": row.state,
            "index_error": row.last_error,
            "index_attempts": int(row.attempts or 0),
            "index_updated_at": _iso(row.updated_at),
        }

    def attach(self, docs: Iterable[KnowledgeDocument]) -> None:
        """把索引状态附加到文档 ORM 对象（供 KnowledgeResponse 序列化）。

        没有状态行的文档（旧数据/种子数据/未走跟踪路径）→ index_state=None，
        不会谎报为 indexed，也不算 failed。
        """
        doc_list: List[KnowledgeDocument] = [d for d in (docs or []) if d is not None]
        if not doc_list:
            return
        ids = [int(d.id) for d in doc_list if getattr(d, "id", None) is not None]
        rows = (
            self.db.query(KnowledgeIndexState)
            .filter(KnowledgeIndexState.doc_id.in_(ids))
            .all()
            if ids
            else []
        )
        by_doc = {int(r.doc_id): r for r in rows}
        for doc in doc_list:
            row = by_doc.get(int(doc.id)) if getattr(doc, "id", None) is not None else None
            if row is None:
                doc.index_state = None
                doc.index_error = None
                doc.index_attempts = 0
                doc.index_updated_at = None
            else:
                doc.index_state = row.state
                doc.index_error = row.last_error
                doc.index_attempts = int(row.attempts or 0)
                doc.index_updated_at = row.updated_at

    # ------------------------------------------------------------------
    # 写：状态流转
    # ------------------------------------------------------------------

    def _require_doc(self, doc_id: int) -> KnowledgeDocument:
        doc = (
            self.db.query(KnowledgeDocument)
            .filter(KnowledgeDocument.id == int(doc_id))
            .first()
        )
        if doc is None:
            raise ValueError("knowledge document not found")
        return doc

    def _get_or_create_row(self, doc_id: int) -> KnowledgeIndexState:
        row = self.get(doc_id)
        if row is not None:
            return row
        self._require_doc(doc_id)
        row = KnowledgeIndexState(
            doc_id=int(doc_id),
            state=INDEX_STATE_PENDING,
            last_error=None,
            attempts=0,
            updated_at=_utcnow(),
        )
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        return row

    def mark_pending(self, doc_id: int) -> KnowledgeIndexState:
        """进入尝试队列：同步落库 pending 并清空上一次的错误。"""
        row = self._get_or_create_row(doc_id)
        row.state = INDEX_STATE_PENDING
        row.last_error = None
        row.updated_at = _utcnow()
        self.db.commit()
        self.db.refresh(row)
        return row

    def index_document(self, doc_id: int) -> Dict[str, Any]:
        """对文档执行一次索引尝试（不吞错，结果体现在返回的状态字段里）。

        入库/规范化已由调用方完成；这里只读取数据库中已存储的文档内容，
        经现有 DocumentIndexer 路径重建索引。
        """
        doc = self._require_doc(doc_id)
        content = str(doc.content or "")
        # 先落 pending，保证失败/中断时不会留下「已索引」的假象
        self.mark_pending(doc_id)
        return self._attempt(int(doc_id), content)

    def _attempt(self, doc_id: int, content: str) -> Dict[str, Any]:
        row = self._get_or_create_row(doc_id)
        row.attempts = int(row.attempts or 0) + 1
        row.updated_at = _utcnow()
        self.db.commit()
        self.db.refresh(row)

        try:
            ok = self._run_index(doc_id, content)
        except Exception as exc:  # noqa: BLE001 - 失败要落 failed + 摘要，而不是抛出
            logger.warning(
                "[KnowledgeIndexState] index doc %s failed: %s", doc_id, exc,
            )
            self.db.rollback()
            return self._finish_failed(doc_id, exc)

        if not ok:
            self.db.rollback()
            return self._finish_failed(
                doc_id,
                KnowledgeIndexFailed(
                    "向量索引未写入任何分块（embedding 失败、向量服务不可用或内容为空）"
                ),
            )

        row = self.get(doc_id)
        if row is None:
            row = self._get_or_create_row(doc_id)
        row.state = INDEX_STATE_INDEXED
        row.last_error = None
        row.updated_at = _utcnow()
        self.db.commit()
        self.db.refresh(row)
        logger.info(
            "[KnowledgeIndexState] doc %s indexed (attempts=%s)", doc_id, row.attempts,
        )
        return self.flat_fields(row)

    def _finish_failed(self, doc_id: int, exc: Any) -> Dict[str, Any]:
        row = self.get(doc_id)
        if row is None:
            # 文档仍应存在（异常来自索引步骤）；保险起见重新取一次
            row = self._get_or_create_row(doc_id)
        row.state = INDEX_STATE_FAILED
        row.last_error = sanitize_index_error(exc)
        row.updated_at = _utcnow()
        self.db.commit()
        self.db.refresh(row)
        return self.flat_fields(row)

    def mark_failed(self, doc_id: int, exc: Any) -> Dict[str, Any]:
        """外部兜底：回滚未完成事务并把文档索引状态落为 failed（权限/审核兜底用）。"""
        self.db.rollback()
        return self._finish_failed(int(doc_id), exc)

    def _run_index(self, doc_id: int, content: str) -> bool:
        """执行真实索引：返回是否成功写入；异常向上抛给 _attempt 记录。"""
        from app.core.config import settings

        if not bool(getattr(settings, "MILVUS_ENABLED", False)):
            # 未启用向量库：关键词/章节检索直接读 DB 中已规范化内容，无额外索引步骤
            return True
        if not content.strip():
            raise KnowledgeIndexFailed("文档内容为空，无法建立向量索引")

        from app.services.knowledge.document_indexer import DocumentIndexer

        indexer = DocumentIndexer(self.db)
        chunks = indexer.index_document(
            int(doc_id), content=content, raise_on_error=True,
        )
        return int(chunks or 0) > 0

    # ------------------------------------------------------------------
    # 重试（幂等）
    # ------------------------------------------------------------------

    def retry(self, doc_id: int) -> Dict[str, Any]:
        """管理员重试索引：同步执行；已 indexed 的文档直接返回，不重复索引。"""
        self._require_doc(doc_id)
        row = self.get(doc_id)
        if row is not None and row.state == INDEX_STATE_INDEXED:
            return {
                "ok": True,
                "doc_id": int(doc_id),
                **self.flat_fields(row),
            }
        fields = self.index_document(doc_id)
        return {
            "ok": fields["index_state"] == INDEX_STATE_INDEXED,
            "doc_id": int(doc_id),
            **fields,
        }

    # ------------------------------------------------------------------
    # 待办 / 失败列表
    # ------------------------------------------------------------------

    def list_issues(
        self,
        state: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """查询索引待办/失败列表；省略 state 时返回 pending + failed。"""
        if state is not None and state not in INDEX_STATE_VALUES:
            raise ValueError("state 必须是 pending / indexed / failed 之一")
        page = max(1, int(page or 1))
        page_size = max(1, min(100, int(page_size or 20)))

        query = self.db.query(KnowledgeIndexState, KnowledgeDocument).join(
            KnowledgeDocument, KnowledgeDocument.id == KnowledgeIndexState.doc_id,
        )
        if state is not None:
            query = query.filter(KnowledgeIndexState.state == state)
        else:
            query = query.filter(
                KnowledgeIndexState.state.in_([INDEX_STATE_PENDING, INDEX_STATE_FAILED])
            )
        total = query.count()
        rows = (
            query.order_by(
                KnowledgeIndexState.updated_at.desc(),
                KnowledgeIndexState.doc_id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )

        items: List[Dict[str, Any]] = []
        for st, doc in rows:
            items.append({
                "doc_id": int(doc.id),
                "title": doc.title,
                "doc_type": doc.doc_type,
                "status": doc.status,
                "index_state": st.state,
                "index_error": st.last_error,
                "index_attempts": int(st.attempts or 0),
                "index_updated_at": _iso(st.updated_at),
            })

        counts = {
            INDEX_STATE_PENDING: 0,
            INDEX_STATE_FAILED: 0,
            INDEX_STATE_INDEXED: 0,
        }
        count_rows = (
            self.db.query(KnowledgeIndexState.state, func.count(KnowledgeIndexState.id))
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeIndexState.doc_id)
            .group_by(KnowledgeIndexState.state)
            .all()
        )
        for st_name, cnt in count_rows:
            if st_name in counts:
                counts[st_name] = int(cnt)

        return {
            "items": items,
            "total": int(total),
            "page": page,
            "page_size": page_size,
            "counts": counts,
        }
