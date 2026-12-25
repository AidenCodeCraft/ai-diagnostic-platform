from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Type

from app.core.config import settings
from app.services.providers.base import BaseProvider
from app.services.providers.deepseek_provider import DeepSeekProvider
from app.services.providers.mock_provider import MockProvider
from app.services.providers.openai_compatible_provider import OpenAICompatibleProvider

logger = logging.getLogger(__name__)

# 与 admin API 使用完全相同的配置文件路径（backend/data/raw/system_config.json）
# admin API:  backend/app/api/admin/__init__.py → ../../.. → backend/data/raw/
# 本文件:    backend/app/services/knowledge/ → ../../.. → backend/data/raw/
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(_BASE_DIR, "..", "..", "..", "data", "raw", "system_config.json")


def _load_admin_config() -> Dict[str, Any]:
    """Load the full admin system_config.json."""
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _get_model_config(model_name: str) -> Optional[Dict[str, Any]]:
    """Look up a specific model's config from the admin models list."""
    cfg = _load_admin_config()
    models: List[Dict[str, Any]] = cfg.get("llm", {}).get("models", [])
    for m in models:
        if m.get("model") == model_name:
            return m
    return None


class ModelConfigurationError(RuntimeError):
    """用户可读的模型配置错误，不再静默回退到 Mock 演示模型。"""


def is_mock_model_identifier(value: Any) -> bool:
    """判断提供方/模型标识是否属于 Mock 演示模型。"""
    text = str(value or "").strip().lower()
    if not text:
        return False
    return text in {"mock", "mock-provider", "mock-proxy"} or any(
        token in {"mock", "demo", "fake"} for token in re.split(r"[^a-z0-9]+", text) if token
    )


def _internal_mock_runtime() -> bool:
    """Mock 仅保留给 pytest 内部单测/显式本地开发开关，不是用户可选模型。"""
    return bool(os.getenv("PYTEST_CURRENT_TEST")) or str(
        os.getenv("LLM_ALLOW_MOCK_FALLBACK", "")
    ).strip().lower() in {"1", "true", "yes", "on"}


def configured_model_entries() -> List[Dict[str, Any]]:
    """返回后台保存的真实模型配置（过滤 Mock 等演示项）。"""
    cfg = _load_admin_config()
    llm = cfg.get("llm") if isinstance(cfg, dict) else None
    if not isinstance(llm, dict):
        return []
    raw_models = llm.get("models")
    if isinstance(raw_models, list):
        entries = [dict(item) for item in raw_models if isinstance(item, dict)]
    elif llm.get("model") and llm.get("provider"):
        entries = [{
            "name": llm.get("name") or llm.get("model"),
            "provider": llm.get("provider"),
            "model": llm.get("model"),
            "isDefault": True,
            "legacy": True,
        }]
    else:
        entries = []
    return [
        item for item in entries
        if str(item.get("model") or "").strip()
        and not is_mock_model_identifier(item.get("provider"))
        and not is_mock_model_identifier(item.get("model"))
    ]


def resolve_user_chat_model(requested: Optional[str] = None) -> str:
    """解析用户会话/分析实际使用的模型，绝不把 Mock 当作可用选项。

    pytest 内部仍返回 mock 以隔离外部模型依赖；非测试运行时必须命中
    后台保存的真实模型或显式配置的真实环境默认模型。
    """
    clean = str(requested or "").strip()
    if _internal_mock_runtime():
        return clean or "mock"
    if is_mock_model_identifier(clean):
        raise ModelConfigurationError("Mock 演示模型已下线，请配置并选择真实可用的大模型。")

    entries = configured_model_entries()
    values = [str(item.get("model") or "").strip() for item in entries]
    if clean:
        if clean in values:
            return clean
        runtime = str(settings.LLM_PROVIDER or "").strip()
        if not entries and runtime and not is_mock_model_identifier(runtime):
            runtime_default = (
                str(settings.DEEPSEEK_MODEL or "deepseek-chat").strip()
                if runtime == "deepseek" else runtime
            )
            if clean == runtime_default or (
                runtime == "deepseek" and clean == "deepseek-chat"
            ):
                return clean
        raise ModelConfigurationError(f"模型「{clean}」未配置或不可用，请从后台已配置模型中选择。")

    if entries:
        preferred = next((item for item in entries if bool(item.get("isDefault"))), entries[0])
        return str(preferred.get("model") or "").strip()

    runtime = str(settings.LLM_PROVIDER or "").strip()
    if runtime and not is_mock_model_identifier(runtime):
        if runtime == "deepseek":
            return str(settings.DEEPSEEK_MODEL or "deepseek-chat").strip()
        if runtime == "openai_compatible" or runtime.startswith("deepseek"):
            return runtime
    raise ModelConfigurationError("尚未配置真实可用的大模型，请联系管理员在后台完成模型配置。")


