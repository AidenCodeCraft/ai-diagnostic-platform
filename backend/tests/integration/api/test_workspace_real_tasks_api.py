"""任务中心真实任务契约：后端字段推导、链接、阶段映射、已读隔离与输入校验。"""

from datetime import datetime, timedelta, timezone

WS = "/api/v1/workspace"
STRONG_PW = "Str0ngPass!234"


def _db():
    from app.database import session as sm

    return sm.SessionLocal()


def _register(client, username):
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": STRONG_PW},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return data["user"]["id"], {"Authorization": f"Bearer {data['access_token']}"}


def _create_log(user_id, filename="device.log", status="uploaded"):
    from app.models.diagnostics.log import Log

    db = _db()
    try:
        log = Log(
            filename=filename,
            file_path=f"logs/{filename or 'device.log'}",
            size=1024,
            status=status,
            upload_user_id=user_id,
        )
        db.add(log)
        db.commit()
        db.refresh(log)
        return log.id
    finally:
        db.close()


def _create_analysis(
    user_id,
    *,
    log_id=None,
    status="completed",
    query="诊断问题",
    summary=None,
    error_message=None,
    run_token=None,
    filename="device.log",
    **overrides,
):
    from app.models.diagnostics.analysis import Analysis

    db = _db()
    try:
        if log_id is None:
            log_id = _create_log(user_id, filename=filename)
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)
        values = dict(
            log_id=log_id,
            owner_id=user_id,
            status=status,
            model="mock",
            user_query=query,
            summary=summary,
            error_message=error_message,
            run_token=run_token,
            created_at=stamp,
            updated_at=stamp,
        )
        values.update(overrides)
        analysis = Analysis(**values)
        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        return analysis.id
    finally:
        db.close()


