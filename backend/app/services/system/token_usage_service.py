"""Token 消耗记账与统计。

写入侧：`record_usage()` 由 ChatService 在一次 LLM 调用结束后调用，
负责把 provider 上报的 usage（或兜底估算值）按「账号 + 会话 + 消耗位置」落一行。
写入失败绝不影响主流程。

读取侧：`TokenUsageService.summary()` 给管理后台「运行监控」用，提供
- 账号维度总量（按 total_tokens 倒序），含估算费用与缓存命中率
- 每个账号下按 scene 拆分的消耗分布
- 全局按 scene / 供应商拆分的分布
- 按小时/按天的消耗与费用趋势
- 消耗最高的会话

**所有带 LIMIT 的结果都回报上限与截断标记**，避免把采样当总量。
费用是估算：单价来自系统参数（元/百万 token），真实账单以服务商为准。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models import TokenUsage, User
from app.services.providers.usage import (
    estimate_messages_tokens,
    estimate_tokens,
    normalize_usage,
)

logger = get_logger(__name__)

# 「全部时间」用 0 表示（与运行监控的时间窗选择器一致）
ALL_TIME_WINDOW = 0

# 账号 / 会话 / 消耗位置三张表的展示上限
ACCOUNT_LIMIT = 20
SCENE_LIMIT = 12
SESSION_LIMIT = 10


def _window_start(window_hours: int) -> Optional[datetime]:
    if window_hours <= 0:
        return None
    return datetime.now(timezone.utc) - timedelta(hours=window_hours)


def _granularity(window_hours: int) -> str:
    """48 小时以内按小时看趋势，更长按天（30 天/全部时间按天才有可读性）。"""
    return "hour" if 0 < window_hours <= 48 else "day"


def _local(moment: datetime) -> datetime:
    """转成服务器本地时区的同一时刻（趋势图 24 小时刻度按本地时间排）。"""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone()


def _hour_axis_since() -> datetime:
    """24 小时刻度轴的数据起点：服务器本地「今天 00:00」（转 UTC 便于比较）。

    轴固定 00:00 ~ 23:59 每整点一格，只统计今天，避免昨天数据落进今天同一格。
    """
    now_local = datetime.now().astimezone()
    midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc)


def _bucket_key(moment: datetime, granularity: str) -> str:
    if granularity == "hour":
        # 小时粒度固定 24 小时制刻度，跨天不跳标签
        return _local(moment).strftime("%H:00")
    return _local(moment).strftime("%m-%d")


def _bucket_times(window_hours: int, granularity: str) -> List[str]:
    """预生成连续桶标签，保证趋势图横轴不缺格。

    小时粒度固定 24 个刻度 `00:00 ~ 23:00`；天粒度按时间窗产出 `MM-DD`。
    """
    if granularity == "hour":
        return [f"{hour:02d}:00" for hour in range(24)]
    now = datetime.now(timezone.utc)
    span = 14 if window_hours <= 0 else min(max(2, int(window_hours / 24) + 1), 31)
    return [
        _bucket_key(now - timedelta(days=offset), granularity)
        for offset in range(span - 1, -1, -1)
    ]


def _as_utc(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _share(part: int, total: int) -> Optional[float]:
    if not total:
        return None
    return round(part / total, 4)


def _unit_prices() -> Tuple[float, float]:
    """token 估算单价（元 / 百万 token）。取系统参数，异常时回退默认。"""
    try:
        from app.services.system.system_config import get_system_config

        cfg = get_system_config()
        return (
            float(cfg.get("token_price_input_per_million") or 2.0),
            float(cfg.get("token_price_output_per_million") or 8.0),
        )
    except Exception:  # noqa: BLE001 - 单价读取失败不能影响统计
        return 2.0, 8.0


def _cost_yuan(prompt: int, completion: int, prices: Tuple[float, float]) -> float:
    return prompt / 1_000_000 * prices[0] + completion / 1_000_000 * prices[1]


def record_usage(
    db: Session,
    *,
    user_id: Optional[int],
    session_id: Optional[int],
    provider: Optional[str],
    model: Optional[str],
    scene: str,
    usage: Any = None,
    messages: Any = None,
    reply: Any = None,
) -> None:
    """落一行 token 记账。

    usage 优先：服务商返回的 usage 最可信。
    usage 缺失时用 messages/reply 的字符数估算，并标记 estimated=True，
    这样「有多少数据是估的」在后台可见，不会把估算当账单。
    """
    try:
        normalized = normalize_usage(usage)
        estimated = False
        if normalized is None:
            prompt = estimate_messages_tokens(messages) if messages is not None else 0
            completion = estimate_tokens(reply) if reply is not None else 0
            if prompt <= 0 and completion <= 0:
                return
            normalized = {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
                "cached_tokens": 0,
            }
            estimated = True

        db.add(TokenUsage(
            user_id=user_id,
            session_id=session_id,
            provider=provider,
            model=model,
            scene=scene or "chat",
            prompt_tokens=normalized["prompt_tokens"],
            completion_tokens=normalized["completion_tokens"],
            total_tokens=normalized["total_tokens"],
            cached_tokens=normalized["cached_tokens"],
            estimated=estimated,
        ))
        db.commit()
    except Exception as exc:  # noqa: BLE001 - 记账失败不阻断主流程
        logger.warning("Failed to record token usage (%s): %s", scene, exc)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


def _provider_label(value: Optional[str]) -> str:
    """供应商显示名。

    记账时 `model` 字段写的是 provider 名（mock/deepseek/openai_compatible），
    但历史数据里也可能写着具体模型标识（deepseek-chat 等），这里两种都认。
    """
    raw = (value or "").strip()
    if not raw:
        return "—"
    lowered = raw.lower()
    if lowered.startswith("mock"):
        return "Mock（本地模拟）"
    if lowered.startswith("deepseek"):
        return "DeepSeek"
    if lowered.startswith(("openai", "gpt", "qwen", "glm", "claude", "gemini")):
        return "OpenAI 兼容"
    return raw


def _scene_label(scene: str) -> str:
    from app.models.chat.token_usage import SCENE_FALLBACK_LABEL, SCENE_LABELS

    return SCENE_LABELS.get(scene, SCENE_FALLBACK_LABEL)


class TokenUsageService:
    """只读统计（管理后台专用）。"""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _base_query(self, window_hours: int):
        query = self.db.query(TokenUsage)
        since = _window_start(window_hours)
        if since is not None:
            query = query.filter(TokenUsage.created_at >= since)
        return query

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def summary(self, window_hours: int = 24, *, account_limit: int = ACCOUNT_LIMIT,
                scene_limit: int = SCENE_LIMIT) -> Dict[str, Any]:
        """账号维度总量 + 消耗位置分布 + 费用估算 + 趋势 + 会话 Top N。"""
        query = self._base_query(window_hours)
        prices = _unit_prices()

        totals = query.with_entities(
            func.coalesce(func.sum(TokenUsage.prompt_tokens), 0),
            func.coalesce(func.sum(TokenUsage.completion_tokens), 0),
            func.coalesce(func.sum(TokenUsage.total_tokens), 0),
            func.coalesce(func.sum(TokenUsage.cached_tokens), 0),
            func.count(TokenUsage.id),
        ).one()
        prompt_total = int(totals[0] or 0)
        completion_total = int(totals[1] or 0)
        total_tokens = int(totals[2] or 0)
        cached_total = int(totals[3] or 0)
        calls = int(totals[4] or 0)

        estimated_count = int(
            query.with_entities(func.count(TokenUsage.id))
            .filter(TokenUsage.estimated.is_(True))
            .scalar() or 0
        )

        # ---- 账号总数（用于判断账号表是否被截断）----
        # COUNT(DISTINCT user_id) 不统计 NULL，而 NULL 代表「系统任务」这一组，
        # 需要单独补一次，否则有系统任务时截断判断永远为 False。
        account_total = int(
            query.with_entities(func.count(func.distinct(TokenUsage.user_id))).scalar() or 0
        )
        has_anonymous = bool(
            query.with_entities(func.count(TokenUsage.id))
            .filter(TokenUsage.user_id.is_(None))
            .scalar()
        )
        if has_anonymous:
            account_total += 1

        # ---- 按账号聚合 ----
        account_rows = (
            query.with_entities(
                TokenUsage.user_id,
                func.coalesce(func.sum(TokenUsage.total_tokens), 0).label("tokens"),
                func.coalesce(func.sum(TokenUsage.prompt_tokens), 0).label("prompt"),
                func.coalesce(func.sum(TokenUsage.completion_tokens), 0).label("completion"),
                func.count(TokenUsage.id).label("calls"),
            )
            .group_by(TokenUsage.user_id)
            .order_by(func.coalesce(func.sum(TokenUsage.total_tokens), 0).desc())
            .limit(account_limit)
            .all()
        )

        user_ids = [row[0] for row in account_rows if row[0] is not None]
        names: Dict[int, str] = {}
        if user_ids:
            for user in self.db.query(User).filter(User.id.in_(user_ids)).all():
                names[user.id] = user.username

        # ---- 每个账号的 scene 分布（一次查询后在内存分组）----
        per_account_scene: Dict[Optional[int], List[Dict[str, Any]]] = {}
        if user_ids or any(row[0] is None for row in account_rows):
            scene_rows = (
                query.with_entities(
                    TokenUsage.user_id,
                    TokenUsage.scene,
                    func.coalesce(func.sum(TokenUsage.prompt_tokens), 0).label("prompt"),
                    func.coalesce(func.sum(TokenUsage.completion_tokens), 0).label("completion"),
                    func.coalesce(func.sum(TokenUsage.total_tokens), 0).label("tokens"),
                    func.count(TokenUsage.id).label("calls"),
                )
                .group_by(TokenUsage.user_id, TokenUsage.scene)
                .all()
            )
            for user_id, scene, prompt, completion, tokens, calls_count in scene_rows:
                per_account_scene.setdefault(user_id, []).append({
                    "scene": scene,
                    "label": _scene_label(scene),
                    "prompt_tokens": int(prompt or 0),
                    "completion_tokens": int(completion or 0),
                    "tokens": int(tokens or 0),
                    "calls": int(calls_count or 0),
                    "cost_yuan": round(
                        _cost_yuan(int(prompt or 0), int(completion or 0), prices), 6
                    ),
                })
            for items in per_account_scene.values():
                items.sort(key=lambda item: item["tokens"], reverse=True)

        accounts = []
        for user_id, tokens, prompt, completion, calls_count in account_rows:
            accounts.append({
                "user_id": user_id,
                "username": names.get(user_id) if user_id is not None else "系统任务",
                "tokens": int(tokens or 0),
                "prompt_tokens": int(prompt or 0),
                "completion_tokens": int(completion or 0),
                "calls": int(calls_count or 0),
                "cost_yuan": round(_cost_yuan(int(prompt or 0), int(completion or 0), prices), 6),
                "scenes": per_account_scene.get(user_id, []),
            })

        # ---- 全局 scene 分布 ----
        scene_rows = (
            query.with_entities(
                TokenUsage.scene,
                func.coalesce(func.sum(TokenUsage.prompt_tokens), 0).label("prompt"),
                func.coalesce(func.sum(TokenUsage.completion_tokens), 0).label("completion"),
                func.coalesce(func.sum(TokenUsage.total_tokens), 0).label("tokens"),
                func.count(TokenUsage.id).label("calls"),
            )
            .group_by(TokenUsage.scene)
            .order_by(func.coalesce(func.sum(TokenUsage.total_tokens), 0).desc())
            .limit(scene_limit)
            .all()
        )
        scene_total = int(
            query.with_entities(func.count(func.distinct(TokenUsage.scene))).scalar() or 0
        )
        scenes = [
            {
                "scene": scene,
                "label": _scene_label(scene),
                "prompt_tokens": int(prompt or 0),
                "completion_tokens": int(completion or 0),
                "tokens": int(tokens or 0),
                "calls": int(calls_count or 0),
                "cost_yuan": round(_cost_yuan(int(prompt or 0), int(completion or 0), prices), 6),
                "share": _share(int(tokens or 0), total_tokens),
            }
            for scene, prompt, completion, tokens, calls_count in scene_rows
        ]

        # ---- 供应商分布（记账时 model 字段写的是 provider 名）----
        model_rows = (
            query.with_entities(
                TokenUsage.model,
                func.coalesce(func.sum(TokenUsage.total_tokens), 0).label("tokens"),
                func.count(TokenUsage.id).label("calls"),
            )
            .group_by(TokenUsage.model)
            .order_by(func.coalesce(func.sum(TokenUsage.total_tokens), 0).desc())
            .limit(scene_limit)
            .all()
        )
        providers = [
            {
                "provider": model or "—",
                "provider_label": _provider_label(model),
                "tokens": int(tokens or 0),
                "calls": int(calls_count or 0),
                "share": _share(int(tokens or 0), total_tokens),
            }
            for model, tokens, calls_count in model_rows
        ]

        # ---- 消耗最高的会话（附带账号，便于定位是哪个账号在烧）----
        session_rows = (
            query.with_entities(
                TokenUsage.session_id,
                func.max(TokenUsage.user_id).label("user_id"),
                func.coalesce(func.sum(TokenUsage.total_tokens), 0).label("tokens"),
                func.coalesce(func.sum(TokenUsage.prompt_tokens), 0).label("prompt"),
                func.coalesce(func.sum(TokenUsage.completion_tokens), 0).label("completion"),
                func.count(TokenUsage.id).label("calls"),
            )
            .group_by(TokenUsage.session_id)
            .order_by(func.coalesce(func.sum(TokenUsage.total_tokens), 0).desc())
            .limit(SESSION_LIMIT)
            .all()
        )
        session_user_ids = {row[1] for row in session_rows if row[1] is not None}
        session_names: Dict[int, str] = {}
        if session_user_ids:
            for user in self.db.query(User).filter(User.id.in_(session_user_ids)).all():
                session_names[user.id] = user.username
        sessions = [
            {
                "session_id": session_id,
                "user_id": user_id,
                "username": session_names.get(user_id) if user_id is not None else "系统任务",
                "tokens": int(tokens or 0),
                "calls": int(calls_count or 0),
                "cost_yuan": round(_cost_yuan(int(prompt or 0), int(completion or 0), prices), 6),
            }
            for session_id, user_id, tokens, prompt, completion, calls_count in session_rows
        ]

        # ---- 趋势（tokens + 费用）----
        granularity = _granularity(window_hours)
        bucket_labels = _bucket_times(window_hours, granularity)
        hour_axis_since = _hour_axis_since()
        trend_map: Dict[str, Dict[str, Any]] = {
            label: {"bucket": label, "tokens": 0, "calls": 0, "cost_yuan": 0.0}
            for label in bucket_labels
        }
        for row in query.all():
            moment = _as_utc(row.created_at)
            if moment is None:
                continue
            # 24 小时刻度轴只统计最近 24 小时，避免历史数据堆到今天的同一小时上
            if granularity == "hour" and moment < hour_axis_since:
                continue
            label = _bucket_key(moment, granularity)
            entry = trend_map.get(label)
            if entry is None:
                entry = {"bucket": label, "tokens": 0, "calls": 0, "cost_yuan": 0.0}
                trend_map[label] = entry
            entry["tokens"] += int(row.total_tokens or 0)
            entry["calls"] += 1
            entry["cost_yuan"] += _cost_yuan(
                int(row.prompt_tokens or 0), int(row.completion_tokens or 0), prices
            )
        trend = []
        for label in bucket_labels:
            entry = trend_map.get(label)
            if entry is None:
                continue
            trend.append({
                "bucket": entry["bucket"],
                "tokens": entry["tokens"],
                "calls": entry["calls"],
                "cost_yuan": round(entry["cost_yuan"], 6),
            })

        estimated_cost = _cost_yuan(prompt_total, completion_total, prices)
        return {
            "window_hours": window_hours,
            "prompt_tokens": prompt_total,
            "completion_tokens": completion_total,
            "total_tokens": total_tokens,
            "cached_tokens": cached_total,
            "cache_hit_rate": _share(cached_total, prompt_total),
            "calls": calls,
            "estimated_calls": estimated_count,
            "estimated_share": _share(estimated_count, calls),
            "estimated_cost_yuan": round(estimated_cost, 4),
            "avg_cost_yuan": round(estimated_cost / calls, 6) if calls else None,
            "avg_tokens_per_call": round(total_tokens / calls, 1) if calls else None,
            "account_total": account_total,
            "account_limit": account_limit,
            "account_truncated": account_total > account_limit,
            "scene_total": scene_total,
            "scene_limit": scene_limit,
            "scene_truncated": scene_total > scene_limit,
            "accounts": accounts,
            "scenes": scenes,
            "providers": providers,
            "sessions": sessions,
            "session_limit": SESSION_LIMIT,
            "trend": trend,
            "trend_granularity": granularity,
            "unit_prices": {
                "input_per_million": prices[0],
                "output_per_million": prices[1],
            },
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }


__all__ = [
    "TokenUsageService",
    "record_usage",
    "ALL_TIME_WINDOW",
    "ACCOUNT_LIMIT",
    "SCENE_LIMIT",
    "SESSION_LIMIT",
]
