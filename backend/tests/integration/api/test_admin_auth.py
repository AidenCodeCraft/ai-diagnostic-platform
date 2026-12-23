"""后台接口鉴权、角色校验与 LLM 密钥脱敏。"""

from app.database import session as session_module
from app.models import User
from app.services.auth import AuthService


def _developer_headers(username: str):
    """直接落库并签发 developer token；管理员已不能授予/创建开发者账号。"""
    db = session_module.create_session()
    try:
        user = User(username=username, role="developer", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        token = AuthService(db)._create_token(user)
        return {"Authorization": f"Bearer {token}"}, user.id
    finally:
        db.close()


class TestAdminAuth:
    def test_admin_endpoints_require_auth(self, anon_client):
        assert anon_client.get("/api/v1/admin/stats").status_code == 401
        assert anon_client.get("/api/v1/users").status_code == 401
        assert anon_client.get("/api/v1/admin/config/llm").status_code == 401
        assert anon_client.put("/api/v1/admin/config/llm", json={"models": []}).status_code == 401

    def test_non_admin_forbidden(self, client, engineer_headers):
        assert client.get("/api/v1/admin/stats", headers=engineer_headers).status_code == 403
        assert client.get("/api/v1/users", headers=engineer_headers).status_code == 403
        assert client.get("/api/v1/admin/config/llm", headers=engineer_headers).status_code == 403

    def test_admin_allowed(self, client, admin_headers):
        assert client.get("/api/v1/admin/stats", headers=admin_headers).status_code == 200
        users = client.get("/api/v1/users", headers=admin_headers)
        assert users.status_code == 200
        assert users.json()["total"] >= 2

    def test_chat_bootstrap_configs_require_auth_but_not_admin(self, client, engineer_headers):
        """对话页初始化依赖这两个接口，普通登录用户必须可用。"""
        assert client.get(
            "/api/v1/admin/config/llm/models", headers=engineer_headers,
        ).status_code == 200
        assert client.get(
            "/api/v1/admin/config/system", headers=engineer_headers,
        ).status_code == 200

    def test_llm_providers_requires_admin(self, anon_client, client, engineer_headers, admin_headers):
        """供应商目录只给后台配置页用，普通用户不可读。"""
        assert anon_client.get("/api/v1/admin/config/llm/providers").status_code == 401
        assert client.get(
            "/api/v1/admin/config/llm/providers", headers=engineer_headers,
        ).status_code == 403
        assert client.get(
            "/api/v1/admin/config/llm/providers", headers=admin_headers,
        ).status_code == 200

    def test_llm_providers_payload_shape(self, client, admin_headers):
        """供应商条目必须带 value/label/base_url/models，供前端下拉直接消费。"""
        resp = client.get("/api/v1/admin/config/llm/providers", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        providers = resp.json()["providers"]
        assert providers, "供应商清单不能为空"

        by_value = {item["value"]: item for item in providers}
        assert "deepseek" in by_value
        deepseek = by_value["deepseek"]
        assert deepseek["label"] == "DeepSeek"
        assert deepseek["base_url"].startswith("https://api.deepseek.com")
        values = [m["value"] for m in deepseek["models"]]
        assert "deepseek-v4-flash" in values
        assert any(m.get("recommended") for m in deepseek["models"])

        for item in providers:
            assert item["value"] and item["label"] and item["base_url"]
            assert isinstance(item["models"], list) and item["models"]

    def test_llm_config_api_key_masked_and_preserved(self, client, admin_headers, tmp_path, monkeypatch):
        import app.api.admin as admin_module

        monkeypatch.setattr(admin_module, "CONFIG_FILE", str(tmp_path / "system_config.json"))

        secret = "sk-live-1234567890abcdef"
        put = client.put(
            "/api/v1/admin/config/llm",
            json={
                "models": [{
                    "name": "DeepSeek V4 Flash",
                    "provider": "deepseek",
                    "model": "deepseek-v4-flash",
                    "api_key": secret,
                }],
            },
            headers=admin_headers,
        )
        assert put.status_code == 200, put.text

        got = client.get("/api/v1/admin/config/llm", headers=admin_headers).json()
        masked = got["models"][0]["api_key"]
        assert masked != secret
        assert "****" in masked
        assert masked.endswith(secret[-4:])

        # 回传掩码再保存：不得把掩码写回配置文件
        client.put("/api/v1/admin/config/llm", json={"models": got["models"]}, headers=admin_headers)
        raw = admin_module._load_config()
        assert raw["llm"]["models"][0]["api_key"] == secret

    def test_delete_user_requires_developer(self, client, admin_headers):
        created = client.post(
            "/api/v1/users",
            json={
                "username": "victim_a",
                "password": "Str0ng!Passw0rd",
                "role": "user",
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert created.status_code == 201, created.text
        uid = created.json()["id"]

        # admin 无删除权限（仅 developer 可删）
        assert client.delete(f"/api/v1/users/{uid}", headers=admin_headers).status_code == 403

    def test_developer_can_delete_user(self, client, admin_headers):
        dev_headers, _ = _developer_headers("dev_a")

        victim = client.post(
            "/api/v1/users",
            json={
                "username": "victim_b",
                "password": "Str0ng!Passw0rd",
                "role": "user",
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert victim.status_code == 201, victim.text

        resp = client.delete(f"/api/v1/users/{victim.json()['id']}", headers=dev_headers)
        assert resp.status_code == 204

    def test_developer_delete_user_clears_references(self, client, admin_headers):
        """删除仍被日志/密钥引用的用户：先清理引用，不能 500。"""
        from datetime import datetime, timezone

        from app.database import session as session_module
        from app.models import ApiKey, ClientLogEntry

        victim = client.post(
            "/api/v1/users",
            json={
                "username": "victim_ref",
                "password": "Str0ng!Passw0rd",
                "role": "user",
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert victim.status_code == 201, victim.text
        victim_id = victim.json()["id"]

        # 用客户端同一引擎的 session 直接造引用数据
        db = session_module.SessionLocal()
        try:
            db.add(ApiKey(user_id=victim_id, name="k", key_hash="h", prefix="abcd1234"))
            db.add(
                ClientLogEntry(
                    id="log-ref-1",
                    timestamp=datetime.now(timezone.utc),
                    level=3,
                    category="user",
                    message="hi",
                    user_id=victim_id,
                )
            )
            db.commit()
        finally:
            db.close()

        dev_headers, _ = _developer_headers("dev_ref")

        resp = client.delete(f"/api/v1/users/{victim_id}", headers=dev_headers)
        assert resp.status_code == 204, resp.text

        db = session_module.SessionLocal()
        try:
            assert db.query(ApiKey).filter(ApiKey.user_id == victim_id).count() == 0
            entry = db.get(ClientLogEntry, "log-ref-1")
            assert entry is not None  # 日志本身保留
            assert entry.user_id is None
        finally:
            db.close()

    def test_developer_cannot_delete_self(self, client, admin_headers):
        dev_headers, dev_id = _developer_headers("dev_self")

        resp = client.delete(f"/api/v1/users/{dev_id}", headers=dev_headers)
        assert resp.status_code == 400

    def test_admin_cannot_create_or_promote_developer(self, client, admin_headers):
        """管理员不能创建开发者账号，也不能修改现有开发者或给自己提权。"""
        created = client.post(
            "/api/v1/users",
            json={
                "username": "forbidden_dev",
                "password": "Str0ng!Passw0rd",
                "role": "developer",
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert created.status_code == 403

        admin = client.get("/api/v1/users", params={"search": "admin"}, headers=admin_headers).json()
        admin_id = next(u["id"] for u in admin["items"] if u["username"] == "admin")
        promoted = client.put(
            f"/api/v1/users/{admin_id}", json={"role": "developer"}, headers=admin_headers,
        )
        assert promoted.status_code == 403

        _, dev_id = _developer_headers("protected_dev")
        takeover = client.put(
            f"/api/v1/users/{dev_id}",
            json={"password": "Str0ng!Passw0rd"},
            headers=admin_headers,
        )
        assert takeover.status_code == 403


def test_developer_cannot_change_own_role_or_deactivate_self(client):
    dev_headers, dev_id = _developer_headers("dev_self_guard")
    changed = client.put(
        f"/api/v1/users/{dev_id}", json={"role": "admin"}, headers=dev_headers,
    )
    assert changed.status_code == 400
    disabled = client.put(
        f"/api/v1/users/{dev_id}", json={"is_active": False}, headers=dev_headers,
    )
    assert disabled.status_code == 400
