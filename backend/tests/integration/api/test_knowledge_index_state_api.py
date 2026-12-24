"""P1 M2：审核通过 ≠ 知识可被检索 —— 索引状态持久化 / 失败可见 / 管理员重试（API 层）。

覆盖：
- 审核通过索引成功 → indexed，审核响应与文档 API 都返回状态
- 索引抛错 → failed + 脱敏错误摘要，反馈仍 approved、文档仍入库，但不谎报可检索
- 重试成功 → indexed（attempts+1，使用数据库中已存储的内容）
- 重试失败 → 仍 failed（含零分块），attempts 递增
- 已 indexed 重复重试幂等（不重复调用索引）
- 权限：未登录 401、非管理员 403、管理员可查询/重试；不存在 404
- 无状态记录的历史/种子文档 → index_state=null（不虚报 indexed）
- 手工知识文档创建/更新同样记录状态
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.database import session as session_module
from app.models import AnswerFeedback, KnowledgeDocument, KnowledgeIndexState
from app.services.knowledge import document_indexer as document_indexer_module

KNOWLEDGE = "/api/v1/knowledge"
ADMIN = "/api/v1/admin/feedbacks"


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------


def _seed_feedback(
    type_code: str = "analysis_wrong",
    content: str = "回答没有定位到供电不足",
    question: str = "USB 插上没反应怎么办",
    answer: str = "先确认供电是否正常。",
) -> int:
    db = session_module.create_session()
    try:
        record = AnswerFeedback(
            kind="not_helpful",
            type_code=type_code,
            type_label="分析错误",
            content=content,
            question=question,
            answer_excerpt=answer,
            status="pending",
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return int(record.id)
    finally:
        db.close()


def _seed_folder(title: str = "设备诊断") -> int:
    db = session_module.create_session()
    try:
        folder = KnowledgeDocument(title=title, content="", doc_type="folder", status="active")
        db.add(folder)
        db.commit()
        db.refresh(folder)
        return int(folder.id)
    finally:
        db.close()


def _approve(client, admin_headers, item_id: int, folder_id: int):
    return client.post(
        f"{ADMIN}/fb-{item_id}/approve",
        json={"parent_id": folder_id, "doc_type": "case"},
        headers=admin_headers,
    )


def _state_row(doc_id: int):
    db = session_module.create_session()
    try:
        return (
            db.query(KnowledgeIndexState)
            .filter(KnowledgeIndexState.doc_id == doc_id)
            .first()
        )
    finally:
        db.close()


class _FakeIndexer:
    """替换 DocumentIndexer：记录调用参数，并按 behavior 成功/抛错/零分块。"""

    calls: list = []
    behavior: str = "ok"
    error_message: str = "Milvus insert failed"
    hook = None

    def __init__(self, db, *args, **kwargs):
        self.db = db

    def index_document(self, doc_id, content=None, force=False, raise_on_error=False):
        type(self).calls.append({
            "doc_id": int(doc_id),
            "content": content,
            "raise_on_error": bool(raise_on_error),
        })
        hook = type(self).hook
        if hook is not None:
            hooked = hook(self, doc_id, content, force, raise_on_error)
            if hooked is not None:
                return hooked
        behavior = type(self).behavior
        if behavior == "raise":
            raise RuntimeError(type(self).error_message)
        if behavior == "zero":
            return 0
        return 3


@pytest.fixture
def vector_index(monkeypatch):
    """启用 Milvus 分支并挂上假索引器（不依赖真实向量库/embedding）。"""
    monkeypatch.setattr(settings, "MILVUS_ENABLED", True)
    monkeypatch.setattr(document_indexer_module, "DocumentIndexer", _FakeIndexer)
    _FakeIndexer.calls = []
    _FakeIndexer.behavior = "ok"
    _FakeIndexer.error_message = "Milvus insert failed"
    _FakeIndexer.hook = None
    return _FakeIndexer


def _doc_from_api(client, headers, doc_id: int) -> dict:
    resp = client.get(f"{KNOWLEDGE}/{doc_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# 审核通过：成功 / 失败
# ---------------------------------------------------------------------------


def test_approve_index_success_reports_indexed(client, admin_headers, vector_index):
    item_id = _seed_feedback()
    folder_id = _seed_folder()

    resp = _approve(client, admin_headers, item_id, folder_id)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    doc_id = body["doc_id"]
    assert body["index_state"] == "indexed"
    assert body["index_error"] is None
    assert body["index_attempts"] == 1
    assert body["index_updated_at"]

    # 实际调用了现有 DocumentIndexer 路径，使用的是入库后的存储内容
    assert len(vector_index.calls) == 1
    call = vector_index.calls[0]
    assert call["doc_id"] == doc_id
    assert call["raise_on_error"] is True
    assert "USB 插上没反应怎么办" in (call["content"] or "")
    stored = _doc_from_api(client, admin_headers, doc_id)
    assert call["content"] == stored["content"]

    # 文档详情返回状态
    assert stored["index_state"] == "indexed"
    assert stored["index_error"] is None
    assert stored["index_attempts"] == 1
    assert stored["index_updated_at"] == body["index_updated_at"]

    # 文档列表返回状态
    listed = client.get(f"{KNOWLEDGE}?parent_id={folder_id}", headers=admin_headers)
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    row = next(i for i in items if i["id"] == doc_id)
    assert row["index_state"] == "indexed"
    assert row["index_error"] is None
    assert row["index_attempts"] == 1

    # 持久化
    state = _state_row(doc_id)
    assert state is not None
    assert state.state == "indexed"
    assert state.last_error is None
    assert state.attempts == 1


def test_pending_is_persisted_before_index_attempt(client, admin_headers, vector_index):
    """索引执行期间（阻塞时）状态必须已是 pending 且已提交落库。"""
    seen = {}
    item_id = _seed_feedback()
    folder_id = _seed_folder()

    def _inspect_pending(self, doc_id, content=None, force=False, raise_on_error=False):
        db = session_module.create_session()
        try:
            row = (
                db.query(KnowledgeIndexState)
                .filter(KnowledgeIndexState.doc_id == int(doc_id))
                .first()
            )
            seen["state_during_index"] = row.state if row is not None else None
            seen["attempts_during_index"] = row.attempts if row is not None else None
        finally:
            db.close()
        return None  # 继续走默认 ok 分支

    vector_index.hook = _inspect_pending

    resp = _approve(client, admin_headers, item_id, folder_id)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert seen == {"state_during_index": "pending", "attempts_during_index": 1}
    assert body["index_state"] == "indexed"
    assert body["index_attempts"] == 1


def test_approve_index_failure_marks_failed_without_false_claim(
    client, admin_headers, vector_index,
):
    vector_index.behavior = "raise"
    vector_index.error_message = (
        "Milvus insert failed: token=sk-secret-9f8a password=hunter2"
    )
    item_id = _seed_feedback()
    folder_id = _seed_folder("现场问题/USB")

    resp = _approve(client, admin_headers, item_id, folder_id)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # 审核/入库本身仍然成功
    assert body["ok"] is True
    doc_id = body["doc_id"]

    # 但索引状态如实为 failed，并给出脱敏后的错误摘要
    assert body["index_state"] == "failed"
    assert body["index_error"]
    assert body["index_attempts"] == 1
    assert body["index_updated_at"]
    assert "RuntimeError" in body["index_error"]
    assert "Milvus insert failed" in body["index_error"]
    assert "sk-secret-9f8a" not in body["index_error"]
    assert "hunter2" not in body["index_error"]
    assert "token=***" in body["index_error"]
    assert "password=***" in body["index_error"]

    # 反馈已 approved 且关联文档；文档仍是 active 且内容已入库（未回滚）
    db = session_module.create_session()
    try:
        record = db.query(AnswerFeedback).filter(AnswerFeedback.id == item_id).first()
        assert record.status == "approved"
        assert record.knowledge_doc_id == doc_id
        doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.id == doc_id).first()
        assert doc is not None
        assert doc.status == "active"
        assert doc.parent_id == folder_id
        assert "## 现象" in doc.content
    finally:
        db.close()

    # 反馈详情带 knowledge_doc_id，审核页可据此查询文档索引状态
    detail = client.get(f"{ADMIN}/fb-{item_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["knowledge_doc_id"] == doc_id
    assert detail.json()["status"] == "approved"

    # 文档 API 同样返回 failed（不谎报 indexed）
    doc_body = _doc_from_api(client, admin_headers, doc_id)
    assert doc_body["index_state"] == "failed"
    assert doc_body["index_error"] == body["index_error"]
    assert doc_body["index_attempts"] == 1

    state = _state_row(doc_id)
    assert state.state == "failed"
    assert state.attempts == 1
    assert state.last_error == body["index_error"]

    # 待办/失败列表（默认 = pending + failed）
    issues = client.get(f"{KNOWLEDGE}/index-issues", headers=admin_headers)
    assert issues.status_code == 200, issues.text
    data = issues.json()
    assert data["counts"] == {"pending": 0, "failed": 1, "indexed": 0}
    assert data["total"] == 1
    entry = data["items"][0]
    assert entry["doc_id"] == doc_id
    assert entry["index_state"] == "failed"
    assert entry["index_error"] == body["index_error"]
    assert entry["index_attempts"] == 1
    assert entry["title"]
    assert entry["index_updated_at"]

    failed = client.get(f"{KNOWLEDGE}/index-issues?state=failed", headers=admin_headers).json()
    assert [i["doc_id"] for i in failed["items"]] == [doc_id]
    pending = client.get(f"{KNOWLEDGE}/index-issues?state=pending", headers=admin_headers).json()
    assert pending["items"] == []
    assert pending["counts"]["failed"] == 1  # 计数是全局的，不受过滤影响

    bad = client.get(f"{KNOWLEDGE}/index-issues?state=unknown", headers=admin_headers)
    assert bad.status_code == 400, bad.text


# ---------------------------------------------------------------------------
# 重试：恢复 / 再失败 / 零分块 / 幂等
# ---------------------------------------------------------------------------


def test_retry_recovers_failed_doc_using_stored_content(client, admin_headers, vector_index):
    vector_index.behavior = "raise"
    vector_index.error_message = "embedding endpoint timeout"
    item_id = _seed_feedback()
    folder_id = _seed_folder()

    approved = _approve(client, admin_headers, item_id, folder_id).json()
    doc_id = approved["doc_id"]
    assert approved["index_state"] == "failed"
    assert len(vector_index.calls) == 1

    # 重试成功
    vector_index.behavior = "ok"
    retry = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=admin_headers)
    assert retry.status_code == 200, retry.text
    body = retry.json()
    assert body["ok"] is True
    assert body["doc_id"] == doc_id
    assert body["index_state"] == "indexed"
    assert body["index_error"] is None
    assert body["index_attempts"] == 2
    assert body["index_updated_at"]

    # 重试读取的是数据库中已存储的文档内容（不是请求参数）
    assert len(vector_index.calls) == 2
    second = vector_index.calls[1]
    assert second["doc_id"] == doc_id
    assert second["raise_on_error"] is True
    stored = _doc_from_api(client, admin_headers, doc_id)
    assert second["content"] == stored["content"]
    assert "## 现象" in second["content"]

    assert stored["index_state"] == "indexed"
    assert stored["index_error"] is None
    assert stored["index_attempts"] == 2

    state = _state_row(doc_id)
    assert state.state == "indexed"
    assert state.last_error is None
    assert state.attempts == 2

    # 失败列表清空，计数更新
    issues = client.get(f"{KNOWLEDGE}/index-issues", headers=admin_headers).json()
    assert issues["items"] == []
    assert issues["total"] == 0
    assert issues["counts"] == {"pending": 0, "failed": 0, "indexed": 1}


def test_retry_failure_stays_failed_and_increments_attempts(client, admin_headers, vector_index):
    vector_index.behavior = "raise"
    vector_index.error_message = "embedding endpoint timeout"
    item_id = _seed_feedback()
    folder_id = _seed_folder()
    doc_id = _approve(client, admin_headers, item_id, folder_id).json()["doc_id"]

    # 第二次尝试仍失败（新的错误原因）
    vector_index.error_message = "Milvus upsert rejected: api_key=abcd1234"
    retry = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=admin_headers)
    assert retry.status_code == 200, retry.text
    body = retry.json()
    assert body["ok"] is False
    assert body["index_state"] == "failed"
    assert body["index_attempts"] == 2
    assert "Milvus upsert rejected" in body["index_error"]
    assert "abcd1234" not in body["index_error"]
    assert "api_key=***" in body["index_error"]
    assert body["index_updated_at"]

    doc_body = _doc_from_api(client, admin_headers, doc_id)
    assert doc_body["index_state"] == "failed"
    assert doc_body["index_error"] == body["index_error"]
    assert doc_body["index_attempts"] == 2

    issues = client.get(f"{KNOWLEDGE}/index-issues?state=failed", headers=admin_headers).json()
    assert issues["counts"] == {"pending": 0, "failed": 1, "indexed": 0}
    assert issues["items"][0]["index_attempts"] == 2
    assert issues["items"][0]["index_error"] == body["index_error"]

    # 第三次：索引器不抛错但写入零分块 → 仍算失败，不能记 indexed
    vector_index.behavior = "zero"
    retry2 = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=admin_headers)
    assert retry2.status_code == 200, retry2.text
    body2 = retry2.json()
    assert body2["ok"] is False
    assert body2["index_state"] == "failed"
    assert body2["index_attempts"] == 3
    assert "未写入任何分块" in body2["index_error"]

    state = _state_row(doc_id)
    assert state.state == "failed"
    assert state.attempts == 3
    assert state.last_error == body2["index_error"]
    # 审核结果不受重试失败影响
    db = session_module.create_session()
    try:
        record = db.query(AnswerFeedback).filter(AnswerFeedback.id == item_id).first()
        assert record.status == "approved"
    finally:
        db.close()


def test_retry_is_idempotent_for_indexed_doc(client, admin_headers, vector_index):
    item_id = _seed_feedback()
    folder_id = _seed_folder()
    approved = _approve(client, admin_headers, item_id, folder_id).json()
    doc_id = approved["doc_id"]
    assert approved["index_state"] == "indexed"
    assert len(vector_index.calls) == 1
    first_updated = approved["index_updated_at"]

    for _ in range(2):
        resp = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        assert body["doc_id"] == doc_id
        assert body["index_state"] == "indexed"
        assert body["index_error"] is None
        assert body["index_attempts"] == 1
        assert body["index_updated_at"] == first_updated

    # 幂等：不重复触发索引，不累加 attempts
    assert len(vector_index.calls) == 1
    state = _state_row(doc_id)
    assert state.state == "indexed"
    assert state.attempts == 1
    assert state.updated_at.isoformat() == first_updated


# ---------------------------------------------------------------------------
# 权限 / 不存在 / 无状态旧数据
# ---------------------------------------------------------------------------


def test_index_retry_and_issues_require_admin(
    client, admin_headers, engineer_headers, vector_index,
):
    vector_index.behavior = "raise"
    vector_index.error_message = "embedding endpoint timeout"
    item_id = _seed_feedback()
    folder_id = _seed_folder()
    doc_id = _approve(client, admin_headers, item_id, folder_id).json()["doc_id"]
    vector_index.behavior = "ok"

    # 普通工程师（非 admin/developer）→ 403，且不改变状态/不触发索引
    calls_before = len(vector_index.calls)
    retry = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=engineer_headers)
    assert retry.status_code == 403, retry.text
    issues = client.get(f"{KNOWLEDGE}/index-issues", headers=engineer_headers)
    assert issues.status_code == 403, issues.text
    assert len(vector_index.calls) == calls_before
    state = _state_row(doc_id)
    assert state.state == "failed"
    assert state.attempts == 1

    # 管理员 → 成功重试
    ok_resp = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=admin_headers)
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["ok"] is True
    assert ok_resp.json()["index_state"] == "indexed"
    assert len(vector_index.calls) == calls_before + 1


def test_index_retry_and_issues_require_auth(anon_client):
    retry = anon_client.post(
        f"{KNOWLEDGE}/1/index/retry", headers={"Authorization": ""},
    )
    assert retry.status_code == 401, retry.text
    issues = anon_client.get(
        f"{KNOWLEDGE}/index-issues", headers={"Authorization": ""},
    )
    assert issues.status_code == 401, issues.text


def test_retry_missing_document_returns_404(client, admin_headers, vector_index):
    resp = client.post(f"{KNOWLEDGE}/999999/index/retry", headers=admin_headers)
    assert resp.status_code == 404, resp.text
    assert vector_index.calls == []


def test_legacy_document_without_state_returns_null_not_indexed(client, admin_headers, vector_index):
    folder_id = _seed_folder("旧数据")
    doc_body = _doc_from_api(client, admin_headers, folder_id)
    assert doc_body["index_state"] is None
    assert doc_body["index_error"] is None
    assert doc_body["index_attempts"] == 0
    assert doc_body["index_updated_at"] is None

    # 无状态记录不算失败/待办，不进入失败计数
    issues = client.get(f"{KNOWLEDGE}/index-issues", headers=admin_headers).json()
    assert issues["items"] == []
    assert issues["counts"] == {"pending": 0, "failed": 0, "indexed": 0}


def test_retry_on_untracked_document_establishes_state(client, admin_headers, vector_index):
    """无状态记录的文档也能通过管理员重试建立索引并写入状态。"""
    db = session_module.create_session()
    try:
        doc = KnowledgeDocument(
            title="历史文档",
            content="## 现象\n\n历史导入内容\n",
            doc_type="manual",
            status="active",
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)
        doc_id = int(doc.id)
    finally:
        db.close()
    assert _doc_from_api(client, admin_headers, doc_id)["index_state"] is None

    resp = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["index_state"] == "indexed"
    assert body["index_attempts"] == 1
    assert len(vector_index.calls) == 1
    assert vector_index.calls[0]["content"] == "## 现象\n\n历史导入内容\n"
    assert _doc_from_api(client, admin_headers, doc_id)["index_state"] == "indexed"


# ---------------------------------------------------------------------------
# 手工知识文档路径
# ---------------------------------------------------------------------------


def test_manual_create_and_update_track_index_state(client, admin_headers, vector_index):
    resp = client.post(
        KNOWLEDGE,
        json={
            "title": "手工条目",
            "content": "## 概述\n\n这是手工录入的知识正文内容。\n",
            "doc_type": "knowledge",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    doc_id = created["id"]
    assert created["index_state"] == "indexed"
    assert created["index_attempts"] == 1
    assert created["index_error"] is None
    assert len(vector_index.calls) == 1

    updated_resp = client.put(
        f"{KNOWLEDGE}/{doc_id}",
        json={"content": "## 概述\n\n更新后的知识正文内容，含更多排查步骤。\n"},
        headers=admin_headers,
    )
    assert updated_resp.status_code == 200, updated_resp.text
    updated = updated_resp.json()
    assert updated["index_state"] == "indexed"
    assert updated["index_attempts"] == 2
    assert updated["index_error"] is None
    assert len(vector_index.calls) == 2
    assert vector_index.calls[1]["content"] == updated["content"]


def test_manual_index_failure_is_failed_and_retryable(client, admin_headers, vector_index):
    vector_index.behavior = "raise"
    vector_index.error_message = "embedding service 503"
    resp = client.post(
        KNOWLEDGE,
        json={"title": "手工条目", "content": "## 概述\n\n手工录入内容。\n", "doc_type": "knowledge"},
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    doc_id = created["id"]
    assert created["index_state"] == "failed"
    assert "embedding service 503" in created["index_error"]
    assert created["index_attempts"] == 1

    vector_index.behavior = "ok"
    retry = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=admin_headers)
    assert retry.status_code == 200, retry.text
    assert retry.json()["ok"] is True
    assert retry.json()["index_state"] == "indexed"
    assert retry.json()["index_attempts"] == 2


def test_delete_document_removes_index_state(
    client, admin_headers, vector_index, monkeypatch,
):
    from app.services import KnowledgeService

    # 测试里 MILVUS_ENABLED 被临时置 True；禁用向量侧后台删除线程，避免真实连接
    monkeypatch.setattr(KnowledgeService, "_remove_index", lambda self, doc_id: None)
    item_id = _seed_feedback()
    folder_id = _seed_folder()
    doc_id = _approve(client, admin_headers, item_id, folder_id).json()["doc_id"]
    assert _state_row(doc_id) is not None

    resp = client.delete(f"{KNOWLEDGE}/{doc_id}", headers=admin_headers)
    assert resp.status_code == 204, resp.text
    assert _state_row(doc_id) is None
    issues = client.get(f"{KNOWLEDGE}/index-issues", headers=admin_headers).json()
    assert issues["counts"] == {"pending": 0, "failed": 0, "indexed": 0}
