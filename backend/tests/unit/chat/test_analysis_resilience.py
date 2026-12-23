"""分析韧性改造的回归测试：消息状态、幂等建任务、刷新恢复接口。"""

from app.models import Analysis, ChatSession, Log


def _new_session(client) -> int:
    resp = client.post("/api/v1/chat-sessions", json={"title": "resilience"})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def test_message_status_and_error_persist(client):
    sid = _new_session(client)
    created = client.post(
        f"/api/v1/chat-sessions/{sid}/messages",
        json={
            "role": "assistant",
            "content": "",
            "status": "failed",
            "error_message": "分析任务创建失败",
            "log_id": 42,
        },
    )
    assert created.status_code in (200, 201), created.text
    body = created.json()
    assert body["status"] == "failed"
    assert body["error_message"] == "分析任务创建失败"
    assert body["log_id"] == 42

    messages = client.get(f"/api/v1/chat-sessions/{sid}/messages").json()
    assert messages[-1]["status"] == "failed"
    assert messages[-1]["log_id"] == 42

    updated = client.put(
        f"/api/v1/chat-sessions/{sid}/messages/{body['id']}",
        json={"status": "ok", "error_message": None, "content": "done"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "ok"
    assert updated.json()["error_message"] is None


def test_session_analysis_endpoint_empty(client):
    sid = _new_session(client)
    resp = client.get(f"/api/v1/chat-sessions/{sid}/analysis")
    assert resp.status_code == 200
    assert resp.json() == {"analysis": None}


def test_run_analysis_async_is_idempotent_by_request_id(db_session, monkeypatch):
    from app.services.diagnostics.analysis_task_service import AnalysisTaskService

    # 不真正跑分析线程
    monkeypatch.setattr(AnalysisTaskService, "_execute_async", lambda self, *a, **k: None)

    log = Log(filename="idem.log", file_path="/tmp/idem.log", size=10, status="uploaded")
    db_session.add(log)
    db_session.commit()

    service = AnalysisTaskService(db_session)
    first = service.run_analysis_async(log.id, model="mock", request_id="req-idem-1")
    second = service.run_analysis_async(log.id, model="mock", request_id="req-idem-1")
    assert first["id"] == second["id"]

    row = db_session.query(Analysis).filter(Analysis.id == first["id"]).first()
    assert row is not None and row.request_id == "req-idem-1"


def test_run_analysis_async_binds_session_log(db_session, monkeypatch):
    from app.services.diagnostics.analysis_task_service import AnalysisTaskService

    monkeypatch.setattr(AnalysisTaskService, "_execute_async", lambda self, *a, **k: None)

    log = Log(filename="bind.log", file_path="/tmp/bind.log", size=10, status="uploaded")
    session = ChatSession(title="bind")
    db_session.add_all([log, session])
    db_session.commit()

    service = AnalysisTaskService(db_session)
    result = service.run_analysis_async(
        log.id, model="mock", request_id="req-bind-1", session_id=session.id,
    )
    db_session.refresh(session)
    assert result["log_id"] == log.id
    assert session.log_id == log.id


def test_analysis_owner_scopes_tasks_idempotency_and_sessions(db_session, monkeypatch):
    from app.models import User
    from app.services.diagnostics.analysis_task_service import AnalysisTaskService

    monkeypatch.setattr(AnalysisTaskService, "_execute_async", lambda self, *a, **k: None)
    alice = User(username="alice-scope", password_hash="x", role="engineer")
    bob = User(username="bob-scope", password_hash="x", role="engineer")
    log = Log(filename="scope.log", file_path="/tmp/scope.log", size=10, status="uploaded")
    db_session.add_all([alice, bob, log])
    db_session.commit()
    alice_session = ChatSession(title="alice", user_id=alice.id)
    bob_session = ChatSession(title="bob", user_id=bob.id)
    db_session.add_all([alice_session, bob_session])
    db_session.commit()

    service = AnalysisTaskService(db_session)
    first = service.run_analysis_async(
        log.id, request_id="shared-request", session_id=alice_session.id,
        user_id=alice.id,
    )
    second = service.run_analysis_async(
        log.id, request_id="shared-request", session_id=bob_session.id,
        user_id=bob.id,
    )
    assert first["id"] != second["id"]
    assert db_session.get(Analysis, first["id"]).owner_id == alice.id
    assert db_session.get(Analysis, second["id"]).owner_id == bob.id
    db_session.refresh(alice_session)
    assert alice_session.log_id == log.id

    assert [item.id for item in service.list_analyses(user_id=bob.id)["items"]] == [second["id"]]
    for call in (
        lambda: service.get_analysis(first["id"], user_id=bob.id),
        lambda: service.get_result(first["id"], user_id=bob.id),
        lambda: service.retry_analysis(first["id"], user_id=bob.id),
        lambda: service.delete_analysis(first["id"], user_id=bob.id),
    ):
        try:
            call()
        except ValueError as exc:
            assert str(exc) in ("analysis not found", "只有失败或已完成的任务可以重试") or "not found" in str(exc)
        else:
            raise AssertionError("cross-owner analysis operation unexpectedly succeeded")

    # 伪造他人 session_id 应在创建任务前拒绝，且不能改绑对方会话。
    try:
        service.run_analysis_async(
            log.id, request_id="forged-session", session_id=alice_session.id,
            user_id=bob.id,
        )
    except ValueError as exc:
        assert str(exc) == "session not found"
    else:
        raise AssertionError("cross-owner session binding unexpectedly succeeded")
    db_session.expire_all()
    assert db_session.get(ChatSession, alice_session.id).log_id == log.id
    assert db_session.query(Analysis).filter(Analysis.request_id == "forged-session").count() == 0
    assert service.delete_analysis(second["id"], user_id=bob.id) is None
