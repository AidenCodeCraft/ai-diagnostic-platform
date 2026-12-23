"""角色限制：知识库读接口、客户端日志上报与限流。"""

CLIENT_LOG_PAYLOAD = {
    "entries": [{
        "id": "test-log-1",
        "timestamp": "2026-11-18T00:00:00Z",
        "level": 4,
        "category": "api",
        "message": "role restriction test",
    }],
}


class TestKnowledgeReadRole:
    """知识库读权限：所有登录用户可读（对话里要能点开引用来源、看原文）。

    写权限（新建/上传/编辑/删除/模板）仍限管理员，覆盖在
    test_knowledge_read_permissions.py::test_user_cannot_write。
    """

    def test_engineer_can_read(self, client, engineer_headers):
        assert client.get("/api/v1/knowledge", headers=engineer_headers).status_code == 200
        assert client.get("/api/v1/knowledge/tree", headers=engineer_headers).status_code == 200
        assert client.get("/api/v1/knowledge/search", params={"q": "x"}, headers=engineer_headers).status_code == 200

    def test_engineer_cannot_write(self, client, engineer_headers):
        assert client.post(
            "/api/v1/knowledge", json={"title": "x", "content": "y"}, headers=engineer_headers,
        ).status_code == 403
        assert client.put(
            "/api/v1/knowledge/1", json={"title": "z"}, headers=engineer_headers,
        ).status_code == 403

    def test_admin_allowed(self, client, admin_headers):
        assert client.get("/api/v1/knowledge", headers=admin_headers).status_code == 200
        assert client.get("/api/v1/knowledge/tree", headers=admin_headers).status_code == 200

    def test_anonymous_forbidden(self, anon_client):
        assert anon_client.get("/api/v1/knowledge").status_code == 401

    def test_image_endpoint_stays_public_for_img_tags(self, anon_client):
        # 图片由 <img src> 加载，无法携带 Authorization，必须保持开放
        assert anon_client.get("/api/v1/knowledge/images/999999").status_code != 401


class TestClientLogsRole:
    def test_anonymous_requires_login(self, anon_client):
        assert anon_client.post("/api/v1/client-logs/batch", json=CLIENT_LOG_PAYLOAD).status_code == 401

    def test_engineer_can_ingest_own_client_logs(self, client, engineer_headers):
        assert client.post(
            "/api/v1/client-logs/batch", json=CLIENT_LOG_PAYLOAD, headers=engineer_headers,
        ).status_code == 201

    def test_admin_can_ingest(self, client, admin_headers):
        payload = {"entries": [{**CLIENT_LOG_PAYLOAD["entries"][0], "id": "test-log-admin"}]}
        assert client.post(
            "/api/v1/client-logs/batch", json=payload, headers=admin_headers,
        ).status_code == 201

    def test_client_logs_are_rate_limited_per_user(self, client, engineer_headers, monkeypatch):
        from app.api.system import client_logs
        from app.core.config import settings

        monkeypatch.setattr(settings, "CLIENT_LOG_RATE_LIMIT_PER_MIN", 1)
        client_logs._RATE_BUCKETS.clear()
        payload = {"entries": [{**CLIENT_LOG_PAYLOAD["entries"][0], "id": "test-log-rate-1"}]}
        assert client.post(
            "/api/v1/client-logs/batch", json=payload, headers=engineer_headers,
        ).status_code == 201
        payload["entries"][0]["id"] = "test-log-rate-2"
        limited = client.post("/api/v1/client-logs/batch", json=payload, headers=engineer_headers)
        assert limited.status_code == 429
        assert limited.headers.get("Retry-After")


class TestChatSessionOrdering:
    def test_new_message_moves_session_to_top(self, client, admin_headers):
        first = client.post(
            "/api/v1/chat-sessions", json={"title": "older"}, headers=admin_headers,
        ).json()
        second = client.post(
            "/api/v1/chat-sessions", json={"title": "newer"}, headers=admin_headers,
        ).json()
        assert second["id"] != first["id"]

        # 给较早的会话发消息后，它应排到最前
        resp = client.post(
            f"/api/v1/chat-sessions/{first['id']}/messages",
            json={"role": "user", "content": "hi"},
            headers=admin_headers,
        )
        assert resp.status_code == 201

        items = client.get("/api/v1/chat-sessions", headers=admin_headers).json()["items"]
        assert items[0]["id"] == first["id"]
