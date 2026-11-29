"""Token 消耗记账与统计。

写入侧：`record_usage()` 由 ChatService 在一次 LLM 调用结束后调用，
负责把 provider 上报的 usage（或兜底估算值）按「账号 + 会话 + 消耗位置」落一行。
写入失败绝不影响主流程。

读取侧：`TokenUsageService.summary()` 给管理后台「运行监控」用，提供
- 账号维度总量（按 total_tokens 倒序）
- 每个账号下按 scene 拆分的消耗分布
- 全局按 scene / model 拆分的分布
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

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


def _window_start(window_hours: int) -> Optional[datetime]:
    if window_hours <= 0:
        return None
    return datetime.now(timezone.utc) - timedelta(hours=window_hours)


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

    def summary(self, window_hours: int = 24, *, account_limit: int = 20,
                scene_limit: int = 12) -> Dict[str, Any]:
        """账号维度总量 + 消耗位置分布。"""
        query = self._base_query(window_hours)

        totals = query.with_entities(
            func.coalesce(func.sum(TokenUsage.prompt_tokens), 0),
            func.coalesce(func.sum(TokenUsage.completion_tokens), 0),
            func.coalesce(func.sum(TokenUsage.total_tokens), 0),
            func.count(TokenUsage.id),
        ).one()
        prompt_total, completion_total, total_tokens, calls = (
            int(totals[0] or 0), int(totals[1] or 0), int(totals[2] or 0), int(totals[3] or 0),
        )

        estimated_count = int(
            query.with_entities(func.count(TokenUsage.id))
            .filter(TokenUsage.estimated.is_(True))
            .scalar() or 0
        )

        # ---- 按账号聚合 ----
        account_rows = (
            query.with_entities(
                TokenUsage.user_id,
                func.coalesce(func.sum(TokenUsage.total_tokens), 0).label("tokens"),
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
                    func.coalesce(func.sum(TokenUsage.total_tokens), 0).label("tokens"),
                    func.count(TokenUsage.id).label("calls"),
                )
                .group_by(TokenUsage.user_id, TokenUsage.scene)
                .all()
            )
            for user_id, scene, tokens, calls_count in scene_rows:
                per_account_scene.setdefault(user_id, []).append({
                    "scene": scene,
                    "label": _scene_label(scene),
                    "tokens": int(tokens or 0),
                    "calls": int(calls_count or 0),
                })
            for items in per_account_scene.values():
                items.sort(key=lambda item: item["tokens"], reverse=True)

        accounts = []
        for user_id, tokens, calls_count in account_rows:
            accounts.append({
                "user_id": user_id,
                "username": names.get(user_id) if user_id is not None else "系统任务",
                "tokens": int(tokens or 0),
                "calls": int(calls_count or 0),
                "scenes": per_account_scene.get(user_id, []),
            })

        # ---- 全局 scene / model 分布 ----
        scene_rows = (
            query.with_entities(
                TokenUsage.scene,
                func.coalesce(func.sum(TokenUsage.total_tokens), 0).label("tokens"),
                func.count(TokenUsage.id).label("calls"),
            )
            .group_by(TokenUsage.scene)
            .order_by(func.coalesce(func.sum(TokenUsage.total_tokens), 0).desc())
            .limit(scene_limit)
            .all()
        )
        scenes = [
            {
                "scene": scene,
                "label": _scene_label(scene),
                "tokens": int(tokens or 0),
                "calls": int(calls_count or 0),
            }
            for scene, tokens, calls_count in scene_rows
        ]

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
        models = [
            {
                "model": model or "—",
                "tokens": int(tokens or 0),
                "calls": int(calls_count or 0),
            }
            for model, tokens, calls_count in model_rows
        ]

        return {
            "window_hours": window_hours,
            "prompt_tokens": prompt_total,
            "completion_tokens": completion_total,
            "total_tokens": total_tokens,
            "calls": calls,
            "estimated_calls": estimated_count,
            "accounts": accounts,
            "scenes": scenes,
            "models": models,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }


__all__ = ["TokenUsageService", "record_usage", "ALL_TIME_WINDOW"]
