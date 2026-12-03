"""模型单价目录：按「供应商 + 模型」解析 token 单价（元 / 百万 token）。

## 价格来源

内置目录的数值取自各供应商公开定价页，当前收录 DeepSeek 官方价格表
（https://api-docs.deepseek.com/zh-cn/quick_start/pricing）：

| 模型 | 输入（缓存命中） | 输入（缓存未命中） | 输出 |
| --- | --- | --- | --- |
| deepseek-v4-flash | 空闲 0.02 / 高峰 0.04 | 空闲 1 / 高峰 2 | 空闲 4 / 高峰 8 |
| deepseek-v4-pro | 空闲 0.15 / 高峰 0.30 | 空闲 4.5 / 高峰 9 | 空闲 13.5 / 高峰 27 |

官方时段口径（2026-12 核对）：**高峰时段为北京时间周一至周五（不含中国法定节假日）
9:00-12:00、14:00-18:00**；其余时段——包括工作日其余小时、周末与法定节假日全天——
均为空闲时段，价格为高峰的一半。目录里同时保留两个时段的单价，计费时按每条记录
自身的时间戳落到对应时段。

> 法定节假日无法在不联网的前提下精确判定，当前实现只按「周一到周五」判断工作日，
> 因此法定节假日当天会按高峰价估算（略高估，不会低估）。

## 更新频率

目录是随镜像发布的静态常量，**每次构建/升级后台服务时随之更新**（不联网抓取，
避免运行期依赖外部站点导致计费不可用）。运行期按 `CACHE_TTL_SECONDS`（24 小时）
缓存解析结果，避免每次统计都重复匹配；手工单价始终实时读取系统参数，改了立即生效。

## 取不到价格时的降级

1. 目录未收录该模型 → 回退系统参数里的手工单价，`source="fallback"`；
2. 系统参数读取异常 → 回退内置默认单价（输入 2.0 / 输出 8.0），`source="default"`；
3. 接口把 `source` 一并返回，界面据此提示「单价来自兜底」，避免把估算当账单。
"""

from __future__ import annotations

import threading
from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

# 高峰时段（**北京时间**）：周一至周五的 09:00-12:00 与 14:00-18:00，其余全为空闲。
# 官方价格表按北京时间划分时段，因此这里固定用 UTC+8 判定，
# 不依赖服务器本地时区（容器默认跑 UTC，用本地时区会整体错 8 小时）。
BEIJING_TZ = timezone(timedelta(hours=8))
PEAK_WINDOWS: Tuple[Tuple[time, time], ...] = ((time(9, 0), time(12, 0)), (time(14, 0), time(18, 0)))

# 内置默认单价（系统参数缺失时的最后兜底）
DEFAULT_INPUT_PRICE = 2.0
DEFAULT_OUTPUT_PRICE = 8.0

# 解析结果缓存时间：目录是静态常量，24 小时足够，且不影响手工单价即时生效
CACHE_TTL_SECONDS = 24 * 60 * 60

# 价格来源标识（前端据此提示用户）
SOURCE_CATALOG = "catalog"  # 命中内置目录
SOURCE_FALLBACK = "fallback"  # 目录未收录，回退系统参数手工单价
SOURCE_DEFAULT = "default"  # 系统参数读取失败，回退内置默认值

# ---------------------------------------------------------------------------
# 内置目录：key 为规范模型标识，aliases 收录同模型的其他写法
# ---------------------------------------------------------------------------
MODEL_PRICE_CATALOG: Dict[str, Dict[str, Any]] = {
    "deepseek-v4-flash": {
        "provider": "deepseek",
        "label": "DeepSeek V4 Flash",
        "aliases": [
            "deepseek-flash",
            "deepseek-v4.1-flash-1017",
            "deepseek-chat",
        ],
        # 高峰时段单价（元 / 百万 token）
        "input_per_million": 2.0,
        "cached_input_per_million": 0.04,
        "output_per_million": 8.0,
        # 空闲时段单价
        "off_peak_input_per_million": 1.0,
        "off_peak_cached_input_per_million": 0.02,
        "off_peak_output_per_million": 4.0,
    },
    "deepseek-v4-pro": {
        "provider": "deepseek",
        "label": "DeepSeek V4 Pro",
        "aliases": [
            "deepseek-v4-pro-0813",
            "deepseek-pro",
        ],
        "input_per_million": 9.0,
        "cached_input_per_million": 0.30,
        "output_per_million": 27.0,
        "off_peak_input_per_million": 4.5,
        "off_peak_cached_input_per_million": 0.15,
        "off_peak_output_per_million": 13.5,
    },
}

# 供应商显示名（与 token_usage_service._provider_label 保持一致的语义）
_PROVIDER_ALIASES = {
    "deepseek": "deepseek",
    "openai_compatible": "openai",
    "openai": "openai",
    "mock": "mock",
}

