"""分析任务 API：按 token 用户隔离结果、重试、删除、幂等键与会话绑定。"""


def test_analysis_api_is_owner_scoped(client, engineer_headers, monkeypatch):
    from app.services.diagnostics.analysis_task_service import AnalysisTaskService

    monkeypatch.setattr(AnalysisTaskService, "_execute_async", lambda self, *a, **k: None)
    upload = client.post(
        "/api/v1/logs/upload",
        files={"file": ("owner.log", b"kernel panic\n", "text/plain")},
    )
    assert upload.status_code in (200, 201), upload.text
    log_id = upload.json()["id"]

    admin_session = client.post(
        "/api/v1/chat-sessions", json={"title": "admin-analysis"},
    ).json()["id"]
    owner = client.post(
        "/api/v1/analyses/async",
        params={
            "log_id": log_id,
            "request_id": "shared-req",
            "session_id": admin_session,
        },
    )
    assert owner.status_code == 200, owner.text
    owner_id = owner.json()["id"]

    # 同一幂等键属于另一位用户：必须新建自己的任务，而非复用对方任务。
    other = client.post(
        "/api/v1/analyses/async",
        params={"log_id": log_id, "request_id": "shared-req"},
        headers=engineer_headers,
    )
    assert other.status_code == 200, other.text
    other_id = other.json()["id"]
    assert other_id != owner_id

    for method, suffix in (
        ("get", ""),
        ("get", "/result"),
        ("post", "/retry"),
        ("delete", ""),
    ):
        denied = getattr(client, method)(
            f"/api/v1/analyses/{owner_id}{suffix}", headers=engineer_headers,
        )
        assert denied.status_code == 404, (method, suffix, denied.text)
    assert client.get(f"/api/v1/analyses/{owner_id}").status_code == 200
    listed = client.get("/api/v1/analyses", headers=engineer_headers).json()
    assert [item["id"] for item in listed["items"]] == [other_id]

    # 用别人的会话绑定自己的分析：404，且不得改绑对方的会话。
    forged = client.post(
        "/api/v1/analyses/async",
        params={"log_id": log_id, "request_id": "forged", "session_id": admin_session},
        headers=engineer_headers,
    )
    assert forged.status_code == 404, forged.text
    admin_detail = client.get(f"/api/v1/chat-sessions/{admin_session}").json()
    assert admin_detail["log_id"] == log_id
    own_session = client.post(
        "/api/v1/chat-sessions", json={"title": "engineer-analysis"},
        headers=engineer_headers,
    ).json()["id"]
    bound = client.post(
        "/api/v1/analyses/async",
        params={"log_id": log_id, "request_id": "own-session", "session_id": own_session},
        headers=engineer_headers,
    )
    assert bound.status_code == 200, bound.text
    assert client.get(
        f"/api/v1/chat-sessions/{own_session}", headers=engineer_headers,
    ).json()["log_id"] == log_id
