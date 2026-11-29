"""LLM usage 上报通道。

Provider 内部只负责「把服务商返回的 usage 报出来」，不关心落到哪里、
属于哪个账号。归属信息（账号 / 会话 / 消耗位置）由调用方用
`usage_scope()` 临时绑定，这样 base provider 的签名不用改动，
也不会把 DB 依赖渗进 provider 层。

约定：
- 没有绑定 reporter 时上报是空操作（大量内部调用不需要记账）。
- reporter 自身异常必须被吞掉：记账永远不能影响主流程。
"""

from __future__ import annotations

import contextvars
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

UsageReporter = Any  # Callable[[Dict[str, Any]], None]

_REPORTER: contextvars.ContextVar[Optional[UsageReporter]] = contextvars.ContextVar(
    "llm_usage_reporter", default=None
)


class usage_scope:
    """在 with 块内把 usage 上报绑定到 reporter。

    用作上下文管理器；也支持手动 start/stop，方便在生成器里跨 yield 使用。
    """

    def __init__(self, reporter: Optional[UsageReporter]) -> None:
        self._reporter = reporter
        self._token = None

    def __enter__(self) -> "usage_scope":
        if self._reporter is not None:
            self._token = _REPORTER.set(self._reporter)
        return self

    def __exit__(self, *_exc) -> bool:
        self.close()
        return False

    def close(self) -> None:
        if self._token is not None:
            try:
                _REPORTER.reset(self._token)
            except ValueError:
                # 跨上下文 reset 会抛错（如生成器在不同 task 中结束），
                # 此时直接丢弃 token 即可，reporter 生命周期已结束。
                pass
            self._token = None


def report_usage(usage: Any) -> None:
    """把一次调用的 usage 交给当前绑定方；无绑定或异常时静默丢弃。"""
    if not usage:
        return
    reporter = _REPORTER.get()
    if reporter is None:
        return
    try:
        reporter(usage)
    except Exception as exc:  # noqa: BLE001 - 记账失败绝不阻断主流程
        logger.warning("[usage] reporter failed: %s", exc)


def normalize_usage(raw: Any) -> Optional[Dict[str, int]]:
    """把 OpenAI 风格的 usage 归一成 prompt/completion/total/cached 四个整数。

    只要有一个有效字段就返回，全部缺失/非数字时返回 None。
    """
    if not isinstance(raw, dict):
        return None

    def _int(value: Any) -> int:
        try:
            return max(int(value), 0)
        except (TypeError, ValueError):
            return 0

    prompt = _int(raw.get("prompt_tokens"))
    completion = _int(raw.get("completion_tokens"))
    total = _int(raw.get("total_tokens"))
    if total <= 0:
        total = prompt + completion

    details = raw.get("prompt_tokens_details")
    cached = _int(details.get("cached_tokens")) if isinstance(details, dict) else 0

    if prompt <= 0 and completion <= 0 and total <= 0:
        return None
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cached_tokens": cached,
    }


# 中英混排的经验值：约 2 个字符 ≈ 1 token。
# 只用于服务商没返回 usage 时的兜底估算，结果会标记 estimated=True。
_CHARS_PER_TOKEN = 2


def estimate_tokens(text: Any) -> int:
    """按字符数粗估 token（仅兜底用）。"""
    if not text:
        return 0
    if not isinstance(text, str):
        text = str(text)
    return max(1, round(len(text) / _CHARS_PER_TOKEN))


def estimate_messages_tokens(messages: Any) -> int:
    """粗估一组 messages 的 prompt token。"""
    if not isinstance(messages, list):
        return estimate_tokens(messages)
    total = 0
    for message in messages:
        if isinstance(message, dict):
            total += estimate_tokens(message.get("content"))
            total += 4  # 角色与分隔符的固定开销
        else:
            total += estimate_tokens(message)
    return total
