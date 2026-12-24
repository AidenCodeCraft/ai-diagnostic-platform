"""生产环境解析到 mock 时必须持续告警（不改变 provider 路由）。"""

import logging

import app.services.knowledge.provider_registry as provider_registry
from app.core.config import settings
from app.services.providers.mock_provider import MockProvider


def _warnings(caplog):
    return [
        record for record in caplog.records
        if record.name == provider_registry.__name__
        and record.levelno >= logging.WARNING
        and "mock" in record.getMessage()
    ]


def test_production_mock_provider_warns(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")
    monkeypatch.setenv("ENVIRONMENT", "production")
    registry = provider_registry.ProviderRegistry(enable_health_tracking=False)

    with caplog.at_level(logging.WARNING, logger=provider_registry.__name__):
        provider = registry.get_provider()
        fallback = registry.get_provider("unknown-model-xyz")

    assert isinstance(provider, MockProvider)
    assert isinstance(fallback, MockProvider)
    assert len(_warnings(caplog)) == 2
    assert "production" in _warnings(caplog)[0].getMessage()


def test_non_production_mock_provider_does_not_warn(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(provider_registry, "CONFIG_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    registry = provider_registry.ProviderRegistry(enable_health_tracking=False)

    with caplog.at_level(logging.WARNING, logger=provider_registry.__name__):
        provider = registry.get_provider()

    assert isinstance(provider, MockProvider)
    assert not _warnings(caplog)
