"""回答模型证据链：消息级 model 持久化、更新、旧消息兼容、会话模型不被单次切换改写。"""

import uuid

PASSWORD = "Str0ng!Passw0rd"


def _register(client):
    username = f"evidence_{uuid.uuid4().hex[:8]}"
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": PASSWORD, "role": "user"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_session(client, headers, model="mock"):
    resp = client.post(
        "/api/v1/chat-sessions",
        json={"title": "证据链", "model": model}, headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_message_model_persisted_updated_and_legacy_compatible(client):
    headers = _register(client)
    session = _create_session(client, headers, model="deepseek-v4-flash")
    sid = session["id"]
    assert session["model"] == "deepseek-v4-flash"

    created = client.post(
        f"/api/v1/chat-sessions/{sid}/messages",
        json={
            "role": "assistant", "content": "带模型的回答",
            "model": "deepseek-v4-flash", "request_id": "ev-model-1",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    message = created.json()
    assert message["model"] == "deepseek-v4-flash"

    messages = client.get(f"/api/v1/chat-sessions/{sid}/messages", headers=headers)
    assert messages.status_code == 200, messages.text
    assert messages.json()[-1]["model"] == "deepseek-v4-flash"

    # 更新模型（前端在回答真正完成后回填实际模型）
    updated = client.put(
        f"/api/v1/chat-sessions/{sid}/messages/{message['id']}",
        json={"model": "mock"}, headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["model"] == "mock"
    assert client.get(
        f"/api/v1/chat-sessions/{sid}/messages", headers=headers,
    ).json()[-1]["model"] == "mock"

    # 保持现有只写非 None 字段的语义：None 不清空已记录模型
    no_clear = client.put(
        f"/api/v1/chat-sessions/{sid}/messages/{message['id']}",
        json={"model": None}, headers=headers,
    )
    assert no_clear.status_code == 200
    assert no_clear.json()["model"] == "mock"

    # 旧客户端/旧消息不传 model 仍可创建与读取
    legacy = client.post(
        f"/api/v1/chat-sessions/{sid}/messages",
        json={"role": "user", "content": "没有 model 的旧消息"},
        headers=headers,
    )
    assert legacy.status_code == 201, legacy.text
    assert legacy.json().get("model") is None
    msgs = client.get(
        f"/api/v1/chat-sessions/{sid}/messages", headers=headers,
    ).json()
    assert len(msgs) == 2
    assert msgs[-1]["content"] == "没有 model 的旧消息"
    assert msgs[-1].get("model") is None
    session_after = client.get(f"/api/v1/chat-sessions/{sid}", headers=headers).json()
    assert session_after["model"] == "deepseek-v4-flash"


def test_non_stream_reply_records_actual_model_without_changing_session_model(client):
    headers = _register(client)
    session = _create_session(client, headers, model="deepseek-v4-flash")
    sid = session["id"]

    reply = client.post(
        f"/api/v1/chat-sessions/{sid}/chat",
        json={"content": "你好", "model": "mock"}, headers=headers,
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["model"] == "mock"

    # 单次切换只影响本次回答，不覆盖会话创建时选择的模型
    session_after = client.get(f"/api/v1/chat-sessions/{sid}", headers=headers)
    assert session_after.status_code == 200
    assert session_after.json()["model"] == "deepseek-v4-flash"

    msgs = client.get(f"/api/v1/chat-sessions/{sid}/messages", headers=headers).json()
    assistant = [m for m in msgs if m["role"] == "assistant"][-1]
    user = [m for m in msgs if m["role"] == "user"][-1]
    assert assistant["content"] == reply.json()["reply"]
    assert assistant["model"] == "mock"
    assert user["content"] == "你好"
    assert user.get("model") is None
