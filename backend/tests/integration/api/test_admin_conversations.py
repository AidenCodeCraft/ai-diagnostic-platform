"""后台管理「日志」页：对话列表 / 详情 / 附件下载 / 物理删除（受系统参数控制）。"""

from datetime import datetime, timezone

import pytest


def _mark_deleted(session_id: int) -> None:
    """模拟用户在对话界面删除：只置软删除标记，不动物理数据。"""
    from app.database import session as session_module
    from app.models import ChatSession

    db = session_module.SessionLocal()
    try:
        session = db.query(ChatSession).filter(ChatSession.id == session_id).first()
        session.is_deleted = True
        session.deleted_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()


@pytest.fixture
def conversation_data():
    """造一条含用户消息、模型回复与附件的会话。"""
    from app.database import session as session_module
    from app.models import ChatMessage, ChatSession, Log

    db = session_module.SessionLocal()
    try:
        log = Log(filename="device.log", file_path="/tmp/device.log", size=1024, status="uploaded")
        db.add(log)
        db.commit()
        db.refresh(log)

        session = ChatSession(title="设备为什么重启", user_id=3, model="deepseek-v4-flash", log_id=log.id)
        db.add(session)
        db.commit()
        db.refresh(session)

        user_msg = ChatMessage(
            session_id=session.id,
            role="user",
            content="帮我看看这个日志 [上传文件: device.log (1.0 KB)]",
            log_id=log.id,
        )
        assistant_msg = ChatMessage(session_id=session.id, role="assistant", content="## 结论\n设备反复重启")
        db.add_all([user_msg, assistant_msg])
        db.commit()
        session_id = session.id
        log_id = log.id
    finally:
        db.close()
    return {"session_id": session_id, "log_id": log_id}


def test_list_conversations_requires_admin(client, engineer_headers):
    assert client.get("/api/v1/admin/conversations", headers=engineer_headers).status_code == 403


def test_list_conversations_returns_fields(client, admin_headers, conversation_data):
    resp = client.get("/api/v1/admin/conversations", headers=admin_headers)
    assert resp.status_code == 200
    items = resp.json()["items"]
    target = next(it for it in items if it["id"] == conversation_data["session_id"])
    assert target["status_label"] == "进行中"
    assert target["has_attachment"] is True
    assert target["model"] == "deepseek-v4-flash"
    assert target["last_active_at"] is not None


def test_soft_deleted_session_visible_as_deprecated(client, admin_headers, conversation_data):
    """用户删除会话后，后台仍能看到并显示「已弃用」。"""
    from app.database import session as session_module
    from app.models import ChatSession

    session_id = conversation_data["session_id"]
    db = session_module.SessionLocal()
    try:
        session = db.query(ChatSession).filter(ChatSession.id == session_id).first()
        session.is_deleted = True
        db.commit()
    finally:
        db.close()

    resp = client.get("/api/v1/admin/conversations", headers=admin_headers)
    target = next(it for it in resp.json()["items"] if it["id"] == session_id)
    assert target["status"] == "deleted"
    assert target["status_label"] == "已弃用"

    detail = client.get(f"/api/v1/admin/conversations/{session_id}", headers=admin_headers)
    assert detail.status_code == 200
    assert detail.json()["session"]["status_label"] == "已弃用"


