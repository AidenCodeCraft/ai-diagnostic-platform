"""回答反馈服务 — 提交、用户反馈列表、质量统计。

一张表（`answer_feedbacks`）承载两类数据，质量统计才能在同一口径下对比：

- `kind='helpful'`     用户点了「有帮助」，直接计入统计，不进入反馈列表。
- `kind='not_helpful'` 用户点了「无帮助」并提交了类型（+ 可选文本），
  同时以 `status='pending'` 进入用户反馈列表。

反馈列表只展示用户「无帮助」提交的反馈，按提交时间倒序；不包含任何
自动生成的知识候选（自进化链路已移除）。

通过的要求是「符合目标知识条目类型的格式」：先用
`KnowledgeFormatService.preview()` 按目标 doc_type 的模板校验，存在
`level='error'` 的 issue 就拒绝通过并回传问题清单，符合的才落库成知识条目。
驳回只是把状态置为 `rejected` 并记录原因，记录始终保留在列表中。
"""

from __future__ import annotations

import inspect
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models import (
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    GoldenSample,
    RegressionRun,
    RetrievalTrace,
    User,
)
from app.models.chat.feedback import (
    KIND_HELPFUL,
    KIND_NOT_HELPFUL,
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUS_WITHDRAWN,
    feedback_type_codes,
    feedback_type_label,
    feedback_types,
    normalize_feedback_type,
)
from app.services.knowledge.format_service import KnowledgeFormatService
from app.services.knowledge.knowledge_service import KnowledgeService
from app.services.knowledge.validator import ERROR
from app.services.quality.golden_sample_service import (
    GoldenSampleError,
    GoldenSampleService,
)
from app.services.quality.regression_evidence import verified_sample_evidence

logger = get_logger(__name__)

# 反馈来源标识（保留字段值，前端与历史数据兼容）
SOURCE_FEEDBACK = "feedback"
SOURCE_ANSWER = "answer"
SOURCE_PLATFORM = "platform"
UNKNOWN_MODEL = "未知模型"

# 管理侧闭环处理状态
PROCESS_STATUSES = ("open", "triaged", "planned", "verifying", "ignored", "closed")
CLOSED_PROCESS_STATUSES = ("closed", "ignored")
# 管理侧允许人工选择的处置类型（与前端反馈处置下拉一致）
RESOLUTION_TYPES = (
    "knowledge_updated",
    "model_updated",
    "golden_sample_added",
    "golden_sample_created",
    "prompt_fixed",
    "product_fix",
    "regression_passed",
    "not_a_bug",
    "duplicated",
    "other",
)
# 可被指派处理反馈的员工角色（普通 user 不作为处理人）
ASSIGNABLE_ROLES = ("admin", "engineer", "developer")

# 用户可见文案（「我的反馈」只输出这些中性标签，不暴露内部字段）
ROLE_LABELS = {"admin": "管理员", "developer": "开发者", "engineer": "工程师"}
PROCESS_STATUS_LABELS = {
    "open": "待处理",
    "triaged": "已分类",
    "planned": "已排期",
    "verifying": "验证中",
    "ignored": "暂不处理",
    "closed": "已关闭",
}
RESOLUTION_TYPE_LABELS = {
    "knowledge_updated": "知识库已更新",
    "model_updated": "模型已调整",
    "golden_sample_added": "已加入黄金样本",
    "golden_sample_created": "已创建黄金样本",
    "prompt_fixed": "提示词已修复",
    "product_fix": "产品已修复",
    "regression_passed": "回归验证通过",
    "not_a_bug": "非缺陷",
    "duplicated": "重复问题",
    "other": "其他",
}
MY_FEEDBACK_STATUSES = (STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED, STATUS_WITHDRAWN)
_ASSIGNEE_LIMIT_MAX = 200


class ReviewNotFound(ValueError):
    """审核项不存在（API 层映射为 404）。"""


class ReviewConflict(ValueError):
    """审核项当前状态不允许该操作（API 层映射为 400）。"""


class FeedbackValidationError(ValueError):
    """用户反馈请求参数非法（API 层映射为 400）。"""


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


def _iso(dt: Optional[datetime]) -> Optional[str]:
    value = _as_naive_utc(dt)
    return value.isoformat() if value else None


