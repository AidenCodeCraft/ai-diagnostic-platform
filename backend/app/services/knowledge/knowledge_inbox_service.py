"""统一知识收件箱：只读聚合知识候选与负向用户反馈。

不迁移任何旧表、不复制审核逻辑。收件箱只负责把两条现有审核流统一成
同一 DTO，写操作仍由各自原有的审核 / 索引重试 API 完成。

- candidate：``KnowledgeCandidate`` 中 pending / approved / rejected 全部记录。
- feedback：``AnswerFeedback`` 中 kind=not_helpful、is_active=true 且
  status in pending / approved / rejected 的记录（helpful / withdrawn 不可见）。

审核通过不等同于可检索：``index_state`` / ``index_error`` 只来自真实的
``KnowledgeIndexState``；旧数据没有状态行或没有关联真实文档时为 null。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import (
    CANDIDATE_STATUSES,
    CANDIDATE_STATUS_LABELS,
    INDEX_STATE_FAILED,
    KIND_NOT_HELPFUL,
    AnswerFeedback,
    KnowledgeCandidate,
    KnowledgeDocument,
    KnowledgeIndexState,
    STATUS_APPROVED as FEEDBACK_STATUS_APPROVED,
    STATUS_LABELS as FEEDBACK_STATUS_LABELS,
    STATUS_PENDING as FEEDBACK_STATUS_PENDING,
    STATUS_REJECTED as FEEDBACK_STATUS_REJECTED,
    User,
)

ITEM_TYPE_CANDIDATE = "candidate"
ITEM_TYPE_FEEDBACK = "feedback"
ITEM_TYPES = (ITEM_TYPE_CANDIDATE, ITEM_TYPE_FEEDBACK)

# 与两条审核流现有状态值一致；这里只列收件箱允许展示 / 筛选的三种状态。
INBOX_STATUSES = CANDIDATE_STATUSES
FEEDBACK_INBOX_STATUSES = (
    FEEDBACK_STATUS_PENDING,
    FEEDBACK_STATUS_APPROVED,
    FEEDBACK_STATUS_REJECTED,
)
COUNT_KEYS = ("pending", "approved", "rejected", "failed_index")

FEEDBACK_TITLE_MAX = 120
FEEDBACK_EMPTY_TITLE = "（无提问内容）"


class KnowledgeInboxError(ValueError):
    """收件箱查询参数错误。"""

    status_code = 400

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(detail)


def _as_utc_naive(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _iso(dt: Optional[datetime]) -> Optional[str]:
    value = _as_utc_naive(dt)
    return value.isoformat() if value is not None else None


def _feedback_title(record: AnswerFeedback) -> str:
    """沿用反馈审核列表的标题口径：提问快照前 120 字符，空则占位。"""
    value = str(record.question or "").strip()
    return value[:FEEDBACK_TITLE_MAX] or FEEDBACK_EMPTY_TITLE


class KnowledgeInboxService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # 查询参数
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_status_filter(status: Optional[str]) -> Optional[str]:
        if status is None:
            return None
        if not isinstance(status, str):
            raise KnowledgeInboxError("status 必须是 pending / approved / rejected 之一")
        value = status.strip()
        if value == "":
            return None
        if value not in INBOX_STATUSES:
            raise KnowledgeInboxError("status 必须是 pending / approved / rejected 之一")
        return value

    @staticmethod
    def _parse_item_type_filter(item_type: Optional[str]) -> Optional[str]:
        if item_type is None:
            return None
        if not isinstance(item_type, str):
            raise KnowledgeInboxError("item_type 必须是 candidate / feedback 之一")
        value = item_type.strip()
        if value == "":
            return None
        if value not in ITEM_TYPES:
            raise KnowledgeInboxError("item_type 必须是 candidate / feedback 之一")
        return value

    @staticmethod
    def _parse_page(page: Any, page_size: Any) -> Tuple[int, int]:
        if isinstance(page, bool) or isinstance(page_size, bool):
            raise KnowledgeInboxError("分页参数不合法")
        try:
            page_value = int(page)
            page_size_value = int(page_size)
        except (TypeError, ValueError) as exc:
            raise KnowledgeInboxError("分页参数不合法") from exc
        if page_value < 1 or page_size_value < 1 or page_size_value > 100:
            raise KnowledgeInboxError("分页参数不合法")
        return page_value, page_size_value

    # ------------------------------------------------------------------
    # 查询条件
    # ------------------------------------------------------------------

    @staticmethod
    def _feedback_visible_filters() -> List[Any]:
        return [
            AnswerFeedback.kind == KIND_NOT_HELPFUL,
            AnswerFeedback.is_active.is_(True),
            AnswerFeedback.status.in_(FEEDBACK_INBOX_STATUSES),
        ]

    @classmethod
    def _candidate_filters(
        cls,
        *,
        status: Optional[str],
    ) -> List[Any]:
        filters: List[Any] = [KnowledgeCandidate.status.in_(INBOX_STATUSES)]
        if status is not None:
            filters.append(KnowledgeCandidate.status == status)
        return filters

    @classmethod
    def _feedback_filters(
        cls,
        *,
        status: Optional[str],
    ) -> List[Any]:
        filters = cls._feedback_visible_filters()
        if status is not None:
            filters.append(AnswerFeedback.status == status)
        return filters

    # ------------------------------------------------------------------
    # 聚合读取
    # ------------------------------------------------------------------

    def list_items(
        self,
        *,
        status: Optional[str] = None,
        item_type: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """统一收件箱分页列表，另附不受筛选影响的全局状态汇总。"""
        status_filter = self._parse_status_filter(status)
        type_filter = self._parse_item_type_filter(item_type)
        page_value, page_size_value = self._parse_page(page, page_size)

        counts = self._global_counts()
        candidate_filters = self._candidate_filters(status=status_filter)
        feedback_filters = self._feedback_filters(status=status_filter)

        candidate_total = 0
        feedback_total = 0
        if type_filter in (None, ITEM_TYPE_CANDIDATE):
            candidate_total = int(
                self.db.query(func.count(KnowledgeCandidate.id))
                .filter(*candidate_filters)
                .scalar()
                or 0
            )
        if type_filter in (None, ITEM_TYPE_FEEDBACK):
            feedback_total = int(
                self.db.query(func.count(AnswerFeedback.id))
                .filter(*feedback_filters)
                .scalar()
                or 0
            )
        total = candidate_total + feedback_total

        # 跨两张表按 created_at 倒序分页：各取全局前 offset+limit 条做稳定归并。
        # 某表第 N 名之后的记录不可能进入全局前 N，因此不会漏项；无需全表加载。
        offset = (page_value - 1) * page_size_value
        top_n = offset + page_size_value
        tagged: List[Tuple[str, KnowledgeCandidate | AnswerFeedback]] = []
        if type_filter in (None, ITEM_TYPE_CANDIDATE) and candidate_total:
            candidate_rows = (
                self.db.query(KnowledgeCandidate)
                .filter(*candidate_filters)
                .order_by(
                    KnowledgeCandidate.created_at.is_(None).asc(),
                    KnowledgeCandidate.created_at.desc(),
                    KnowledgeCandidate.id.desc(),
                )
                .limit(top_n)
                .all()
            )
            tagged.extend((ITEM_TYPE_CANDIDATE, row) for row in candidate_rows)
        if type_filter in (None, ITEM_TYPE_FEEDBACK) and feedback_total:
            feedback_rows = (
                self.db.query(AnswerFeedback)
                .filter(*feedback_filters)
                .order_by(
                    AnswerFeedback.created_at.is_(None).asc(),
                    AnswerFeedback.created_at.desc(),
                    AnswerFeedback.id.desc(),
                )
                .limit(top_n)
                .all()
            )
            tagged.extend((ITEM_TYPE_FEEDBACK, row) for row in feedback_rows)

        # 倒序：created_at DESC → item_type DESC → id DESC，跨表也完全确定。
        tagged.sort(
            key=lambda pair: (
                _as_utc_naive(pair[1].created_at) or datetime.min,
                pair[0],
                int(pair[1].id),
            ),
            reverse=True,
        )
        page_rows = tagged[offset : offset + page_size_value]
        items = self._serialize(page_rows)
        return {
            "items": items,
            "total": total,
            "page": page_value,
            "page_size": page_size_value,
            "has_more": offset + len(items) < total,
            "counts": counts,
        }

    def _global_counts(self) -> Dict[str, int]:
        """全局汇总：不受 status / item_type / 分页影响，只统计收件箱可见项。"""
        counts = {key: 0 for key in COUNT_KEYS}
        grouped = (
            self.db.query(KnowledgeCandidate.status, func.count(KnowledgeCandidate.id))
            .filter(KnowledgeCandidate.status.in_(INBOX_STATUSES))
            .group_by(KnowledgeCandidate.status)
            .all()
        )
        for value, count in grouped:
            if value in counts:
                counts[str(value)] += int(count)
        grouped = (
            self.db.query(AnswerFeedback.status, func.count(AnswerFeedback.id))
            .filter(*self._feedback_visible_filters())
            .group_by(AnswerFeedback.status)
            .all()
        )
        for value, count in grouped:
            if value in counts:
                counts[str(value)] += int(count)

        # 失败索引按「收件箱项」计数（不是按文档去重）；悬空引用不算。
        candidate_failed = (
            self.db.query(func.count(KnowledgeCandidate.id))
            .join(
                KnowledgeIndexState,
                KnowledgeIndexState.doc_id == KnowledgeCandidate.knowledge_doc_id,
            )
            .join(
                KnowledgeDocument,
                KnowledgeDocument.id == KnowledgeCandidate.knowledge_doc_id,
            )
            .filter(
                KnowledgeCandidate.status.in_(INBOX_STATUSES),
                KnowledgeIndexState.state == INDEX_STATE_FAILED,
            )
            .scalar()
            or 0
        )
        feedback_failed = (
            self.db.query(func.count(AnswerFeedback.id))
            .join(
                KnowledgeIndexState,
                KnowledgeIndexState.doc_id == AnswerFeedback.knowledge_doc_id,
            )
            .join(
                KnowledgeDocument,
                KnowledgeDocument.id == AnswerFeedback.knowledge_doc_id,
            )
            .filter(
                *self._feedback_visible_filters(),
                KnowledgeIndexState.state == INDEX_STATE_FAILED,
            )
            .scalar()
            or 0
        )
        counts["failed_index"] = int(candidate_failed) + int(feedback_failed)
        return counts

    # ------------------------------------------------------------------
    # DTO 组装：用户名 / 文档 / 索引状态均批量查询
    # ------------------------------------------------------------------

    def _serialize(
        self,
        rows: Sequence[Tuple[str, KnowledgeCandidate | AnswerFeedback]],
    ) -> List[Dict[str, Any]]:
        if not rows:
            return []
        user_ids = sorted({
            int(record.user_id)
            for _, record in rows
            if record.user_id is not None
        })
        users: Dict[int, str] = {}
        if user_ids:
            users = {
                int(user_id): username
                for user_id, username in (
                    self.db.query(User.id, User.username)
                    .filter(User.id.in_(user_ids))
                    .all()
                )
            }

        raw_doc_ids = sorted({
            int(record.knowledge_doc_id)
            for _, record in rows
            if record.knowledge_doc_id is not None
        })
        # 只承认真实存在的文档：旧反馈的 knowledge_doc_id 没有外键，可能悬空。
        documents: Dict[int, Tuple[Optional[str], Optional[str]]] = {}
        if raw_doc_ids:
            documents = {
                int(doc_id): (doc_type, category)
                for doc_id, doc_type, category in (
                    self.db.query(
                        KnowledgeDocument.id,
                        KnowledgeDocument.doc_type,
                        KnowledgeDocument.category,
                    )
                    .filter(KnowledgeDocument.id.in_(raw_doc_ids))
                    .all()
                )
            }
        states: Dict[int, Tuple[Optional[str], Optional[str]]] = {}
        if documents:
            states = {
                int(doc_id): (state, last_error)
                for doc_id, state, last_error in (
                    self.db.query(
                        KnowledgeIndexState.doc_id,
                        KnowledgeIndexState.state,
                        KnowledgeIndexState.last_error,
                    )
                    .filter(KnowledgeIndexState.doc_id.in_(sorted(documents)))
                    .all()
                )
            }

        items: List[Dict[str, Any]] = []
        for item_type, record in rows:
            raw_doc_id = (
                int(record.knowledge_doc_id)
                if record.knowledge_doc_id is not None
                else None
            )
            doc_id = raw_doc_id if raw_doc_id in documents else None
            doc_info = documents.get(doc_id) if doc_id is not None else None
            state_info = states.get(doc_id) if doc_id is not None else None
            submitter_name = (
                users.get(int(record.user_id))
                if record.user_id is not None
                else None
            )
            if item_type == ITEM_TYPE_CANDIDATE:
                title = record.title
                note = record.note
                status_label = CANDIDATE_STATUS_LABELS.get(record.status, record.status)
                review_note = record.review_note
            else:
                title = _feedback_title(record)
                note = None
                status_label = FEEDBACK_STATUS_LABELS.get(record.status, record.status)
                review_note = record.reject_reason
            items.append({
                "key": f"{item_type}:{int(record.id)}",
                "item_type": item_type,
                "id": int(record.id),
                "source_type": (
                    record.source_type
                    if item_type == ITEM_TYPE_CANDIDATE
                    else record.source
                ),
                "title": title,
                "content": record.content,
                "question": record.question,
                "submitter_name": submitter_name,
                "note": note,
                "status": record.status,
                "status_label": status_label,
                "knowledge_doc_id": doc_id,
                "index_state": state_info[0] if state_info is not None else None,
                "index_error": state_info[1] if state_info is not None else None,
                "created_at": _iso(record.created_at),
                "reviewed_at": _iso(record.reviewed_at),
                "review_note": review_note,
                "doc_type": doc_info[0] if doc_info is not None else None,
                "category": doc_info[1] if doc_info is not None else None,
            })
        return items
