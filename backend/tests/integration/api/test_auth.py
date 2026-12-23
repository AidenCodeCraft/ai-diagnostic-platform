"""Tests for User Authentication (v0.5)."""

import base64
import json

import pytest

from app.core.config import settings
from app.database import seed as seed_module
from app.services.auth.auth_service import AuthService
from app.database import session as sm


# ------------------------------------------------------------------
# Register
# ------------------------------------------------------------------

def test_register_creates_user(client):
    """POST /auth/register returns token + user info."""
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": "alice", "password": "Secret123!@#", "role": "developer"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert data["user"]["username"] == "alice"
    assert data["user"]["role"] == "user"
    assert data["user"]["is_active"] is True


def test_register_duplicate_username(client):
    """Duplicate username returns 400."""
    client.post(
        "/api/v1/auth/register",
        json={"username": "bob", "password": "Secret123!@#"},
    )
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": "bob", "password": "Another456!@#"},
    )
    assert resp.status_code in (400, 409)


def test_register_short_password(client):
    """Short password returns 422 validation error."""
    resp = client.post("/api/v1/auth/register", json={"username": "short", "password": "12"})
    assert resp.status_code == 422


# ------------------------------------------------------------------
# Login
# ------------------------------------------------------------------

def test_login_returns_token(client):
    """Login with valid credentials returns token."""
    client.post(
        "/api/v1/auth/register",
        json={"username": "charlie", "password": "MyPassword123!@#"},
    )
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "charlie", "password": "MyPassword123!@#"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"
    assert data["user"]["username"] == "charlie"


def test_login_wrong_password(client):
    """Wrong password returns 401."""
    client.post(
        "/api/v1/auth/register",
        json={"username": "dave", "password": "Correct123!@#"},
    )
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "dave", "password": "wrong"},
    )
    assert resp.status_code == 401


def test_login_nonexistent_user(client):
    """Login with nonexistent user returns 401."""
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "ghost", "password": "nope"},
    )
    assert resp.status_code == 401


# ------------------------------------------------------------------
# Token
# ------------------------------------------------------------------

def test_token_is_valid_jwt(client):
    """Issued JWT token can be verified."""
    client.post(
        "/api/v1/auth/register",
        json={"username": "eve", "password": "JwtPass123!@#"},
    )
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"username": "eve", "password": "JwtPass123!@#"},
    )
    token = login_resp.json()["access_token"]

    db = sm.create_session()
    try:
        user_id = AuthService(db).verify_token(token)
        assert user_id is not None
    finally:
        db.close()


@pytest.mark.parametrize("attempted_role", ["engineer", "admin", "developer"])
def test_register_ignores_privileged_role(client, attempted_role):
    """公开注册请求中的角色字段不能提权。"""
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "username": f"role_{attempted_role}",
            "password": "RoleTest123!@#",
            "role": attempted_role,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["user"]["role"] == "user"


def test_auth_service_refuses_public_privileged_registration():
    db = sm.create_session()
    try:
        with pytest.raises(ValueError, match="公开注册只能创建普通用户"):
            AuthService(db).register("direct_admin", "RoleTest123!@#", role="admin")
    finally:
        db.close()


@pytest.mark.parametrize("bad_secret", ["", "x" * 31, "CHANGE_ME_IN_PRODUCTION_GENERATE_RANDOM_64_CHAR", "local-dev-" + "a" * 40])
def test_jwt_secret_rejects_missing_weak_or_placeholder(monkeypatch, bad_secret):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setattr(settings, "JWT_SECRET", bad_secret)
    with pytest.raises(RuntimeError, match="JWT_SECRET 未配置或强度不足"):
        AuthService.validate_configuration()


def test_jwt_rejects_non_hs256_header():
    def encode(obj):
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    token = (
        encode({"alg": "none", "typ": "JWT"})
        + "."
        + encode({"user_id": 1, "exp": 9999999999})
        + "."
    )
    service = AuthService.__new__(AuthService)
    with pytest.raises(ValueError, match="unsupported token header"):
        service._decode_token(token)


def test_seed_users_is_disabled_outside_debug(monkeypatch):
    calls = []
    monkeypatch.setattr(seed_module.settings, "DEBUG", False)
    monkeypatch.setattr(seed_module.session, "init_db", lambda: calls.append("init_db"))
    monkeypatch.setattr(seed_module.session, "create_session", lambda: calls.append("session"))
    seed_module.seed_users()
    assert calls == []


# ------------------------------------------------------------------
# 认证与对象属主边界（chat / function-calling / vector / api-keys）
# ------------------------------------------------------------------

def _register_user(client, username: str):
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Boundary123!@#"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return body["user"]["id"], {"Authorization": f"Bearer {body['access_token']}"}


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("post", "/api/v1/api-keys", {"user_id": 1}),
        ("get", "/api/v1/api-keys", None),
        ("post", "/api/v1/agents/run/1", None),
        ("get", "/api/v1/agents/tasks", None),
        ("get", "/api/v1/agents/tasks/missing", None),
        ("delete", "/api/v1/agents/tasks/missing", None),
        ("post", "/api/v1/function-calling/chat", {"messages": [{"role": "user", "content": "hi"}]}),
        ("get", "/api/v1/function-calling/tools", None),
        ("post", "/api/v1/vector/search", {"query": "anything"}),
        ("get", "/api/v1/vector/status", None),
        ("post", "/api/v1/vector/reindex-all", None),
    ],
)
def test_chat_management_and_vector_routes_require_authentication(anon_client, method, path, payload):
    kwargs = {"json": payload} if payload is not None else {}
    resp = getattr(anon_client, method)(path, **kwargs)
    assert resp.status_code == 401, f"{method.upper()} {path}: {resp.status_code} {resp.text}"