def test_detail_returns_messages_and_attachments(client, admin_headers, conversation_data):
    session_id = conversation_data["session_id"]
    resp = client.get(f"/api/v1/admin/conversations/{session_id}", headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["user", "assistant"]
    assert body["messages"][0]["attachment_names"] == ["device.log"]
    assert body["messages"][0]["attachment"]["log_id"] == conversation_data["log_id"]
    assert body["hard_delete_allowed"] is False


def test_detail_404_for_unknown(client, admin_headers):
    assert client.get("/api/v1/admin/conversations/999999", headers=admin_headers).status_code == 404


def test_hard_delete_blocked_by_default(client, admin_headers, conversation_data):
    session_id = conversation_data["session_id"]
    resp = client.delete(f"/api/v1/admin/conversations/{session_id}", headers=admin_headers)
    assert resp.status_code == 403
    assert "允许删除对话" in resp.json()["detail"]


def test_hard_delete_allowed_when_system_flag_enabled(
    client, admin_headers, conversation_data, monkeypatch
):
    """系统参数开启后，已弃用的对话允许物理删除。"""
    import app.api.admin.conversations as conv_module

    monkeypatch.setattr(
        conv_module, "get_system_config", lambda: {"allow_session_hard_delete": True}
    )
    session_id = conversation_data["session_id"]
    _mark_deleted(session_id)
    resp = client.delete(f"/api/v1/admin/conversations/{session_id}", headers=admin_headers)
    assert resp.status_code == 204

    from app.database import session as session_module
    from app.models import ChatMessage, ChatSession

    db = session_module.SessionLocal()
    try:
        assert db.query(ChatSession).filter(ChatSession.id == session_id).count() == 0
        assert db.query(ChatMessage).filter(ChatMessage.session_id == session_id).count() == 0
    finally:
        db.close()


def test_hard_delete_rejected_for_active_conversation(
    client, admin_headers, conversation_data, monkeypatch
):
    """进行中的对话不允许物理删除，必须先在对话界面删除（软删除）。"""
    import app.api.admin.conversations as conv_module

    monkeypatch.setattr(
        conv_module, "get_system_config", lambda: {"allow_session_hard_delete": True}
    )
    session_id = conversation_data["session_id"]
    resp = client.delete(f"/api/v1/admin/conversations/{session_id}", headers=admin_headers)
    assert resp.status_code == 409
    assert "进行中" in resp.json()["detail"]

    from app.database import session as session_module
    from app.models import ChatSession

    db = session_module.SessionLocal()
    try:
        assert db.query(ChatSession).filter(ChatSession.id == session_id).count() == 1
    finally:
        db.close()


def test_hard_delete_clears_trace_and_feedback_references(
    client, admin_headers, conversation_data, monkeypatch
):
    """删除会话前先摘掉黄金集与反馈对轨迹/消息的引用，避免外键 500。"""
    import app.api.admin.conversations as conv_module
    from app.database import session as session_module
    from app.models import (
        AnswerFeedback,
        ChatMessage,
        GoldenSample,
        RetrievalTrace,
    )

    session_id = conversation_data["session_id"]
    db = session_module.SessionLocal()
    try:
        message_id = (
            db.query(ChatMessage.id).filter(ChatMessage.session_id == session_id).first()[0]
        )
        trace = RetrievalTrace(
            session_id=session_id, message_id=message_id, question="设备为什么重启"
        )
        db.add(trace)
        db.commit()
        db.refresh(trace)

        sample = GoldenSample(question="设备为什么重启", trace_id=trace.id)
        feedback = AnswerFeedback(
            session_id=session_id,
            message_id=message_id,
            user_id=3,
            kind="answer",
            question="设备为什么重启",
        )
        db.add_all([sample, feedback])
        db.commit()
        sample_id, feedback_id, trace_id = sample.id, feedback.id, trace.id
    finally:
        db.close()

    monkeypatch.setattr(
        conv_module, "get_system_config", lambda: {"allow_session_hard_delete": True}
    )
    _mark_deleted(session_id)
    resp = client.delete(f"/api/v1/admin/conversations/{session_id}", headers=admin_headers)
    assert resp.status_code == 204

    db = session_module.SessionLocal()
    try:
        assert db.query(RetrievalTrace).filter(RetrievalTrace.id == trace_id).count() == 0
        kept_sample = db.query(GoldenSample).filter(GoldenSample.id == sample_id).first()
        assert kept_sample is not None and kept_sample.trace_id is None
        kept_feedback = (
            db.query(AnswerFeedback).filter(AnswerFeedback.id == feedback_id).first()
        )
        assert kept_feedback is not None
        assert kept_feedback.session_id is None and kept_feedback.message_id is None
    finally:
        db.close()


def test_list_times_are_explicit_utc(client, admin_headers, conversation_data):
    """列表时间字段显式带 UTC 时区，前端才能稳定换算北京时间。"""
    resp = client.get("/api/v1/admin/conversations", headers=admin_headers)
    items = resp.json()["items"]
    target = next(it for it in items if it["id"] == conversation_data["session_id"])
    assert target["last_active_at"].endswith("+00:00")
    assert target["created_at"].endswith("+00:00")


def test_system_config_exposes_flag(client, admin_headers):
    resp = client.get("/api/v1/admin/config/system", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["allow_session_hard_delete"] is False


# ── 列表快照时间与「失败消息」角标 ───────────────────────────


def test_list_returns_snapshot_at(client, admin_headers, conversation_data):
    """列表响应带 UTC 快照时间（左下角「快照时间」与运行监控同格式）。"""
    resp = client.get("/api/v1/admin/conversations", headers=admin_headers)
    body = resp.json()
    snapshot = body.get("snapshot_at")
    assert snapshot, "列表响应必须带 snapshot_at"
    assert snapshot.endswith("+00:00")
    # 可被前端 formatUtcDateTime 正常解析
    datetime.fromisoformat(snapshot)


def test_failed_message_count_counts_only_failed_messages(client, admin_headers, conversation_data):
    """角标统计的是失败的回答消息，而不是 analyses 里的失败任务。"""
    from app.database import session as session_module
    from app.models import ChatMessage

    base = client.get("/api/v1/admin/conversations/failed-count", headers=admin_headers)
    assert base.status_code == 200
    baseline = base.json()["total"]

    session_id = conversation_data["session_id"]
    db = session_module.SessionLocal()
    try:
        db.add(
            ChatMessage(
                session_id=session_id,
                role="assistant",
                content="",
                status="failed",
                error_message="模型调用超时",
            )
        )
        db.commit()
    finally:
        db.close()

    after = client.get("/api/v1/admin/conversations/failed-count", headers=admin_headers)
    assert after.json()["total"] == baseline + 1

    # 会话列表里该会话的失败数同步为 1，供「失败消息」列展示
    items = client.get("/api/v1/admin/conversations", headers=admin_headers).json()["items"]
    target = next(it for it in items if it["id"] == session_id)
    assert target["failed_message_count"] == 1


def test_failed_message_count_ignores_deprecated_sessions(
    client, admin_headers, conversation_data
):
    """会话被弃用（软删除）后不再计入角标，这就是角标的「消除条件」之一。"""
    from app.database import session as session_module
    from app.models import ChatMessage

    session_id = conversation_data["session_id"]
    db = session_module.SessionLocal()
    try:
        db.add(
            ChatMessage(
                session_id=session_id,
                role="assistant",
                content="",
                status="failed",
                error_message="模型调用超时",
            )
        )
        db.commit()
    finally:
        db.close()

    before = client.get("/api/v1/admin/conversations/failed-count", headers=admin_headers)
    assert before.json()["total"] >= 1

    _mark_deleted(session_id)

    after = client.get("/api/v1/admin/conversations/failed-count", headers=admin_headers)
    assert after.json()["total"] == before.json()["total"] - 1


def test_failed_count_requires_admin(client, engineer_headers):
    resp = client.get("/api/v1/admin/conversations/failed-count", headers=engineer_headers)
    assert resp.status_code == 403
