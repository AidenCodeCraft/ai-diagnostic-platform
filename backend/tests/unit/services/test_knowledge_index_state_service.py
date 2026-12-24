"""P1 M2 单元测试：索引错误脱敏、索引器失败传播、状态服务基础行为。"""

from __future__ import annotations

import pytest

from app.models.knowledge.knowledge import INDEX_STATE_PENDING, INDEX_STATE_VALUES
from app.services.knowledge.document_indexer import DocumentIndexer
from app.services.knowledge.index_state_service import (
    ERROR_MAX_LEN,
    KnowledgeIndexFailed,
    KnowledgeIndexStateService,
    sanitize_index_error,
)
from app.services.knowledge.vector_service import VectorService


# ---------------------------------------------------------------------------
# sanitize_index_error
# ---------------------------------------------------------------------------


def test_sanitize_prefixes_exception_type_and_handles_empty():
    text = sanitize_index_error(RuntimeError("collection not loaded"))
    assert text == "RuntimeError: collection not loaded"
    # 已经带类型名前缀时不重复加
    assert sanitize_index_error(RuntimeError("RuntimeError: already")) == (
        "RuntimeError: already"
    )
    # 无消息的异常退化为类型名；非异常/空值给可读兜底
    assert sanitize_index_error(RuntimeError()) == "RuntimeError"
    assert sanitize_index_error("") == "未知索引错误"
    assert sanitize_index_error(None) == "未知索引错误"


def test_sanitize_redacts_credentials_and_collapses_whitespace():
    raw = (
        "connect postgres://svc:s3cr3t@db:5432 refused\n"
        "Authorization: Bearer eyJhbGciOi.payload.sig "
        "api_key=sk-live-123456 password: hunter2 "
        'secret=\'topsecret\' {"token": "tok-9f8a7b"} '
        "X-Request-Id=req-0001"
    )
    text = sanitize_index_error(RuntimeError(raw))

    for secret in (
        "s3cr3t", "eyJhbGciOi", "sk-live-123456", "hunter2",
        "topsecret", "tok-9f8a7b",
    ):
        assert secret not in text, f"secret leaked: {secret}"
    assert "postgres://***:***@db:5432" in text
    assert "Authorization: ***" in text
    assert "api_key=***" in text
    assert "password: ***" in text
    assert "secret=***" in text
    # 非敏感上下文保留，摘要仍有诊断价值
    assert "X-Request-Id=req-0001" in text
    assert "\n" not in text


def test_sanitize_truncates_with_ellipsis_and_caps_length():
    text = sanitize_index_error(RuntimeError("x" * 2000))
    assert len(text) <= ERROR_MAX_LEN
    assert text.endswith("…")
    assert text.startswith("RuntimeError: xxxx")


# ---------------------------------------------------------------------------
# DocumentIndexer.index_document(raise_on_error=...)
# ---------------------------------------------------------------------------


class _BoomVectorService:
    available = True

    def index_document(self, doc_id, content, title="", raise_on_error=False):
        raise RuntimeError("milvus insert boom")


class _ZeroVectorService:
    available = True

    def index_document(self, doc_id, content, title="", raise_on_error=False):
        return 0


class _OkVectorService:
    available = True

    def __init__(self):
        self.calls = []

    def index_document(self, doc_id, content, title="", raise_on_error=False):
        self.calls.append({
            "doc_id": doc_id, "content": content, "title": title,
            "raise_on_error": raise_on_error,
        })
        return 4


def test_document_indexer_default_swallows_errors_for_backward_compat():
    vector = _BoomVectorService()
    indexer = DocumentIndexer(db=object(), vector_service=vector, embedding_service=object())
    assert indexer.index_document(1, content="some content") == 0
    assert indexer.stats["total_failed"] == 1


def test_document_indexer_raise_on_error_propagates_error():
    vector = _BoomVectorService()
    indexer = DocumentIndexer(db=object(), vector_service=vector, embedding_service=object())
    with pytest.raises(RuntimeError, match="milvus insert boom"):
        indexer.index_document(1, content="some content", raise_on_error=True)
    assert indexer.stats["total_failed"] == 1


def test_document_indexer_raise_on_error_for_empty_content():
    vector = _OkVectorService()
    indexer = DocumentIndexer(db=object(), vector_service=vector, embedding_service=object())
    assert indexer.index_document(1, content="  ") == 0
    with pytest.raises(ValueError, match="文档内容为空"):
        indexer.index_document(1, content="  ", raise_on_error=True)
    assert vector.calls == []


def test_document_indexer_passes_raise_flag_only_when_requested():
    vector = _OkVectorService()
    indexer = DocumentIndexer(db=object(), vector_service=vector, embedding_service=object())
    assert indexer.index_document(7, content="abc") == 4
    assert indexer.index_document(7, content="abc", raise_on_error=True) == 4
    assert [c["raise_on_error"] for c in vector.calls] == [False, True]
    assert vector.calls[0]["title"] == ""  # 无 DB 标题时降级为空串，不阻断索引


def test_document_indexer_zero_chunks_returns_zero_without_raising():
    vector = _ZeroVectorService()
    indexer = DocumentIndexer(db=object(), vector_service=vector, embedding_service=object())
    assert indexer.index_document(3, content="abc", raise_on_error=True) == 0


# ---------------------------------------------------------------------------
# VectorService.index_document(raise_on_error=...)
# ---------------------------------------------------------------------------


def test_vector_service_unavailable_raise_on_error_uses_schema_error():
    svc = VectorService.__new__(VectorService)
    svc._schema_error = "collection dim mismatch: got 512, expected 1024"
    # 测试环境 MILVUS_ENABLED=false → available=False
    assert svc.index_document(1, "content") == 0
    with pytest.raises(RuntimeError, match="collection dim mismatch"):
        svc.index_document(1, "content", raise_on_error=True)


def test_vector_service_unavailable_default_message():
    svc = VectorService.__new__(VectorService)
    svc._schema_error = None
    with pytest.raises(RuntimeError, match="Milvus 不可用或 embedding 服务未就绪"):
        svc.index_document(1, "content", raise_on_error=True)


# ---------------------------------------------------------------------------
# 状态服务常量 / 纯函数
# ---------------------------------------------------------------------------


def test_index_state_enum_and_flat_fields():
    assert INDEX_STATE_VALUES == ("pending", "indexed", "failed")
    service = KnowledgeIndexStateService(db=None)  # flat_fields 不触库
    assert service.flat_fields(None) == {
        "index_state": None,
        "index_error": None,
        "index_attempts": 0,
        "index_updated_at": None,
    }


def test_index_failed_exception_type_is_runtime_error():
    assert issubclass(KnowledgeIndexFailed, RuntimeError)