def test_api_keys_are_bound_to_the_authenticated_account(client):
    alice_id, alice_headers = _register_user(client, "key_alice")
    bob_id, bob_headers = _register_user(client, "key_bob")

    forbidden = client.post(
        "/api/v1/api-keys",
        headers=alice_headers,
        json={"user_id": bob_id, "name": "not-mine"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"].endswith("API Key")

    created = client.post("/api/v1/api-keys", headers=alice_headers, json={"name": "mine"})
    assert created.status_code == 201
    key_id = created.json()["id"]
    assert created.json()["api_key"].startswith("ak-")

    assert client.get("/api/v1/api-keys", headers=bob_headers).json() == []
    assert client.get(
        f"/api/v1/api-keys?user_id={alice_id}", headers=bob_headers
    ).status_code == 403
    # 冒用 user_id 也不能吊销其他账号的 Key。
    assert client.delete(
        f"/api/v1/api-keys/{key_id}?user_id={alice_id}", headers=bob_headers
    ).status_code == 404
    assert client.delete(f"/api/v1/api-keys/{key_id}", headers=alice_headers).status_code == 204


def test_agent_objects_are_scoped_to_owner(client):
    alice_id, alice_headers = _register_user(client, "agent_alice")
    _, bob_headers = _register_user(client, "agent_bob")

    upload = client.post(
        "/api/v1/logs/upload",
        headers=alice_headers,
        files={"file": ("kernel.log", b"kernel: [ 123.456789] usb 1-1: timeout\n", "text/plain")},
        data={"description": "owner isolation"},
    )
    assert upload.status_code == 200, upload.text
    log_id = upload.json()["id"]

    bob_run = client.post(f"/api/v1/agents/run/{log_id}", headers=bob_headers)
    assert bob_run.status_code == 200, bob_run.text
    bob_task_id = bob_run.json()["task_id"]
    bob_items = client.get("/api/v1/agents/tasks", headers=bob_headers).json()["items"]
    assert [task["task_id"] for task in bob_items] == [bob_task_id]

    alice_run = client.post(f"/api/v1/agents/run/{log_id}", headers=alice_headers)
    assert alice_run.status_code == 200, alice_run.text
    alice_task_id = alice_run.json()["task_id"]

    alice_items = client.get("/api/v1/agents/tasks", headers=alice_headers).json()["items"]
    assert [task["task_id"] for task in alice_items] == [alice_task_id]
    assert alice_items[0]["log_id"] == log_id
    # Bob 的列表仍只有自己的任务；直接按 id 取/删 Alice 的任务必须不可见。
    assert [
        task["task_id"]
        for task in client.get("/api/v1/agents/tasks", headers=bob_headers).json()["items"]
    ] == [bob_task_id]
    assert client.get(f"/api/v1/agents/tasks/{alice_task_id}", headers=bob_headers).status_code == 404
    assert client.delete(f"/api/v1/agents/tasks/{alice_task_id}", headers=bob_headers).status_code == 404

    # 管理侧仍可查看全量任务（含历史 owner_id 为空的任务）。
    admin_items = client.get("/api/v1/agents/tasks").json()["items"]
    assert {alice_task_id, bob_task_id} <= {task["task_id"] for task in admin_items}
    # 只删除自己的任务。
    assert client.delete(f"/api/v1/agents/tasks/{alice_task_id}", headers=alice_headers).status_code == 204
    assert client.get(f"/api/v1/agents/tasks/{alice_task_id}", headers=alice_headers).status_code == 404
    assert client.get(f"/api/v1/agents/tasks/{bob_task_id}", headers=bob_headers).status_code == 200
    assert alice_id > 0


def test_vector_reads_are_authenticated_and_writes_require_admin(client):
    _, user_headers = _register_user(client, "vector_user")
    assert client.get("/api/v1/vector/status", headers=user_headers).status_code == 200
    assert client.post(
        "/api/v1/vector/index", headers=user_headers, json={"doc_id": 1}
    ).status_code == 403
    assert client.delete("/api/v1/vector/index/1", headers=user_headers).status_code == 403
    assert client.post("/api/v1/vector/reindex-all", headers=user_headers).status_code == 403
    assert client.post(
        "/api/v1/vector/embed", headers=user_headers, json={"text": "spend guard"}
    ).status_code == 403


def test_function_calling_validates_messages_and_iteration_budget(client):
    _, user_headers = _register_user(client, "tool_user")
    too_many_messages = [
        {"role": "user", "content": "x"} for _ in range(21)
    ]
    assert client.post(
        "/api/v1/function-calling/chat",
        headers=user_headers,
        json={"messages": too_many_messages},
    ).status_code == 422
    assert client.post(
        "/api/v1/function-calling/chat",
        headers=user_headers,
        json={"messages": [{"role": "user", "content": "hi"}], "max_iterations": 11},
    ).status_code == 422
    assert client.post(
        "/api/v1/function-calling/chat",
        headers=user_headers,
        json={"messages": [], "max_iterations": 1},
    ).status_code == 422