_cache_lock = threading.Lock()
_cache_built_at: Optional[datetime] = None
_cache_index: Dict[str, str] = {}


def _normalize(value: Optional[str]) -> str:
    return (value or "").strip().lower()


def _normalize_provider(value: Optional[str]) -> str:
    """供应商归一：deepseek-* / DeepSeek 都归到 deepseek。"""
    raw = _normalize(value)
    if not raw:
        return ""
    for key, canonical in _PROVIDER_ALIASES.items():
        if raw.startswith(key):
            return canonical
    return raw


def _build_index() -> Dict[str, str]:
    """构建「模型标识 → 目录 key」索引（含别名）。"""
    index: Dict[str, str] = {}
    for key, entry in MODEL_PRICE_CATALOG.items():
        index[key] = key
        for alias in entry.get("aliases") or []:
            index[_normalize(alias)] = key
    return index


def _provider_default_key(provider: Optional[str]) -> Optional[str]:
    """给不出模型标识时，用供应商取目录里的第一条（推荐档）作为代表价。"""
    wanted = _normalize_provider(provider)
    if not wanted:
        return None
    for key, entry in MODEL_PRICE_CATALOG.items():
        if _normalize_provider(entry.get("provider")) == wanted:
            return key
    return None


def _current_index() -> Dict[str, str]:
    """取索引，超过 TTL 重建一次（目录为静态常量，重建只是防御性刷新）。"""
    global _cache_built_at, _cache_index
    now = datetime.now()
    with _cache_lock:
        if (
            _cache_built_at is None
            or (now - _cache_built_at) > timedelta(seconds=CACHE_TTL_SECONDS)
            or not _cache_index
        ):
            _cache_index = _build_index()
            _cache_built_at = now
        return _cache_index


def reset_cache() -> None:
    """清空缓存（测试与热更新用）。"""
    global _cache_built_at, _cache_index
    with _cache_lock:
        _cache_built_at = None
        _cache_index = {}


def peak_windows_text() -> List[str]:
    """高峰时段文案（供后台展示）：按 09:00-12:00 / 14:00-18:00 返回。"""
    return [f"{start.strftime('%H:%M')}-{end.strftime('%H:%M')}" for start, end in PEAK_WINDOWS]


def is_off_peak(moment: Optional[datetime] = None) -> bool:
    """判断某一时刻是否落在空闲时段。

    官方口径：北京时间**周一至周五**的 09:00-12:00、14:00-18:00 为高峰，
    其余时段（工作日其余小时、周末、法定节假日全天）均为空闲，空闲价为高峰的一半。

    官方价格表按北京时间划分，因此这里统一换算到 UTC+8 再比较，
    不受服务器本地时区影响（容器通常跑 UTC）。
    法定节假日无法离线判定，按工作日处理（结果略偏向高峰价，不会低估费用）。
    """
    if moment is None:
        instant = datetime.now(timezone.utc)
    elif moment.tzinfo is None:
        instant = moment.replace(tzinfo=timezone.utc)
    else:
        instant = moment
    local = instant.astimezone(BEIJING_TZ)
    if local.weekday() >= 5:  # 5=周六、6=周日 → 全天空闲
        return True
    current = local.time()
    for start, end in PEAK_WINDOWS:
        if start <= current < end:
            return False
    return True


def _manual_prices() -> Tuple[float, float, str]:
    """读取系统参数里的手工单价；读取失败回退内置默认值。"""
    try:
        from app.services.system.system_config import get_system_config

        cfg = get_system_config()
        return (
            float(cfg.get("token_price_input_per_million") or DEFAULT_INPUT_PRICE),
            float(cfg.get("token_price_output_per_million") or DEFAULT_OUTPUT_PRICE),
            SOURCE_FALLBACK,
        )
    except Exception:  # noqa: BLE001 - 单价读取失败不能影响统计
        return DEFAULT_INPUT_PRICE, DEFAULT_OUTPUT_PRICE, SOURCE_DEFAULT


def price_mode() -> str:
    """单价模式：auto（按目录自动匹配）/ manual（一律用手工单价）。"""
    try:
        from app.services.system.system_config import get_system_config

        mode = str(get_system_config().get("token_price_mode") or "auto").strip().lower()
    except Exception:  # noqa: BLE001
        return "auto"
    return mode if mode in ("auto", "manual") else "auto"