class ProviderRegistry:
    """Registry of available LLM providers with model-name routing.

    Resolution order (per get_provider call):
    1. Exact match in PROVIDER_MAP (canonical provider names)
    2. Look up in admin config models list → use the model's `provider` field
    3. Prefix match (e.g. "deepseek-*" → DeepSeekProvider)
    4. 未配置/未知模型报错；仅 pytest 内部运行时允许 Mock 兜底

    Adding a model in the admin panel is automatically picked up
    by step 2 — no code changes needed.
    """

    # Canonical provider names → provider classes
    PROVIDER_MAP: Dict[str, Type[BaseProvider]] = {
        "mock": MockProvider,
        "deepseek": DeepSeekProvider,
        "openai_compatible": OpenAICompatibleProvider,
    }

    def __init__(self, enable_health_tracking: bool = True) -> None:
        self.providers = dict(self.PROVIDER_MAP)
        self._enable_health = enable_health_tracking
        self._health_tracker = None

    @property
    def health_tracker(self):
        """懒加载健康度追踪器。"""
        if self._health_tracker is None and self._enable_health:
            from app.services.knowledge.provider_health import get_provider_health_tracker
            self._health_tracker = get_provider_health_tracker()
        return self._health_tracker

    def get_provider(self, provider_or_model: Optional[str] = None) -> BaseProvider:
        """Return a provider instance for the given name/model.

        Reads per-model config (api_key, base_url, etc.) from the
        admin system_config.json when available.
        """
        selected = str(provider_or_model or settings.LLM_PROVIDER or "").strip()
        if not selected and _internal_mock_runtime():
            selected = "mock"
        if is_mock_model_identifier(selected):
            if _internal_mock_runtime():
                return MockProvider(model=selected or "mock")
            raise ModelConfigurationError(
                "Mock 演示模型已下线，请配置并选择真实可用的大模型。"
            )

        # 1. Exact canonical name match
        provider_cls = self.providers.get(selected)
        if provider_cls:
            return self._instantiate(provider_cls)

        # 2. Admin config models list lookup — fully dynamic
        model_cfg = _get_model_config(selected)
        if model_cfg:
            provider_name = str(model_cfg.get("provider") or "").strip()
            if is_mock_model_identifier(provider_name) or is_mock_model_identifier(model_cfg.get("model")):
                if _internal_mock_runtime():
                    return MockProvider(model=selected)
                raise ModelConfigurationError(
                    "Mock 演示模型已下线，请配置并选择真实可用的大模型。"
                )
            provider_cls = self.providers.get(provider_name)
            if provider_cls:
                return self._instantiate(provider_cls, model_cfg=model_cfg)
            # provider field points to an unknown provider → try prefix
            return self._resolve_by_prefix(selected, model_cfg)

        # 3. Prefix heuristic
        return self._resolve_by_prefix(selected)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _resolve_by_prefix(
        self, selected: str, model_cfg: Optional[Dict[str, Any]] = None,
    ) -> BaseProvider:
        """Fallback routing by model name prefix."""
        if selected.startswith("deepseek"):
            return self._instantiate(DeepSeekProvider, model_cfg=model_cfg, model=selected)
        if _internal_mock_runtime():
            return MockProvider(model=selected or "mock")
        raise ModelConfigurationError(
            f"模型「{selected or '未配置'}」不可用，请在后台配置并选择真实模型。"
        )

    def _instantiate(
        self,
        provider_cls: Type[BaseProvider],
        model_cfg: Optional[Dict[str, Any]] = None,
        **extra_kwargs: Any,
    ) -> BaseProvider:
        """Instantiate a provider, merging admin config overrides.

        Priority: model-specific config > top-level llm config > defaults.
        """
        cfg = _load_admin_config().get("llm", {})

        kwargs: Dict[str, Any] = {}
        kwargs.setdefault("timeout", 60.0)

        # API key: model-specific → top-level → env var
        api_key = ""
        if model_cfg and model_cfg.get("api_key"):
            api_key = model_cfg["api_key"]
        elif cfg.get("api_key"):
            api_key = cfg["api_key"]
        if api_key:
            kwargs["api_key"] = api_key

        # Base URL: model-specific → top-level → default
        base_url = ""
        if model_cfg and model_cfg.get("base_url"):
            base_url = model_cfg["base_url"]
        elif cfg.get("base_url"):
            base_url = cfg["base_url"]
        if base_url:
            kwargs["base_url"] = base_url

        # Model name: explicit extra_kwargs > model_cfg > top-level config
        if extra_kwargs.get("model"):
            kwargs["model"] = extra_kwargs["model"]
        elif model_cfg and model_cfg.get("model"):
            kwargs["model"] = model_cfg["model"]
        elif cfg.get("model"):
            kwargs["model"] = cfg["model"]

        return provider_cls(**kwargs) if kwargs else provider_cls()

    def register(self, name: str, provider_cls: Type[BaseProvider]) -> None:
        self.providers[name] = provider_cls

    @property
    def available_providers(self) -> list[str]:
        return list(self.providers.keys())