def _clean_model(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text[:120] if text else None


def _is_mock_model(value: Optional[str]) -> bool:
    """明确标注为演示/占位用途的模型名；NULL 的历史记录不在此列。"""
    if value is None:
        return False
    text = str(value).strip().lower()
    if not text:
        return False
    if text == "mock":
        return True
    return any(text.startswith(prefix) for prefix in ("mock-", "mock_", "mock:", "mock/"))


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
    """反馈提交 + 用户反馈审核 + 质量统计。"""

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
        source: Optional[str] = None,
        answer_version: Optional[int] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        """记录一次反馈。

        「有帮助」重复点击不重复计数：同一条消息只保留一条 helpful 记录，
        撤回后再次点击会复活原记录。
        「无帮助」若消息上仍有内容完全相同的活跃待审记录则幂等返回旧记录；
        否则把该消息上仍待审核的旧记录置为已驳回后新建，避免审核队列堆积。
        """
        kind = KIND_HELPFUL if kind == KIND_HELPFUL else KIND_NOT_HELPFUL
        source_value = str(source or SOURCE_ANSWER).strip().lower() or SOURCE_ANSWER
        if source_value not in (SOURCE_ANSWER, SOURCE_PLATFORM):
            raise FeedbackValidationError("source 仅支持 answer / platform")
        if answer_version is not None:
            if isinstance(answer_version, bool) or not isinstance(answer_version, int):
                raise FeedbackValidationError("answer_version 必须为非负整数")
            if answer_version < 0:
                raise FeedbackValidationError("answer_version 必须为非负整数")
        # 先校验会话/消息归属，再做任何快照查询与落库，避免跨用户枚举或抢占消息。
        self._assert_submit_ownership(user_id, session_id, message_id)
        # message_id 指向 chat_messages.id（数据库主键）。前端曾经把毫秒时间戳
        # 当 id 传上来，超 int32 会让 INSERT 抛 NumericValueOutOfRange 变成 500，
        # 这里统一兜成「未关联消息」，反馈照常入库。
        if message_id is not None and not (-2_147_483_648 <= message_id <= 2_147_483_647):
            message_id = None
        question, answer, resolved_model = self._snapshot_context(
            session_id, message_id, answer_version=answer_version, passed_model=model,
        )

        if kind == KIND_HELPFUL:
            return self._submit_helpful(
                user_id, session_id, message_id, question, answer,
                source=source_value, answer_version=answer_version, model=resolved_model,
            )
        return self._submit_not_helpful(
            user_id, session_id, message_id, type_code, content, question, answer,
            source=source_value, answer_version=answer_version, model=resolved_model,
        )

    def _submit_helpful(
        self,
        user_id: Optional[int],
        session_id: Optional[int],
        message_id: Optional[int],
        question: Optional[str],
        answer: Optional[str],
        source: str = SOURCE_ANSWER,
        answer_version: Optional[int] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        existing = None
        if message_id is not None:
            existing = (
                self.db.query(AnswerFeedback)
                .filter(
                    AnswerFeedback.message_id == message_id,
                    AnswerFeedback.kind == KIND_HELPFUL,
                    AnswerFeedback.user_id == user_id,
                )
                .order_by(AnswerFeedback.id.asc())
                .first()
            )
        duplicate = existing is not None
        now = _utcnow()
        if existing is not None:
            existing.user_id = user_id or existing.user_id
            existing.session_id = session_id or existing.session_id
            # 重复点击（含撤回后重新点击）：恢复为有效且已通过，不新增统计记录
            existing.is_active = True
            existing.status = STATUS_APPROVED
            existing.withdrawn_at = None
            existing.source = source
            existing.answer_version = answer_version if answer_version is not None else existing.answer_version
            existing.model = model or existing.model
            if question is not None:
                existing.question = question
            if answer is not None:
                existing.answer_excerpt = answer
            existing.updated_at = now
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
                source=source,
                answer_version=answer_version,
                model=model,
                is_active=True,
                process_status="open",
            )
            self.db.add(record)
            self.db.commit()
            self.db.refresh(record)
        return self._submit_result(record, duplicate=duplicate)

    def _submit_not_helpful(
        self,
        user_id: Optional[int],
        session_id: Optional[int],
        message_id: Optional[int],
        type_code: Optional[str],
        content: Optional[str],
        question: Optional[str],
        answer: Optional[str],
        source: str = SOURCE_ANSWER,
        answer_version: Optional[int] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        code = normalize_feedback_type(type_code)
        content_value = _truncate(content, 2000)
        now = _utcnow()
        # 幂等：同一条消息上活跃且待审、类型/内容/版本完全相同的反馈直接返回旧记录
        if message_id is not None:
            idem_query = self.db.query(AnswerFeedback).filter(
                AnswerFeedback.message_id == message_id,
                AnswerFeedback.kind == KIND_NOT_HELPFUL,
                AnswerFeedback.status == STATUS_PENDING,
                AnswerFeedback.is_active.is_(True),
                AnswerFeedback.user_id == user_id,
                AnswerFeedback.type_code == code,
                AnswerFeedback.answer_version == answer_version,
            )
            if content_value is None:
                idem_query = idem_query.filter(AnswerFeedback.content.is_(None))
            else:
                idem_query = idem_query.filter(AnswerFeedback.content == content_value)
            existing = idem_query.order_by(AnswerFeedback.id.desc()).first()
            if existing is not None:
                existing.updated_at = now
                self.db.commit()
                self.db.refresh(existing)
                return self._submit_result(existing, duplicate=True)
        # 同一条消息上仍待审核的旧反馈作废，避免审核队列出现重复项
        if message_id is not None:
            self.db.query(AnswerFeedback).filter(
                AnswerFeedback.message_id == message_id,
                AnswerFeedback.kind == KIND_NOT_HELPFUL,
                AnswerFeedback.status == STATUS_PENDING,
                AnswerFeedback.is_active.is_(True),
                AnswerFeedback.user_id == user_id,
            ).update(
                {
                    AnswerFeedback.status: STATUS_REJECTED,
                    AnswerFeedback.reject_reason: "用户重新提交了反馈",
                    AnswerFeedback.updated_at: now,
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
            content=content_value,
            question=question,
            answer_excerpt=answer,
            status=STATUS_PENDING,
            source=source,
            answer_version=answer_version,
            model=model,
            is_active=True,
            process_status="open",
        )
        self.db.add(record)
        self.db.commit()
        self.db.refresh(record)
        return self._submit_result(record, duplicate=False)

    def _submit_result(self, record: AnswerFeedback, duplicate: bool) -> Dict[str, Any]:
        receipt = self._receipt(record)
        return {
            "ok": True,
            "duplicate": duplicate,
            **receipt,
        }

    @staticmethod
    def _receipt_no(record_id: int) -> str:
        return f"FB-{int(record_id):06d}"

    @staticmethod
    def _parse_feedback_id(identifier: Any) -> int:
        """接收数字 id 或收据号（FB-000001/fb-1）。"""
        if isinstance(identifier, bool):
            raise ReviewNotFound("反馈不存在")
        if isinstance(identifier, int):
            if identifier > 0:
                return identifier
            raise ReviewNotFound("反馈不存在")
        text = str(identifier or "").strip().upper()
        if text.startswith("FB-"):
            text = text[3:]
        if not text.isdigit():
            raise ReviewNotFound("反馈不存在")
        value = int(text)
        if value <= 0:
            raise ReviewNotFound("反馈不存在")
        return value

    def _receipt(self, record: AnswerFeedback) -> Dict[str, Any]:
        return {
            "id": record.id,
            "receipt_no": self._receipt_no(record.id),
            "kind": record.kind,
            "status": record.status,
            "type_code": record.type_code,
            "type_label": record.type_label or (
                feedback_type_label(record.type_code) if record.type_code else None
            ),
            "content": record.content,
            "question": record.question,
            "answer_excerpt": record.answer_excerpt,
            "session_id": record.session_id,
            "message_id": record.message_id,
            "answer_version": record.answer_version,
            "model": record.model,
            "source": record.source or SOURCE_ANSWER,
            "is_active": bool(record.is_active) if record.is_active is not None else True,
            "process_status": record.process_status or "open",
            "assigned_to": record.assigned_to,
            "resolution_type": record.resolution_type,
            "resolution_note": record.resolution_note,
            "golden_sample_id": record.golden_sample_id,
            "resolved_at": _iso(record.resolved_at),
            "created_at": _iso(record.created_at),
            "updated_at": _iso(record.updated_at),
            "withdrawn_at": _iso(record.withdrawn_at),
        }

    @staticmethod
    def _resolve_model(
        passed_model: Optional[str],
        message: Optional[ChatMessage],
        session: Optional[ChatSession],
    ) -> Optional[str]:
        # 优先显式入参；未显式传时用回答模型；历史回答无 model 时回退会话模型
        # （即使会话模型是 mock 也如实记录，由统计口径排除演示数据）。
        for value in (
            passed_model,
            getattr(message, "model", None) if message is not None else None,
            getattr(session, "model", None) if session is not None else None,
        ):
            cleaned = _clean_model(value)
            if cleaned:
                return cleaned
        return None

    def _assert_submit_ownership(
        self,
        user_id: Optional[int],
        session_id: Optional[int],
        message_id: Optional[int],
    ) -> None:
        """提交反馈前确认会话/消息属于当前用户且消息与会话一致。"""
        if user_id is None:
            raise ReviewNotFound("反馈关联的会话不存在")
        session = None
        if session_id is not None:
            session = (
                self.db.query(ChatSession)
                .filter(ChatSession.id == session_id)
                .first()
            )
            if session is None or session.user_id != user_id:
                raise ReviewNotFound("反馈关联的会话不存在")
        if message_id is not None:
            message = (
                self.db.query(ChatMessage)
                .filter(ChatMessage.id == message_id)
                .first()
            )
            if message is None:
                raise ReviewNotFound("反馈关联的消息不存在")
            if session_id is not None:
                if message.session_id != session_id:
                    raise ReviewNotFound("反馈关联的消息不存在")
            else:
                session = (
                    self.db.query(ChatSession)
                    .filter(ChatSession.id == message.session_id)
                    .first()
                )
                if session is None or session.user_id != user_id:
                    raise ReviewNotFound("反馈关联的消息不存在")

    def _version_content(self, message: Optional[ChatMessage], answer_version: Optional[int]) -> Optional[str]:
        """按 versions 数组下标取版本内容；无有效版本时返回 None。"""
        if message is None or answer_version is None:
            return None
        versions = message.versions
        if not isinstance(versions, list):
            return None
        if answer_version < 0 or answer_version >= len(versions):
            return None
        entry = versions[answer_version]
        if isinstance(entry, str):
            return entry
        if isinstance(entry, dict) and entry.get("content") is not None:
            return str(entry.get("content"))
        return None

    def _snapshot_context(
        self,
        session_id: Optional[int],
        message_id: Optional[int],
        answer_version: Optional[int] = None,
        passed_model: Optional[str] = None,
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """取该回答版本及其上一条用户提问，作为审核/统计用的上下文快照。"""
        if message_id is None:
            return None, None, self._resolve_model(passed_model, None, None)
        query = self.db.query(ChatMessage).filter(ChatMessage.id == message_id)
        if session_id is not None:
            query = query.filter(ChatMessage.session_id == session_id)
        message = query.first()
        if message is None:
            return None, None, self._resolve_model(passed_model, None, None)
        effective_session_id = session_id if session_id is not None else message.session_id
        session = None
        if effective_session_id is not None:
            session = self.db.query(ChatSession).filter(ChatSession.id == effective_session_id).first()
        version_content = self._version_content(message, answer_version)
        answer = _truncate(version_content if version_content is not None else message.content, _ANSWER_MAX)
        question = (
            self.db.query(ChatMessage)
            .filter(
                ChatMessage.session_id == effective_session_id,
                ChatMessage.role == "user",
                ChatMessage.id < message_id,
            )
            .order_by(ChatMessage.id.desc())
            .first()
        )
        return (
            _truncate(question.content if question else None, _QUESTION_MAX),
            answer,
            self._resolve_model(passed_model, message, session),
        )

    # ------------------------------------------------------------------
    # 对话侧：用户收据 / 修改 / 撤回
    # ------------------------------------------------------------------

    def _get_owned(self, user_id: int, identifier: Any) -> AnswerFeedback:
        record_id = self._parse_feedback_id(identifier)
        record = (
            self.db.query(AnswerFeedback)
            .filter(AnswerFeedback.id == record_id, AnswerFeedback.user_id == user_id)
            .first()
        )
        if record is None:
            raise ReviewNotFound("反馈不存在")
        return record

    def list_receipts(
        self,
        user_id: int,
        session_id: Optional[int] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = 50
        limit_value = max(1, min(100, limit_value))
        query = self.db.query(AnswerFeedback).filter(AnswerFeedback.user_id == user_id)
        if session_id is not None:
            query = query.filter(AnswerFeedback.session_id == session_id)
        total = query.count()
        rows = (
            query.order_by(AnswerFeedback.created_at.desc(), AnswerFeedback.id.desc())
            .limit(limit_value)
            .all()
        )
        return {
            "items": [self._receipt(row) for row in rows],
            "total": total,
            "limit": limit_value,
        }

    def get_user_feedback(self, user_id: int, identifier: Any) -> Dict[str, Any]:
        return self._receipt(self._get_owned(user_id, identifier))

    # ------------------------------------------------------------------
    # 用户侧「我的反馈与处理结果」（只读、脱敏投影）
    # ------------------------------------------------------------------

    @classmethod
    def _mine_item(cls, record: AnswerFeedback) -> Dict[str, Any]:
        """当前用户可见的安全字段投影。

        不含内部审核备注/审核人/分配人/知识路径/黄金样本等管理字段；
        处理说明只回传面向用户的 resolution_note 与 resolved_at。
        """
        process_status = record.process_status or "open"
        resolution_type = record.resolution_type
        return {
            "id": record.id,
            "receipt_no": cls._receipt_no(record.id),
            "kind": record.kind,
            "type_code": record.type_code,
            "type_label": record.type_label or (
                feedback_type_label(record.type_code) if record.type_code else None
            ),
            "content": record.content,
            "question": record.question,
            "answer_excerpt": record.answer_excerpt,
            "session_id": record.session_id,
            "message_id": record.message_id,
            "answer_version": record.answer_version,
            "model": record.model,
            "source": record.source or SOURCE_ANSWER,
            "is_active": bool(record.is_active) if record.is_active is not None else True,
            "status": record.status,
            "status_label": cls._status_label(record.status),
            "process_status": process_status,
            "process_label": PROCESS_STATUS_LABELS.get(process_status, process_status),
            "resolution_type": resolution_type,
            "resolution_label": (
                RESOLUTION_TYPE_LABELS.get(resolution_type, resolution_type)
                if resolution_type else None
            ),
            "resolution_note": record.resolution_note,
            "resolved_at": _iso(record.resolved_at),
            "created_at": _iso(record.created_at),
            "updated_at": _iso(record.updated_at),
            "withdrawn_at": _iso(record.withdrawn_at),
        }

    def list_my_feedback(
        self,
        user_id: int,
        *,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """当前登录用户的反馈列表（严格按认证 user_id 过滤，分页倒序）。"""
        status_filter: Optional[str] = None
        if status is not None and str(status).strip() != "":
            status_filter = str(status).strip()
            if status_filter not in MY_FEEDBACK_STATUSES:
                raise FeedbackValidationError(
                    "status 必须是 pending / approved / rejected / withdrawn 之一"
                )
        if isinstance(page, bool) or isinstance(page_size, bool):
            raise FeedbackValidationError("分页参数不合法")
        try:
            page_value = int(page)
            page_size_value = int(page_size)
        except (TypeError, ValueError) as exc:
            raise FeedbackValidationError("分页参数不合法") from exc
        if page_value < 1 or page_size_value < 1 or page_size_value > 100:
            raise FeedbackValidationError("分页参数不合法")

        query = self.db.query(AnswerFeedback).filter(AnswerFeedback.user_id == user_id)
        if status_filter is not None:
            query = query.filter(AnswerFeedback.status == status_filter)
        total = int(query.count())
        rows = (
            query.order_by(AnswerFeedback.created_at.desc(), AnswerFeedback.id.desc())
            .offset((page_value - 1) * page_size_value)
            .limit(page_size_value)
            .all()
        )
        return {
            "items": [self._mine_item(row) for row in rows],
            "total": total,
            "page": page_value,
            "page_size": page_size_value,
            "has_more": page_value * page_size_value < total,
        }

    def get_my_feedback_detail(self, user_id: int, identifier: Any) -> Dict[str, Any]:
        """查看本人单条反馈（安全投影）；非本人或不存在统一 404。"""
        return self._mine_item(self._get_owned(user_id, identifier))

    def update_user_feedback(self, user_id: int, identifier: Any, data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        record = self._get_owned(user_id, identifier)
        if not record.is_active or record.status == STATUS_WITHDRAWN:
            raise ReviewConflict("反馈已撤回，不能修改")
        data = data or {}
        allowed = {"type_code", "content", "answer_version"}
        extra = set(data.keys()) - allowed
        if extra:
            raise FeedbackValidationError(f"不支持的字段: {', '.join(sorted(extra))}")
        now = _utcnow()
        if record.kind == KIND_HELPFUL:
            if data.get("type_code") is not None or data.get("answer_version") is not None:
                raise FeedbackValidationError("有帮助反馈仅支持修改补充说明 content")
            if "content" in data:
                record.content = _truncate(data.get("content"), 2000)
            record.updated_at = now
            self.db.commit()
            self.db.refresh(record)
            return self._receipt(record)

        # 无帮助反馈仅在待审核状态可编辑；已通过/已驳回/已撤回均锁定。
        if record.status != STATUS_PENDING:
            raise ReviewConflict("仅待审核的反馈可以修改")
        if "type_code" in data:
            code = data.get("type_code")
            if code is None or str(code).strip() not in set(feedback_type_codes()):
                raise FeedbackValidationError("type_code 非法")
            record.type_code = str(code).strip()
            record.type_label = feedback_type_label(record.type_code)
        if "content" in data:
            record.content = _truncate(data.get("content"), 2000)
        if "answer_version" in data:
            version = data.get("answer_version")
            if version is not None:
                if isinstance(version, bool) or not isinstance(version, int) or version < 0:
                    raise FeedbackValidationError("answer_version 必须为非负整数")
            record.answer_version = version
            if version is not None and record.message_id is not None:
                message_query = self.db.query(ChatMessage).filter(ChatMessage.id == record.message_id)
                if record.session_id is not None:
                    message_query = message_query.filter(ChatMessage.session_id == record.session_id)
                message = message_query.first()
                matched = self._version_content(message, version)
                if matched is not None:
                    record.answer_excerpt = _truncate(matched, _ANSWER_MAX)
        # 无帮助反馈修改后保持 pending（状态不变）
        record.status = STATUS_PENDING
        record.updated_at = now
        self.db.commit()
        self.db.refresh(record)
        return self._receipt(record)

    def withdraw_feedback(self, user_id: int, identifier: Any) -> Dict[str, Any]:
        record = self._get_owned(user_id, identifier)
        if not record.is_active or record.status == STATUS_WITHDRAWN:
            return {
                "ok": True,
                "id": record.id,
                "receipt_no": self._receipt_no(record.id),
                "status": STATUS_WITHDRAWN,
            }
        now = _utcnow()
        record.is_active = False
        record.status = STATUS_WITHDRAWN
        record.withdrawn_at = now
        record.updated_at = now
        self.db.commit()
        self.db.refresh(record)
        return {
            "ok": True,
            "id": record.id,
            "receipt_no": self._receipt_no(record.id),
            "status": STATUS_WITHDRAWN,
        }

    # ------------------------------------------------------------------
    # 管理侧：用户反馈列表
    # ------------------------------------------------------------------

    def _resolve_assignable_user(self, raw_assigned: Any) -> Optional[int]:
        """校验可指派负责人：None/空串=清空；否则必须是启用的处理人员。"""
        if raw_assigned is None or raw_assigned == "":
            return None
        if isinstance(raw_assigned, bool):
            raise FeedbackValidationError("assigned_to 必须为管理员用户 ID")
        try:
            assigned_to = int(raw_assigned)
        except (TypeError, ValueError) as exc:
            raise FeedbackValidationError("assigned_to 必须为管理员用户 ID") from exc
        if assigned_to <= 0:
            raise FeedbackValidationError("assigned_to 必须为管理员用户 ID")
        assignee = self.db.query(User).filter(User.id == assigned_to).first()
        if (
            assignee is None
            or not bool(assignee.is_active)
            or assignee.role not in ASSIGNABLE_ROLES
        ):
            raise FeedbackValidationError(
                "assigned_to 必须为存在的处理人员（管理员/工程师/开发者）"
            )
        return assigned_to

    def list_assignees(
        self, query: Optional[str] = None, limit: int = 50,
    ) -> Dict[str, Any]:
        """管理员选择反馈负责人：仅返回启用的员工账号（不含普通用户/禁用账号）。"""
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = 50
        limit_value = max(1, min(_ASSIGNEE_LIMIT_MAX, limit_value))

        base = self.db.query(User).filter(
            User.is_active.is_(True),
            User.role.in_(ASSIGNABLE_ROLES),
        )
        keyword = str(query).strip() if query is not None else ""
        if keyword:
            escaped = (
                keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            pattern = f"%{escaped}%"
            base = base.filter(
                or_(
                    User.username.ilike(pattern, escape="\\"),
                    User.email.ilike(pattern, escape="\\"),
                )
            )
        total = int(base.count())
        users = (
            base.order_by(User.username.asc(), User.id.asc())
            .limit(limit_value)
            .all()
        )
        ids = [u.id for u in users]
        counts: Dict[int, int] = {}
        if ids:
            rows = (
                self.db.query(AnswerFeedback.assigned_to, func.count(AnswerFeedback.id))
                .filter(
                    AnswerFeedback.assigned_to.in_(ids),
                    AnswerFeedback.kind == KIND_NOT_HELPFUL,
                    AnswerFeedback.is_active.is_(True),
                    or_(
                        AnswerFeedback.status.is_(None),
                        AnswerFeedback.status != STATUS_WITHDRAWN,
                    ),
                    or_(
                        AnswerFeedback.process_status.is_(None),
                        AnswerFeedback.process_status.notin_(CLOSED_PROCESS_STATUSES),
                    ),
                )
                .group_by(AnswerFeedback.assigned_to)
                .all()
            )
            counts = {int(uid): int(cnt) for uid, cnt in rows}
        items = [
            {
                "id": u.id,
                "username": u.username,
                # User 模型没有独立显示名列：稳定回退为用户名，前端无需分支。
                "display_name": u.username,
                "role": u.role,
                "role_label": ROLE_LABELS.get(u.role, u.role),
                "open_feedback_count": counts.get(u.id, 0),
            }
            for u in users
        ]
        return {"items": items, "total": total}

    def list_review_items(
        self,
        page: int = 1,
        page_size: int = 20,
        status: Optional[str] = None,
        type_code: Optional[str] = None,
        keyword: Optional[str] = None,
        source: Optional[str] = None,
        process_status: Optional[str] = None,
        model: Optional[str] = None,
        days: Optional[int] = None,
    ) -> Dict[str, Any]:
        """列出用户「无帮助」反馈，按提交时间倒序分页。

        `status` 是展示状态（pending / approved / rejected），直接比对表字段。
        不传 `status` 时返回全部状态（已驳回的行不会消失），但默认排除
        已软撤回的记录；显式传 status=withdrawn 可查询撤回记录。
        """
        rows = self._feedback_rows(
            status, type_code, keyword,
            source=source, process_status=process_status, model=model,
            days=days,
        )

        # 统一排序：时间倒序，时间缺失的排最后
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
            # 本次查询的数据快照时间（UTC ISO 串）。与「运行监控」generated_at、
            # 「对话内容」/黄金集的 snapshot_at 同源同格式，前端统一格式化展示。
            "snapshot_at": datetime.now(timezone.utc).isoformat(),
        }

    def _feedback_rows(
        self,
        status: Optional[str],
        type_code: Optional[str],
        keyword: Optional[str],
        source: Optional[str] = None,
        process_status: Optional[str] = None,
        model: Optional[str] = None,
        days: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        query = self.db.query(AnswerFeedback, ChatSession.title, User.username).outerjoin(
            ChatSession, AnswerFeedback.session_id == ChatSession.id
        ).outerjoin(User, AnswerFeedback.user_id == User.id)
        query = query.filter(AnswerFeedback.kind == KIND_NOT_HELPFUL)
        if status:
            query = query.filter(AnswerFeedback.status == status)
        else:
            # 默认只展示活跃记录；撤回/历史停用记录需显式按状态查询
            query = query.filter(
                AnswerFeedback.is_active.is_(True),
                AnswerFeedback.status != STATUS_WITHDRAWN,
            )
        if source:
            query = query.filter(AnswerFeedback.source == source)
        if process_status:
            query = query.filter(AnswerFeedback.process_status == process_status)
        if model:
            if model == UNKNOWN_MODEL:
                query = query.filter(
                    or_(AnswerFeedback.model.is_(None), AnswerFeedback.model == "")
                )
            else:
                query = query.filter(AnswerFeedback.model == model)
        if days is not None:
            # 与 clusters 的 days 口径一致：0 表示不限，其余按滚动自然日窗口。
            days_value = max(0, min(3650, int(days)))
            if days_value > 0:
                query = query.filter(
                    AnswerFeedback.created_at.isnot(None),
                    AnswerFeedback.created_at >= _utcnow() - timedelta(days=days_value),
                )
        if type_code:
            query = query.filter(AnswerFeedback.type_code == type_code)
        if keyword:
            like = f"%{keyword}%"
            query = query.filter(
                (AnswerFeedback.question.ilike(like))
                | (AnswerFeedback.content.ilike(like))
                | (AnswerFeedback.answer_excerpt.ilike(like))
            )

        now = _utcnow()
        items: List[Dict[str, Any]] = []
        for record, session_title, username in query.all():
            created = _as_naive_utc(record.created_at)
            golden_status, golden_version = self._golden_summary(record)
            updated = _as_naive_utc(record.updated_at)
            items.append({
                "id": f"fb-{record.id}",
                "raw_id": record.id,
                "source": SOURCE_FEEDBACK,
                "source_label": "用户反馈",
                "feedback_source": record.source or SOURCE_ANSWER,
                "receipt_no": self._receipt_no(record.id),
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
                "answer_version": record.answer_version,
                "model": record.model,
                "status": record.status,
                "status_label": self._status_label(record.status),
                "is_active": bool(record.is_active) if record.is_active is not None else True,
                "process_status": record.process_status or "open",
                "assigned_to": record.assigned_to,
                "resolution_type": record.resolution_type,
                "resolution_note": record.resolution_note,
                "golden_sample_id": record.golden_sample_id,
                "golden_sample_status": golden_status,
                "golden_sample_version": golden_version,
                "resolved_at": _iso(record.resolved_at),
                "age_days": self._age_days(created, now),
                "completion_days": self._completion_days(created, record.resolved_at),
                "reject_reason": record.reject_reason,
                "knowledge_parent_id": record.knowledge_parent_id,
                "knowledge_doc_id": record.knowledge_doc_id,
                "knowledge_path_label": record.knowledge_path_label,
                "title": _truncate(record.question, _TITLE_MAX) or "（无提问内容）",
                "doc_type": None,
                "quality_score": None,
                "issues": [],
                "created_at": created.isoformat() if created else None,
                "updated_at": updated.isoformat() if updated else None,
            })
        return items

    @staticmethod
    def _status_label(status: Optional[str]) -> str:
        return {
            STATUS_PENDING: "待审核",
            STATUS_APPROVED: "已通过",
            STATUS_REJECTED: "已驳回",
            STATUS_WITHDRAWN: "已撤回",
        }.get(str(status or ""), str(status or ""))

    @staticmethod
    def _age_days(created_naive: Optional[datetime], now: datetime) -> Optional[int]:
        if created_naive is None:
            return None
        now_naive = _as_naive_utc(now)
        if now_naive is None:
            return None
        return max(0, (now_naive - created_naive).days)

    @staticmethod
    def _completion_days(
        created_naive: Optional[datetime],
        resolved_at: Optional[datetime],
    ) -> Optional[float]:
        if created_naive is None or resolved_at is None:
            return None
        resolved_naive = _as_naive_utc(resolved_at)
        if resolved_naive is None:
            return None
        return round(max(0.0, (resolved_naive - created_naive).total_seconds() / 86400), 2)

    def _golden_summary(self, record: AnswerFeedback) -> Tuple[Optional[str], Optional[int]]:
        if not record.golden_sample_id:
            return None, None
        sample = (
            self.db.query(GoldenSample.status, GoldenSample.sample_version)
            .filter(GoldenSample.id == record.golden_sample_id)
            .first()
        )
        if sample is None:
            return None, None
        return sample[0], sample[1]

    # ------------------------------------------------------------------
    # 管理侧：查看 / 编辑
    # ------------------------------------------------------------------

    def get_item(self, item_id: str) -> Dict[str, Any]:
        _, raw_id = self._parse_item_id(item_id)
        record = self._get_feedback(raw_id)
        return self._feedback_detail(record)

    def update_item(self, item_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """编辑反馈内容：可改类型、用户提问与补充说明。改完仍保留原状态。"""
        _, raw_id = self._parse_item_id(item_id)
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

    # ------------------------------------------------------------------
    # 管理侧：处理闭环（流程状态 / 责任归属 / 转黄金样本）
    # ------------------------------------------------------------------

    def update_workflow(
        self,
        item_id: str,
        data: Optional[Dict[str, Any]],
        operator: Optional[User] = None,
        request: Any = None,
    ) -> Dict[str, Any]:
        """更新反馈处理流程。

        人工关闭只需选择非 ``regression_passed`` 的处置类型并填写说明；
        ``regression_passed`` 仍须绑定真实通过的逐样本全量回归证据。
        旧数据中已关闭的记录允许继续维护、重新打开或补充关联样本，不追溯校验。
        """
        _, raw_id = self._parse_item_id(item_id)
        record = self._get_feedback(raw_id)
        if not record.is_active or record.status == STATUS_WITHDRAWN:
            raise ReviewConflict("已撤回的反馈不可更新处理流程")
        data = data or {}
        allowed = {"process_status", "assigned_to", "resolution_type", "resolution_note"}
        extra = set(data.keys()) - allowed
        if extra:
            raise FeedbackValidationError(f"不支持的字段: {', '.join(sorted(extra))}")

        old_status = record.process_status or "open"
        new_status = old_status
        if "process_status" in data:
            candidate = data.get("process_status")
            if candidate not in PROCESS_STATUSES:
                raise FeedbackValidationError(
                    f"process_status 必须是 {', '.join(PROCESS_STATUSES)} 之一"
                )
            new_status = candidate

        assigned_to = record.assigned_to
        if "assigned_to" in data:
            assigned_to = self._resolve_assignable_user(data.get("assigned_to"))

        previous_resolution_type = record.resolution_type
        resolution_type = previous_resolution_type
        resolution_type_explicit = "resolution_type" in data
        if "resolution_type" in data:
            raw_resolution = data.get("resolution_type")
            if raw_resolution is None or raw_resolution == "":
                resolution_type = None
            elif (
                not isinstance(raw_resolution, str)
                or raw_resolution.strip() not in RESOLUTION_TYPES
            ):
                raise FeedbackValidationError(
                    f"resolution_type 必须是 {', '.join(RESOLUTION_TYPES)} 之一"
                )
            else:
                resolution_type = raw_resolution.strip()
        resolution_note = record.resolution_note
        if "resolution_note" in data:
            resolution_note = _truncate(data.get("resolution_note"), 4000)

        entering_closed = new_status == "closed" and old_status != "closed"
        resolution_type_changed = (
            resolution_type_explicit and resolution_type != previous_resolution_type
        )
        if entering_closed and not (resolution_type_explicit and resolution_type):
            raise FeedbackValidationError(
                "关闭反馈必须显式选择有效的 resolution_type"
            )
        if (
            new_status == "closed"
            and resolution_type_explicit
            and not resolution_type
            and previous_resolution_type
        ):
            # 旧 closed 本就没有类型时，空值是与存量一致的 no-op，允许负责人/
            # 备注的旧客户端整包回传；已有最终类型则禁止清空。
            raise FeedbackValidationError("已关闭反馈的 resolution_type 不能为空")

        if new_status == "ignored":
            # 前端显式置为 ignored 时必须同时给出处理说明
            if "process_status" in data and not (resolution_note or "").strip():
                raise FeedbackValidationError("ignored（暂不处理）必须填写 resolution_note")
            if not (resolution_note or "").strip():
                raise FeedbackValidationError("ignored（暂不处理）必须填写 resolution_note")

        has_resolution_note = bool((resolution_note or "").strip())
        had_resolution_note = bool((record.resolution_note or "").strip())
        asserting_manual_close = (
            new_status == "closed"
            and resolution_type not in (None, "regression_passed")
            and (
                entering_closed
                or resolution_type_changed
                or (had_resolution_note and not has_resolution_note)
            )
        )
        if asserting_manual_close and not has_resolution_note:
            raise FeedbackValidationError(
                "人工关闭反馈必须填写 resolution_note（处置说明）"
            )

        # 仅对“新宣称回归通过”的请求做证据门禁：
        # - 新进入 closed 且本次显式提交 regression_passed；
        # - 或把处置类型新改为 regression_passed（含非 closed 状态）。
        # 已保存的 regression_passed、旧 closed 的备注/负责人维护和 reopen
        # 不因历史证据失效而被追溯阻断；再次从非 closed 关闭仍会重新强校验。
        asserting_regression_pass = (
            resolution_type == "regression_passed"
            and (entering_closed or resolution_type_changed)
        )
        if asserting_regression_pass and not self._regression_passed_evidence(record):
            raise ReviewConflict(
                "缺少逐样本回归证据：关联黄金样本须已通过审核，最新回归须整体通过，"
                "且该样本在记录的运行/版本/配置下确实通过"
            )

        now = _utcnow()
        record.assigned_to = assigned_to
        record.resolution_type = resolution_type
        record.resolution_note = resolution_note
        record.process_status = new_status
        if new_status in CLOSED_PROCESS_STATUSES:
            if old_status != new_status or record.resolved_at is None:
                record.resolved_at = now
        else:
            record.resolved_at = None
        record.updated_at = now
        self.db.commit()
        self.db.refresh(record)

        try:
            from app.services.system.audit_log import record_operation

            record_operation(
                self.db,
                operator,
                "feedback.workflow",
                target_type="feedback",
                target_id=record.id,
                detail={
                    "from_status": old_status,
                    "to_status": new_status,
                    "assigned_to": assigned_to,
                    "resolution_type": resolution_type,
                    "resolution_note": resolution_note,
                },
                request=request,
            )
        except Exception as exc:  # noqa: BLE001 - 审计失败不阻断业务
            logger.warning("[FeedbackService] audit workflow failed: %s", exc)
        return self._feedback_detail(record)

    def _regression_passed_evidence(self, record: AnswerFeedback) -> bool:
        """校验关联黄金样本在最新一次通过的回归中有逐样本强证据。

        要求：
        - 反馈已关联真实存在且状态为 approved 的黄金样本；
        - 最新一条回归记录状态为 passed、失败数为 0、样本数 > 0；
        - 回归完成时间不早于样本最近一次审核/修改时间。
        - 该运行的 metrics.sample_evidence 必须证明：同一 golden 指纹与
          run_id、样本版本与内容指纹、所含阶段全部通过、scope 合法，且记录
          的测试配置/版本仍与当前回归装置一致。仅有旧版汇总计数的记录不算证据。
        """
        if not record.golden_sample_id:
            return False
        sample = (
            self.db.query(GoldenSample)
            .filter(GoldenSample.id == record.golden_sample_id)
            .first()
        )
        if sample is None or sample.status != "approved":
            return False
        run = (
            self.db.query(RegressionRun)
            .order_by(RegressionRun.id.desc())
            .first()
        )
        if run is None or run.status != "passed":
            return False
        total = run.total_samples
        if not isinstance(total, int) or isinstance(total, bool) or total <= 0:
            return False
        if run.failed is not None and run.failed != 0:
            return False
        if run.passed is not None and run.passed < total:
            return False
        finished = _as_naive_utc(run.finished_at)
        if finished is None:
            return False
        sample_times = [
            _as_naive_utc(sample.approved_at),
            _as_naive_utc(sample.updated_at),
            _as_naive_utc(sample.created_at),
        ]
        sample_times = [value for value in sample_times if value is not None]
        if not sample_times or finished < max(sample_times):
            return False
        evidence = verified_sample_evidence(self.db, run, sample)
        # A selective failure rerun only covers its selected samples.  It may
        # prove those samples for the workbench, but it can never close a
        # feedback as a full-regression pass.
        return (
            evidence is not None
            and evidence.get("scope") == "full_regression"
        )

    def _verified_regression_evidence(self, record: AnswerFeedback) -> Optional[Dict[str, Any]]:
        """只向 API 暴露通过强校验的样本级证明（供界面如实标注测试范围）。"""
        if not record.golden_sample_id:
            return None
        sample = self.db.get(GoldenSample, record.golden_sample_id)
        run = self.db.query(RegressionRun).order_by(RegressionRun.id.desc()).first()
        if sample is None or run is None:
            return None
        evidence = verified_sample_evidence(self.db, run, sample)
        if evidence is None or evidence.get("scope") != "full_regression":
            return None
        return evidence

    @staticmethod
    def _regression_evidence_summary(
        evidence: Dict[str, Any], sample_id: int,
    ) -> Optional[Dict[str, Any]]:
        matches = [
            row for row in evidence.get("samples", [])
            if isinstance(row, dict) and row.get("sample_id") == sample_id
        ]
        if len(matches) != 1:
            return None
        return {
            "run_id": evidence["run_id"],
            "sample_id": sample_id,
            "sample_version": matches[0]["sample_version"],
            "scope": evidence["scope"],
            "tested_config": dict(evidence["tested_config"]),
            # A deterministic/mock replay is not a test of the LLM or
            # configuration that produced the original user answer.
            "original_answer_config_verified": False,
        }

    def convert_to_golden_sample(
        self,
        item_id: str,
        data: Optional[Dict[str, Any]] = None,
        operator: Optional[User] = None,
    ) -> Dict[str, Any]:
        """将无帮助反馈转为草稿黄金样本，并幂等回填关联。"""
        _, raw_id = self._parse_item_id(item_id)
        record = self._get_feedback(raw_id)
        if record.kind != KIND_NOT_HELPFUL:
            raise FeedbackValidationError("只有「无帮助」反馈可以转黄金样本")
        if not record.is_active or record.status == STATUS_WITHDRAWN:
            raise ReviewConflict("已撤回的反馈不能转黄金样本")
        data = data or {}
        allowed = {"expected_answer", "category", "device_model"}
        extra = set(data.keys()) - allowed
        if extra:
            raise FeedbackValidationError(f"不支持的字段: {', '.join(sorted(extra))}")

        if record.golden_sample_id:
            existing = (
                self.db.query(GoldenSample)
                .filter(GoldenSample.id == record.golden_sample_id)
                .first()
            )
            if existing is not None:
                return {
                    "ok": True,
                    "created": False,
                    "sample": self._golden_sample_summary(existing),
                    "feedback": self._feedback_detail(record),
                }

        expected_answer = data.get("expected_answer")
        if expected_answer is not None and not isinstance(expected_answer, str):
            expected_answer = str(expected_answer)
        category = _truncate(data.get("category"), 64)
        device_model = _truncate(data.get("device_model"), 120)
        question = record.question or record.content or "用户反馈"
        trace_id = None
        if record.message_id is not None:
            trace = (
                self.db.query(RetrievalTrace.id)
                .filter(RetrievalTrace.message_id == record.message_id)
                .order_by(RetrievalTrace.id.desc())
                .first()
            )
            trace_id = trace[0] if trace else None

        actor_id = getattr(operator, "id", None)
        actor_role = getattr(operator, "role", None) or "admin"
        actor_name = getattr(operator, "username", None)
        create_kwargs: Dict[str, Any] = {
            "question": question,
            "actor_id": actor_id,
            "actor_role": actor_role,
            "actor_name": actor_name,
            "expected_answer": expected_answer or "",
            "category": category,
            "device_model": device_model,
            "trace_id": trace_id,
            "submit": False,  # 反馈生成的样本先进入草稿，需人工补全与审核
        }
        create_params = inspect.signature(GoldenSampleService.create).parameters
        if "source_type" in create_params:
            create_kwargs["source_type"] = SOURCE_FEEDBACK
        if "source_feedback_id" in create_params:
            create_kwargs["source_feedback_id"] = record.id
        try:
            sample = GoldenSampleService(self.db).create(**create_kwargs)
        except GoldenSampleError as exc:
            raise ReviewConflict(str(exc)) from exc
        sample.source_type = SOURCE_FEEDBACK
        sample.source_feedback_id = record.id
        self.db.flush()

        already_finally_resolved = (
            record.process_status == "closed"
            and bool((record.resolution_type or "").strip())
        )
        if record.process_status not in ("verifying", "closed"):
            record.process_status = "planned"
        # 已关闭且已有最终处置类型时，转样本只补充证据关联，不重写人工闭环结论。
        if not already_finally_resolved:
            record.resolution_type = "golden_sample_created"
        record.golden_sample_id = sample.id
        record.updated_at = _utcnow()
        self.db.commit()
        self.db.refresh(sample)
        self.db.refresh(record)
        return {
            "ok": True,
            "created": True,
            "sample": self._golden_sample_summary(sample),
            "feedback": self._feedback_detail(record),
        }

    @staticmethod
    def _golden_sample_summary(sample: GoldenSample) -> Dict[str, Any]:
        return {
            "id": sample.id,
            "question": sample.question,
            "status": sample.status,
            "sample_version": sample.sample_version,
            "source_type": sample.source_type,
            "source_feedback_id": sample.source_feedback_id,
            "expected_answer": sample.expected_answer,
            "category": sample.category,
            "device_model": sample.device_model,
            "trace_id": sample.trace_id,
        }

    # ------------------------------------------------------------------
    # 管理侧：反馈聚合（按类型 / 模型 / 处理状态 / 账龄）
    # ------------------------------------------------------------------

    def clusters(self, days: int = 30, source: str = SOURCE_ANSWER) -> Dict[str, Any]:
        source_value = str(source or SOURCE_ANSWER).strip().lower() or SOURCE_ANSWER
        if source_value != SOURCE_ANSWER:
            raise FeedbackValidationError("clusters 仅支持统计 source=answer 的回答反馈")
        try:
            days_value = int(days if days is not None else 30)
        except (TypeError, ValueError):
            days_value = 30
        days_value = max(0, min(3650, days_value))
        now = _utcnow()
        now_naive = _as_naive_utc(now)
        since_naive: Optional[datetime] = None
        if days_value > 0:
            since_naive = now_naive - timedelta(days=days_value)
        since = (
            since_naive.replace(tzinfo=timezone.utc).isoformat()
            if since_naive is not None else None
        )

        query = self.db.query(AnswerFeedback).filter(
            AnswerFeedback.is_active.is_(True),
            AnswerFeedback.source == SOURCE_ANSWER,
        )
        if since_naive is not None:
            query = query.filter(
                AnswerFeedback.created_at.isnot(None),
                AnswerFeedback.created_at >= since_naive,
            )
        records: List[AnswerFeedback] = query.all()

        negative = [r for r in records if r.kind == KIND_NOT_HELPFUL]
        helpful_count = sum(1 for r in records if r.kind == KIND_HELPFUL)
        recent_start = now_naive - timedelta(days=7)
        previous_start = now_naive - timedelta(days=14)

        cluster_map: Dict[str, Dict[str, Any]] = {}
        cluster_models: Dict[str, Counter] = defaultdict(Counter)
        cluster_affected: Dict[str, set] = defaultdict(set)
        by_model: Dict[str, Dict[str, Any]] = {}
        process_counter: Counter = Counter()
        aging_counts = {"0-1d": 0, "1-3d": 0, "3-7d": 0, "7d+": 0}
        affected_messages = set()
        affected_sessions = set()
        recent_negative = 0
        previous_negative = 0

        for record in records:
            created = _as_naive_utc(record.created_at)
            model_key = _clean_model(record.model) or UNKNOWN_MODEL
            model_entry = by_model.setdefault(model_key, {
                "model": model_key, "count": 0, "pending": 0, "helpful": 0, "negative": 0,
            })
            model_entry["count"] += 1
            if record.status == STATUS_PENDING:
                model_entry["pending"] += 1
            if record.kind == KIND_HELPFUL:
                model_entry["helpful"] += 1
            else:
                model_entry["negative"] += 1

            if record.kind != KIND_NOT_HELPFUL:
                continue
            code = record.type_code or "other"
            entry = cluster_map.get(code)
            if entry is None:
                entry = {
                    "type_code": code,
                    "type_label": record.type_label or feedback_type_label(code),
                    "count": 0,
                    "pending": 0,
                    "approved": 0,
                    "rejected": 0,
                    "open": 0,
                    "closed": 0,
                }
                cluster_map[code] = entry
            entry["count"] += 1
            if record.status == STATUS_PENDING:
                entry["pending"] += 1
            elif record.status == STATUS_APPROVED:
                entry["approved"] += 1
            elif record.status == STATUS_REJECTED:
                entry["rejected"] += 1
            process_status = record.process_status or "open"
            # 处置流程（待排查/已分类/…）只属于无帮助反馈；有帮助反馈没有闭环流程，
            # 若计入会让前端「待闭环（未关闭）」把已自动通过的 helpful 也算进去。
            process_counter[process_status] += 1
            if process_status == "open":
                entry["open"] += 1
            elif process_status == "closed":
                entry["closed"] += 1
            if model_key != UNKNOWN_MODEL:
                cluster_models[code][model_key] += 1

            if record.message_id is not None:
                key = ("m", record.message_id)
                cluster_affected[code].add(key)
                affected_messages.add(key)
            if record.session_id is not None:
                affected_sessions.add(record.session_id)

            if created is not None:
                if created >= recent_start:
                    recent_negative += 1
                elif created >= previous_start:
                    previous_negative += 1
                age_days_value = max(0.0, (now_naive - created).total_seconds() / 86400.0)
                if age_days_value < 1:
                    aging_counts["0-1d"] += 1
                elif age_days_value < 3:
                    aging_counts["1-3d"] += 1
                elif age_days_value < 7:
                    aging_counts["3-7d"] += 1
                else:
                    aging_counts["7d+"] += 1
            else:
                aging_counts["7d+"] += 1

        cluster_list: List[Dict[str, Any]] = []
        knowledge_gaps: List[Dict[str, Any]] = []
        for code, entry in cluster_map.items():
            models = cluster_models.get(code)
            top_model = None
            if models:
                top_model = sorted(models.items(), key=lambda item: (-item[1], item[0]))[0][0]
            entry["top_model"] = top_model
            entry["affected_messages"] = len(cluster_affected.get(code, set()))
            delta = 0
            for record in negative:
                if (record.type_code or "other") != code:
                    continue
                created = _as_naive_utc(record.created_at)
                if created is None:
                    continue
                if created >= recent_start:
                    delta += 1
                elif created >= previous_start:
                    delta -= 1
            entry["delta_7d"] = delta
            cluster_list.append(entry)
        cluster_list.sort(key=lambda item: (-item["count"], item["type_code"]))
        for entry in cluster_list:
            if entry["type_code"] in ("other", "not_helpful", ""):
                continue
            knowledge_gaps.append({
                "type_code": entry["type_code"],
                "type_label": entry["type_label"],
                "count": entry["count"],
                "delta_7d": entry["delta_7d"],
                "affected_messages": entry["affected_messages"],
            })

        aging = [
            {"key": "0-1d", "label": "0-1天", "count": aging_counts["0-1d"]},
            {"key": "1-3d", "label": "1-3天", "count": aging_counts["1-3d"]},
            {"key": "3-7d", "label": "3-7天", "count": aging_counts["3-7d"]},
            {"key": "7d+", "label": "7天以上", "count": aging_counts["7d+"]},
        ]
        model_list = sorted(
            by_model.values(), key=lambda item: (-item["count"], item["model"])
        )
        process_list = [
            {"status": status, "count": count}
            for status, count in sorted(
                process_counter.items(), key=lambda item: (-item[1], item[0])
            )
        ]
        # 以下闭环指标均只针对无帮助反馈（有帮助反馈不进入处置流程）。
        golden_linked = sum(1 for r in negative if r.golden_sample_id)
        regression_linked = sum(1 for r in negative if r.resolution_type == "regression_passed")
        closed_count = sum(1 for r in negative if (r.process_status or "") == "closed")
        ignored_count = sum(1 for r in negative if (r.process_status or "") == "ignored")
        open_backlog = sum(
            1 for r in negative
            if (r.process_status or "open") not in CLOSED_PROCESS_STATUSES
        )
        return {
            "window_days": days_value,
            "since": since,
            "source": SOURCE_ANSWER,
            "total": len(records),
            "helpful_total": helpful_count,
            "negative_total": len(negative),
            "negative_rate": round(len(negative) / len(records), 4) if records else 0.0,
            "clusters": cluster_list,
            "knowledge_gaps": knowledge_gaps,
            "by_model": model_list,
            "by_process_status": process_list,
            "aging": aging,
            "golden_linked": golden_linked,
            "regression_linked": regression_linked,
            "closed": closed_count,
            "ignored": ignored_count,
            "open_backlog": open_backlog,
            "affected_messages": len(affected_messages),
            "affected_sessions": len(affected_sessions),
            "recent_7d": recent_negative,
            "previous_7d": previous_negative,
            "delta_7d": recent_negative - previous_negative,
        }

    @staticmethod
    def _parse_item_id(item_id: str) -> Tuple[str, int]:
        text = str(item_id or "").strip()
        try:
            if text.lower().startswith("fb-"):
                return SOURCE_FEEDBACK, int(text.split("-", 1)[1])
            if text.upper().startswith("FB-"):
                return SOURCE_FEEDBACK, int(text[3:])
            return SOURCE_FEEDBACK, int(text)
        except (TypeError, ValueError) as exc:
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
        session_model = None
        if record.session_id is not None:
            session = (
                self.db.query(ChatSession.title, ChatSession.model)
                .filter(ChatSession.id == record.session_id)
                .first()
            )
            if session:
                session_title = session[0]
                session_model = session[1]
        username = None
        if record.user_id is not None:
            user = self.db.query(User.username).filter(
                User.id == record.user_id
            ).first()
            username = user[0] if user else None
        created = _as_naive_utc(record.created_at)
        updated = _as_naive_utc(record.updated_at)
        now = _utcnow()
        golden_sample = None
        trace_id = None
        golden_status, golden_version = self._golden_summary(record)
        if record.golden_sample_id:
            sample = (
                self.db.query(GoldenSample)
                .filter(GoldenSample.id == record.golden_sample_id)
                .first()
            )
            if sample is not None:
                golden_sample = {
                    "id": sample.id,
                    "question": sample.question,
                    "status": sample.status,
                    "sample_version": sample.sample_version,
                    "source_type": sample.source_type,
                    "source_feedback_id": sample.source_feedback_id,
                    "expected_answer": sample.expected_answer,
                    "category": sample.category,
                    "device_model": sample.device_model,
                    "trace_id": sample.trace_id,
                }
                trace_id = sample.trace_id
        if trace_id is None and record.message_id is not None:
            trace = (
                self.db.query(RetrievalTrace.id)
                .filter(RetrievalTrace.message_id == record.message_id)
                .order_by(RetrievalTrace.id.desc())
                .first()
            )
            trace_id = trace[0] if trace else None
        regression_evidence = None
        # 回归证据是可选佐证：无论人工处置类型为何，只要关联样本的有效证据
        # 仍通过强校验就如实返回；无效/过期/缺失时一律为 None。
        if record.golden_sample_id and self._regression_passed_evidence(record):
            evidence = self._verified_regression_evidence(record)
            if evidence is not None:
                regression_evidence = self._regression_evidence_summary(
                    evidence, record.golden_sample_id,
                )
        return {
            "id": f"fb-{record.id}",
            "raw_id": record.id,
            "source": SOURCE_FEEDBACK,
            "source_label": "用户反馈",
            "feedback_source": record.source or SOURCE_ANSWER,
            "receipt_no": self._receipt_no(record.id),
            "session_id": record.session_id,
            "message_id": record.message_id,
            "session_title": session_title or "（无标题）",
            "session_model": session_model,
            "username": username or "未知用户",
            "type_code": record.type_code,
            "type_label": record.type_label or feedback_type_label(record.type_code),
            "kind": record.kind,
            "content": record.content,
            "question": record.question,
            "answer_excerpt": record.answer_excerpt,
            "answer_version": record.answer_version,
            "model": record.model,
            "status": record.status,
            "status_label": self._status_label(record.status),
            "is_active": bool(record.is_active) if record.is_active is not None else True,
            "process_status": record.process_status or "open",
            "assigned_to": record.assigned_to,
            "resolution_type": record.resolution_type,
            "resolution_note": record.resolution_note,
            "regression_evidence": regression_evidence,
            "golden_sample_id": record.golden_sample_id,
            "golden_sample_status": golden_status,
            "golden_sample_version": golden_version,
            "golden_sample": golden_sample,
            "trace_id": trace_id,
            "resolved_at": _iso(record.resolved_at),
            "withdrawn_at": _iso(record.withdrawn_at),
            "reject_reason": record.reject_reason,
            "knowledge_parent_id": record.knowledge_parent_id,
            "knowledge_doc_id": record.knowledge_doc_id,
            "knowledge_path_label": record.knowledge_path_label,
            "title": _truncate(record.question, _TITLE_MAX) or "（无提问内容）",
            "doc_type": None,
            "quality_score": None,
            "issues": [],
            "created_at": created.isoformat() if created else None,
            "updated_at": updated.isoformat() if updated else None,
            "age_days": self._age_days(created, now),
            "completion_days": self._completion_days(created, record.resolved_at),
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
        _, raw_id = self._parse_item_id(item_id)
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

        # 「审核通过」只代表内容入库；是否可被检索由独立的索引状态表达。
        # 先落 pending，再同步尝试索引；失败记 failed + 脱敏摘要且不抛出，
        # 审核结果仍成功（反馈 approved、文档 active），由前端提示并允许重试。
        from app.services.knowledge.index_state_service import (
            KnowledgeIndexStateService,
            sanitize_index_error,
        )

        doc_id = int(doc.id)
        index_fields: Dict[str, Any]
        try:
            index_fields = KnowledgeIndexStateService(self.db).index_document(doc_id)
        except Exception as exc:  # noqa: BLE001 - 索引状态异常不能把审核改写成失败
            logger.exception(
                "[FeedbackService] track index state for approved doc %s failed: %s",
                doc_id, exc,
            )
            try:
                index_fields = KnowledgeIndexStateService(self.db).mark_failed(doc_id, exc)
            except Exception:  # noqa: BLE001 - 连失败状态都写不进时仍如实返回 failed
                logger.exception(
                    "[FeedbackService] persist failed index state for doc %s failed", doc_id,
                )
                index_fields = {
                    "index_state": "failed",
                    "index_error": sanitize_index_error(exc),
                    "index_attempts": 0,
                    "index_updated_at": None,
                }

        result: Dict[str, Any] = {
            "ok": True,
            "id": record.id,
            "doc_id": doc_id,
            "quality_score": fmt.get("quality_score"),
            "issues": fmt["issues"],
        }
        result.update(index_fields)
        return result

    def reject(
        self,
        item_id: str,
        reason: Optional[str] = None,
        reviewer_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """驳回：只把状态置为 rejected 并记录原因，记录保留在列表中。"""
        _, raw_id = self._parse_item_id(item_id)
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
        _, raw_id = self._parse_item_id(item_id)
        target = (doc_type or "").strip() or "case"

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
        """与知识库手工入库一致的规范化：分节、元信息、诊断剧本。

        索引不在这里吞错执行：审核通过后由 KnowledgeIndexStateService 单独
        跟踪 pending → indexed/failed，避免 reindex 失败被忽略却显示已索引。
        """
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
                AnswerFeedback.source == SOURCE_ANSWER,
                AnswerFeedback.is_active.is_(True),
            )
            .all()
        )

        helpful_total = 0
        not_helpful_total = 0
        excluded_mock_count = 0
        open_feedback_count = 0
        closed_feedback_count = 0
        golden_converted_count = 0
        type_counter: Counter = Counter()
        type_labels = {
            str(t["code"]): str(t["label"]) for t in feedback_types()
        }
        status_counter: Counter = Counter()
        model_stats: Dict[str, Dict[str, Any]] = {}

        daily: Dict[str, Dict[str, int]] = defaultdict(
            lambda: {"helpful": 0, "not_helpful": 0}
        )
        for key, _label, _start in buckets:
            daily[key]  # 预置空白桶，趋势图不出现断点

        for record in rows:
            created = _as_naive_utc(record.created_at)
            if created is None:
                continue
            # 按回答模型明细始终包含演示模型流量（带 is_mock 标记，供前端标注「演示」）；
            # 但演示/占位模型不计入质量汇总、趋势、类型分布等正式统计（NULL 历史记录保留）。
            is_mock = _is_mock_model(record.model)
            model_key = _clean_model(record.model) or UNKNOWN_MODEL
            model_entry = model_stats.setdefault(model_key, {
                "model": model_key,
                "helpful": 0,
                "not_helpful": 0,
                "pending_review": 0,
                "is_mock": is_mock,
            })
            if record.kind == KIND_HELPFUL:
                model_entry["helpful"] += 1
            else:
                model_entry["not_helpful"] += 1
                if record.status == STATUS_PENDING:
                    model_entry["pending_review"] += 1
            if is_mock:
                excluded_mock_count += 1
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
                process_status = record.process_status or "open"
                if process_status == "closed":
                    closed_feedback_count += 1
                elif process_status != "ignored":
                    open_feedback_count += 1
                if record.golden_sample_id:
                    golden_converted_count += 1

        model_breakdown = []
        for entry in model_stats.values():
            total_by_model = entry["helpful"] + entry["not_helpful"]
            model_breakdown.append({
                "model": entry["model"],
                "helpful": entry["helpful"],
                "not_helpful": entry["not_helpful"],
                "total": total_by_model,
                "helpful_rate": round(entry["helpful"] / total_by_model, 4) if total_by_model else 0.0,
                "pending_review": entry["pending_review"],
                "is_mock": entry["is_mock"],
            })
        model_breakdown.sort(key=lambda item: (-item["total"], item["model"]))

        platform_total = (
            self.db.query(AnswerFeedback)
            .filter(
                AnswerFeedback.created_at.isnot(None),
                AnswerFeedback.created_at >= since_naive,
                AnswerFeedback.source == SOURCE_PLATFORM,
                AnswerFeedback.is_active.is_(True),
            )
            .count()
        )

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
        recent_candidates = (
            self.db.query(AnswerFeedback)
            .filter(
                AnswerFeedback.created_at.isnot(None),
                AnswerFeedback.source == SOURCE_ANSWER,
                AnswerFeedback.is_active.is_(True),
            )
            .order_by(AnswerFeedback.created_at.desc(), AnswerFeedback.id.desc())
            .all()
        )
        recent_candidates = [
            record for record in recent_candidates
            if not _is_mock_model(record.model)
        ]
        recent_total = len(recent_candidates)
        total_pages = max(1, (recent_total + recent_page_size - 1) // recent_page_size)
        recent_page = max(1, min(total_pages, int(recent_page or 1)))
        start = (recent_page - 1) * recent_page_size
        recent = recent_candidates[start:start + recent_page_size]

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
                "open_feedback": open_feedback_count,
                "closed_feedback": closed_feedback_count,
                "golden_converted": golden_converted_count,
                "platform_total": platform_total,
                "excluded_mock_count": excluded_mock_count,
            },
            "type_breakdown": type_breakdown,
            "top_type": top_type,
            "trend": trend,
            "model_breakdown": model_breakdown,
            "recent_total": recent_total,
            "recent_page": recent_page,
            "recent_page_size": recent_page_size,
            "recent": [
                {
                    "id": record.id,
                    "receipt_no": self._receipt_no(record.id),
                    "kind": record.kind,
                    "type_code": record.type_code,
                    "type_label": record.type_label
                    or feedback_type_label(record.type_code),
                    "status": record.status,
                    "model": record.model,
                    "source": record.source or SOURCE_ANSWER,
                    "process_status": record.process_status or "open",
                    "answer_version": record.answer_version,
                    "question": _truncate(record.question, 120),
                    "content": _truncate(record.content, 200),
                    "created_at": (
                        _as_naive_utc(record.created_at).isoformat()
                        if record.created_at else None
                    ),
                }
                for record in recent
            ],
            "definitions": {
                "excluded_models": "model 为 mock（或 mock-/mock_/mock:/mock/ 前缀）的反馈不计入质量统计；历史 NULL 记录保留",
                "answer_scope": "仅统计 source=answer 且 is_active=True 的反馈",
                "golden_converted": "窗口内已关联 golden_sample_id 的无帮助反馈数",
            },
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
