"""生产运行时不得选择或回退到 Mock 演示 Provider。"""

import pytest

import app.services.knowledge.provider_registry as provider_registry
from app.core.config import settings
from app.services.knowledge.provider_registry import (
    ModelConfigurationError,
    resolve_user_chat_model,
)


def _forbid_internal_mock(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("LLM_ALLOW_MOCK_FALLBACK", raising=False)


def test_production_mock_provider_is_rejected(tmp_path, monkeypatch):
    _forbid_internal_mock(monkeypatch)
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")
    monkeypatch.setenv("ENVIRONMENT", "production")
    registry = provider_registry.ProviderRegistry(enable_health_tracking=False)

    with pytest.raises(ModelConfigurationError):
        registry.get_provider()
    with pytest.raises(ModelConfigurationError):
        registry.get_provider("unknown-model-xyz")


def test_production_empty_config_rejects_mock_fallback(tmp_path, monkeypatch):
    _forbid_internal_mock(monkeypatch)
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(settings, "LLM_PROVIDER", "")
    registry = provider_registry.ProviderRegistry(enable_health_tracking=False)

    with pytest.raises(ModelConfigurationError):
        registry.get_provider()


def test_production_real_runtime_config_still_routes(tmp_path, monkeypatch):
    _forbid_internal_mock(monkeypatch)
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(settings, "LLM_PROVIDER", "deepseek")
    provider = provider_registry.ProviderRegistry(enable_health_tracking=False).get_provider()
    assert provider.name == "deepseek"


def test_production_user_model_follows_admin_configuration(tmp_path, monkeypatch):
    _forbid_internal_mock(monkeypatch)
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(
        provider_registry,
        "_load_admin_config",
        lambda: {"llm": {"models": [
            {"provider": "deepseek", "model": "deepseek-v4-flash"},
            {"provider": "deepseek", "model": "deepseek-v4-pro", "isDefault": True},
            {"provider": "mock", "model": "mock"},
        ]}},
    )

    assert resolve_user_chat_model(None) == "deepseek-v4-pro"
    assert resolve_user_chat_model("deepseek-v4-flash") == "deepseek-v4-flash"
    with pytest.raises(ModelConfigurationError, match="未配置或不可用"):
        resolve_user_chat_model("not-configured")
    with pytest.raises(ModelConfigurationError, match="Mock"):
        resolve_user_chat_model("mock")


def test_production_user_model_supports_real_runtime_default(tmp_path, monkeypatch):
    _forbid_internal_mock(monkeypatch)
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(provider_registry, "_load_admin_config", lambda: {})
    monkeypatch.setattr(settings, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(settings, "DEEPSEEK_MODEL", "deepseek-chat")

    assert resolve_user_chat_model(None) == "deepseek-chat"
    assert resolve_user_chat_model("deepseek-chat") == "deepseek-chat"


def test_empty_production_model_config_has_no_mock_fallback(tmp_path, monkeypatch):
    _forbid_internal_mock(monkeypatch)
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(provider_registry, "_load_admin_config", lambda: {})
    monkeypatch.setattr(settings, "LLM_PROVIDER", "")

    with pytest.raises(ModelConfigurationError, match="尚未配置"):
        resolve_user_chat_model(None)


def test_mock_available_only_via_explicit_local_development_switch(tmp_path, monkeypatch):
    _forbid_internal_mock(monkeypatch)
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setenv("LLM_ALLOW_MOCK_FALLBACK", "true")
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")

    assert resolve_user_chat_model(None) == "mock"
    provider = provider_registry.ProviderRegistry(enable_health_tracking=False).get_provider()
    assert provider.name == "mock"