def _create_session(user_id, log_id=None, *, is_deleted=False, title="测试会话"):
    from app.models.chat.chat_session import ChatSession

    db = _db()
    try:
        session = ChatSession(
            user_id=user_id,
            log_id=log_id,
            title=title,
            is_deleted=is_deleted,
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        return session.id
    finally:
        db.close()


def _create_message(session_id, analysis_id=None, *, role="assistant", content="回答"):
    from app.models.chat.chat_session import ChatMessage

    db = _db()
    try:
        message = ChatMessage(
            session_id=session_id,
            analysis_id=analysis_id,
            role=role,
            content=content,
            status="ok",
        )
        db.add(message)
        db.commit()
        db.refresh(message)
        return message.id
    finally:
        db.close()


def _read_receipts():
    from app.models.chat.user_workspace import TaskReadReceipt

    db = _db()
    try:
        return [(int(r.user_id), int(r.analysis_id)) for r in db.query(TaskReadReceipt).all()]
    finally:
        db.close()


def _count_analyses(owner_id):
    from app.models.diagnostics.analysis import Analysis

    db = _db()
    try:
        return db.query(Analysis).filter(Analysis.owner_id == owner_id).count()
    finally:
        db.close()


def _grant_receipt(user_id, analysis_id):
    """直接写入已读回执（用于模拟 API 正常路径之外遗留的跨用户回执）。"""
    from app.models.chat.user_workspace import TaskReadReceipt

    db = _db()
    try:
        db.add(TaskReadReceipt(user_id=user_id, analysis_id=analysis_id))
        db.commit()
    finally:
        db.close()


def test_task_title_normalization_fallback_and_clipping(client):
    user_id, headers = _register(client, "ws_real_title")

    normalized_id = _create_analysis(
        user_id, status="pending", query="  多行\n\t问题   USB   掉盘  ",
    )
    long_query = "诊断：" + "异常" * 150
    clipped_id = _create_analysis(user_id, status="pending", query=long_query)
    filename_id = _create_analysis(user_id, status="pending", query="", filename="设备A-电源故障.log")
    fallback_id = _create_analysis(user_id, status="pending", query="   ", filename="   ")

    def title_of(task_id):
        resp = client.get(f"{WS}/tasks/{task_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        return resp.json()["title"]

    assert title_of(normalized_id) == "多行 问题 USB 掉盘"
    clipped = title_of(clipped_id)
    assert len(clipped) == 200
    assert clipped == long_query[:199].rstrip() + "…"
    assert title_of(filename_id) == "设备A-电源故障.log"
    assert title_of(fallback_id) == f"日志分析 #{fallback_id}"

    listed = client.get(f"{WS}/tasks?page=1&page_size=10", headers=headers).json()
    assert {item["id"]: item["title"] for item in listed["items"]} == {
        normalized_id: "多行 问题 USB 掉盘",
        clipped_id: clipped,
        filename_id: "设备A-电源故障.log",
        fallback_id: f"日志分析 #{fallback_id}",
    }


def test_task_links_from_own_message_or_log_session(client):
    user_id, headers = _register(client, "ws_real_links")
    other_id, other_headers = _register(client, "ws_real_links_other")

    # A1：优先取本人在未删除会话中最早引用该 analysis 的消息；他人/软删会话忽略。
    log_a = _create_log(user_id, filename="link-a.log")
    a1 = _create_analysis(user_id, log_id=log_a, status="running", query="A1")
    other_sess_a = _create_session(other_id, log_id=log_a)
    _create_message(other_sess_a, a1)
    deleted_sess_a = _create_session(user_id, log_id=log_a, is_deleted=True)
    _create_message(deleted_sess_a, a1)
    s1 = _create_session(user_id, log_id=log_a)
    m1 = _create_message(s1, a1)
    _create_message(s1, a1)
    _create_session(user_id, log_id=log_a)  # 更新的会话不应覆盖消息链接

    # A2：没有消息引用时回退到同一 log 的本人最新未删除会话，message_id 为空。
    log_b = _create_log(user_id, filename="link-b.log")
    a2 = _create_analysis(user_id, log_id=log_b, status="pending", query="A2")
    _create_session(user_id, log_id=log_b)
    s4 = _create_session(user_id, log_id=log_b)
    _create_session(other_id, log_id=log_b)  # 他人更新的会话不得被选中
    _create_session(user_id, log_id=log_b, is_deleted=True)

    # A3：没有任何关联会话。
    a3 = _create_analysis(user_id, status="pending", query="A3")

    # A4：消息链接只存在于软删会话 → 忽略并回退到同 log 的活跃会话。
    log_d = _create_log(user_id, filename="link-d.log")
    a4 = _create_analysis(user_id, log_id=log_d, status="running", query="A4")
    active_d = _create_session(user_id, log_id=log_d)
    deleted_d = _create_session(user_id, log_id=log_d, is_deleted=True)
    _create_message(deleted_d, a4)

    # A5：仅他人会话持有同 log 的会话 → 不泄露给本人。
    log_e = _create_log(user_id, filename="link-e.log")
    a5 = _create_analysis(user_id, log_id=log_e, status="pending", query="A5")
    _create_session(other_id, log_id=log_e)

    expected = {
        a1: (s1, m1),
        a2: (s4, None),
        a3: (None, None),
        a4: (active_d, None),
        a5: (None, None),
    }
    for task_id, (session_id, message_id) in expected.items():
        resp = client.get(f"{WS}/tasks/{task_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        item = resp.json()
        assert (item["session_id"], item["message_id"]) == (session_id, message_id), task_id

    listed = client.get(f"{WS}/tasks?page=1&page_size=20", headers=headers).json()
    assert {item["id"]: (item["session_id"], item["message_id"]) for item in listed["items"]} == expected
    # 列表与详情字段完全一致
    detail = client.get(f"{WS}/tasks/{a1}", headers=headers).json()
    listed_a1 = next(item for item in listed["items"] if item["id"] == a1)
    assert detail == listed_a1

    # 他人自己的列表看不到这些任务，只有其本人真实任务的链接。
    own_other_log = _create_log(other_id, filename="other.log")
    other_task = _create_analysis(other_id, log_id=own_other_log, status="pending", query="他人任务")
    other_session = _create_session(other_id, log_id=own_other_log)
    other_list = client.get(f"{WS}/tasks", headers=other_headers).json()
    assert [item["id"] for item in other_list["items"]] == [other_task]
    assert other_list["items"][0]["session_id"] == other_session
    assert other_list["items"][0]["message_id"] is None
    assert other_list["active_count"] == 1
    assert other_list["total"] == 1 and other_list["unread_count"] == 1


def test_task_status_progress_stage_and_summary_mapping(client):
    user_id, headers = _register(client, "ws_real_stages")
    stamp = "2026-01-01T00:00:01+00:00"

    progress_text = "④ 用知识库剧本校验日志证据…"
    running_progress = _create_analysis(
        user_id, status="running", summary=f"[进度] {progress_text}", query="运行-有进度",
    )
    running_plain = _create_analysis(
        user_id, status="running", summary="普通摘要不是进度", query="运行-普通摘要",
    )
    running_empty_prefix = _create_analysis(
        user_id, status="running", summary="[进度]    ", query="运行-空进度",
    )
    running_bare_prefix = _create_analysis(
        user_id, status="running", summary="[进度]", query="运行-仅前缀",
    )
    long_progress = "阶段" * 80
    running_long = _create_analysis(
        user_id, status="running", summary=f"[进度] {long_progress}", query="运行-超长进度",
    )
    pending = _create_analysis(
        user_id, status="pending", summary="[进度] 不应显示的伪进度", query="排队",
    )
    failed = _create_analysis(
        user_id, status="failed", summary="失败摘要不外露", error_message="诊断超时", query="失败",
    )
    cancelled = _create_analysis(
        user_id, status="cancelled", summary="取消摘要不外露", error_message="用户已取消", query="取消",
    )
    completed = _create_analysis(
        user_id, status="completed", summary=" 根因：\n  电源模块老化  ", query="完成",
    )
    completed_long = _create_analysis(
        user_id, status="completed", summary="根" * 350, query="完成-长摘要",
    )
    completed_empty = _create_analysis(
        user_id, status="completed", summary="", query="完成-空摘要",
    )

    def view(task_id):
        resp = client.get(f"{WS}/tasks/{task_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        return resp.json()

    def base_asserts(item):
        assert item["id"] == item["analysis_id"]
        assert item["kind"] == "analysis"
        assert item["log_id"] is not None
        assert item["created_at"] == stamp
        assert item["updated_at"] == stamp

    v = view(running_progress)
    base_asserts(v)
    assert v["status"] == "running" and v["progress"] is None
    assert v["stage"] == progress_text
    assert v["result_summary"] is None and v["completed_at"] is None
    assert v["error_message"] is None and v["is_read"] is False

    for task_id in (running_plain, running_empty_prefix, running_bare_prefix):
        v = view(task_id)
        assert v["status"] == "running"
        assert v["progress"] is None
        assert v["stage"] == "分析中"
        assert v["result_summary"] is None and v["completed_at"] is None

    v = view(running_long)
    assert v["stage"] == long_progress[:99].rstrip() + "…"
    assert len(v["stage"]) == 100

    v = view(pending)
    base_asserts(v)
    assert v["status"] == "queued" and v["progress"] == 0
    assert v["stage"] == "排队中"
    assert v["result_summary"] is None and v["completed_at"] is None

    v = view(failed)
    base_asserts(v)
    assert v["status"] == "failed" and v["progress"] is None
    assert v["stage"] == "失败"
    assert v["error_message"] == "诊断超时"
    assert v["result_summary"] is None and v["completed_at"] is None

    v = view(cancelled)
    base_asserts(v)
    assert v["status"] == "cancelled" and v["progress"] is None
    assert v["stage"] == "已取消"
    assert v["error_message"] == "用户已取消"
    assert v["result_summary"] is None and v["completed_at"] is None

    v = view(completed)
    base_asserts(v)
    assert v["status"] == "completed" and v["progress"] == 100
    assert v["stage"] == "已完成"
    assert v["result_summary"] == "根因： 电源模块老化"
    assert v["completed_at"] == stamp
    assert v["error_message"] is None

    v = view(completed_long)
    assert v["result_summary"] == "根" * 299 + "…"
    assert len(v["result_summary"]) == 300

    v = view(completed_empty)
    assert v["result_summary"] is None and v["completed_at"] == stamp

    # 筛选与角标：running 5 条、pending 1 条 → active_count 6；全部 11 条均未读。
    only_running = client.get(f"{WS}/tasks?status=running", headers=headers).json()
    assert only_running["total"] == 5
    assert {item["id"] for item in only_running["items"]} == {
        running_progress,
        running_plain,
        running_empty_prefix,
        running_bare_prefix,
        running_long,
    }
    assert all(item["status"] == "running" for item in only_running["items"])
    assert only_running["active_count"] == 6
    assert only_running["unread_count"] == 11

    only_queued = client.get(f"{WS}/tasks?status=queued", headers=headers).json()
    assert [item["id"] for item in only_queued["items"]] == [pending]
    assert only_queued["active_count"] == 6 and only_queued["unread_count"] == 11

    only_completed = client.get(f"{WS}/tasks?status=completed&page=1&page_size=2", headers=headers).json()
    assert only_completed["total"] == 3
    assert only_completed["active_count"] == 6
    assert only_completed["unread_count"] == 11
    assert only_completed["has_more"] is True

    unread_false = client.get(f"{WS}/tasks?unread=false", headers=headers).json()
    assert unread_false["items"] == []
    assert unread_false["total"] == 0
    assert unread_false["active_count"] == 6 and unread_false["unread_count"] == 11


def test_anonymous_analyses_and_read_receipts_are_owner_isolated(client):
    u1, h1 = _register(client, "ws_real_iso_one")
    u2, h2 = _register(client, "ws_real_iso_two")

    # owner_id 为空的匿名 /analysis 记录不属于任何登录用户，不能泄漏也不能计入角标。
    anonymous = _create_analysis(u1, owner_id=None, status="pending", query="匿名任务")
    for headers in (h1, h2):
        listing = client.get(f"{WS}/tasks", headers=headers)
        assert listing.status_code == 200, listing.text
        assert listing.json() == {"items": [], "total": 0, "unread_count": 0, "active_count": 0}
        assert client.get(f"{WS}/tasks/{anonymous}", headers=headers).status_code == 404
        assert client.patch(f"{WS}/tasks/{anonymous}", json={"is_read": True}, headers=headers).status_code == 404
        assert client.post(f"{WS}/tasks/{anonymous}/retry", headers=headers).status_code == 404
        assert client.post(f"{WS}/tasks/{anonymous}/cancel", headers=headers).status_code == 404
        assert client.delete(f"{WS}/tasks/{anonymous}", headers=headers).status_code == 404

    t1_done = _create_analysis(u1, status="completed", summary="u1 完成")
    t1_active = _create_analysis(u1, status="pending", query="u1 排队")
    t2_done = _create_analysis(u2, status="completed", summary="u2 完成")
    t2_active = _create_analysis(u2, status="running", query="u2 运行")

    # 跨用户访问 / 写入一律 404，且不产生回执、不改变任何字段。
    for method, path, kwargs in (
        ("get", f"{WS}/tasks/{t1_done}", {}),
        ("patch", f"{WS}/tasks/{t1_done}", {"json": {"is_read": True}}),
        ("post", f"{WS}/tasks/{t1_done}/retry", {}),
        ("post", f"{WS}/tasks/{t1_active}/cancel", {}),
        ("delete", f"{WS}/tasks/{t1_done}", {}),
    ):
        resp = getattr(client, method)(path, headers=h2, **kwargs)
        assert resp.status_code == 404, (method, path, resp.status_code, resp.text)

    one = client.get(f"{WS}/tasks", headers=h1).json()
    assert {item["id"] for item in one["items"]} == {t1_done, t1_active}
    assert one["total"] == 2 and one["unread_count"] == 2 and one["active_count"] == 1
    two = client.get(f"{WS}/tasks", headers=h2).json()
    assert {item["id"] for item in two["items"]} == {t2_done, t2_active}
    assert two["total"] == 2 and two["unread_count"] == 2 and two["active_count"] == 1
    assert _read_receipts() == []

    # u2 标记自己的已完成任务已读，只影响 u2；u1 的角标与任务 is_read 不受影响。
    marked = client.patch(f"{WS}/tasks/{t2_done}", json={"is_read": True}, headers=h2)
    assert marked.status_code == 200, marked.text
    assert marked.json()["is_read"] is True
    assert _read_receipts() == [(u2, t2_done)]
    two = client.get(f"{WS}/tasks", headers=h2).json()
    assert two["unread_count"] == 1 and two["active_count"] == 1
    assert two["total"] == 2
    assert client.get(f"{WS}/tasks?unread=true", headers=h2).json()["total"] == 1
    assert [item["id"] for item in client.get(f"{WS}/tasks?unread=false", headers=h2).json()["items"]] == [t2_done]
    one = client.get(f"{WS}/tasks", headers=h1).json()
    assert one["unread_count"] == 2 and one["active_count"] == 1
    assert all(item["is_read"] is False for item in one["items"])

    # u1 标记自己的已完成任务已读；重复标记幂等；仍只有两条回执。
    assert client.patch(f"{WS}/tasks/{t1_done}", json={"is_read": True}, headers=h1).status_code == 200
    assert client.patch(f"{WS}/tasks/{t1_done}", json={"is_read": True}, headers=h1).status_code == 200
    assert sorted(_read_receipts()) == sorted([(u1, t1_done), (u2, t2_done)])
    one = client.get(f"{WS}/tasks", headers=h1).json()
    assert one["unread_count"] == 1 and one["active_count"] == 1
    assert client.get(f"{WS}/tasks/{t1_done}", headers=h1).json()["is_read"] is True
    assert client.get(f"{WS}/tasks/{t2_done}", headers=h1).status_code == 404

    # 取消 u2 自己唯一的活跃任务后 active_count 归零；u1 仍为 1。
    cancelled = client.post(f"{WS}/tasks/{t2_active}/cancel", headers=h2)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled" and cancelled.json()["is_read"] is False
    two = client.get(f"{WS}/tasks", headers=h2).json()
    assert two["active_count"] == 0 and two["unread_count"] == 1  # 已读的 t2_done + 未读的已取消 t2_active
    one = client.get(f"{WS}/tasks", headers=h1).json()
    assert one["active_count"] == 1 and one["unread_count"] == 1


def test_task_input_validation_and_removed_create_endpoint(client):
    user_id, headers = _register(client, "ws_real_invalid")
    task_id = _create_analysis(user_id, status="completed", summary="原始摘要", query="原始问题")
    before = client.get(f"{WS}/tasks/{task_id}", headers=headers).json()

    # 不存在的任务统一 404
    missing = 987654321
    assert client.get(f"{WS}/tasks/{missing}", headers=headers).status_code == 404
    assert client.patch(f"{WS}/tasks/{missing}", json={"is_read": True}, headers=headers).status_code == 404
    assert client.post(f"{WS}/tasks/{missing}/retry", headers=headers).status_code == 404
    assert client.post(f"{WS}/tasks/{missing}/cancel", headers=headers).status_code == 404
    assert client.delete(f"{WS}/tasks/{missing}", headers=headers).status_code == 404

    # 非法筛选值 422
    for bad_status in ("bogus", "analysis", "pending", "done"):
        resp = client.get(f"{WS}/tasks?status={bad_status}", headers=headers)
        assert resp.status_code == 422, (bad_status, resp.text)

    # 已移除对外伪创建：POST /workspace/tasks 不再存在，也不会生成任何 Analysis。
    created = client.post(f"{WS}/tasks", json={"title": "伪任务", "status": "running"}, headers=headers)
    assert created.status_code == 405, created.text
    assert _count_analyses(user_id) == 1

    # PATCH 只接受 {"is_read": bool}；任何其它字段都整体拒绝且不产生副作用。
    forbidden_payloads = [
        {"status": "failed"},
        {"status": "completed", "is_read": True},
        {"progress": 100},
        {"stage": "已完成"},
        {"title": "篡改标题"},
        {"kind": "analysis"},
        {"result_summary": "篡改摘要"},
        {"error_message": "伪造错误"},
        {"completed_at": "2026-01-02T00:00:00+00:00"},
        {"log_id": 1},
        {"session_id": 1},
        {"message_id": 1},
        {"analysis_id": task_id},
        {"user_id": user_id},
    ]
    for payload in forbidden_payloads:
        resp = client.patch(f"{WS}/tasks/{task_id}", json=payload, headers=headers)
        assert resp.status_code == 422, (payload, resp.status_code, resp.text)

    for payload in ({}, {"is_read": None}, {"is_read": "true"}, {"is_read": 1}, {"is_read": 0}):
        resp = client.patch(f"{WS}/tasks/{task_id}", json=payload, headers=headers)
        assert resp.status_code == 422, (payload, resp.status_code, resp.text)

    for raw_payload in ([1], "hello"):
        resp = client.patch(
            f"{WS}/tasks/{task_id}",
            content=__import__("json").dumps(raw_payload),
            headers={**headers, "Content-Type": "application/json"},
        )
        assert resp.status_code == 422, (raw_payload, resp.status_code, resp.text)

    assert client.put(f"{WS}/tasks/{task_id}", json={"is_read": True}, headers=headers).status_code == 405
    after = client.get(f"{WS}/tasks/{task_id}", headers=headers).json()
    assert after == before
    assert after["status"] == "completed" and after["progress"] == 100
    assert after["stage"] == "已完成" and after["title"] == "原始问题"
    assert after["result_summary"] == "原始摘要" and after["is_read"] is False
    assert _read_receipts() == []


def test_delete_task_clears_refs_and_receipts_but_keeps_sessions_and_messages(client):
    """删除真实 Analysis：同一事务清理消息引用与回执，会话/全部消息保留。"""
    from app.models.chat.chat_session import ChatMessage, ChatSession
    from app.models.chat.user_workspace import TaskReadReceipt
    from app.models.diagnostics.analysis import Analysis

    user_id, headers = _register(client, "ws_real_delete_owner")
    other_id, other_headers = _register(client, "ws_real_delete_other")

    log_id = _create_log(user_id, filename="delete-me.log")
    target = _create_analysis(
        user_id, log_id=log_id, status="completed", summary="待删除摘要", query="待删除任务",
    )
    survivor = _create_analysis(
        user_id, log_id=log_id, status="completed", summary="保留摘要", query="保留任务",
    )

    session_id = _create_session(user_id, log_id=log_id, title="保留会话")
    target_answer = _create_message(
        session_id, target, role="assistant", content="引用待删除任务的回答",
    )
    survivor_answer = _create_message(
        session_id, survivor, role="assistant", content="引用保留任务的回答",
    )
    user_question = _create_message(
        session_id, None, role="user", content="用户问题，analysis_id 为空",
    )
    other_session = _create_session(other_id, title="他人会话")
    foreign_ref = _create_message(
        other_session, target, role="assistant", content="他人会话对同一 analysis 的引用",
    )
    soft_delete_session = _create_session(user_id, is_deleted=True, title="已软删会话")
    soft_deleted_ref = _create_message(
        soft_delete_session, target, role="assistant", content="软删会话中的引用",
    )

    # 本人经 API 标记 target 已读；再直接落一条他人的残留回执。
    # API 不允许跨用户标记，但服务层删除物理行时必须清掉全部引用回执。
    mark = client.patch(f"{WS}/tasks/{target}", json={"is_read": True}, headers=headers)
    assert mark.status_code == 200 and mark.json()["is_read"] is True
    _grant_receipt(other_id, target)
    assert sorted(_read_receipts()) == sorted([(user_id, target), (other_id, target)])

    before = client.get(f"{WS}/tasks", headers=headers).json()
    assert {item["id"] for item in before["items"]} == {target, survivor}
    assert (before["total"], before["unread_count"], before["active_count"]) == (2, 1, 0)

    deleted = client.delete(f"{WS}/tasks/{target}", headers=headers)
    assert deleted.status_code == 204, deleted.text
    assert deleted.content == b""

    db = _db()
    try:
        assert db.get(Analysis, target) is None
        kept_analysis = db.get(Analysis, survivor)
        assert kept_analysis is not None
        assert kept_analysis.summary == "保留摘要" and kept_analysis.status == "completed"

        # 会话全部保留，软删状态与 log 关联不被改动。
        kept_session = db.get(ChatSession, session_id)
        assert kept_session is not None
        assert kept_session.user_id == user_id and kept_session.log_id == log_id
        assert kept_session.is_deleted is False
        assert db.get(ChatSession, other_session) is not None
        soft = db.get(ChatSession, soft_delete_session)
        assert soft is not None and soft.is_deleted is True
        assert db.query(ChatSession).count() == 3

        # 所有引用被删 analysis 的消息仍在原会话里，内容/角色不变，仅逻辑引用置空。
        for msg_id, sid, role, content in (
            (target_answer, session_id, "assistant", "引用待删除任务的回答"),
            (foreign_ref, other_session, "assistant", "他人会话对同一 analysis 的引用"),
            (soft_deleted_ref, soft_delete_session, "assistant", "软删会话中的引用"),
        ):
            msg = db.get(ChatMessage, msg_id)
            assert msg is not None, msg_id
            assert (msg.session_id, msg.role, msg.content) == (sid, role, content)
            assert msg.analysis_id is None, msg_id
        # 不相关的消息及指向保留任务的引用不受影响。
        kept_ref = db.get(ChatMessage, survivor_answer)
        assert kept_ref is not None
        assert kept_ref.analysis_id == survivor
        assert kept_ref.content == "引用保留任务的回答"
        assert db.get(ChatMessage, user_question).analysis_id is None
        assert db.query(ChatMessage).count() == 5

        # 被删任务的本人回执与他人的残留回执全部清理。
        assert db.query(TaskReadReceipt).filter(TaskReadReceipt.analysis_id == target).count() == 0
        assert db.query(TaskReadReceipt).count() == 0
    finally:
        db.close()

    # 已删任务不可再读取/标记/重试/取消/重复删除，列表与计数均不再包含它。
    for method, path, kwargs in (
        ("get", f"{WS}/tasks/{target}", {}),
        ("patch", f"{WS}/tasks/{target}", {"json": {"is_read": True}}),
        ("post", f"{WS}/tasks/{target}/retry", {}),
        ("post", f"{WS}/tasks/{target}/cancel", {}),
        ("delete", f"{WS}/tasks/{target}", {}),
    ):
        resp = getattr(client, method)(path, headers=headers, **kwargs)
        assert resp.status_code == 404, (method, path, resp.status_code, resp.text)

    after = client.get(f"{WS}/tasks", headers=headers).json()
    assert [item["id"] for item in after["items"]] == [survivor]
    kept_item = after["items"][0]
    assert kept_item["status"] == "completed" and kept_item["is_read"] is False
    assert (kept_item["session_id"], kept_item["message_id"]) == (session_id, survivor_answer)
    assert (after["total"], after["unread_count"], after["active_count"]) == (1, 1, 0)
    assert client.get(f"{WS}/tasks/{survivor}", headers=headers).status_code == 200
    assert client.get(f"{WS}/tasks", headers=other_headers).json() == {
        "items": [], "total": 0, "unread_count": 0, "active_count": 0,
    }

    # 删除最后一条任务后，会话与全部消息依然保留，计数归零。
    assert client.delete(f"{WS}/tasks/{survivor}", headers=headers).status_code == 204
    db = _db()
    try:
        assert db.query(Analysis).count() == 0
        assert db.query(TaskReadReceipt).count() == 0
        assert db.query(ChatSession).count() == 3
        messages = db.query(ChatMessage).order_by(ChatMessage.id).all()
        assert [m.id for m in messages] == [
            target_answer, survivor_answer, user_question, foreign_ref, soft_deleted_ref,
        ]
        assert all(m.analysis_id is None for m in messages)
        assert [m.content for m in messages] == [
            "引用待删除任务的回答",
            "引用保留任务的回答",
            "用户问题，analysis_id 为空",
            "他人会话对同一 analysis 的引用",
            "软删会话中的引用",
        ]
    finally:
        db.close()
    empty = client.get(f"{WS}/tasks", headers=headers).json()
    assert empty == {"items": [], "total": 0, "unread_count": 0, "active_count": 0}
    assert client.get(f"{WS}/tasks/{survivor}", headers=headers).status_code == 404


def test_direct_analysis_delete_also_keeps_chat_history(client):
    """DELETE /analyses/{id} 复用同一服务层清理策略，不留下悬空引用。"""
    from app.models.chat.chat_session import ChatMessage, ChatSession
    from app.models.chat.user_workspace import TaskReadReceipt
    from app.models.diagnostics.analysis import Analysis

    user_id, headers = _register(client, "ws_real_delete_direct")
    log_id = _create_log(user_id, filename="direct-delete.log")
    analysis_id = _create_analysis(
        user_id, log_id=log_id, status="completed", summary="直接接口删除", query="直接删除",
    )
    session_id = _create_session(user_id, log_id=log_id, title="直接接口保留会话")
    msg_id = _create_message(session_id, analysis_id, role="assistant", content="保留的回答")
    mark = client.patch(f"{WS}/tasks/{analysis_id}", json={"is_read": True}, headers=headers)
    assert mark.status_code == 200

    resp = client.delete(f"/api/v1/analyses/{analysis_id}", headers=headers)
    assert resp.status_code == 204, resp.text

    db = _db()
    try:
        assert db.get(Analysis, analysis_id) is None
        assert db.query(TaskReadReceipt).count() == 0
        session = db.get(ChatSession, session_id)
        assert session is not None and session.is_deleted is False and session.log_id == log_id
        msg = db.get(ChatMessage, msg_id)
        assert msg is not None and msg.analysis_id is None
        assert (msg.session_id, msg.role, msg.content) == (session_id, "assistant", "保留的回答")
    finally:
        db.close()

    assert client.get(f"{WS}/tasks/{analysis_id}", headers=headers).status_code == 404
    assert client.get(f"{WS}/tasks", headers=headers).json() == {
        "items": [], "total": 0, "unread_count": 0, "active_count": 0,
    }
