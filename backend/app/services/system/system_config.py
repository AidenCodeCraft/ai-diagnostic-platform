"""系统参数（后台管理 → 系统配置 → 系统参数）读取。

配置持久化在 backend/data/raw/system_config.json 的 "system" 段，
与后台管理 API（app.api.admin）读写同一文件。键名统一为 snake_case，
读取时兼容旧版 camelCase 键。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict

CONFIG_FILE = os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "data", "raw", "system_config.json"
)

# 系统参数默认值（与后台管理「系统参数」表单一一对应）
DEFAULTS: Dict[str, Any] = {
    "max_upload_mb": 100,
    "timeout_seconds": 300,
    "log_retention_days": 90,
    # 多对话并行提问：开关 + 单用户最大并行提问对话数
    "parallel_chat_enabled": True,
    "max_parallel_chats": 3,
    # 最大同时在线人数（并发提问上限，0 = 不限制）
    "max_online_users": 200,
    # 是否允许后台管理「日志」页物理删除对话（默认不支持删除，仅置为已弃用）
    "allow_session_hard_delete": False,
    # 注意：token 单价不再由系统参数配置，统一走 services/system/model_pricing.py
    # 的内置价格目录（按供应商 + 模型自动匹配），随镜像发布更新。
}

# 兼容旧版 camelCase 键名
KEY_ALIASES = {
    "maxUploadMb": "max_upload_mb",
    "timeoutSeconds": "timeout_seconds",
    "logRetentionDays": "log_retention_days",
    "parallelChatEnabled": "parallel_chat_enabled",
    "maxParallelChats": "max_parallel_chats",
    "maxOnlineUsers": "max_online_users",
    "allowSessionHardDelete": "allow_session_hard_delete",
}

_INT_KEYS = {
    "max_upload_mb", "timeout_seconds", "log_retention_days",
    "max_parallel_chats", "max_online_users",
}
_BOOL_KEYS = {"parallel_chat_enabled", "allow_session_hard_delete"}


def normalize(raw: Dict[str, Any]) -> Dict[str, Any]:
    """把原始配置（含旧键名/脏数据）归一为完整的 snake_case 配置。"""
    result = dict(DEFAULTS)
    for key, value in (raw or {}).items():
        key = KEY_ALIASES.get(key, key)
        if key not in result:
            continue
        if key == "max_upload_mb":
            # 上传限额只接受 1..1024（MB）；非法值保留已有有效值/默认值，
            # 不允许 0、负数或超大值让上传入口失效或失控。
            if isinstance(value, bool):
                continue
            try:
                ivalue = int(value)
            except (TypeError, ValueError):
                continue
            if isinstance(value, float) and not value.is_integer():
                continue
            if 1 <= ivalue <= 1024:
                result[key] = ivalue
            continue
        if key in _INT_KEYS:
            try:
                ivalue = int(value)
                if ivalue >= 0:
                    result[key] = ivalue
                continue
            except (TypeError, ValueError):
                continue
        if key in _BOOL_KEYS:
            result[key] = bool(value)
            continue
        result[key] = value
    return result


def get_system_config() -> Dict[str, Any]:
    """读取系统参数（默认值 + 文件配置）。每次调用读取小 JSON 文件，开销可忽略。"""
    raw: Dict[str, Any] = {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            raw = data.get("system") or {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        raw = {}
    return normalize(raw)


# 分片大小固定 8MB（前端按 upload-policy 返回的 chunk_size 切块）。
_MAX_CHUNK_SIZE_MB = 8


def get_upload_policy() -> Dict[str, Any]:
    """上传限额单一来源：统一读取运行期系统参数 max_upload_mb。

    每次调用都从 get_system_config() 读取，后台保存后立即生效。
    """
    configured = get_system_config().get("max_upload_mb")
    try:
        max_mb = int(configured)
    except (TypeError, ValueError):
        max_mb = int(DEFAULTS["max_upload_mb"])
    if not 1 <= max_mb <= 1024:
        max_mb = int(DEFAULTS["max_upload_mb"])
    max_bytes = max_mb * 1024 * 1024
    chunk_bytes = _MAX_CHUNK_SIZE_MB * 1024 * 1024
    return {
        "max_upload_mb": max_mb,
        "max_upload_bytes": max_bytes,
        "max_image_size_mb": max_mb,
        "max_image_bytes": max_bytes,
        "max_chat_images": 5,
        "max_chunk_size_mb": _MAX_CHUNK_SIZE_MB,
        "max_chunk_size_bytes": chunk_bytes,
        "accepted_chat_extensions": [".log", ".txt", ".zip", ".md"],
        "accepted_screenshot_types": ["image/png", "image/jpeg", "image/webp"],
    }
