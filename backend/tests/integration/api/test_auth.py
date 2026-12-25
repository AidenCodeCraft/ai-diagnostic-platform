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
# 认证与向量接口边界（vector）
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
        ("post", "/api/v1/vector/search", {"query": "anything"}),
        ("get", "/api/v1/vector/status", None),
        ("post", "/api/v1/vector/reindex-all", None),
    ],
)
def test_chat_management_and_vector_routes_require_authentication(anon_client, method, path, payload):
    kwargs = {"json": payload} if payload is not None else {}
    resp = getattr(anon_client, method)(path, **kwargs)
    assert resp.status_code == 401, f"{method.upper()} {path}: {resp.status_code} {resp.text}"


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
