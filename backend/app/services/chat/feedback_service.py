"""回答反馈服务 — 提交、内容审核队列、质量统计。

一张表（`answer_feedbacks`）承载两类数据，质量统计才能在同一口径下对比：

- `kind='helpful'`     用户点了「有帮助」，直接计入统计，不进入审核队列。
- `kind='not_helpful'` 用户点了「无帮助」并提交了类型（+ 可选文本），
  同时以 `status='pending'` 进入内容审核队列。

审核队列把两类待审内容合并在同一列表里，用 `source` 字段区分：

- `source='feedback'` 用户「无帮助」反馈。
- `source='distill'`  用户点「已解决」后蒸馏出的知识候选
  （即原「知识自进化审核」tab，`knowledge_diagnosis_profiles.status='draft'`）。

审核通过的要求是「符合目标知识条目类型的格式」：先用
`KnowledgeFormatService.preview()` 按目标 doc_type 的模板校验，存在
`level='error'` 的 issue 就拒绝通过并回传问题清单，符合的才落库成知识条目。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models import (
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    KnowledgeDocument,
    User,
)
from app.models.chat.feedback import (
    KIND_HELPFUL,
    KIND_NOT_HELPFUL,
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    feedback_type_label,
    feedback_types,
    normalize_feedback_type,
)
from app.services.knowledge.format_service import KnowledgeFormatService
from app.services.knowledge.knowledge_service import KnowledgeService
from app.services.knowledge.profile_service import KnowledgeProfileService
from app.services.knowledge.validator import ERROR

logger = get_logger(__name__)

# 审核队列来源
SOURCE_FEEDBACK = "feedback"
SOURCE_DISTILL = "distill"

# 审核状态 ↔ 自进化剧本状态。审核页统一用 pending/approved/rejected
# 表达，剧本侧落在 draft/active/archived，两者互查时依赖下面两张表。
_REVIEW_TO_PROFILE_STATUS = {
    STATUS_PENDING: "draft",
    STATUS_APPROVED: "active",
    STATUS_REJECTED: "archived",
}
_PROFILE_TO_REVIEW_STATUS = {v: k for k, v in _REVIEW_TO_PROFILE_STATUS.items()}


class ReviewNotFound(ValueError):
    """审核项不存在（API 层映射为 404）。"""


class ReviewConflict(ValueError):
    """审核项当前状态不允许该操作（API 层映射为 400）。"""


# 上下文快照长度上限（够审核判断，又不把整篇回答塞进库里）
_QUESTION_MAX = 2000
_ANSWER_MAX = 4000
_TITLE_MAX = 120


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _truncate(text: Optional[str], limit: int) -> Optional[str]:
    if text is None:
        return None
    value = str(text).strip()
    if not value:
        return None
    return value[:limit]


def _as_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """统一成 naive UTC 便于与无时区列比较。"""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


# 质量统计的「全部」时间窗固定展示最近 12 个月
STATS_MONTH_SPAN = 12


def _local_midnight(moment: datetime) -> datetime:
    """服务器本地时区当天 00:00（带时区），为「当天 / 近 N 天」提供对齐起点。

    时间窗必须对齐自然日，否则滚动窗口会把昨天的数据算进今天，
    与界面上「当天」「近 N 天」的语义不一致。
    """
    local = moment.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def _stats_buckets(days: int, now: datetime) -> Tuple[str, List[Tuple[str, str, datetime]]]:
    """按时间范围生成 (粒度, [(key, label, bucket 起点 UTC)])。

    - days == 1（当天）：按小时，固定 24 格 00:00~23:00
    - days == 3/7/30：按天
    - days == 0（全部）：按月，固定最近 12 个月
    """
    if days <= 0:
        local_now = now.astimezone()
        total = local_now.year * 12 + (local_now.month - 1)
        buckets: List[Tuple[str, str, datetime]] = []
        for offset in range(STATS_MONTH_SPAN - 1, -1, -1):
            index = total - offset
            year, month = index // 12, index % 12 + 1
            start = datetime(year, month, 1, tzinfo=local_now.tzinfo)
            buckets.append((
                f"{year:04d}-{month:02d}",
                f"{year:04d}-{month:02d}",
                start.astimezone(timezone.utc),
            ))
        return "month", buckets

    if days == 1:
        start_local = _local_midnight(now)
        hourly: List[Tuple[str, str, datetime]] = []
        for hour in range(24):
            begin = start_local + timedelta(hours=hour)
            hourly.append((
                begin.strftime("%Y-%m-%d %H:00"),
                f"{hour:02d}:00",
                begin.astimezone(timezone.utc),
            ))
        return "hour", hourly

    start_local = _local_midnight(now) - timedelta(days=max(1, days) - 1)
    daily: List[Tuple[str, str, datetime]] = []
    for offset in range(max(1, days)):
        begin = start_local + timedelta(days=offset)
        daily.append((
            begin.strftime("%Y-%m-%d"),
            begin.strftime("%m-%d"),
            begin.astimezone(timezone.utc),
        ))
    return "day", daily


def _bucket_key_for(moment: datetime, granularity: str) -> str:
    local = moment.astimezone()
    if granularity == "hour":
        return local.strftime("%Y-%m-%d %H:00")
    if granularity == "month":
        return local.strftime("%Y-%m")
    return local.strftime("%Y-%m-%d")


class FeedbackService:
    """反馈提交 + 内容审核 + 质量统计。"""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # 对话侧：提交反馈
    # ------------------------------------------------------------------

    def submit(
        self,
        user_id: Optional[int],
        session_id: Optional[int],
        message_id: Optional[int],
        kind: str,
        type_code: Optional[str] = None,
        content: Optional[str] = None,
    ) -> Dict[str, Any]:
        """记录一次反馈。

        「有帮助」重复点击不重复计数：同一条消息只保留一条 helpful 记录。
        「无帮助」每次提交都新建一行（用户可能改类型再提一次），并把该消息
        上仍待审核的旧记录置为已驳回，避免审核队列堆积重复项。
        """
        kind = KIND_HELPFUL if kind == KIND_HELPFUL else KIND_NOT_HELPFUL
        # message_id 指向 chat_messages.id（数据库主键）。前端曾经把毫秒时间戳
        # 当 id 传上来，超 int32 会让 INSERT 抛 NumericValueOutOfRange 变成 500，
        # 这里统一兜成「未关联消息」，反馈照常入库。
        if message_id is not None and not (-2_147_483_648 <= message_id <= 2_147_483_647):
            message_id = None
        question, answer = self._snapshot_context(session_id, message_id)

        if kind == KIND_HELPFUL:
            return self._submit_helpful(
                user_id, session_id, message_id, question, answer,
            )
        return self._submit_not_helpful(
            user_id, session_id, message_id, type_code, content, question, answer,
        )

    def _submit_helpful(
        self,
        user_id: Optional[int],
        session_id: Optional[int],
        message_id: Optional[int],
        question: Optional[str],
        answer: Optional[str],
    ) -> Dict[str, Any]:
        existing = None
        if message_id is not None:
            existing = (
                self.db.query(AnswerFeedback)
                .filter(
                    AnswerFeedback.message_id == message_id,
                    AnswerFeedback.kind == KIND_HELPFUL,
                )
                .first()
            )
        if existing is not None:
            existing.user_id = user_id or existing.user_id
            existing.session_id = session_id or existing.session_id
            existing.updated_at = _utcnow()
            self.db.commit()
            self.db.refresh(existing)
            record = existing
        else:
            record = AnswerFeedback(
                session_id=session_id,
                message_id=message_id,
                user_id=user_id,
                kind=KIND_HELPFUL,
                status=STATUS_APPROVED,  # 有帮助不进入审核队列
                question=question,
                answer_excerpt=answer,
            )
            self.db.add(record)
            self.db.commit()
            self.db.refresh(record)
        return {"ok": True, "id": record.id, "kind": record.kind}

    def _submit_not_helpful(
        self,
        user_id: Optional[int],
        session_id: Optional[int],
        message_id: Optional[int],
        type_code: Optional[str],
        content: Optional[str],
        question: Optional[str],
        answer: Optional[str],
    ) -> Dict[str, Any]:
        code = normalize_feedback_type(type_code)
        # 同一条消息上仍待审核的旧反馈作废，避免审核队列出现重复项
        if message_id is not None:
            self.db.query(AnswerFeedback).filter(
                AnswerFeedback.message_id == message_id,
                AnswerFeedback.kind == KIND_NOT_HELPFUL,
                AnswerFeedback.status == STATUS_PENDING,
            ).update(
                {
                    AnswerFeedback.status: STATUS_REJECTED,
                    AnswerFeedback.reject_reason: "用户重新提交了反馈",
                    AnswerFeedback.updated_at: _utcnow(),
                },
                synchronize_session=False,
            )

        record = AnswerFeedback(
            session_id=session_id,
            message_id=message_id,
            user_id=user_id,
            kind=KIND_NOT_HELPFUL,
            type_code=code,
            type_label=feedback_type_label(code),
            content=_truncate(content, 2000),
            question=question,
            answer_excerpt=answer,
            status=STATUS_PENDING,
        )
        self.db.add(record)
        self.db.commit()
        self.db.refresh(record)
        return {
            "ok": True,
            "id": record.id,
            "kind": record.kind,
            "type_code": record.type_code,
            "type_label": record.type_label,
            "status": record.status,
        }

    def _snapshot_context(
        self, session_id: Optional[int], message_id: Optional[int],
    ) -> Tuple[Optional[str], Optional[str]]:
        """取该回答及其上一条用户提问，作为审核/统计用的上下文快照。"""
        if session_id is None or message_id is None:
            return None, None
        message = (
            self.db.query(ChatMessage)
            .filter(
                ChatMessage.id == message_id,
                ChatMessage.session_id == session_id,
            )
            .first()
        )
        if message is None:
            return None, None
        answer = _truncate(message.content, _ANSWER_MAX)
        question = (
            self.db.query(ChatMessage)
            .filter(
                ChatMessage.session_id == session_id,
                ChatMessage.role == "user",
                ChatMessage.id < message_id,
            )
            .order_by(ChatMessage.id.desc())
            .first()
        )
        return _truncate(question.content if question else None, _QUESTION_MAX), answer

    # ------------------------------------------------------------------
    # 管理侧：审核队列（反馈 + 蒸馏候选合并）
    # ------------------------------------------------------------------

    def list_review_items(
        self,
        page: int = 1,
        page_size: int = 20,
        status: Optional[str] = None,
        source: Optional[str] = None,
        type_code: Optional[str] = None,
        keyword: Optional[str] = None,
    ) -> Dict[str, Any]:
        """合并两类内容，按创建时间倒序分页。

        `status` 是审核页的展示状态（pending / approved / rejected），
        对反馈记录是表字段直比，对自进化候选映射为剧本状态
        （pending→draft、approved→active、rejected→archived）。
        不传 `status` 时返回全部状态：已驳回的行不会因为默认过滤而消失。
        """
        rows: List[Dict[str, Any]] = []
        if source in (None, "", SOURCE_FEEDBACK):
            rows.extend(self._feedback_rows(status, type_code, keyword))
        if source in (None, "", SOURCE_DISTILL):
            rows.extend(self._distill_rows(keyword, status))

        # 合并后统一排序：时间倒序，时间缺失的排最后
        rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
        total = len(rows)
        start = max(0, (page - 1) * page_size)
        items = rows[start:start + page_size]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "type_options": feedback_types(),
        }

    def _feedback_rows(
        self,
        status: Optional[str],
        type_code: Optional[str],
        keyword: Optional[str],
    ) -> List[Dict[str, Any]]:
        query = self.db.query(AnswerFeedback, ChatSession.title, User.username).outerjoin(
            ChatSession, AnswerFeedback.session_id == ChatSession.id
        ).outerjoin(User, AnswerFeedback.user_id == User.id)
        query = query.filter(AnswerFeedback.kind == KIND_NOT_HELPFUL)
        if status:
            query = query.filter(AnswerFeedback.status == status)
        if type_code:
            query = query.filter(AnswerFeedback.type_code == type_code)
        if keyword:
            like = f"%{keyword}%"
            query = query.filter(
                (AnswerFeedback.question.ilike(like))
                | (AnswerFeedback.content.ilike(like))
                | (AnswerFeedback.answer_excerpt.ilike(like))
            )

        items: List[Dict[str, Any]] = []
        for record, session_title, username in query.all():
            created = _as_naive_utc(record.created_at)
            items.append({
                "id": f"fb-{record.id}",
                "raw_id": record.id,
                "source": SOURCE_FEEDBACK,
                "source_label": "用户反馈",
                "session_id": record.session_id,
                "message_id": record.message_id,
                "session_title": session_title or "（无标题）",
                "username": username or "未知用户",
                "type_code": record.type_code,
                "type_label": record.type_label
                or feedback_type_label(record.type_code),
                "kind": record.kind,
                "content": record.content,
                "question": record.question,
                "answer_excerpt": record.answer_excerpt,
                "status": record.status,
                "status_label": self._status_label(record.status),
                "reject_reason": record.reject_reason,
                "knowledge_parent_id": record.knowledge_parent_id,
                "knowledge_path_label": record.knowledge_path_label,
                "title": _truncate(record.question, _TITLE_MAX) or "（无提问内容）",
                "doc_type": None,
                "quality_score": None,
                "issues": [],
                "created_at": created.isoformat() if created else None,
            })
        return items

    def _distill_rows(
        self, keyword: Optional[str], status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """自进化候选映射到审核队列。

        剧本状态与审核状态一一映射：draft→pending、active→approved、
        archived→rejected。`status` 过滤在查询层完成，未命中映射的
        取值（如非法值）按「无匹配」处理。
        """
        wanted_profile_status = _REVIEW_TO_PROFILE_STATUS.get(str(status or "").strip())
        if status and wanted_profile_status is None:
            return []
        statuses = [wanted_profile_status] if wanted_profile_status else ["draft", "archived"]
        rows = KnowledgeProfileService(self.db).list_drafts_with_docs(statuses=statuses)
        items: List[Dict[str, Any]] = []
        for row in rows:
            if keyword:
                haystack = " ".join(
                    str(row.get(key) or "")
                    for key in ("title", "symptom", "content", "root_cause", "solution")
                )
                if keyword.lower() not in haystack.lower():
                    continue
            created = row.get("created_at")
            review_status = _PROFILE_TO_REVIEW_STATUS.get(
                str(row.get("status") or "draft"), STATUS_PENDING,
            )
            items.append({
                "id": f"kp-{row.get('id')}",
                "raw_id": row.get("id"),
                "source": SOURCE_DISTILL,
                "source_label": "自进化候选",
                "session_id": None,
                "message_id": None,
                "session_title": "—",
                "username": "system",
                "type_code": None,
                "type_label": "—",
                "kind": KIND_NOT_HELPFUL,
                "content": row.get("root_cause") or row.get("solution"),
                "question": row.get("symptom"),
                "answer_excerpt": _truncate(row.get("content"), _ANSWER_MAX),
                "status": review_status,
                "status_label": self._status_label(review_status),
                "reject_reason": row.get("reject_reason"),
                "knowledge_parent_id": None,
                "knowledge_path_label": None,
                "title": row.get("title") or "（无标题）",
                "doc_type": row.get("doc_type"),
                "quality_score": row.get("quality_score"),
                "issues": [],
                "profile_id": row.get("id"),
                "doc_id": row.get("doc_id"),
                "created_at": created,
            })
        return items

    @staticmethod
    def _status_label(status: Optional[str]) -> str:
        return {
            STATUS_PENDING: "待审核",
            STATUS_APPROVED: "已通过",
            STATUS_REJECTED: "已驳回",
        }.get(str(status or ""), str(status or ""))

    # ------------------------------------------------------------------
    # 管理侧：查看 / 编辑
    # ------------------------------------------------------------------

    def get_item(self, item_id: str) -> Dict[str, Any]:
        source, raw_id = self._parse_item_id(item_id)
        if source == SOURCE_FEEDBACK:
            record = self._get_feedback(raw_id)
            return self._feedback_detail(record)
        profile = self._get_profile(raw_id)
        doc = self.db.query(KnowledgeDocument).filter(
            KnowledgeDocument.id == profile.doc_id
        ).first()
        payload = KnowledgeProfileService.to_dict(profile)
        review_status = _PROFILE_TO_REVIEW_STATUS.get(
            str(profile.status or "draft"), STATUS_PENDING,
        )
        payload.update({
            "id": f"kp-{profile.id}",
            "raw_id": profile.id,
            "source": SOURCE_DISTILL,
            "source_label": "自进化候选",
            "title": doc.title if doc else None,
            "content": doc.content if doc else None,
            "doc_type": doc.doc_type if doc else None,
            "status": review_status,
            "status_label": self._status_label(review_status),
            "reject_reason": profile.reject_reason,
            "rejected_at": (
                profile.rejected_at.isoformat() if profile.rejected_at else None
            ),
        })
        return payload

    def update_item(self, item_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """编辑待审内容。

        反馈类条目允许改类型、说明与（可选的）待入库正文；蒸馏候选改的是
        其知识条目正文与诊断剧本字段。改完仍留在待审核状态。
        """
        source, raw_id = self._parse_item_id(item_id)
        if source == SOURCE_FEEDBACK:
            record = self._get_feedback(raw_id)
            if "type_code" in data and data["type_code"]:
                code = normalize_feedback_type(data["type_code"])
                record.type_code = code
                record.type_label = feedback_type_label(code)
            if "content" in data:
                record.content = _truncate(data["content"], 2000)
            if "question" in data and data["question"] is not None:
                record.question = _truncate(data["question"], _QUESTION_MAX)
            record.updated_at = _utcnow()
            self.db.commit()
            self.db.refresh(record)
            return self._feedback_detail(record)

        profile = self._get_profile(raw_id)
        doc = self.db.query(KnowledgeDocument).filter(
            KnowledgeDocument.id == profile.doc_id
        ).first()
        if doc is not None:
            if data.get("title"):
                doc.title = str(data["title"])[:200]
            if data.get("content") is not None:
                doc.content = str(data["content"])
            if data.get("doc_type"):
                doc.doc_type = str(data["doc_type"])
            doc.updated_at = _utcnow()
        profile_fields = {
            key: data[key]
            for key in (
                "symptom", "environment", "expected", "root_cause", "solution",
                "log_keywords", "log_patterns", "negative_patterns",
            )
            if key in data and data[key] is not None
        }
        if profile_fields:
            KnowledgeProfileService(self.db).upsert(profile.doc_id, profile_fields)
        self.db.commit()
        return self.get_item(item_id)

    @staticmethod
    def _parse_item_id(item_id: str) -> Tuple[str, int]:
        text = str(item_id or "").strip()
        try:
            if text.startswith("kb-") or text.startswith("kp-"):
                return SOURCE_DISTILL, int(text.split("-", 1)[1])
            if text.startswith("fb-"):
                return SOURCE_FEEDBACK, int(text.split("-", 1)[1])
            return SOURCE_FEEDBACK, int(text)
        except (TypeError, ValueError) as exc:
            raise ReviewNotFound("审核项不存在") from exc

    def _get_profile(self, raw_id: int):
        """取诊断剧本候选；不存在统一抛 ReviewNotFound（API 层映射 404）。"""
        try:
            return KnowledgeProfileService(self.db).get_by_id(raw_id)
        except ValueError as exc:
            raise ReviewNotFound("审核项不存在") from exc

    def _get_feedback(self, raw_id: int) -> AnswerFeedback:
        record = (
            self.db.query(AnswerFeedback)
            .filter(AnswerFeedback.id == raw_id)
            .first()
        )
        if record is None:
            raise ReviewNotFound("feedback not found")
        return record

    def _feedback_detail(self, record: AnswerFeedback) -> Dict[str, Any]:
        session_title = None
        if record.session_id is not None:
            session = (
                self.db.query(ChatSession.title)
                .filter(ChatSession.id == record.session_id)
                .first()
            )
            session_title = session[0] if session else None
        username = None
        if record.user_id is not None:
            user = self.db.query(User.username).filter(
                User.id == record.user_id
            ).first()
            username = user[0] if user else None
        created = _as_naive_utc(record.created_at)
        return {
            "id": f"fb-{record.id}",
            "raw_id": record.id,
            "source": SOURCE_FEEDBACK,
            "source_label": "用户反馈",
            "session_id": record.session_id,
            "message_id": record.message_id,
            "session_title": session_title or "（无标题）",
            "username": username or "未知用户",
            "type_code": record.type_code,
            "type_label": record.type_label or feedback_type_label(record.type_code),
            "kind": record.kind,
            "content": record.content,
            "question": record.question,
            "answer_excerpt": record.answer_excerpt,
            "status": record.status,
            "status_label": self._status_label(record.status),
            "reject_reason": record.reject_reason,
            "knowledge_parent_id": record.knowledge_parent_id,
            "knowledge_path_label": record.knowledge_path_label,
            "title": _truncate(record.question, _TITLE_MAX) or "（无提问内容）",
            "doc_type": None,
            "quality_score": None,
            "issues": [],
            "created_at": created.isoformat() if created else None,
        }

    # ------------------------------------------------------------------
    # 管理侧：通过 / 驳回（通过前必须过格式校验）
    # ------------------------------------------------------------------

    def check_approval(
        self, item_id: str, parent_id: Optional[int], doc_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """预检：这条内容能否按目标路径的文件类型格式通过审核。

        前端在选择路径后调用，拿到 `ok=False` 时就地展示问题清单，
        不允许点确认通过。
        """
        content, target_doc_type = self._content_for_approval(item_id, doc_type)
        fmt = KnowledgeFormatService().preview(
            content, target_doc_type, title=None,
        )
        errors = [i for i in fmt["issues"] if i.get("level") == ERROR]
        return {
            "ok": not errors,
            "doc_type": target_doc_type,
            "parent_id": parent_id,
            "quality_score": fmt.get("quality_score"),
            "issues": fmt.get("issues", []),
            "errors": errors,
            "normalized_content": fmt.get("normalized_content"),
        }

    def approve(
        self,
        item_id: str,
        parent_id: Optional[int] = None,
        doc_type: Optional[str] = None,
        reviewer_id: Optional[int] = None,
        path_label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """通过审核：先校验格式，符合才写入所选知识库路径。"""
        source, raw_id = self._parse_item_id(item_id)

        if source == SOURCE_DISTILL:
            return self._approve_distill(raw_id, parent_id, path_label)
        return self._approve_feedback(
            raw_id, parent_id, doc_type, reviewer_id, path_label,
        )

    def _approve_feedback(
        self,
        raw_id: int,
        parent_id: Optional[int],
        doc_type: Optional[str],
        reviewer_id: Optional[int],
        path_label: Optional[str],
    ) -> Dict[str, Any]:
        record = self._get_feedback(raw_id)
        if record.status == STATUS_APPROVED:
            raise ReviewConflict("该反馈已通过审核")

        content, target_doc_type = self._content_for_approval(
            f"fb-{raw_id}", doc_type,
        )
        fmt = KnowledgeFormatService().preview(content, target_doc_type)
        errors = [i for i in fmt["issues"] if i.get("level") == ERROR]
        if errors:
            # 不符合目标类型的格式要求：拒绝通过，回传问题清单
            return {
                "ok": False,
                "reason": "format_invalid",
                "message": "内容不符合目标知识条目类型的格式要求，不能通过",
                "doc_type": target_doc_type,
                "issues": fmt["issues"],
                "errors": errors,
            }

        doc = KnowledgeService(self.db).create({
            "title": self._derive_title(record, target_doc_type),
            "content": fmt["normalized_content"] or content,
            "doc_type": target_doc_type,
            "category": "feedback",
            "source": "user_feedback",
            "parent_id": parent_id,
            "status": "active",
        }, auto_index=False)
        # 与知识库手工入库保持一致的副作用：分节/元信息/诊断剧本
        self._standardize_document(doc.id)

        record.status = STATUS_APPROVED
        record.knowledge_doc_id = doc.id
        record.knowledge_parent_id = parent_id
        record.knowledge_path_label = _truncate(path_label, 500)
        record.reviewed_by = reviewer_id
        record.reviewed_at = _utcnow()
        record.updated_at = _utcnow()
        self.db.commit()
        return {
            "ok": True,
            "id": record.id,
            "doc_id": doc.id,
            "quality_score": fmt.get("quality_score"),
            "issues": fmt["issues"],
        }

    def _approve_distill(
        self,
        raw_id: int,
        parent_id: Optional[int],
        path_label: Optional[str],
    ) -> Dict[str, Any]:
        service = KnowledgeProfileService(self.db)
        profile = self._get_profile(raw_id)
        doc = self.db.query(KnowledgeDocument).filter(
            KnowledgeDocument.id == profile.doc_id
        ).first()
        if doc is None:
            raise ReviewNotFound("候选对应的知识条目不存在")

        fmt = KnowledgeFormatService().preview(doc.content or "", doc.doc_type, doc.title)
        errors = [i for i in fmt["issues"] if i.get("level") == ERROR]
        if errors:
            return {
                "ok": False,
                "reason": "format_invalid",
                "message": "内容不符合目标知识条目类型的格式要求，不能通过",
                "doc_type": doc.doc_type,
                "issues": fmt["issues"],
                "errors": errors,
            }

        doc.content = fmt["normalized_content"] or doc.content
        if parent_id is not None:
            doc.parent_id = parent_id
        service.approve(profile.id)
        self._standardize_document(int(doc.id))
        self.db.commit()
        return {
            "ok": True,
            "id": raw_id,
            "doc_id": doc.id,
            "quality_score": fmt.get("quality_score"),
            "issues": fmt["issues"],
        }

    def reject(
        self,
        item_id: str,
        reason: Optional[str] = None,
        reviewer_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        source, raw_id = self._parse_item_id(item_id)
        if source == SOURCE_DISTILL:
            self._get_profile(raw_id)
            KnowledgeProfileService(self.db).reject(raw_id, reason=reason)
            return {"ok": True, "id": item_id}
        record = self._get_feedback(raw_id)
        record.status = STATUS_REJECTED
        record.reject_reason = _truncate(reason, 500)
        record.reviewed_by = reviewer_id
        record.reviewed_at = _utcnow()
        record.updated_at = _utcnow()
        self.db.commit()
        return {"ok": True, "id": item_id}

    def batch(
        self,
        action: str,
        item_ids: List[str],
        parent_id: Optional[int] = None,
        doc_type: Optional[str] = None,
        reason: Optional[str] = None,
        reviewer_id: Optional[int] = None,
        path_label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """批量通过 / 驳回：逐条执行，汇总成功与失败明细。"""
        succeeded: List[str] = []
        failed: List[Dict[str, Any]] = []
        for item_id in item_ids:
            try:
                if action == "approve":
                    result = self.approve(
                        item_id, parent_id=parent_id, doc_type=doc_type,
                        reviewer_id=reviewer_id, path_label=path_label,
                    )
                    if not result.get("ok", True):
                        failed.append({
                            "id": item_id,
                            "message": result.get("message"),
                            "issues": result.get("issues", []),
                        })
                        continue
                elif action == "reject":
                    self.reject(item_id, reason=reason, reviewer_id=reviewer_id)
                else:
                    failed.append({"id": item_id, "message": f"不支持的操作: {action}"})
                    continue
            except Exception as exc:  # noqa: BLE001 - 单条失败不阻断批量
                logger.warning(
                    "[FeedbackService] batch %s %s failed: %s", action, item_id, exc,
                )
                failed.append({"id": item_id, "message": str(exc)})
                continue
            succeeded.append(item_id)
        return {"ok": not failed, "succeeded": succeeded, "failed": failed}

    # ------------------------------------------------------------------
    # 管理侧：正文与标题推导
    # ------------------------------------------------------------------

    def _content_for_approval(
        self, item_id: str, doc_type: Optional[str] = None,
    ) -> Tuple[str, str]:
        """按目标 doc_type 的模板骨架生成待校验正文。"""
        source, raw_id = self._parse_item_id(item_id)
        target = (doc_type or "").strip() or "case"

        if source == SOURCE_DISTILL:
            profile = self._get_profile(raw_id)
            doc = self.db.query(KnowledgeDocument).filter(
                KnowledgeDocument.id == profile.doc_id
            ).first()
            if doc is None:
                raise ReviewNotFound("候选对应的知识条目不存在")
            return (doc.content or ""), (doc.doc_type or target)

        record = self._get_feedback(raw_id)
        return self._compose_case_content(record, target), target

    def _compose_case_content(self, record: AnswerFeedback, doc_type: str) -> str:
        """用反馈内容套目标类型的模板骨架。

        用户反馈通常只有「提问 + 回答 + 不满意原因」：
        现象=提问，原因=用户指出的问题，处理结果=当时的回答。

        缺失的部分**留空**而不是填占位文案 —— 校验会给必填章节空内容
        报 error，从而按「不符合格式不能通过」的规则拦下来；审核人先在
        「编辑」里补全内容，才能通过。
        """
        question = (record.question or "").strip()
        answer = (record.answer_excerpt or "").strip()
        reason = (record.content or "").strip()
        type_label = record.type_label or feedback_type_label(record.type_code)
        keywords = "\n".join(
            f"- {kw}" for kw in (question.split()[:6] if question else [])
        )

        if doc_type == "faq":
            return "\n".join([
                "## 现象", "", question, "",
                "## 分析", "", reason, "",
                "## 关键字", "", f"- {type_label}", "",
                "## 关键字解释", "",
                f"- {type_label}：用户反馈的该回答的问题类型。", "",
            ])
        if doc_type in ("code_logic", "knowledge"):
            return "\n".join([
                "## 概述", "", question, "",
                "## 详细说明", "", answer, "",
                "## 参考资料", "", f"- 用户反馈类型：{type_label}", "",
            ])
        # 默认 case 模板
        return "\n".join([
            "## 现象", "", question, "",
            "## 特征点", "", f"- 反馈类型：{type_label}", "",
            "## 原因", "", reason, "",
            "## 处理结果", "", answer, "",
            "## 日志特征", "", "### 关键词", "", keywords, "",
            "### 正则", "", "", "",
        ])

    @staticmethod
    def _derive_title(record: AnswerFeedback, doc_type: str) -> str:
        base = (record.question or record.content or "用户反馈").strip()
        base = base.replace("\n", " ").strip()
        prefix = {
            "case": "现场问题",
            "faq": "FAQ",
            "code_logic": "代码逻辑",
            "knowledge": "基础知识",
        }.get(doc_type, "知识")
        return f"[{prefix}] {base[:_TITLE_MAX] or '用户反馈'}"

    def _standardize_document(self, doc_id: int) -> None:
        """与知识库手工入库一致的规范化：分节、元信息、诊断剧本、索引。"""
        try:
            from app.services.knowledge.document_meta_service import (
                KnowledgeDocumentMetaService,
                KnowledgeSectionService,
            )
            from app.services.knowledge.section_parser import SectionParser

            doc = KnowledgeService(self.db).get(doc_id)
            parsed = SectionParser.parse(doc.content or "", doc.doc_type)
            KnowledgeSectionService(self.db).replace(doc_id, parsed)
            KnowledgeDocumentMetaService(self.db).upsert(doc_id, {
                "template_key": doc.doc_type,
                "quality_score": KnowledgeFormatService().preview(
                    doc.content or "", doc.doc_type, doc.title,
                ).get("quality_score", 0.0),
                "content_hash": KnowledgeDocumentMetaService.compute_hash(
                    doc.content or ""
                ),
            })
            KnowledgeService(self.db).reindex(doc_id, doc.content or "")
        except Exception as exc:  # noqa: BLE001 - 后处理失败不影响审核结果
            logger.warning(
                "[FeedbackService] standardize doc %s failed: %s", doc_id, exc,
            )

    # ------------------------------------------------------------------
    # 质量统计
    # ------------------------------------------------------------------

    def stats(
        self,
        days: int = 30,
        recent_page: int = 1,
        recent_page_size: int = 10,
    ) -> Dict[str, Any]:
        """有帮助 / 无帮助两类数据 + 汇总 + 趋势 + 类型分布 + 最近反馈（分页）。

        `days` 同时决定趋势粒度，与运行监控 / 费用页的时间范围选择器一致：

        - `days == 0`：全部时间，按月聚合，固定最近 12 个月；
        - `days == 1`：当天，按小时聚合，固定 00:00 ~ 23:00 共 24 格；
        - 其余（近 3 / 7 / 30 天）：按天聚合，窗口对齐到自然日。

        「最近反馈」列表单独分页：翻页/切换每页条数只影响 recent，
        汇总与趋势始终按时间范围全量计算，页大小上限 100。
        """
        days = max(0, min(365, int(days if days is not None else 30)))
        now = _utcnow()
        granularity, buckets = _stats_buckets(days, now)
        # 汇总区间：从第一个桶的起点开始，与趋势图横轴严格对齐
        since = buckets[0][2]
        since_naive = _as_naive_utc(since)

        rows = (
            self.db.query(AnswerFeedback)
            .filter(
                AnswerFeedback.created_at.isnot(None),
                AnswerFeedback.created_at >= since_naive,
            )
            .all()
        )

        helpful_total = 0
        not_helpful_total = 0
        type_counter: Counter = Counter()
        type_labels = {
            str(t["code"]): str(t["label"]) for t in feedback_types()
        }
        status_counter: Counter = Counter()

        daily: Dict[str, Dict[str, int]] = defaultdict(
            lambda: {"helpful": 0, "not_helpful": 0}
        )
        for key, _label, _start in buckets:
            daily[key]  # 预置空白桶，趋势图不出现断点

        for record in rows:
            created = _as_naive_utc(record.created_at)
            if created is None:
                continue
            key = _bucket_key_for(created.replace(tzinfo=timezone.utc), granularity)
            if key not in daily:
                continue
            if record.kind == KIND_HELPFUL:
                helpful_total += 1
                daily[key]["helpful"] += 1
            else:
                not_helpful_total += 1
                daily[key]["not_helpful"] += 1
                type_counter[str(record.type_code or "")] += 1
                status_counter[str(record.status or "")] += 1

        # 类型分布：注册表里的类型全部列出（数量为 0 也展示，便于对比）
        type_breakdown = []
        for code, label in type_labels.items():
            count = type_counter.get(code, 0)
            type_breakdown.append({"code": code, "label": label, "count": count})
        # 未注册/历史 code 也带上，不让旧数据凭空消失
        for code, count in type_counter.items():
            if code and code not in type_labels:
                type_breakdown.append({
                    "code": code,
                    "label": feedback_type_label(code),
                    "count": count,
                })
        type_breakdown.sort(key=lambda item: item["count"], reverse=True)
        top_type = (
            type_breakdown[0]
            if type_breakdown and type_breakdown[0]["count"]
            else None
        )

        trend = [
            {
                "date": key,
                "label": label,
                "helpful": daily[key]["helpful"],
                "not_helpful": daily[key]["not_helpful"],
            }
            for key, label, _start in buckets
        ]

        recent_page_size = max(1, min(100, int(recent_page_size or 10)))
        recent_query = self.db.query(AnswerFeedback).filter(
            AnswerFeedback.created_at.isnot(None)
        )
        recent_total = recent_query.count()
        total_pages = max(1, (recent_total + recent_page_size - 1) // recent_page_size)
        recent_page = max(1, min(total_pages, int(recent_page or 1)))
        recent = (
            recent_query
            .order_by(AnswerFeedback.created_at.desc(), AnswerFeedback.id.desc())
            .offset((recent_page - 1) * recent_page_size)
            .limit(recent_page_size)
            .all()
        )

        total = helpful_total + not_helpful_total
        return {
            "range_days": days,
            "granularity": granularity,
            "since": since.isoformat(),
            "until": now.isoformat(),
            "summary": {
                "total": total,
                "helpful": helpful_total,
                "not_helpful": not_helpful_total,
                "helpful_rate": round(helpful_total / total, 4) if total else 0.0,
                "pending_review": status_counter.get(STATUS_PENDING, 0),
                "approved": status_counter.get(STATUS_APPROVED, 0),
                "rejected": status_counter.get(STATUS_REJECTED, 0),
            },
            "type_breakdown": type_breakdown,
            "top_type": top_type,
            "trend": trend,
            "recent_total": recent_total,
            "recent_page": recent_page,
            "recent_page_size": recent_page_size,
            "recent": [
                {
                    "id": record.id,
                    "kind": record.kind,
                    "type_code": record.type_code,
                    "type_label": record.type_label
                    or feedback_type_label(record.type_code),
                    "status": record.status,
                    "question": _truncate(record.question, 120),
                    "content": _truncate(record.content, 200),
                    "created_at": (
                        _as_naive_utc(record.created_at).isoformat()
                        if record.created_at else None
                    ),
                }
                for record in recent
            ],
        }

    # ------------------------------------------------------------------
    # 知识库路径（给审核页的路径选择器）
    # ------------------------------------------------------------------

    def knowledge_paths(self) -> List[Dict[str, Any]]:
        """返回只含文件夹的层级树，供路径选择器直接渲染。"""
        tree = KnowledgeService(self.db).get_tree()

        def prune(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            result = []
            for node in nodes:
                children = prune(node.get("children") or [])
                if node.get("doc_type") == "folder":
                    result.append({
                        "id": node.get("id"),
                        "title": node.get("title"),
                        "children": children,
                    })
                else:
                    # 非文件夹节点不占层级，但它的文件夹子节点仍需上浮
                    result.extend(children)
            return result

        return prune(tree)

    # ------------------------------------------------------------------
    # 反馈类型注册表
    # ------------------------------------------------------------------

    @staticmethod
    def types() -> List[Dict[str, Any]]:
        return feedback_types()