def resolve_price(provider: Optional[str], model: Optional[str]) -> Dict[str, Any]:
    """解析某个供应商/模型的单价。

    返回字段：
    - `model_key`：命中的目录 key（未命中为 None）
    - `input_per_million` / `output_per_million`：高峰时段单价（用于界面展示）
    - `cached_input_per_million`：缓存命中时的输入单价
    - `off_peak_*`：空闲时段单价
    - `source`：catalog / fallback / default
    """
    try:
        manual_input, manual_output, manual_source = _manual_prices()
    except Exception:  # noqa: BLE001 - 单价读取异常一律降级，不能影响统计
        manual_input, manual_output = DEFAULT_INPUT_PRICE, DEFAULT_OUTPUT_PRICE
        manual_source = SOURCE_DEFAULT

    try:
        mode = price_mode()
    except Exception:  # noqa: BLE001
        mode = "auto"

    if mode == "manual":
        return _priced(
            None, manual_input, manual_output, manual_input, manual_source,
            manual_input, manual_output,
        )

    index = _current_index()
    key = index.get(_normalize(model)) or _provider_default_key(provider)
    if key:
        entry = MODEL_PRICE_CATALOG[key]
        return _priced(
            key,
            float(entry["input_per_million"]),
            float(entry["output_per_million"]),
            float(entry.get("cached_input_per_million") or entry["input_per_million"]),
            SOURCE_CATALOG,
            float(entry.get("off_peak_input_per_million") or entry["input_per_million"]),
            float(entry.get("off_peak_output_per_million") or entry["output_per_million"]),
            float(entry.get("off_peak_cached_input_per_million") or 0.0),
        )

    # 目录未收录：回退手工单价，并标记来源，前端提示「单价来自兜底」
    return _priced(
        None, manual_input, manual_output, manual_input, manual_source,
        manual_input, manual_output,
    )


def _priced(
    model_key: Optional[str],
    input_price: float,
    output_price: float,
    cached_input_price: float,
    source: str,
    off_peak_input: float,
    off_peak_output: float,
    off_peak_cached: float = 0.0,
) -> Dict[str, Any]:
    return {
        "model_key": model_key,
        "input_per_million": input_price,
        "output_per_million": output_price,
        "cached_input_per_million": cached_input_price,
        "off_peak_input_per_million": off_peak_input,
        "off_peak_output_per_million": off_peak_output,
        "off_peak_cached_input_per_million": off_peak_cached or cached_input_price,
        "source": source,
    }


def price_at(resolved: Dict[str, Any], moment: Optional[datetime]) -> Tuple[float, float, float]:
    """按某一时刻取该时段的 (输入单价, 输出单价, 缓存命中输入单价)。"""
    if is_off_peak(moment):
        return (
            float(resolved.get("off_peak_input_per_million") or resolved["input_per_million"]),
            float(resolved.get("off_peak_output_per_million") or resolved["output_per_million"]),
            float(
                resolved.get("off_peak_cached_input_per_million")
                or resolved.get("cached_input_per_million")
                or resolved["input_per_million"]
            ),
        )
    return (
        float(resolved["input_per_million"]),
        float(resolved["output_per_million"]),
        float(resolved.get("cached_input_per_million") or resolved["input_per_million"]),
    )


def cost_yuan(
    resolved: Dict[str, Any],
    *,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
    moment: Optional[datetime] = None,
) -> float:
    """按单价与时段算一次调用的费用（元）。

    缓存命中的输入 token 走更低的缓存单价：命中部分从 prompt 里扣出来单独计价。
    """
    input_price, output_price, cached_price = price_at(resolved, moment)
    cached = max(0, min(int(cached_tokens or 0), int(prompt_tokens or 0)))
    fresh = max(0, int(prompt_tokens or 0) - cached)
    return (
        fresh / 1_000_000 * input_price
        + cached / 1_000_000 * cached_price
        + int(completion_tokens or 0) / 1_000_000 * output_price
    )


def catalog_snapshot() -> List[Dict[str, Any]]:
    """导出目录快照（供后台展示「自动获取到的单价」）。"""
    items: List[Dict[str, Any]] = []
    for key, entry in MODEL_PRICE_CATALOG.items():
        items.append({
            "model_key": key,
            "provider": entry.get("provider"),
            "label": entry.get("label"),
            "aliases": list(entry.get("aliases") or []),
            "input_per_million": entry["input_per_million"],
            "cached_input_per_million": entry.get("cached_input_per_million"),
            "output_per_million": entry["output_per_million"],
            "off_peak_input_per_million": entry.get("off_peak_input_per_million"),
            "off_peak_output_per_million": entry.get("off_peak_output_per_million"),
        })
    return items


__all__ = [
    "MODEL_PRICE_CATALOG",
    "SOURCE_CATALOG",
    "SOURCE_FALLBACK",
    "SOURCE_DEFAULT",
    "CACHE_TTL_SECONDS",
    "PEAK_WINDOWS",
    "peak_windows_text",
    "resolve_price",
    "price_at",
    "cost_yuan",
    "is_off_peak",
    "price_mode",
    "catalog_snapshot",
    "reset_cache",
]
