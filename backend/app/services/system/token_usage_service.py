"""Token 消耗记账与统计。

写入侧：`record_usage()` 由 ChatService 在一次 LLM 调用结束后调用，
负责把 provider 上报的 usage（或兜底估算值）按「账号 + 会话 + 消耗位置」落一行。
写入失败绝不影响主流程。

读取侧：`TokenUsageService.summary()` 给后台管理「费用」页用，提供
- 账号维度总量（按 total_tokens 倒序），含估算费用与缓存命中率
- 每个账号下按 scene 拆分的消耗分布
- 全局按 scene / 供应商拆分的分布
- 按小时（当天/近 3 天内）、按天、按月的消耗与费用趋势
- 消耗最高的会话（含账号与最近消耗时间）

**费用按「供应商 + 模型」自动取单价**（见 `app.services.system.model_pricing`）：
命中内置目录就用目录价，未收录回退系统参数的手工单价，读取异常再回退默认值，
`price_source` 一并返回，界面据此提示估算是否来自兜底。

**所有带 LIMIT 的结果都回报上限与截断标记**，避免把采样当总量。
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
from app.services.system import model_pricing

logger = get_logger(__name__)

# 「全部时间」用 0 表示（与运行监控的时间窗选择器一致）
ALL_TIME_WINDOW = 0

# 账号 / 会话 / 消耗位置三张表的展示上限
ACCOUNT_LIMIT = 20
SCENE_LIMIT = 12
SESSION_LIMIT = 10

# 全部时间趋势的月粒度展示跨度
MONTH_SPAN = 12

# 「当天」的时间窗取值：与前端下拉框的 24 小时选项一致
DAY_WINDOW_HOURS = 24


def _window_start(window_hours: int) -> Optional[datetime]:
    """时间窗起点；window_hours <= 0 表示「全部时间」。

    「当天」对齐到服务器本地自然日 00:00（而不是滚动 24 小时），否则昨天
    下午的消耗会被算进今天的汇总里，与界面上「当天」和 00:00~23:59 的
    趋势轴语义不一致。
    """
    if window_hours <= 0:
        return None
    if window_hours == DAY_WINDOW_HOURS:
        return _hour_axis_since()
    return datetime.now(timezone.utc) - timedelta(hours=window_hours)


def _granularity(window_hours: int) -> str:
    """趋势粒度。

    - 当天 / 近 3 天（≤48h）：按小时，横轴固定 00:00 ~ 23:00
    - 近 7 天 / 近 30 天：按天
    - 全部时间：「按月」——跨度可能跨年，按天会挤成上百根柱子
    """
    if window_hours <= 0:
        return "month"
    return "hour" if window_hours <= 48 else "day"


def _local(moment: datetime) -> datetime:
    """转成服务器本地时区的同一时刻（趋势刻度按本地时间排）。"""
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
    local = _local(moment)
    if granularity == "hour":
        return local.strftime("%H:00")
    if granularity == "month":
        return local.strftime("%Y-%m")
    return local.strftime("%m-%d")


def _bucket_times(window_hours: int, granularity: str) -> List[str]:
    """预生成连续桶标签，保证趋势图横轴不缺格。"""
    if granularity == "hour":
        return [f"{hour:02d}:00" for hour in range(24)]
    if granularity == "month":
        now_local = datetime.now().astimezone()
        year, month = now_local.year, now_local.month
        labels: List[str] = []
        for offset in range(MONTH_SPAN - 1, -1, -1):
            total = (year * 12 + (month - 1)) - offset
            labels.append(f"{total // 12:04d}-{total % 12 + 1:02d}")
        return labels
    now = datetime.now(timezone.utc)
    span = min(max(2, int(window_hours / 24) + 1), 31)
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


def _manual_unit_prices() -> Tuple[float, float]:
    """系统参数里的手工单价（元 / 百万 token），异常时回退默认。"""
    try:
        from app.services.system.system_config import get_system_config

        cfg = get_system_config()
        return (
            float(cfg.get("token_price_input_per_million") or model_pricing.DEFAULT_INPUT_PRICE),
            float(cfg.get("token_price_output_per_million") or model_pricing.DEFAULT_OUTPUT_PRICE),
        )
    except Exception:  # noqa: BLE001 - 单价读取失败不能影响统计
        return model_pricing.DEFAULT_INPUT_PRICE, model_pricing.DEFAULT_OUTPUT_PRICE


def _row_cost(row: TokenUsage, resolved: Dict[str, Any]) -> float:
    """按单价与时段算一行记录的费用。"""
    return model_pricing.cost_yuan(
        resolved,
        prompt_tokens=int(row.prompt_tokens or 0),
        completion_tokens=int(row.completion_tokens or 0),
        cached_tokens=int(row.cached_tokens or 0),
        moment=_as_utc(row.created_at),
    )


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


class _Bucket:
    """趋势桶的累加器。"""

    __slots__ = ("bucket", "tokens", "calls", "cost")

    def __init__(self, bucket: str) -> None:
        self.bucket = bucket
        self.tokens = 0
        self.calls = 0
        self.cost = 0.0


class TokenUsageService:
    """只读统计（后台管理专用）。"""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _base_query(self, window_hours: int):
        query = self.db.query(TokenUsage)
        since = _window_start(window_hours)
        if since is not None:
            query = query.filter(TokenUsage.created_at >= since)
        return query

    def summary(self, window_hours: int = 24, *, account_limit: int = ACCOUNT_LIMIT,
                scene_limit: int = SCENE_LIMIT) -> Dict[str, Any]:
        """账号维度总量 + 消耗位置分布 + 费用估算 + 趋势 + 会话 Top N。"""
        query = self._base_query(window_hours)
        rows: List[TokenUsage] = query.all()

        granularity = _granularity(window_hours)
        bucket_labels = _bucket_times(window_hours, granularity)
        hour_axis_since = _hour_axis_since()

        # 单价按「供应商 + 模型」解析，结果缓存避免每行重复查目录
        resolved_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}

        def resolve(provider: Optional[str], model: Optional[str]) -> Dict[str, Any]:
            key = ((provider or "").lower(), (model or "").lower())
            if key not in resolved_cache:
                resolved_cache[key] = model_pricing.resolve_price(provider, model)
            return resolved_cache[key]

        # ---- 单趟累加：总量 / 账号 / scene / 供应商 / 会话 / 趋势 ----
        prompt_total = completion_total = total_tokens = cached_total = 0
        estimated_count = 0
        cost_total = 0.0

        accounts_raw: Dict[Optional[int], Dict[str, Any]] = {}
        scene_raw: Dict[str, Dict[str, Any]] = {}
        provider_raw: Dict[str, Dict[str, Any]] = {}
        session_raw: Dict[Optional[int], Dict[str, Any]] = {}
        trend_buckets: Dict[str, _Bucket] = {label: _Bucket(label) for label in bucket_labels}

        for row in rows:
            moment = _as_utc(row.created_at)
            # 24 小时刻度轴只统计今天，避免历史数据堆到今天的同一小时上
            if granularity == "hour":
                if moment is None or moment < hour_axis_since:
                    continue

            prompt = int(row.prompt_tokens or 0)
            completion = int(row.completion_tokens or 0)
            tokens = int(row.total_tokens or 0)
            cached = int(row.cached_tokens or 0)
            resolved = resolve(row.provider, row.model)
            cost = model_pricing.cost_yuan(
                resolved,
                prompt_tokens=prompt,
                completion_tokens=completion,
                cached_tokens=cached,
                moment=moment,
            )

            prompt_total += prompt
            completion_total += completion
            total_tokens += tokens
            cached_total += cached
            cost_total += cost
            if row.estimated:
                estimated_count += 1

            account = accounts_raw.setdefault(row.user_id, {
                "prompt": 0, "completion": 0, "tokens": 0, "calls": 0, "cost": 0.0,
                "scenes": {},
            })
            account["prompt"] += prompt
            account["completion"] += completion
            account["tokens"] += tokens
            account["calls"] += 1
            account["cost"] += cost
            scene_entry = account["scenes"].setdefault(row.scene, {
                "scene": row.scene,
                "label": _scene_label(row.scene),
                "prompt": 0, "completion": 0, "tokens": 0, "calls": 0, "cost": 0.0,
            })
            scene_entry["prompt"] += prompt
            scene_entry["completion"] += completion
            scene_entry["tokens"] += tokens
            scene_entry["calls"] += 1
            scene_entry["cost"] += cost

            global_scene = scene_raw.setdefault(row.scene, {
                "scene": row.scene,
                "label": _scene_label(row.scene),
                "prompt": 0, "completion": 0, "tokens": 0, "calls": 0, "cost": 0.0,
            })
            global_scene["prompt"] += prompt
            global_scene["completion"] += completion
            global_scene["tokens"] += tokens
            global_scene["calls"] += 1
            global_scene["cost"] += cost

            provider_key = row.model or "—"
            provider_entry = provider_raw.setdefault(provider_key, {
                "provider": provider_key,
                "provider_label": _provider_label(row.model),
                "tokens": 0,
                "calls": 0,
                "cost": 0.0,
                "pricing": resolved,
            })
            provider_entry["tokens"] += tokens
            provider_entry["calls"] += 1
            provider_entry["cost"] += cost

            session_entry = session_raw.setdefault(row.session_id, {
                "session_id": row.session_id,
                "user_id": row.user_id,
                "tokens": 0,
                "calls": 0,
                "cost": 0.0,
                "last_used_at": moment,
            })
            session_entry["tokens"] += tokens
            session_entry["calls"] += 1
            session_entry["cost"] += cost
            if session_entry["user_id"] is None and row.user_id is not None:
                session_entry["user_id"] = row.user_id
            if moment is not None:
                last = session_entry["last_used_at"]
                if last is None or moment > last:
                    session_entry["last_used_at"] = moment

            label = _bucket_key(moment, granularity) if moment is not None else None
            bucket = trend_buckets.get(label) if label else None
            if bucket is not None:
                bucket.tokens += tokens
                bucket.calls += 1
                bucket.cost += cost

        # ---- 账号（按 tokens 倒序，带用户名）----
        user_ids = [uid for uid in accounts_raw if uid is not None]
        names: Dict[int, str] = {}
        if user_ids:
            for user in self.db.query(User).filter(User.id.in_(user_ids)).all():
                names[user.id] = user.username

        account_items = sorted(
            accounts_raw.items(), key=lambda pair: pair[1]["tokens"], reverse=True
        )
        account_total = len(account_items)
        accounts = []
        for user_id, data in account_items[:account_limit]:
            scenes_of_account = sorted(
                data["scenes"].values(), key=lambda item: item["tokens"], reverse=True
            )
            accounts.append({
                "user_id": user_id,
                "username": names.get(user_id) if user_id is not None else "系统任务",
                "tokens": data["tokens"],
                "prompt_tokens": data["prompt"],
                "completion_tokens": data["completion"],
                "calls": data["calls"],
                "cost_yuan": round(data["cost"], 6),
                "scenes": [
                    {
                        "scene": item["scene"],
                        "label": item["label"],
                        "prompt_tokens": item["prompt"],
                        "completion_tokens": item["completion"],
                        "tokens": item["tokens"],
                        "calls": item["calls"],
                        "cost_yuan": round(item["cost"], 6),
                    }
                    for item in scenes_of_account
                ],
            })

        # ---- 全局 scene 分布 ----
        scene_items = sorted(
            scene_raw.values(), key=lambda item: item["tokens"], reverse=True
        )
        scenes = [
            {
                "scene": item["scene"],
                "label": item["label"],
                "prompt_tokens": item["prompt"],
                "completion_tokens": item["completion"],
                "tokens": item["tokens"],
                "calls": item["calls"],
                "cost_yuan": round(item["cost"], 6),
                "share": _share(item["tokens"], total_tokens),
            }
            for item in scene_items[:scene_limit]
        ]

        # ---- 供应商 / 单价来源 ----
        provider_items = sorted(
            provider_raw.values(), key=lambda item: item["tokens"], reverse=True
        )
        providers = [
            {
                "provider": item["provider"],
                "provider_label": item["provider_label"],
                "tokens": item["tokens"],
                "calls": item["calls"],
                "cost_yuan": round(item["cost"], 6),
                "share": _share(item["tokens"], total_tokens),
                "pricing": {
                    "model_key": item["pricing"].get("model_key"),
                    "input_per_million": item["pricing"].get("input_per_million"),
                    "output_per_million": item["pricing"].get("output_per_million"),
                    "cached_input_per_million": item["pricing"].get("cached_input_per_million"),
                    "source": item["pricing"].get("source"),
                },
            }
            for item in provider_items
        ]

        # ---- 消耗最高的会话（账号 + 最近消耗时间）----
        session_items = sorted(
            session_raw.values(), key=lambda item: item["tokens"], reverse=True
        )[:SESSION_LIMIT]
        session_user_ids = {
            item["user_id"] for item in session_items if item["user_id"] is not None
        }
        session_names: Dict[int, str] = {}
        if session_user_ids:
            for user in self.db.query(User).filter(User.id.in_(session_user_ids)).all():
                session_names[user.id] = user.username
        sessions = [
            {
                "session_id": item["session_id"],
                "user_id": item["user_id"],
                "username": session_names.get(item["user_id"])
                if item["user_id"] is not None else "系统任务",
                "tokens": item["tokens"],
                "calls": item["calls"],
                "cost_yuan": round(item["cost"], 6),
                "last_used_at": (
                    item["last_used_at"].isoformat() if item["last_used_at"] else None
                ),
            }
            for item in session_items
        ]

        # ---- 趋势 ----
        trend = [
            {
                "bucket": bucket_labels_entry,
                "tokens": trend_buckets[bucket_labels_entry].tokens,
                "calls": trend_buckets[bucket_labels_entry].calls,
                "cost_yuan": round(trend_buckets[bucket_labels_entry].cost, 6),
            }
            for bucket_labels_entry in bucket_labels
            if bucket_labels_entry in trend_buckets
        ]

        manual_input, manual_output = _manual_unit_prices()
        return {
            "window_hours": window_hours,
            "prompt_tokens": prompt_total,
            "completion_tokens": completion_total,
            "total_tokens": total_tokens,
            "cached_tokens": cached_total,
            "cache_hit_rate": _share(cached_total, prompt_total),
            "calls": len(rows) if granularity != "hour" else sum(
                1 for row in rows if _as_utc(row.created_at) is None
                or _as_utc(row.created_at) >= hour_axis_since
            ),
            "estimated_calls": estimated_count,
            "estimated_share": _share(estimated_count, len(rows)),
            "estimated_cost_yuan": round(cost_total, 4),
            "avg_cost_yuan": round(cost_total / len(rows), 6) if rows else None,
            "avg_tokens_per_call": round(total_tokens / len(rows), 1) if rows else None,
            "account_total": account_total,
            "account_limit": account_limit,
            "account_truncated": account_total > account_limit,
            "scene_total": len(scene_items),
            "scene_limit": scene_limit,
            "scene_truncated": len(scene_items) > scene_limit,
            "accounts": accounts,
            "scenes": scenes,
            "providers": providers,
            "sessions": sessions,
            "session_limit": SESSION_LIMIT,
            "trend": trend,
            "trend_granularity": granularity,
            "unit_prices": {
                "input_per_million": manual_input,
                "output_per_million": manual_output,
            },
            "price_mode": model_pricing.price_mode(),
            "price_catalog": model_pricing.catalog_snapshot(),
            "price_sources": {
                item["provider"]: item["pricing"]["source"] for item in providers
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
