"""BGE 启动预热：真实编码、失败隔离与单例并发保护。"""

import threading
import time

import app.services.knowledge.embedding as embedding
from app.core.config import settings


class _FakeService:
    def __init__(self, provider: str, healthy: bool = True):
        self._provider = provider
        self._healthy = healthy
        self.embedded = []

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def dimension(self) -> int:
        return 8

    def embed(self, text: str):
        self.embedded.append(text)
        return [0.0] * self.dimension

    def health_check(self) -> bool:
        return self._healthy


def test_prewarm_runs_real_encoding_for_bge(monkeypatch):
    service = _FakeService("BGEEmbedder")
    monkeypatch.setattr(embedding, "get_embedder", lambda: service)

    assert embedding.prewarm_embedder() is True
    assert len(service.embedded) == 1


def test_prewarm_skips_inference_for_non_bge(monkeypatch):
    service = _FakeService("HashingEmbedder")
    monkeypatch.setattr(embedding, "get_embedder", lambda: service)

    assert embedding.prewarm_embedder() is True
    assert service.embedded == []


def test_prewarm_reports_unhealthy_provider(monkeypatch):
    service = _FakeService("BGEEmbedder", healthy=False)
    monkeypatch.setattr(embedding, "get_embedder", lambda: service)

    assert embedding.prewarm_embedder() is False


def test_start_prewarm_respects_disabled_and_non_local(monkeypatch):
    called = threading.Event()
    monkeypatch.setattr(embedding, "prewarm_embedder", lambda: called.set() or True)

    monkeypatch.setattr(settings, "EMBEDDING_PREWARM", False)
    assert embedding.start_embedding_prewarm() is None

    monkeypatch.setattr(settings, "EMBEDDING_PREWARM", True)
    for provider in ("hash", "api"):
        monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", provider)
        assert embedding.start_embedding_prewarm() is None
    assert not called.is_set()


def test_start_prewarm_local_runs_in_background(monkeypatch):
    called = threading.Event()
    monkeypatch.setattr(settings, "EMBEDDING_PREWARM", True)
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(embedding, "prewarm_embedder", lambda: called.set() or True)

    thread = embedding.start_embedding_prewarm()
    assert thread is not None
    assert thread.name == "embedding-prewarm"
    assert thread.daemon is True
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert called.is_set()


def test_start_prewarm_swallows_failure(monkeypatch):
    def _fail():
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(settings, "EMBEDDING_PREWARM", True)
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(embedding, "prewarm_embedder", _fail)

    thread = embedding.start_embedding_prewarm()
    assert thread is not None
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_get_embedder_initializes_once_under_concurrency(monkeypatch):
    created = []
    barrier = threading.Barrier(8)
    results = []
    errors = []

    class _SlowEmbeddingService:
        def __init__(self, config=None):
            created.append(config)
            time.sleep(0.05)

    def _worker():
        try:
            barrier.wait(timeout=2)
            results.append(embedding.get_embedder())
        except Exception as exc:  # pragma: no cover - 失败时由断言给出
            errors.append(exc)

    monkeypatch.setattr(embedding, "_global_embedder", None)
    monkeypatch.setattr(embedding, "EmbeddingService", _SlowEmbeddingService)
    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=3)

    assert errors == []
    assert len(results) == 8
    assert len(created) == 1
    assert len({id(result) for result in results}) == 1
