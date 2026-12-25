"""知识候选服务：用户提交（服务端取真实来源快照）→ 管理员人工审核 → 入库。

职责边界：
- 归属只取认证 ``user_id``，来源（收藏/诊断任务/回答）必须真实存在且属于
  当前用户；跨用户/不存在统一 404，不泄露存在性。
- 提交请求里的正文/归属字段一律忽略，正文只从数据库中的真实来源复制快照。
- 候选初始 ``pending``，此时不创建任何 ``KnowledgeDocument``，不进入检索。
- 只有管理员 ``approve`` 才在真实事务中调用 ``KnowledgeService.create``
  创建文档、做规范化（分节/元信息），再用 ``KnowledgeIndexStateService``
  登记索引状态；文档创建或规范化失败时清理已建文档并保持候选 pending。
- 索引失败不伪报成功：审核结果仍为 approved（文档真实存在），但
  ``index_state=failed`` 且保留脱敏后的 ``index_error``。
- 重复审核同一终态幂等返回；相反终态返回 409；审核备注、审核人、时间持久化。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models import (
    CANDIDATE_SOURCE_TYPES,
    CANDIDATE_STATUS_APPROVED,
    CANDIDATE_STATUS_LABELS,
    CANDIDATE_STATUS_PENDING,
    CANDIDATE_STATUS_REJECTED,
    CANDIDATE_STATUSES,
    SOURCE_TYPE_ANSWER,
    SOURCE_TYPE_FAVORITE,
    SOURCE_TYPE_TASK,
    Analysis,
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    KnowledgeCandidate,
    KnowledgeDocument,
    KnowledgeDocumentMeta,
    KnowledgeIndexState,
    KnowledgeSection,
    Log,
    User,
    UserFavorite,
)
from app.services.knowledge.index_state_service import (
    KnowledgeIndexStateService,
    sanitize_index_error,
)
from app.services.knowledge.knowledge_service import KnowledgeService

logger = get_logger(__name__)

CANDIDATE_TITLE_MAX = 200
CANDIDATE_NOTE_MAX = 1000
CANDIDATE_REVIEW_NOTE_MAX = 1000
CANDIDATE_CONTENT_MAX = 20000
CANDIDATE_QUESTION_MAX = 2000
CANDIDATE_DOC_TYPE = "manual"
CANDIDATE_DOC_CATEGORY = "knowledge_candidate"
CANDIDATE_DOC_SOURCE = "knowledge_candidate"
REVIEW_DECISIONS = ("approve", "reject")


class CandidateError(ValueError):
    """知识候选业务错误（API 层按 status_code 映射为 HTTP 错误）。"""

    status_code = 400

    def __init__(self, detail: str, status_code: Optional[int] = None) -> None:
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        super().__init__(detail)


class CandidateNotFound(CandidateError):
    status_code = 404


class CandidateValidationError(CandidateError):
    status_code = 400


class CandidateConflict(CandidateError):
    status_code = 409


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat()


def _clip(text: Optional[Any], limit: int) -> Optional[str]:
    if text is None:
        return None
    value = str(text).strip()
    if not value:
        return None
    return value[:limit]


class KnowledgeCandidateService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # 请求字段校验
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_source_type(value: Any) -> str:
        if not isinstance(value, str):
            raise CandidateValidationError("source_type 必须是 favorite / task / answer 之一")
        source_type = value.strip()
        if source_type not in CANDIDATE_SOURCE_TYPES:
            raise CandidateValidationError("source_type 必须是 favorite / task / answer 之一")
        return source_type

    @staticmethod
    def _parse_positive_int(value: Any, field: str, *, message: str) -> int:
        if isinstance(value, bool):
            raise CandidateValidationError(message)
        if isinstance(value, str):
            text = value.strip()
            if not text.isdigit():
                raise CandidateValidationError(message)
            parsed = int(text)
        elif isinstance(value, int):
            parsed = value
        else:
            raise CandidateValidationError(message)
        if parsed <= 0:
            raise CandidateValidationError(message)
        return parsed

    @staticmethod
    def _parse_title(value: Any) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise CandidateValidationError("title 必须为字符串")
        title = value.strip()
        if len(title) > CANDIDATE_TITLE_MAX:
            raise CandidateValidationError(
                f"title 长度不能超过{CANDIDATE_TITLE_MAX}个字符"
            )
        return title or None

    @staticmethod
    def _parse_note(value: Any, *, max_len: int, field: str) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise CandidateValidationError(f"{field} 必须为字符串")
        note = value.strip()
        if len(note) > max_len:
            raise CandidateValidationError(
                f"{field} 长度不能超过{max_len}个字符"
            )
        return note or None

    @staticmethod
    def _parse_status_filter(status: Optional[str]) -> Optional[str]:
        if status is None:
            return None
        if not isinstance(status, str):
            raise CandidateValidationError(
                "status 必须是 pending / approved / rejected 之一"
            )
        value = status.strip()
        if value == "":
            return None
        if value not in CANDIDATE_STATUSES:
            raise CandidateValidationError(
                "status 必须是 pending / approved / rejected 之一"
            )
        return value

    @staticmethod
    def _parse_page(page: Any, page_size: Any) -> tuple[int, int]:
        if isinstance(page, bool) or isinstance(page_size, bool):
            raise CandidateValidationError("分页参数不合法")
        try:
            page_value = int(page)
            page_size_value = int(page_size)
        except (TypeError, ValueError) as exc:
            raise CandidateValidationError("分页参数不合法") from exc
        if page_value < 1 or page_size_value < 1 or page_size_value > 100:
            raise CandidateValidationError("分页参数不合法")
        return page_value, page_size_value

    # ------------------------------------------------------------------
    # 来源读取（只按认证 user_id + 真实记录）
    # ------------------------------------------------------------------

    def _load_source_snapshot(
        self, user_id: int, source_type: str, source_id: int,
    ) -> tuple[str, Optional[str], Optional[str]]:
        """返回 (正文, 问题上下文, 默认标题)；来源不存在/不属于当前用户 → 404。"""
        if source_type == SOURCE_TYPE_FAVORITE:
            favorite = (
                self.db.query(UserFavorite)
                .filter(
                    UserFavorite.id == source_id,
                    UserFavorite.user_id == user_id,
                )
                .first()
            )
            if favorite is None:
                raise CandidateNotFound("来源不存在或无权访问")
            return (
                str(favorite.content or ""),
                favorite.question,
                favorite.title,
            )
        if source_type == SOURCE_TYPE_TASK:
            # 任务来源只认当前用户已完成的真实 Analysis（diagnostic_tasks 已废弃，
            # 仅保留历史数据兼容，不再作为候选来源）。
            row = (
                self.db.query(Analysis, Log)
                .outerjoin(Log, Log.id == Analysis.log_id)
                .filter(
                    Analysis.id == source_id,
                    Analysis.owner_id == user_id,
                    Analysis.status == "completed",
                )
                .first()
            )
            if row is None:
                raise CandidateNotFound("来源不存在或无权访问")
            analysis, log = row
            title = ""
            for candidate in (
                analysis.user_query,
                log.filename if log is not None else None,
            ):
                normalized = re.sub(r"\s+", " ", str(candidate or "")).strip()
                if normalized:
                    title = normalized
                    break
            if not title:
                title = f"日志分析 #{int(analysis.id)}"
            if len(title) > CANDIDATE_TITLE_MAX:
                title = title[: CANDIDATE_TITLE_MAX - 1].rstrip() + "…"
            return (
                str(analysis.summary or ""),
                title,
                title,
            )
        # answer：回答必须属于当前用户拥有的会话，且角色为 assistant
        row = (
            self.db.query(ChatMessage, ChatSession)
            .join(ChatSession, ChatSession.id == ChatMessage.session_id)
            .filter(
                ChatMessage.id == source_id,
                ChatSession.user_id == user_id,
            )
            .first()
        )
        if row is None:
            raise CandidateNotFound("来源不存在或无权访问")
        message, _session = row
        if (message.role or "").strip().lower() != "assistant":
            raise CandidateNotFound("来源不存在或无权访问")
        previous_question = (
            self.db.query(ChatMessage)
            .filter(
                ChatMessage.session_id == message.session_id,
                ChatMessage.role == "user",
                ChatMessage.id < message.id,
            )
            .order_by(ChatMessage.id.desc())
            .first()
        )
        return (
            str(message.content or ""),
            previous_question.content if previous_question is not None else None,
            None,
        )

    @staticmethod
    def _derive_title(
        explicit: Optional[str],
        default_title: Optional[str],
        question: Optional[str],
        content: str,
    ) -> str:
        if explicit:
            return explicit
        for candidate in (default_title, question):
            cleaned = str(candidate or "").strip().replace("\n", " ")
            if cleaned:
                return cleaned[:CANDIDATE_TITLE_MAX]
        first_line = next(
            (line.strip() for line in content.splitlines() if line.strip()),
            "",
        )
        return (first_line or "知识候选")[:CANDIDATE_TITLE_MAX]

    # ------------------------------------------------------------------
    # 用户侧
    # ------------------------------------------------------------------

    def submit(self, user_id: int, data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """提交知识候选（初始 pending；正文只取服务端快照）。"""
        payload = data if isinstance(data, dict) else {}
        source_type = self._parse_source_type(payload.get("source_type"))
        source_id = self._parse_positive_int(
            payload.get("source_id"),
            "source_id",
            message="source_id 必须为正整数",
        )
        explicit_title = self._parse_title(payload.get("title"))
        note = self._parse_note(
            payload.get("note"), max_len=CANDIDATE_NOTE_MAX, field="note",
        )

        raw_content, raw_question, default_title = self._load_source_snapshot(
            user_id, source_type, source_id,
        )
        # 请求体里的 content / user_id / status 等字段一律忽略：
        # 正文只来自上面的真实来源快照。
        content = raw_content.strip()
        if not content:
            raise CandidateValidationError("来源内容为空，无法提交知识候选")
        if len(content) > CANDIDATE_CONTENT_MAX:
            raise CandidateValidationError(
                f"来源内容超过{CANDIDATE_CONTENT_MAX}个字符，暂不适合作为知识候选"
            )
        question = _clip(raw_question, CANDIDATE_QUESTION_MAX)
        title = self._derive_title(explicit_title, default_title, question, content)

        duplicate = (
            self.db.query(KnowledgeCandidate.id)
            .filter(
                KnowledgeCandidate.user_id == user_id,
                KnowledgeCandidate.source_type == source_type,
                KnowledgeCandidate.source_id == source_id,
                KnowledgeCandidate.status == CANDIDATE_STATUS_PENDING,
            )
            .first()
        )
        if duplicate is not None:
            raise CandidateConflict("该来源已有待审核的知识候选，请勿重复提交")

        now = _utcnow()
        record = KnowledgeCandidate(
            user_id=user_id,
            source_type=source_type,
            source_id=source_id,
            title=title,
            content=content,
            question=question,
            note=note,
            status=CANDIDATE_STATUS_PENDING,
            pending_dedupe_key=f"u{user_id}:{source_type}:{source_id}",
            knowledge_doc_id=None,
            reviewer_id=None,
            reviewed_at=None,
            review_note=None,
            created_at=now,
            updated_at=now,
        )
        self.db.add(record)
        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            # 并发重复提交由唯一键兜底：统一按冲突返回。
            raise CandidateConflict("该来源已有待审核的知识候选，请勿重复提交") from exc
        self.db.refresh(record)
        return self._user_item(record)

    def list_mine(
        self,
        user_id: int,
        *,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        status_filter = self._parse_status_filter(status)
        page_value, page_size_value = self._parse_page(page, page_size)
        query = self.db.query(KnowledgeCandidate).filter(
            KnowledgeCandidate.user_id == user_id
        )
        if status_filter is not None:
            query = query.filter(KnowledgeCandidate.status == status_filter)
        total = int(query.count())
        rows = (
            query.order_by(KnowledgeCandidate.created_at.desc(), KnowledgeCandidate.id.desc())
            .offset((page_value - 1) * page_size_value)
            .limit(page_size_value)
            .all()
        )
        states = self._index_states(rows)
        return {
            "items": [self._user_item(r, states=states) for r in rows],
            "total": total,
            "page": page_value,
            "page_size": page_size_value,
            "has_more": page_value * page_size_value < total,
        }

    # ------------------------------------------------------------------
    # 管理侧
    # ------------------------------------------------------------------

    def list_for_admin(
        self,
        *,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        status_filter = self._parse_status_filter(status)
        page_value, page_size_value = self._parse_page(page, page_size)
        query = self.db.query(KnowledgeCandidate)
        if status_filter is not None:
            query = query.filter(KnowledgeCandidate.status == status_filter)
        total = int(query.count())
        rows = (
            query.order_by(KnowledgeCandidate.created_at.desc(), KnowledgeCandidate.id.desc())
            .offset((page_value - 1) * page_size_value)
            .limit(page_size_value)
            .all()
        )
        return {
            "items": self._admin_items(rows),
            "total": total,
            "page": page_value,
            "page_size": page_size_value,
            "has_more": page_value * page_size_value < total,
        }

    def review(
        self,
        candidate_id: Any,
        decision: Any,
        *,
        note: Optional[str] = None,
        reviewer_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """人工审核：approve 入库并登记索引状态；reject 仅改状态不建文档。"""
        record_id = self._parse_positive_int(
            candidate_id,
            "candidate_id",
            message="知识候选不存在",
        )
        record = (
            self.db.query(KnowledgeCandidate)
            .filter(KnowledgeCandidate.id == record_id)
            .first()
        )
        if record is None:
            raise CandidateNotFound("知识候选不存在")
        if not isinstance(decision, str) or decision.strip() not in REVIEW_DECISIONS:
            raise CandidateValidationError("decision 必须是 approve 或 reject")
        decision_value = decision.strip()
        review_note = self._parse_note(
            note, max_len=CANDIDATE_REVIEW_NOTE_MAX, field="note",
        )

        if record.status == CANDIDATE_STATUS_APPROVED:
            if decision_value == "approve":
                return {"ok": True, "item": self._admin_item(record)}
            raise CandidateConflict("该候选已通过审核，不能驳回")
        if record.status == CANDIDATE_STATUS_REJECTED:
            if decision_value == "reject":
                return {"ok": True, "item": self._admin_item(record)}
            raise CandidateConflict("该候选已驳回，不能通过审核")
        if record.status != CANDIDATE_STATUS_PENDING:
            raise CandidateConflict("该候选当前状态不可审核")

        if decision_value == "reject":
            now = _utcnow()
            record.status = CANDIDATE_STATUS_REJECTED
            record.reviewer_id = reviewer_id
            record.reviewed_at = now
            record.review_note = review_note
            record.pending_dedupe_key = None
            record.updated_at = now
            self.db.commit()
            self.db.refresh(record)
            return {"ok": True, "item": self._admin_item(record)}

        return {"ok": True, "item": self._approve(record, reviewer_id, review_note)}

    def _approve(
        self,
        record: KnowledgeCandidate,
        reviewer_id: Optional[int],
        review_note: Optional[str],
    ) -> Dict[str, Any]:
        doc_id: Optional[int] = None
        try:
            doc = KnowledgeService(self.db).create(
                {
                    "title": record.title[:CANDIDATE_TITLE_MAX] or "知识候选",
                    "content": record.content,
                    "doc_type": CANDIDATE_DOC_TYPE,
                    "category": CANDIDATE_DOC_CATEGORY,
                    "source": CANDIDATE_DOC_SOURCE,
                    "status": "active",
                },
                auto_index=False,
            )
            doc_id = int(doc.id)
            self._standardize_document(doc_id)
        except Exception as exc:  # noqa: BLE001 - 失败必须清理并保持 pending
            logger.warning(
                "[KnowledgeCandidateService] approve candidate %s failed at ingest: %s",
                record.id, exc,
            )
            self._cleanup_failed_document(doc_id)
            raise CandidateError(
                f"批准失败，知识文档未能入库：{sanitize_index_error(exc)}",
                status_code=500,
            ) from exc

        now = _utcnow()
        record.status = CANDIDATE_STATUS_APPROVED
        record.knowledge_doc_id = doc_id
        record.reviewer_id = reviewer_id
        record.reviewed_at = now
        record.review_note = review_note
        record.pending_dedupe_key = None
        record.updated_at = now
        try:
            self.db.commit()
        except Exception as exc:  # noqa: BLE001 - 状态写不进则不能留下孤儿文档
            logger.warning(
                "[KnowledgeCandidateService] approve candidate %s failed at status commit: %s",
                record.id, exc,
            )
            self.db.rollback()
            self._cleanup_failed_document(doc_id)
            raise CandidateError(
                f"批准失败，审核状态未能保存：{sanitize_index_error(exc)}",
                status_code=500,
            ) from exc
        self.db.refresh(record)

        # 「审核通过」只代表文档已入库；是否可被检索由独立索引状态如实表达。
        try:
            KnowledgeIndexStateService(self.db).index_document(doc_id)
        except Exception as exc:  # noqa: BLE001 - 索引异常不把已入库文档改写为失败
            logger.exception(
                "[KnowledgeCandidateService] index candidate doc %s failed: %s",
                doc_id, exc,
            )
            try:
                KnowledgeIndexStateService(self.db).mark_failed(doc_id, exc)
            except Exception:  # noqa: BLE001 - 连失败状态都写不进时保留真实查询结果
                logger.exception(
                    "[KnowledgeCandidateService] persist failed index state for doc %s failed",
                    doc_id,
                )
        return self._admin_item(record)

    def _standardize_document(self, doc_id: int) -> None:
        """规范化已入库文档（分节 + 元信息）；失败抛出由调用方清理回滚。"""
        from app.services.knowledge.document_meta_service import (
            KnowledgeDocumentMetaService,
            KnowledgeSectionService,
        )
        from app.services.knowledge.format_service import KnowledgeFormatService
        from app.services.knowledge.section_parser import SectionParser

        doc = KnowledgeService(self.db).get(doc_id)
        parsed = SectionParser.parse(doc.content or "", doc.doc_type)
        KnowledgeSectionService(self.db).replace(doc_id, parsed)
        KnowledgeDocumentMetaService(self.db).upsert(
            doc_id,
            {
                "template_key": doc.doc_type,
                "quality_score": KnowledgeFormatService().preview(
                    doc.content or "", doc.doc_type, doc.title,
                ).get("quality_score", 0.0),
                "content_hash": KnowledgeDocumentMetaService.compute_hash(
                    doc.content or ""
                ),
            },
        )

    def _cleanup_failed_document(self, doc_id: Optional[int]) -> None:
        """清理入库/规范化中途失败产生的文档痕迹，避免半成品进入知识库。"""
        try:
            self.db.rollback()
        except Exception:  # noqa: BLE001
            pass
        if doc_id is None:
            return
        try:
            self.db.query(KnowledgeSection).filter(
                KnowledgeSection.doc_id == doc_id
            ).delete(synchronize_session=False)
            self.db.query(KnowledgeDocumentMeta).filter(
                KnowledgeDocumentMeta.doc_id == doc_id
            ).delete(synchronize_session=False)
            self.db.query(KnowledgeIndexState).filter(
                KnowledgeIndexState.doc_id == doc_id
            ).delete(synchronize_session=False)
            self.db.query(KnowledgeDocument).filter(
                KnowledgeDocument.id == doc_id
            ).delete(synchronize_session=False)
            self.db.commit()
        except Exception as exc:  # noqa: BLE001 - 清理失败只能记录，候选仍未审核通过
            logger.exception(
                "[KnowledgeCandidateService] cleanup failed doc %s failed: %s",
                doc_id, exc,
            )
            try:
                self.db.rollback()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    # 序列化投影
    # ------------------------------------------------------------------

    def _index_states(self, records: List[KnowledgeCandidate]) -> Dict[int, KnowledgeIndexState]:
        doc_ids = [int(r.knowledge_doc_id) for r in records if r.knowledge_doc_id]
        if not doc_ids:
            return {}
        rows = (
            self.db.query(KnowledgeIndexState)
            .filter(KnowledgeIndexState.doc_id.in_(doc_ids))
            .all()
        )
        return {int(row.doc_id): row for row in rows}

    @staticmethod
    def _status_label(status: Optional[str]) -> str:
        return CANDIDATE_STATUS_LABELS.get(str(status or ""), str(status or ""))

    def _user_item(
        self,
        record: KnowledgeCandidate,
        *,
        states: Optional[Dict[int, KnowledgeIndexState]] = None,
    ) -> Dict[str, Any]:
        state_map = states or {}
        state_row = (
            state_map.get(int(record.knowledge_doc_id))
            if record.knowledge_doc_id is not None
            else None
        )
        return {
            "id": record.id,
            "source_type": record.source_type,
            "source_id": record.source_id,
            "title": record.title,
            "content": record.content,
            "question": record.question,
            "note": record.note,
            "status": record.status,
            "status_label": self._status_label(record.status),
            "knowledge_doc_id": record.knowledge_doc_id,
            "has_knowledge_doc": record.knowledge_doc_id is not None,
            "index_state": state_row.state if state_row is not None else None,
            "review_note": record.review_note,
            "reviewed_at": _iso(record.reviewed_at),
            "created_at": _iso(record.created_at),
            "updated_at": _iso(record.updated_at),
        }

    def _admin_items(self, records: List[KnowledgeCandidate]) -> List[Dict[str, Any]]:
        if not records:
            return []
        user_ids = {int(r.user_id) for r in records if r.user_id is not None}
        user_ids |= {
            int(r.reviewer_id) for r in records if r.reviewer_id is not None
        }
        users: Dict[int, str] = {}
        if user_ids:
            rows = (
                self.db.query(User.id, User.username)
                .filter(User.id.in_(sorted(user_ids)))
                .all()
            )
            users = {int(uid): username for uid, username in rows}
        states = self._index_states(records)
        items: List[Dict[str, Any]] = []
        for record in records:
            state_row = (
                states.get(int(record.knowledge_doc_id))
                if record.knowledge_doc_id is not None
                else None
            )
            items.append(
                {
                    "id": record.id,
                    "user_id": record.user_id,
                    "username": users.get(int(record.user_id)) if record.user_id is not None else None,
                    "source_type": record.source_type,
                    "source_id": record.source_id,
                    "title": record.title,
                    "content": record.content,
                    "question": record.question,
                    "note": record.note,
                    "status": record.status,
                    "status_label": self._status_label(record.status),
                    "knowledge_doc_id": record.knowledge_doc_id,
                    "has_knowledge_doc": record.knowledge_doc_id is not None,
                    "reviewer_id": record.reviewer_id,
                    "reviewer_name": (
                        users.get(int(record.reviewer_id))
                        if record.reviewer_id is not None else None
                    ),
                    "reviewed_at": _iso(record.reviewed_at),
                    "review_note": record.review_note,
                    "index_state": state_row.state if state_row is not None else None,
                    "index_error": state_row.last_error if state_row is not None else None,
                    "created_at": _iso(record.created_at),
                    "updated_at": _iso(record.updated_at),
                }
            )
        return items

    def _admin_item(self, record: KnowledgeCandidate) -> Dict[str, Any]:
        return self._admin_items([record])[0]
