"""运营闭环看板聚合服务。

口径（与前端 ``apps/web/src/api/operations.ts`` 对齐）：

- 窗口按 UTC 自然日计算：``days > 0`` 时从 ``(今天 - days + 1)`` 的 00:00Z 到当前时刻；
  ``days == 0`` 表示全量（daily 从最早活动日到今天）。
- 正式指标排除 mock / demo / fake 类模型或 provider；Mock 活动单独汇总在 ``mock``。
- 会话、回答、反馈、轨迹、Token 用量只统计未删除会话；回答反馈是快照，不依赖会话存在。
- 黄金样本、回归运行、知识库文档存量是全局口径，不受窗口和模型过滤影响；零命中率按窗口统计。
- ``model`` 过滤只影响会话/回答/反馈/轨迹/Token 相关的窗口指标与 ``models`` 列表。
- 费用只在价格目录/provider 档位命中时计算；落在内置兜底默认价（source == "default"）
  时按 0 计，避免为未知模型猜测价格。
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import (
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    GoldenSample,
    KnowledgeDocument,
    RegressionRun,
    RetrievalTrace,
    TokenUsage,
)
from app.services.system import model_pricing

UNKNOWN_MODEL = "未知模型"
MOCK_NAMES = {"mock", "mock-provider", "mock-proxy", "demo", "demo-provider", "fake"}


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """SQLite 会丢时区信息：naive 视为 UTC，aware 统一转 UTC。"""

    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def iso_utc(value: Optional[datetime]) -> Optional[str]:
    dt = as_utc(value)
    if dt is None:
        return None
    return dt.isoformat().replace("+00:00", "Z")


def rate(numerator: int, denominator: int) -> Optional[float]:
    if not denominator:
        return None
    return round(float(numerator) / float(denominator), 4)


def normalize_model(value: Any) -> str:
    text = str(value).strip() if value is not None else ""
    return text or UNKNOWN_MODEL


def is_mock_name(value: Any) -> bool:
    """mock / demo / fake 类名称（忽略大小写与供应商前缀分隔符）。"""

    if value is None:
        return False
    text = str(value).strip().lower()
    if not text:
        return False
    if text in MOCK_NAMES:
        return True
    tokens = [token for token in re.split(r"[^a-z0-9]+", text) if token]
    return any(token in {"mock", "demo", "fake"} for token in tokens)


def is_mock_row(provider: Any = None, model: Any = None) -> bool:
    return is_mock_name(provider) or is_mock_name(model)


def _runtime_default_provider() -> str:
    """返回当前生效的默认 LLM Provider，用于判断是否处于 Mock 演示模式。

    聊天模型的后台配置（``system_config.json``）优先于启动环境
    ``LLM_PROVIDER``；环境变量仍作为未写入后台配置时的默认值。
    这样后台已切换为真实模型时，不会因容器环境仍保留 ``mock`` 而误报。
    """

    env_provider = str(getattr(settings, "LLM_PROVIDER", "") or "").strip()
    try:
        from app.services.knowledge import provider_registry as registry_module

        cfg = registry_module._load_admin_config()
        llm = cfg.get("llm") if isinstance(cfg, dict) else None
        if isinstance(llm, dict):
            models = llm.get("models")
            if isinstance(models, list):
                chosen = next(
                    (
                        item
                        for item in models
                        if isinstance(item, dict) and bool(item.get("isDefault"))
                    ),
                    next((item for item in models if isinstance(item, dict)), None),
                )
                if chosen is not None and str(chosen.get("model") or "").strip():
                    provider = str(chosen.get("provider") or "").strip()
                    if provider:
                        return provider
            legacy_provider = str(llm.get("provider") or "").strip()
            if legacy_provider and str(llm.get("model") or "").strip():
                return legacy_provider
    except Exception:  # noqa: BLE001 - 配置不可读时退回启动环境默认值
        pass
    return env_provider


def _doc_id_from_value(value: Any) -> Optional[int]:
    """把 candidate doc_id / sources[].id 统一成正整数；无法识别返回 None。"""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = int(text)
        except ValueError:
            return None
        return number if number > 0 else None
    if isinstance(value, dict):
        for key in ("doc_id", "document_id", "knowledge_doc_id", "id"):
            if key in value:
                found = _doc_id_from_value(value.get(key))
                if found is not None:
                    return found
        return None
    return None


def _candidate_entries(value: Any) -> List[Any]:
    """把 RetrievalTrace.kb_candidates 归一成候选列表。"""

    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, dict):
        if "candidates" in value:
            candidates = value.get("candidates")
            if candidates is None:
                return []
            if isinstance(candidates, list):
                return candidates
            if isinstance(candidates, tuple):
                return list(candidates)
            # 容错：单个候选 / 以 doc_id 为 key 的映射
            if isinstance(candidates, dict):
                if any(k in candidates for k in ("doc_id", "document_id", "id")):
                    return [candidates]
                return list(candidates.values())
            return [candidates] if isinstance(candidates, (int, str)) else []
        if any(k in value for k in ("doc_id", "document_id", "knowledge_doc_id", "id")):
            return [value]
        return list(value.values()) if value else []
    if isinstance(value, (int, str)):
        return [value]
    return []


def candidate_doc_ids(value: Any) -> Set[int]:
    """单条轨迹里命中的文档 id 集合（一条轨迹同一文档最多计一次）。"""

    ids: Set[int] = set()
    for entry in _candidate_entries(value):
        doc_id = _doc_id_from_value(entry)
        if doc_id is not None:
            ids.add(doc_id)
    return ids


def message_doc_ids(value: Any) -> Set[int]:
    """单条回答 sources 里的文档 id 集合（一条消息同一文档最多计一次）。"""

    ids: Set[int] = set()
    if value is None:
        return ids
    entries: List[Any]
    if isinstance(value, dict):
        if "sources" in value and isinstance(value.get("sources"), (list, tuple)):
            entries = list(value["sources"])
        else:
            entries = [value]
    elif isinstance(value, (list, tuple)):
        entries = list(value)
    else:
        entries = [value]
    for entry in entries:
        doc_id = _doc_id_from_value(entry)
        if doc_id is not None:
            ids.add(doc_id)
    return ids


def _iso_rate_bucket(num: int, den: int) -> Optional[float]:
    return rate(num, den)


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------


class OperationsService:
    """运营闭环看板（只读聚合，Python 侧计算以保证 SQLite / PostgreSQL 一致）。"""

    def __init__(self, db: Session):
        self.db = db

    # -- public API ---------------------------------------------------------

    def overview(self, days: int = 7, model: Optional[str] = None) -> Dict[str, Any]:
        days = int(days)
        if days < 0 or days > 365:
            raise ValueError("days must be between 0 and 365")
        model_filter = (str(model).strip() if model is not None else "") or None
        filter_cf = model_filter.casefold() if model_filter else None
        now = utc_now()
        today = now.date()
        start_dt: Optional[datetime]
        if days > 0:
            start_dt = datetime.combine(today - timedelta(days=days - 1), time.min, tzinfo=timezone.utc)
        else:
            start_dt = None

        def in_window(value: Optional[datetime]) -> bool:
            dt = as_utc(value)
            if dt is None:
                return False
            if dt > now:
                return False
            return start_dt is None or dt >= start_dt

        # ---- raw metadata (never load large text content) -----------------
        session_rows = (
            self.db.query(ChatSession.id, ChatSession.model, ChatSession.is_deleted, ChatSession.created_at).all()
        )
        session_model: Dict[int, str] = {}
        session_deleted: Dict[int, bool] = {}
        session_created: Dict[int, Optional[datetime]] = {}
        for row in session_rows:
            session_model[int(row.id)] = normalize_model(row.model)
            session_deleted[int(row.id)] = bool(row.is_deleted)
            session_created[int(row.id)] = as_utc(row.created_at)

        def session_is_deleted(session_id: Any) -> bool:
            if session_id is None:
                return False
            try:
                sid = int(session_id)
            except (TypeError, ValueError):
                return False
            return bool(session_deleted.get(sid, False))

        message_rows = (
            self.db.query(
                ChatMessage.id,
                ChatMessage.session_id,
                ChatMessage.role,
                ChatMessage.model,
                ChatMessage.sources,
                ChatMessage.created_at,
            ).all()
        )
        message_model: Dict[int, str] = {}
        message_session: Dict[int, Optional[int]] = {}
        message_created: Dict[int, Optional[datetime]] = {}
        message_meta: List[Tuple[int, Optional[int], str, str, Any, Optional[datetime]]] = []
        for row in message_rows:
            mid = int(row.id)
            sid = int(row.session_id) if row.session_id is not None else None
            msg_model = normalize_model(row.model if getattr(row, "model", None) not in (None, "") else (session_model.get(sid) if sid is not None else None))
            message_model[mid] = msg_model
            message_session[mid] = sid
            message_created[mid] = as_utc(row.created_at)
            message_meta.append((mid, sid, str(row.role or "").strip().lower(), msg_model, row.sources, message_created[mid]))

        def resolve_trace_model(row: Any) -> str:
            mid = int(row.message_id) if getattr(row, "message_id", None) is not None else None
            if mid is not None and mid in message_model:
                return message_model[mid]
            sid = int(row.session_id) if getattr(row, "session_id", None) is not None else None
            if sid is not None and sid in session_model:
                return session_model[sid]
            return UNKNOWN_MODEL

        trace_rows = (
            self.db.query(
                RetrievalTrace.id,
                RetrievalTrace.session_id,
                RetrievalTrace.message_id,
                RetrievalTrace.kb_candidates,
                RetrievalTrace.conclusion,
                RetrievalTrace.question,
                RetrievalTrace.created_at,
            ).all()
        )

        # knowledge inventory: citations are all-time and not model/window filtered
        doc_rows = (
            self.db.query(
                KnowledgeDocument.id,
                KnowledgeDocument.status,
                KnowledgeDocument.created_at,
                KnowledgeDocument.updated_at,
                KnowledgeDocument.last_verified_at,
            ).all()
        )
        doc_ids_all: Set[int] = set()
        docs_total = 0
        docs_active = 0
        docs_unused = 0
        docs_verified = 0
        docs_unverified = 0
        docs_stale_unverified = 0
        docs_stale_unused = 0
        for row in doc_rows:
            docs_total += 1
            did = int(row.id)
            doc_ids_all.add(did)
            if str(row.status or "") == "active":
                docs_active += 1
            verified_at = as_utc(row.last_verified_at)
            if verified_at is None:
                docs_unverified += 1
            elif verified_at > now - timedelta(days=30):
                docs_verified += 1
            else:
                docs_stale_unverified += 1
            touched = as_utc(row.updated_at) or as_utc(row.created_at) or now
            if touched < now - timedelta(days=30):
                docs_unused += 1

        cited_doc_ids: Set[int] = set()
        for row in trace_rows:
            cited_doc_ids.update(candidate_doc_ids(row.kb_candidates))
        for row in message_rows:
            cited_doc_ids.update(message_doc_ids(row.sources))

        feedback_rows = (
            self.db.query(
                AnswerFeedback.id,
                AnswerFeedback.session_id,
                AnswerFeedback.message_id,
                AnswerFeedback.source,
                AnswerFeedback.is_active,
                AnswerFeedback.kind,
                AnswerFeedback.status,
                AnswerFeedback.model,
                AnswerFeedback.created_at,
                AnswerFeedback.process_status,
                AnswerFeedback.golden_sample_id,
                AnswerFeedback.knowledge_doc_id,
            ).all()
        )
        for row in feedback_rows:
            if str(row.source or "answer") == "answer" and bool(row.is_active):
                if str(row.status or "") == "approved" and row.knowledge_doc_id is not None:
                    did = _doc_id_from_value(row.knowledge_doc_id)
                    if did is not None:
                        cited_doc_ids.add(did)
        cited_docs = len(cited_doc_ids & doc_ids_all) if doc_ids_all else 0
        uncited_docs = max(0, docs_total - cited_docs)
        # stale_unused: untouched docs among uncited, older than 30d
        docs_stale_unused = 0
        if uncited_docs:
            cited_effective = cited_doc_ids
            for row in doc_rows:
                did = int(row.id)
                if did in cited_effective:
                    continue
                touched = as_utc(row.updated_at) or as_utc(row.created_at) or now
                if touched < now - timedelta(days=30):
                    docs_stale_unused += 1
        docs_unused = uncited_docs
        docs_stale_unused = min(docs_stale_unused, docs_unused)

        # ---- feedback ------------------------------------------------------
        mock_feedback_activity = 0
        helpful = not_helpful = fb_total = pending_review = open_count = closed_count = 0
        golden_converted = resolution_num = withdrawn = 0
        fb_helpful_by_model: Dict[str, int] = defaultdict(int)
        fb_negative_by_model: Dict[str, int] = defaultdict(int)
        fb_model_total: Set[str] = set()
        aged_open = 0
        for row in feedback_rows:
            source = str(row.source or "answer")
            if source != "answer":
                continue
            sid = int(row.session_id) if row.session_id is not None else None
            # 反馈是自包含快照：即使原会话已删除，仍按快照中的模型/时间和 source 统计。
            mid = int(row.message_id) if row.message_id is not None else None
            fb_model = normalize_model(
                row.model
                if getattr(row, "model", None) not in (None, "")
                else (message_model.get(mid) if mid is not None else (session_model.get(sid) if sid is not None else None))
            )
            if not in_window(row.created_at):
                continue
            mock_row = is_mock_row(None, fb_model)
            if filter_cf and fb_model.casefold() != filter_cf:
                continue
            if mock_row:
                mock_feedback_activity += 1
                continue
            active = bool(row.is_active)
            kind = str(row.kind or "")
            if not active:
                withdrawn += 1
                continue
            if kind == "helpful":
                helpful += 1
                fb_helpful_by_model[fb_model] += 1
                fb_model_total.add(fb_model)
            elif kind == "not_helpful":
                not_helpful += 1
                fb_negative_by_model[fb_model] += 1
                fb_model_total.add(fb_model)
                if str(row.status or "") == "pending":
                    pending_review += 1
                if str(row.process_status or "open") == "closed":
                    closed_count += 1
                else:
                    open_count += 1
                    created = as_utc(row.created_at)
                    if created is not None and created < now - timedelta(days=3):
                        aged_open += 1
                if row.golden_sample_id is not None:
                    golden_converted += 1
                if str(row.process_status or "open") == "closed" or row.golden_sample_id is not None:
                    resolution_num += 1
        fb_total = helpful + not_helpful
        helpful_rate = rate(helpful, fb_total)
        feedback_summary = {
            "helpful": helpful,
            "not_helpful": not_helpful,
            "total": fb_total,
            "helpful_rate": helpful_rate,
            "pending_review": pending_review,
            "open": open_count,
            "closed": closed_count,
            "golden_converted": golden_converted,
            "withdrawn": withdrawn,
        }

        # ---- golden samples & regression runs ------------------------------
        golden_statuses = self.db.query(GoldenSample.status).all()
        golden_counts: Dict[str, int] = defaultdict(int)
        for row in golden_statuses:
            golden_counts[str(row.status or "")] += 1
        golden_total = sum(golden_counts.values())
        latest_run = (
            self.db.query(
                RegressionRun.status,
                RegressionRun.passed,
                RegressionRun.failed,
                RegressionRun.started_at,
                RegressionRun.finished_at,
            )
            .filter(~RegressionRun.status.in_(("running", "error")))
            .order_by(RegressionRun.started_at.desc(), RegressionRun.id.desc())
            .first()
        )
        last_run_status: Optional[str] = None
        last_run_at: Optional[str] = None
        golden_pass_rate: Optional[float] = None
        latest_passed = 0
        if latest_run is not None:
            last_run_status = str(latest_run.status or "") or None
            last_run_at = iso_utc(latest_run.finished_at or latest_run.started_at)
            ran = int(latest_run.passed or 0) + int(latest_run.failed or 0)
            latest_passed = int(latest_run.passed or 0)
            golden_pass_rate = rate(latest_passed, ran)
        golden_summary = {
            "total": golden_total,
            "approved": golden_counts.get("approved", 0),
            "draft": golden_counts.get("draft", 0),
            "in_review": golden_counts.get("in_review", 0),
            "needs_recheck": golden_counts.get("needs_recheck", 0),
            "pass_rate": golden_pass_rate,
            "last_run_at": last_run_at,
            "last_run_status": last_run_status,
        }

        # ---- window metrics: sessions, answers, traces, tokens ------------
        model_sessions: Dict[str, int] = defaultdict(int)
        model_answers: Dict[str, int] = defaultdict(int)
        daily_sessions: Dict[str, int] = defaultdict(int)
        daily_answers: Dict[str, int] = defaultdict(int)
        daily_helpful: Dict[str, int] = defaultdict(int)
        daily_negative: Dict[str, int] = defaultdict(int)
        daily_dates: Set[date] = set()
        sessions_count = 0
        answers_count = 0

        for row in session_rows:
            if bool(row.is_deleted):
                continue
            model_name = normalize_model(row.model)
            if is_mock_row(None, model_name):
                continue
            if filter_cf and model_name.casefold() != filter_cf:
                continue
            created = as_utc(row.created_at)
            if not in_window(created):
                continue
            sessions_count += 1
            model_sessions[model_name] += 1
            if created is not None:
                key = created.date().isoformat()
                daily_sessions[key] += 1
                daily_dates.add(created.date())

        for mid, sid, role, model_name, _sources, created in message_meta:
            if role != "assistant":
                continue
            if sid is not None and session_is_deleted(sid):
                continue
            if is_mock_row(None, model_name):
                continue
            if filter_cf and model_name.casefold() != filter_cf:
                continue
            if not in_window(created):
                continue
            answers_count += 1
            model_answers[model_name] += 1
            if created is not None:
                key = created.date().isoformat()
                daily_answers[key] += 1
                daily_dates.add(created.date())

        # feedback daily buckets (already formal, windowed, filtered)
        for row in feedback_rows:
            source = str(row.source or "answer")
            if source != "answer" or not bool(row.is_active):
                continue
            sid = int(row.session_id) if row.session_id is not None else None
            # 同上：反馈快照独立于会话删除状态。
            mid = int(row.message_id) if row.message_id is not None else None
            fb_model = normalize_model(
                row.model
                if getattr(row, "model", None) not in (None, "")
                else (message_model.get(mid) if mid is not None else (session_model.get(sid) if sid is not None else None))
            )
            if is_mock_row(None, fb_model):
                continue
            if filter_cf and fb_model.casefold() != filter_cf:
                continue
            created = as_utc(row.created_at)
            if not in_window(created) or created is None:
                continue
            key = created.date().isoformat()
            kind = str(row.kind or "")
            if kind == "helpful":
                daily_helpful[key] += 1
                daily_dates.add(created.date())
            elif kind == "not_helpful":
                daily_negative[key] += 1
                daily_dates.add(created.date())

        # traces: zero hits and model attribution
        trace_total = 0
        zero_hit_count = 0
        for row in trace_rows:
            sid = int(row.session_id) if row.session_id is not None else None
            if sid is not None and session_is_deleted(sid):
                continue
            model_name = resolve_trace_model(row)
            if is_mock_row(None, model_name):
                continue
            if filter_cf and model_name.casefold() != filter_cf:
                continue
            created = as_utc(row.created_at)
            if not in_window(created):
                continue
            trace_total += 1
            if created is not None:
                daily_dates.add(created.date())
            if not _candidate_entries(row.kb_candidates):
                zero_hit_count += 1
        zero_hit_rate = rate(zero_hit_count, trace_total)

        # token usage
        token_rows = (
            self.db.query(
                TokenUsage.id,
                TokenUsage.session_id,
                TokenUsage.provider,
                TokenUsage.model,
                TokenUsage.prompt_tokens,
                TokenUsage.completion_tokens,
                TokenUsage.total_tokens,
                TokenUsage.cached_tokens,
                TokenUsage.created_at,
            ).all()
        )
        model_tokens: Dict[str, int] = defaultdict(int)
        model_cost: Dict[str, float] = defaultdict(float)
        mock_tokens = 0
        mock_cost = 0.0
        mock_models_set: Set[str] = set()
        mock_providers_set: Set[str] = set()
        mock_sessions_set: Set[int] = set()
        for row in token_rows:
            if session_is_deleted(row.session_id):
                continue
            model_name = normalize_model(getattr(row, "model", None))
            provider_name = getattr(row, "provider", None)
            token_count = int(row.total_tokens or 0)
            if not token_count:
                token_count = int(row.prompt_tokens or 0) + int(row.completion_tokens or 0)
            moment = as_utc(row.created_at)
            if not in_window(moment):
                continue
            if filter_cf and model_name.casefold() != filter_cf:
                continue
            # cost: only when pricing resolves to catalog/provider; default fallback is not a quote
            cost_value = 0.0
            try:
                resolved = model_pricing.resolve_price(provider_name, row.model)
                if resolved and resolved.get("source") != "default":
                    cost_value = float(
                        model_pricing.cost_yuan(
                            resolved,
                            prompt_tokens=int(row.prompt_tokens or 0),
                            completion_tokens=int(row.completion_tokens or 0),
                            cached_tokens=int(row.cached_tokens or 0),
                            moment=moment,
                        )
                    )
            except Exception:
                cost_value = 0.0
            if is_mock_row(provider_name, model_name):
                mock_tokens += token_count
                mock_cost += cost_value
                mock_models_set.add(model_name)
                if provider_name:
                    mock_providers_set.add(str(provider_name).strip())
                if row.session_id is not None:
                    mock_sessions_set.add(int(row.session_id))
                continue
            model_tokens[model_name] += token_count
            model_cost[model_name] += cost_value
            if moment is not None:
                daily_dates.add(moment.date())

        # mock sessions / models / activity (session rows and answers marked mock)
        mock_model_names: Set[str] = set(mock_models_set)
        mock_sessions_count = len(mock_sessions_set)
        for row in session_rows:
            if bool(row.is_deleted):
                continue
            model_name = normalize_model(row.model)
            if is_mock_row(None, model_name):
                if filter_cf and model_name.casefold() != filter_cf:
                    continue
                if in_window(row.created_at):
                    mock_model_names.add(model_name)
                    mock_sessions_count += 1
                    if row.id is not None:
                        mock_sessions_set.add(int(row.id))
        for mid, sid, role, model_name, _sources, created in message_meta:
            if role != "assistant" or (sid is not None and session_is_deleted(sid)):
                continue
            if is_mock_row(None, model_name) and in_window(created):
                if filter_cf and model_name.casefold() != filter_cf:
                    continue
                mock_model_names.add(model_name)
                if sid is not None:
                    mock_sessions_set.add(sid)
        mock_sessions_count = len(mock_sessions_set)
        if not mock_sessions_set:
            # sessions without ids / feedback-only activity still count roughly
            mock_sessions_count = mock_feedback_activity if mock_feedback_activity else 0

        runtime_provider_raw = _runtime_default_provider()
        runtime_mock = is_mock_name(runtime_provider_raw)
        mock_activity = bool(mock_model_names) or bool(mock_sessions_set) or mock_tokens > 0 or bool(mock_feedback_activity)
        mock_active = runtime_mock or mock_activity
        mock_alert: Optional[str] = None
        if runtime_mock:
            mock_alert = "当前运行时 LLM Provider 为 Mock 演示模式，正式指标已排除 Mock 数据"
        elif mock_activity:
            mock_alert = "检测到 Mock 演示数据，已从正式指标中排除"
        mock_model_name: Optional[str] = sorted(mock_model_names)[0] if mock_model_names else None
        mock_provider_name: Optional[str] = None
        if runtime_mock:
            mock_provider_name = runtime_provider_raw
        elif mock_providers_set:
            mock_provider_name = sorted(mock_providers_set)[0]
        elif mock_activity:
            mock_provider_name = "mock"
        mock_summary = {
            "active": bool(mock_active),
            "models": len(mock_model_names),
            "sessions": int(mock_sessions_count),
            "cost": round(float(mock_cost), 6),
            "token": int(mock_tokens),
            "alert": mock_alert,
            "provider": mock_provider_name,
            "model": mock_model_name,
            "model_names": sorted(mock_model_names),
            "feedback": int(mock_feedback_activity),
        }

        # ---- models rows ---------------------------------------------------
        model_names: Set[str] = set(model_sessions) | set(model_answers) | set(fb_model_total) | set(model_tokens)
        models_out: List[Dict[str, Any]] = []
        for name in model_names:
            h = fb_helpful_by_model.get(name, 0)
            n = fb_negative_by_model.get(name, 0)
            models_out.append(
                {
                    "model": name,
                    "sessions": int(model_sessions.get(name, 0)),
                    "answers": int(model_answers.get(name, 0)),
                    "helpful": int(h),
                    "not_helpful": int(n),
                    "helpful_rate": rate(h, h + n),
                    "tokens": int(model_tokens.get(name, 0)),
                    "estimated_cost": round(float(model_cost.get(name, 0.0)), 6),
                }
            )
        models_out.sort(key=lambda item: (-item["answers"], -item["tokens"], item["model"]))

        # ---- daily series --------------------------------------------------
        daily_out: List[Dict[str, Any]] = []
        if days > 0:
            day_list = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
        else:
            earliest = min(daily_dates) if daily_dates else today
            span = (today - earliest).days + 1
            day_list = [earliest + timedelta(days=offset) for offset in range(max(span, 1))]
        for day_value in day_list:
            key = day_value.isoformat()
            daily_out.append(
                {
                    "date": key,
                    "sessions": int(daily_sessions.get(key, 0)),
                    "answers": int(daily_answers.get(key, 0)),
                    "helpful": int(daily_helpful.get(key, 0)),
                    "not_helpful": int(daily_negative.get(key, 0)),
                }
            )

        # ---- funnel & rates ------------------------------------------------
        resolution_rate = rate(resolution_num, not_helpful)
        feedback_coverage = rate(fb_total, answers_count)
        funnel = [
            {"key": "sessions", "label": "对话会话", "count": sessions_count},
            {"key": "answers", "label": "回答消息", "count": answers_count},
            {"key": "feedback", "label": "已回答评价", "count": fb_total},
            {"key": "negative", "label": "无帮助反馈", "count": not_helpful},
            {"key": "pending", "label": "待处理反馈", "count": open_count},
            {"key": "golden", "label": "黄金样本", "count": golden_total},
            {"key": "regression", "label": "最近回归通过", "count": latest_passed},
        ]
        rates = {
            "helpful_rate": helpful_rate,
            "resolution_rate": resolution_rate,
            "golden_pass_rate": golden_pass_rate,
            "feedback_coverage": feedback_coverage,
        }

        # ---- alerts --------------------------------------------------------
        alerts: List[Dict[str, Any]] = []
        if runtime_mock:
            alerts.append(
                {
                    "key": "mock_mode",
                    "severity": "high",
                    "title": "运行时处于 Mock 演示模式",
                    "hint": "当前 LLM Provider 配置为 Mock，回答与指标仅用于演示；正式运营请切换真实模型。",
                    "count": int(mock_sessions_count),
                    "route": "/admin/settings",
                }
            )
        elif mock_activity:
            alerts.append(
                {
                    "key": "mock_activity",
                    "severity": "low",
                    "title": "检测到 Mock 演示数据",
                    "hint": "Mock 会话/模型数据已从正式漏斗、比率和模型明细中排除。",
                    "count": int(mock_sessions_count),
                    "route": "/admin/settings",
                }
            )
        if zero_hit_rate is not None and zero_hit_rate > 0.3:
            alerts.append(
                {
                    "key": "knowledge_zero_hit",
                    "severity": "high" if zero_hit_rate > 0.5 else "medium",
                    "title": "知识库零命中率偏高",
                    "hint": f"窗口内 {trace_total} 次检索中 {zero_hit_count} 次未召回任何知识候选，建议补充知识库或检查检索链路。",
                    "count": int(zero_hit_count),
                    "route": "/admin/knowledge",
                }
            )
        for item in models_out:
            n = item["not_helpful"]
            h_rate = item["helpful_rate"]
            if n >= 3 and h_rate is not None and h_rate < 0.5:
                alerts.append(
                    {
                        "key": f"model_negative:{item['model']}",
                        "severity": "high" if h_rate < 0.3 else "medium",
                        "title": f"模型 {item['model']} 无帮助反馈偏高",
                        "hint": f"有帮助率 {round(h_rate * 100, 1)}%（{n} 条无帮助 / {item['helpful']} 条有帮助），建议复核回答质量。",
                        "count": int(n),
                        "route": "/admin/overview",
                    }
                )
        if aged_open > 0:
            alerts.append(
                {
                    "key": "feedback_aging",
                    "severity": "medium",
                    "title": "反馈待处理超过 3 天",
                    "hint": f"{aged_open} 条未关闭的无帮助反馈已创建超过 3 天，建议分派排查或转黄金样本。",
                    "count": int(aged_open),
                    "route": "/admin/audit",
                }
            )

        knowledge_summary = {
            "total": docs_total,
            "active": docs_active,
            "cited_docs": cited_docs,
            "uncited_docs": uncited_docs,
            "zero_hit_questions": zero_hit_count,
            "zero_hit_rate": zero_hit_rate,
            "needs_recheck": golden_counts.get("needs_recheck", 0),
            "stale_unused": docs_stale_unused,
            "verified": docs_verified,
            "unverified": docs_unverified,
            "stale_unverified": docs_stale_unverified,
        }

        return {
            "generated_at": iso_utc(now),
            "window_days": days,
            "funnel": funnel,
            "rates": rates,
            "feedback": feedback_summary,
            "knowledge": knowledge_summary,
            "golden": golden_summary,
            "models": models_out,
            "daily": daily_out,
            "alerts": alerts,
            "mock": mock_summary,
        }

    def models(self, days: int = 30, model: Optional[str] = None) -> Dict[str, Any]:
        """可选的模型列表接口（复用 overview 的正式模型口径）。"""

        data = self.overview(days=days, model=model)
        return {
            "generated_at": data["generated_at"],
            "window_days": data["window_days"],
            "models": data["models"],
        }


__all__ = [
    "OperationsService",
    "UNKNOWN_MODEL",
    "as_utc",
    "iso_utc",
    "is_mock_name",
    "is_mock_row",
    "candidate_doc_ids",
    "message_doc_ids",
]
