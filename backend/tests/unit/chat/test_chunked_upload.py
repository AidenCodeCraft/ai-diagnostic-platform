"""分片上传与版本行证据抽取的回归测试。"""

from app.services.diagnostics.chunked_upload import ChunkedUploadService, ChunkedUploadError
from app.services.diagnostics.diagnosis_pipeline import DiagnosisPipeline


def _log_bytes() -> bytes:
    return (
        "[2026-11-26 11:05:08] [MASTER_Start 0259] pri: 2.6.11.2_L3C_10\n"
        "[2026-11-26 11:05:09] normal line without version\n"
    ).encode("utf-8")


def test_chunked_upload_roundtrip(client):
    data = _log_bytes()
    init = client.post(
        "/api/v1/logs/uploads/init",
        json={"filename": "chunk.log", "size": len(data), "description": "版本"},
    )
    assert init.status_code == 200, init.text
    payload = init.json()
    upload_id = payload["upload_id"]
    assert payload["total_chunks"] == 1

    put = client.put(
        f"/api/v1/logs/uploads/{upload_id}/chunks/0",
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert put.status_code == 200, put.text
    assert put.json()["received"] == [0]

    status = client.get(f"/api/v1/logs/uploads/{upload_id}")
    assert status.status_code == 200
    assert status.json()["received_count"] == 1

    done = client.post(f"/api/v1/logs/uploads/{upload_id}/complete")
    assert done.status_code == 200, done.text
    log_id = done.json()["id"]
    assert log_id > 0

    # 完成后分片目录应被清理
    assert client.get(f"/api/v1/logs/uploads/{upload_id}").status_code == 404


def test_chunked_upload_rejects_missing_chunks(client):
    data = _log_bytes()
    init = client.post(
        "/api/v1/logs/uploads/init",
        json={"filename": "missing.log", "size": len(data)},
    )
    upload_id = init.json()["upload_id"]
    resp = client.post(f"/api/v1/logs/uploads/{upload_id}/complete")
    assert resp.status_code == 400
    assert "分片不完整" in resp.json()["detail"]


def test_chunked_upload_init_requires_size(client):
    resp = client.post("/api/v1/logs/uploads/init", json={"filename": "x.log", "size": 0})
    assert resp.status_code == 400


def test_chunked_uploads_require_auth(anon_client):
    data = _log_bytes()
    upload_id = "a" * 32
    assert anon_client.post(
        "/api/v1/logs/uploads/init",
        json={"filename": "chunk.log", "size": len(data)},
    ).status_code == 401
    assert anon_client.put(
        f"/api/v1/logs/uploads/{upload_id}/chunks/0", content=data,
    ).status_code == 401
    assert anon_client.get(f"/api/v1/logs/uploads/{upload_id}").status_code == 401
    assert anon_client.post(f"/api/v1/logs/uploads/{upload_id}/complete").status_code == 401
    assert anon_client.get("/api/v1/logs/by-request/rid-any").status_code == 401
    assert anon_client.post(
        "/api/v1/logs/upload",
        files={"file": ("a.log", data, "text/plain")},
    ).status_code == 401


def test_chunked_upload_owner_cannot_be_spoofed_or_resumed(
    client, engineer_headers, db_session,
):
    from app.models import Log

    data = _log_bytes()
    admin_init = client.post(
        "/api/v1/logs/uploads/init",
        json={
            "filename": "admin.log", "size": len(data),
            "fingerprint": "same-fp", "request_id": "admin-rid",
        },
    )
    assert admin_init.status_code == 200, admin_init.text
    admin_upload = admin_init.json()["upload_id"]

    # 同一指纹也不能让另一用户接管或探测管理员的上传任务；
    # 即使请求体伪造 upload_user_id，归属也只认登录身份。
    engineer_init = client.post(
        "/api/v1/logs/uploads/init",
        headers=engineer_headers,
        json={
            "filename": "mine.log", "size": len(data), "upload_user_id": 1,
            "fingerprint": "same-fp", "request_id": "admin-rid",
        },
    )
    assert engineer_init.status_code == 200, engineer_init.text
    engineer_upload = engineer_init.json()["upload_id"]
    assert engineer_upload != admin_upload

    put_headers = {"Content-Type": "application/octet-stream"}
    assert client.put(
        f"/api/v1/logs/uploads/{admin_upload}/chunks/0",
        headers={**put_headers, **engineer_headers}, content=data,
    ).status_code == 404
    assert client.get(
        f"/api/v1/logs/uploads/{admin_upload}", headers=engineer_headers,
    ).status_code == 404
    assert client.post(
        f"/api/v1/logs/uploads/{admin_upload}/complete", headers=engineer_headers,
    ).status_code == 404

    # 本人同一请求仍可断点续传并完成；所有权不被客户端字段覆盖。
    resumed = client.post(
        "/api/v1/logs/uploads/init",
        json={
            "filename": "admin.log", "size": len(data),
            "fingerprint": "same-fp", "request_id": "admin-rid",
        },
    )
    assert resumed.json()["upload_id"] == admin_upload
    assert client.put(
        f"/api/v1/logs/uploads/{admin_upload}/chunks/0",
        headers=put_headers, content=data,
    ).status_code == 200
    done_admin = client.post(f"/api/v1/logs/uploads/{admin_upload}/complete")
    assert done_admin.status_code == 200, done_admin.text
    admin_log = db_session.get(Log, done_admin.json()["id"])
    assert admin_log.upload_user_id == 1
    assert client.get("/api/v1/logs/by-request/admin-rid").status_code == 200
    assert client.get(
        "/api/v1/logs/by-request/admin-rid", headers=engineer_headers,
    ).status_code == 404

    assert client.put(
        f"/api/v1/logs/uploads/{engineer_upload}/chunks/0",
        headers={**put_headers, **engineer_headers}, content=data,
    ).status_code == 200
    done_engineer = client.post(
        f"/api/v1/logs/uploads/{engineer_upload}/complete", headers=engineer_headers,
    )
    assert done_engineer.status_code == 200, done_engineer.text
    assert done_engineer.json()["id"] != done_admin.json()["id"]
    engineer_log = db_session.get(Log, done_engineer.json()["id"])
    assert engineer_log.upload_user_id != 1
    engineer_found = client.get(
        "/api/v1/logs/by-request/admin-rid", headers=engineer_headers,
    )
    assert engineer_found.status_code == 200
    assert engineer_found.json()["id"] == done_engineer.json()["id"]


def test_append_version_lines_keeps_master_start():
    pipeline = object.__new__(DiagnosisPipeline)
    lines = [
        "[2026-11-26 11:05:08] [MASTER_Start 0259] pri: 2.6.11.2_L3C_10",
        "[2026-11-26 11:05:09] heartbeat ok",
    ]
    out = pipeline._append_version_lines(
        "## 分析\n旧内容", lines, "这个日志中程序版本是多少？",
    )
    assert "## 版本相关日志行" in out
    assert "2.6.11.2_L3C_10" in out


def test_append_version_lines_skipped_without_version_question():
    pipeline = object.__new__(DiagnosisPipeline)
    out = pipeline._append_version_lines(
        "base", ["[MASTER_Start 0259] pri: 2.6.11.2"], "为什么设备离线？",
    )
    assert out == "base"


def test_upload_request_id_is_idempotent(client, db_session):
    """同一 request_id 重复上传只产生一条日志（刷新重试不会留孤儿 log）。"""
    from app.models import Log

    data = _log_bytes()
    first = client.post(
        "/api/v1/logs/upload",
        files={"file": ("a.log", data, "text/plain")},
        data={"request_id": "rid-idem-1", "description": "版本"},
    )
    second = client.post(
        "/api/v1/logs/upload",
        files={"file": ("a.log", data, "text/plain")},
        data={"request_id": "rid-idem-1", "description": "版本"},
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["id"] == second.json()["id"]

    rows = db_session.query(Log).filter(Log.request_id == "rid-idem-1").all()
    assert len(rows) == 1

    found = client.get("/api/v1/logs/by-request/rid-idem-1")
    assert found.status_code == 200
    assert found.json()["id"] == first.json()["id"]
    assert client.get("/api/v1/logs/by-request/not-exist").status_code == 404


def test_chunked_upload_keeps_request_id(client):
    """分片上传完成时把 init 的 request_id 落到日志行，刷新可按 request_id 找回。"""
    data = _log_bytes()
    init = client.post(
        "/api/v1/logs/uploads/init",
        json={"filename": "chunk-rid.log", "size": len(data), "request_id": "rid-chunk-1"},
    )
    assert init.status_code == 200, init.text
    upload_id = init.json()["upload_id"]
    assert client.put(
        f"/api/v1/logs/uploads/{upload_id}/chunks/0",
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    ).status_code == 200
    done = client.post(f"/api/v1/logs/uploads/{upload_id}/complete")
    assert done.status_code == 200, done.text

    found = client.get("/api/v1/logs/by-request/rid-chunk-1")
    assert found.status_code == 200
    assert found.json()["id"] == done.json()["id"]


def test_message_persists_upload_request_id(client):
    session = client.post("/api/v1/chat-sessions", json={"title": "upload-resume"})
    assert session.status_code == 201, session.text
    session_id = session.json()["id"]

    created = client.post(
        f"/api/v1/chat-sessions/{session_id}/messages",
        json={
            "role": "assistant", "content": "", "status": "pending",
            "request_id": "rid-msg-1",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["request_id"] == "rid-msg-1"

    listed = client.get(f"/api/v1/chat-sessions/{session_id}/messages")
    assert listed.status_code == 200
    assert listed.json()[-1]["request_id"] == "rid-msg-1"
