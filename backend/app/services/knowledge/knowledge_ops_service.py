"""知识库运营洞察与批量操作服务。

- 列表包含文件夹（``doc_type='folder'``）：文件夹没有引用/负反馈指标，按 0 计。
- 引用口径：RetrievalTrace.kb_candidates 候选 ∪ ChatMessage.sources（每条轨迹/消息内同文档去重，
  两者之间合计）。``citations_7d`` 为滚动最近 7 天的引用次数（最近 7 天窗口内的轨迹/消息事件数）；
  ``summary.cited_7d`` 为至少有一次近 7 日引用的文档数。
- 负反馈口径：AnswerFeedback source='answer'、is_active=True、kind='not_helpful'、
  knowledge_doc_id 指向该文档（不限时间，不要求反馈已审核通过）。
- 健康状态优先级：risk(负反馈) > unused(零引用) > stale(从未人工验证，或验证已超过 30 天) > healthy。
  文件夹同样应用该规则（前端对文件夹隐藏健康标签），其指标恒为 0。
- ``summary`` 是全量文档口径（不受 q/category/status/parent_id 过滤）；``total`` 是过滤后的列表总数。
- 零命中问题：窗口内 RetrievalTrace 的候选列表为空/缺失，按归一化 question 聚合，Top 20。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy.orm import Session

from app.models import (
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    KnowledgeDocument,
    RetrievalTrace,
)
from app.services.system.audit_log import record_operation
from app.services.system.operations_service import (
    _candidate_entries,
    _doc_id_from_value,
    as_utc,
    candidate_doc_ids,
    iso_utc,
    message_doc_ids,
    utc_now,
)

SORT_KEYS = (
    "updated_desc",
    "updated_asc",
    "cited_desc",
    "cited_asc",
    "negative_desc",
    "negative_asc",
    "title_asc",
)
BATCH_ACTIONS = (
    "pin",
    "unpin",
    "archive",
    "activate",
    "set_category",
    "verify",
)
_EPOCH_MIN = datetime.min.replace(tzinfo=timezone.utc)


def _health_for(
    *, cited_count: int, negative_count: int, last_verified_at: Optional[datetime], now: datetime
) -> Tuple[str, str]:
    if negative_count > 0:
        return "risk", "有负反馈"
    if cited_count <= 0:
        return "unused", "未命中"
    verified = as_utc(last_verified_at)
    if verified is None:
        return "stale", "待验证"
    if verified < now - timedelta(days=30):
        return "stale", "待复核"
    return "healthy", "正常"


class KnowledgeOpsService:
    """知识库运营洞察（Python 聚合，SQLite / PostgreSQL 兼容）。"""

    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------
    # list / metrics
    # ------------------------------------------------------------------

    def list_ops(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        q: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        sort: str = "updated_desc",
        parent_id: Optional[int] = None,
        days: int = 30,
    ) -> Dict[str, Any]:
        page = int(page)
        page_size = int(page_size)
        if page < 1:
            raise ValueError("page must be >= 1")
        if page_size < 1 or page_size > 100:
            raise ValueError("page_size must be between 1 and 100")
        if sort not in SORT_KEYS:
            raise ValueError(f"unsupported sort: {sort}")
        days = int(days)
        if days < 0 or days > 365:
            raise ValueError("days must be between 0 and 365")
        if parent_id is not None and int(parent_id) < 0:
            raise ValueError("parent_id must be >= 0")
        now = utc_now()

        # ---- documents metadata (never load content) -------------------
        doc_rows = (
            self.db.query(
                KnowledgeDocument.id,
                KnowledgeDocument.title,
                KnowledgeDocument.category,
                KnowledgeDocument.doc_type,
                KnowledgeDocument.status,
                KnowledgeDocument.is_pinned,
                KnowledgeDocument.parent_id,
                KnowledgeDocument.created_at,
                KnowledgeDocument.updated_at,
                KnowledgeDocument.last_verified_at,
            ).all()
        )

        # ---- messages: sources only (for citation attribution) ----------
        message_rows = self.db.query(
            ChatMessage.id,
            ChatMessage.session_id,
            ChatMessage.sources,
            ChatMessage.created_at,
        ).all()
        message_session: Dict[int, Optional[int]] = {}
        # doc_id -> list of citation events (created_at, session_id)
        citation_events: Dict[int, List[Tuple[Optional[datetime], Optional[int]]]] = defaultdict(list)
        for row in message_rows:
            mid = int(row.id)
            sid = int(row.session_id) if row.session_id is not None else None
            message_session[mid] = sid
            created = as_utc(row.created_at)
            for doc_id in message_doc_ids(row.sources):
                citation_events[doc_id].append((created, sid))

        # ---- traces: candidate doc ids only ------------------------------
        trace_rows = self.db.query(
            RetrievalTrace.id,
            RetrievalTrace.session_id,
            RetrievalTrace.message_id,
            RetrievalTrace.kb_candidates,
            RetrievalTrace.question,
            RetrievalTrace.created_at,
        ).all()
        for row in trace_rows:
            created = as_utc(row.created_at)
            sid = int(row.session_id) if row.session_id is not None else None
            if sid is None and row.message_id is not None:
                sid = message_session.get(int(row.message_id))
            for doc_id in candidate_doc_ids(row.kb_candidates):
                citation_events[doc_id].append((created, sid))

        # ---- active negative feedback linked to docs ---------------------
        negative_rows = (
            self.db.query(AnswerFeedback.knowledge_doc_id)
            .filter(
                AnswerFeedback.source == "answer",
                AnswerFeedback.is_active.is_(True),
                AnswerFeedback.kind == "not_helpful",
                AnswerFeedback.knowledge_doc_id.isnot(None),
            )
            .all()
        )
        negative_by_doc: Dict[int, int] = defaultdict(int)
        for row in negative_rows:
            did = _doc_id_from_value(row.knowledge_doc_id)
            if did is not None:
                negative_by_doc[did] += 1

        seven_ago = now - timedelta(days=7)

        def build_item(row: Any) -> Dict[str, Any]:
            doc_id = int(row.id)
            events = citation_events.get(doc_id, [])
            cited_count = len(events)
            session_ids = {sid for dt, sid in events if sid is not None}
            times = [dt for dt, _sid in events if dt is not None]
            last_cited_at = max(times) if times else None
            citations_7d = sum(1 for dt in times if seven_ago <= dt <= now)
            negative_count = int(negative_by_doc.get(doc_id, 0))
            last_verified_at = as_utc(row.last_verified_at)
            health_status, health_label = _health_for(
                cited_count=cited_count,
                negative_count=negative_count,
                last_verified_at=last_verified_at,
                now=now,
            )
            created_at = as_utc(row.created_at)
            age_days: Optional[int] = None
            if created_at is not None:
                age_days = max(0, (now - created_at).days)
            updated_at = as_utc(row.updated_at)
            return {
                "id": doc_id,
                "title": str(row.title or ""),
                "category": row.category,
                "doc_type": str(row.doc_type or "manual"),
                "status": str(row.status or "active"),
                "is_pinned": bool(row.is_pinned),
                "parent_id": int(row.parent_id) if row.parent_id is not None else None,
                "created_at": iso_utc(created_at),
                "updated_at": iso_utc(updated_at),
                "last_verified_at": iso_utc(last_verified_at),
                "cited_count": int(cited_count),
                "unique_session_count": len(session_ids),
                "citations_7d": int(citations_7d),
                "negative_count": negative_count,
                "last_cited_at": iso_utc(last_cited_at),
                "age_days": age_days,
                "health_status": health_status,
                "health_label": health_label,
                "_updated_raw": updated_at,
                "_verified_raw": last_verified_at,
            }

        all_items: List[Dict[str, Any]] = [build_item(row) for row in doc_rows]

        # ---- global summary (all docs) -----------------------------------
        total_all = len(all_items)
        active_count = sum(1 for item in all_items if item["status"] == "active")
        archived_count = sum(1 for item in all_items if item["status"] == "archived")
        cited_count_docs = sum(1 for item in all_items if item["cited_count"] > 0)
        with_negative = sum(1 for item in all_items if item["negative_count"] > 0)
        stale_cutoff = now - timedelta(days=30)
        stale_unused = sum(
            1
            for item in all_items
            if item["cited_count"] <= 0
            and (item["_updated_raw"] is None or item["_updated_raw"] < stale_cutoff)
        )
        unverified = sum(1 for item in all_items if item["_verified_raw"] is None)
        verified = sum(
            1
            for item in all_items
            if item["_verified_raw"] is not None and item["_verified_raw"] >= stale_cutoff
        )
        stale_unverified = sum(
            1
            for item in all_items
            if item["_verified_raw"] is not None and item["_verified_raw"] < stale_cutoff
        )
        cited_7d_docs = sum(1 for item in all_items if int(item["citations_7d"] or 0) > 0)
        summary = {
            "total": total_all,
            "active": active_count,
            "archived": archived_count,
            "cited": cited_count_docs,
            "uncited": max(0, total_all - cited_count_docs),
            "with_negative": with_negative,
            "stale_unused": stale_unused,
            "unverified": unverified,
            "verified": verified,
            "stale_unverified": stale_unverified,
            "cited_7d": cited_7d_docs,
        }

        # ---- filters ------------------------------------------------------
        q_cf = str(q).strip().casefold() if q is not None else ""
        category_filter = category if category not in (None, "") else None
        status_filter = status if status not in (None, "") else None
        parent_filter = int(parent_id) if parent_id is not None else None
        filtered: List[Dict[str, Any]] = []
        for item in all_items:
            if status_filter is not None:
                if item["status"] != status_filter:
                    continue
            elif item["status"] not in ("active", "archived"):
                continue
            if category_filter is not None and item["category"] != category_filter:
                continue
            if parent_filter is not None:
                if parent_filter == 0:
                    if item["parent_id"] is not None:
                        continue
                elif item["parent_id"] != parent_filter:
                    continue
            if q_cf:
                title_cf = item["title"].casefold()
                category_cf = str(item["category"] or "").casefold()
                if q_cf not in title_cf and q_cf not in category_cf:
                    continue
            filtered.append(item)

        # ---- sort ---------------------------------------------------------
        if sort == "updated_desc":
            filtered.sort(key=lambda it: (it["_updated_raw"] or _EPOCH_MIN, it["id"]), reverse=True)
        elif sort == "updated_asc":
            filtered.sort(key=lambda it: (it["_updated_raw"] or _EPOCH_MIN, it["id"]))
        elif sort == "cited_desc":
            filtered.sort(key=lambda it: (it["cited_count"], it["id"]), reverse=True)
        elif sort == "cited_asc":
            filtered.sort(key=lambda it: (it["cited_count"], it["id"]))
        elif sort == "negative_desc":
            filtered.sort(key=lambda it: (it["negative_count"], it["id"]), reverse=True)
        elif sort == "negative_asc":
            filtered.sort(key=lambda it: (it["negative_count"], it["id"]))
        elif sort == "title_asc":
            filtered.sort(key=lambda it: (it["title"].casefold(), it["id"]))

        total_filtered = len(filtered)
        offset = (page - 1) * page_size
        items_out: List[Dict[str, Any]] = []
        for item in filtered[offset : offset + page_size]:
            public = {key: value for key, value in item.items() if not key.startswith("_")}
            items_out.append(public)

        return {
            "items": items_out,
            "total": total_filtered,
            "page": page,
            "page_size": page_size,
            "summary": summary,
            "zero_hit_questions": self._zero_hit_questions(trace_rows=trace_rows, days=days, now=now),
            "days": days,
        }

    def _zero_hit_questions(
        self, *, trace_rows: Sequence[Any], days: int, now: datetime
    ) -> List[Dict[str, Any]]:
        """零命中问题 Top 20（按归一化后的 question 聚合）。"""

        if days > 0:
            today = now.date()
            start = datetime.combine(today - timedelta(days=days - 1), time.min, tzinfo=timezone.utc)
        else:
            start = None
        grouped: Dict[str, Dict[str, Any]] = {}
        for row in trace_rows:
            created = as_utc(row.created_at)
            if created is None or created > now:
                continue
            if start is not None and created < start:
                continue
            if _candidate_entries(row.kb_candidates):
                continue
            question = " ".join(str(row.question or "").split())
            if not question:
                continue
            trace_id = int(row.id)
            current = grouped.get(question)
            if current is None:
                grouped[question] = {
                    "question": question,
                    "frequency": 1,
                    "last_ts": created,
                    "recent_trace_id": trace_id,
                }
                continue
            current["frequency"] += 1
            if created > current["last_ts"] or (
                created == current["last_ts"] and trace_id > int(current["recent_trace_id"])
            ):
                current["last_ts"] = created
                current["recent_trace_id"] = trace_id
        ordered = sorted(
            grouped.values(),
            key=lambda item: (-item["frequency"], -item["last_ts"].timestamp(), item["question"]),
        )
        result: List[Dict[str, Any]] = []
        for item in ordered[:20]:
            result.append(
                {
                    "question": item["question"],
                    "frequency": int(item["frequency"]),
                    "last_asked_at": iso_utc(item["last_ts"]),
                    "recent_trace_id": int(item["recent_trace_id"]),
                }
            )
        return result

    # ------------------------------------------------------------------
    # batch operations
    # ------------------------------------------------------------------

    def batch(
        self,
        *,
        ids: Sequence[int],
        action: str,
        category: Optional[str] = None,
        operator: Any = None,
        request: Any = None,
    ) -> Dict[str, Any]:
        if action not in BATCH_ACTIONS:
            raise ValueError(f"unsupported action: {action}")
        if not isinstance(ids, (list, tuple)) or len(ids) == 0:
            raise ValueError("ids must be a non-empty list")
        if len(ids) > 200:
            raise ValueError("ids must contain at most 200 items")
        normalized_ids: List[int] = []
        seen: Set[int] = set()
        for raw_id in ids:
            if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id <= 0:
                raise ValueError("ids must be positive integers")
            if raw_id not in seen:
                seen.add(raw_id)
                normalized_ids.append(raw_id)

        new_category: Optional[str] = None
        if action == "set_category":
            new_category = str(category).strip() if category is not None else ""
            if not new_category:
                raise ValueError("category is required for set_category")
            if len(new_category) > 64:
                raise ValueError("category must be at most 64 characters")

        docs = (
            self.db.query(KnowledgeDocument)
            .filter(KnowledgeDocument.id.in_(normalized_ids))
            .all()
        )
        docs_by_id = {int(doc.id): doc for doc in docs}
        now = utc_now()
        for doc_id in normalized_ids:
            doc = docs_by_id.get(doc_id)
            if doc is None:
                continue
            if action == "pin":
                doc.is_pinned = True
            elif action == "unpin":
                doc.is_pinned = False
            elif action == "archive":
                doc.status = "archived"
            elif action == "activate":
                doc.status = "active"
            elif action == "set_category":
                doc.category = new_category
            elif action == "verify":
                doc.last_verified_at = now
        updated = len(docs_by_id)
        skipped = len(normalized_ids) - updated

        if docs_by_id:
            self.db.commit()
        result_items: List[Dict[str, Any]] = []
        for doc_id in normalized_ids:
            doc = docs_by_id.get(doc_id)
            if doc is None:
                continue
            result_items.append(
                {
                    "id": int(doc.id),
                    "status": str(doc.status or ""),
                    "is_pinned": bool(doc.is_pinned),
                    "category": doc.category,
                }
            )

        detail: Dict[str, Any] = {
            "action": action,
            "ids": normalized_ids,
            "updated": updated,
        }
        if action == "set_category":
            detail["category"] = new_category
        record_operation(
            self.db,
            operator,
            "knowledge.batch_ops",
            target_type="knowledge",
            detail=detail,
            request=request,
        )
        # record_operation commits internally; commit again so document writes are guaranteed persisted
        self.db.commit()
        return {
            "ok": True,
            "updated": updated,
            "skipped": skipped,
            "items": result_items,
        }


__all__ = ["KnowledgeOpsService", "SORT_KEYS", "BATCH_ACTIONS"]
