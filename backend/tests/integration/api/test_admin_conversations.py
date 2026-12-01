"""管理后台「日志」页：对话列表 / 详情 / 附件下载 / 物理删除（受系统参数控制）。"""

import pytest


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
    """系统参数开启后允许物理删除。"""
    import app.api.admin.conversations as conv_module

    monkeypatch.setattr(
        conv_module, "get_system_config", lambda: {"allow_session_hard_delete": True}
    )
    session_id = conversation_data["session_id"]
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


def test_system_config_exposes_flag(client, admin_headers):
    resp = client.get("/api/v1/admin/config/system", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["allow_session_hard_delete"] is False
