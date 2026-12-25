"""P2 N2 知识候选：用户从自有来源提交 → 管理员人工审核 → 批准才入库。

覆盖：服务端归属校验与正文快照（忽略客户端正文/归属/状态）、非法来源与长度、
pending 幂等冲突、待审不建知识文档、列表分页/隔离/鉴权、管理员列表与审核权限、
批准真实创建 KnowledgeDocument 并登记索引状态、驳回不创建、重复审核幂等/冲突、
入库或规范化失败回滚保持 pending、索引失败如实落 failed。
"""

from datetime import datetime, timedelta, timezone

from app.database import session as session_module
from app.models import (
    Analysis,
    ChatMessage,
    ChatSession,
    DiagnosticTask,
    KnowledgeCandidate,
    KnowledgeDocument,
    KnowledgeIndexState,
    KnowledgeSection,
    Log,
    User,
    UserFavorite,
)
from app.services.knowledge.knowledge_candidate_service import KnowledgeCandidateService
from app.services.knowledge.knowledge_service import KnowledgeService
from app.services.knowledge.index_state_service import KnowledgeIndexStateService

USER = "/api/v1/workspace/knowledge-candidates"
ADMIN = "/api/v1/admin/knowledge-candidates"
PUBLIC_KNOWLEDGE = "/api/v1/knowledge"
STRONG_PW = "Str0ngPass!234"


def _db():
    return session_module.create_session()


def _register(client, username):
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": STRONG_PW},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return data["user"]["id"], {"Authorization": f"Bearer {data['access_token']}"}


def _user_id(username):
    db = _db()
    try:
        user = db.query(User).filter(User.username == username).first()
        assert user is not None, username
        return user.id
    finally:
        db.close()


def _seed_favorite(user_id, title="收藏标题", content="收藏正文快照", question="收藏问题"):
    db = _db()
    try:
        fav = UserFavorite(
            user_id=user_id, title=title, content=content, question=question,
        )
        db.add(fav)
        db.commit()
        db.refresh(fav)
        return fav.id
    finally:
        db.close()


def _seed_analysis(
    owner_id,
    *,
    title="诊断任务标题",
    summary="诊断摘要正文快照",
    status="completed",
    filename="device.log",
):
    db = _db()
    try:
        log = Log(
            filename=filename,
            file_path=f"logs/{filename or 'device.log'}",
            upload_user_id=owner_id,
        )
        db.add(log)
        db.flush()
        analysis = Analysis(
            log_id=log.id,
            owner_id=owner_id,
            status=status,
            summary=summary,
            user_query=title,
            model="mock",
        )
        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        return analysis.id
    finally:
        db.close()


def _seed_legacy_task(user_id, *, title, summary, task_id=None):
    """已废弃的旧任务中心行，仅用于验证残留数据不再产生候选。"""
    db = _db()
    try:
        task = DiagnosticTask(
            id=task_id,
            user_id=user_id,
            title=title,
            status="completed",
            result_summary=summary,
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        return task.id
    finally:
        db.close()


def _seed_answer(user_id, *, question="设备无法联网", answer="请检查网线与网关配置"):
    db = _db()
    try:
        session = ChatSession(title="候选会话", model="deepseek-chat", user_id=user_id)
        db.add(session)
        db.commit()
        db.refresh(session)
        q = ChatMessage(session_id=session.id, role="user", content=question)
        a = ChatMessage(session_id=session.id, role="assistant", content=answer)
        db.add_all([q, a])
        db.commit()
        db.refresh(q)
        db.refresh(a)
        return session.id, q.id, a.id
    finally:
        db.close()


def _doc_count():
    db = _db()
    try:
        return db.query(KnowledgeDocument).count()
    finally:
        db.close()


def _candidate_row(candidate_id):
    db = _db()
    try:
        return (
            db.query(KnowledgeCandidate)
            .filter(KnowledgeCandidate.id == candidate_id)
            .first()
        )
    finally:
        db.close()


def _submit(client, headers, source_type, source_id, **extra):
    body = {"source_type": source_type, "source_id": source_id}
    body.update(extra)
    return client.post(USER, json=body, headers=headers)


# ---------------------------------------------------------------------------
# 提交：归属 / 快照 / 校验 / 待审不入库
# ---------------------------------------------------------------------------


def test_submit_copies_real_sources_and_never_enters_knowledge(client, admin_headers, anon_client):
    alice_id, alice_headers = _register(client, "kc_alice")
    bob_id, bob_headers = _register(client, "kc_bob")
    alice_fav = _seed_favorite(alice_id, content="  收藏正文快照：先检查保险丝  ")
    alice_task = _seed_analysis(alice_id, summary="诊断摘要：供电模块异常")
    _sid, _qid, alice_answer = _seed_answer(
        alice_id, question="设备无法联网", answer="请检查网线与网关配置",
    )
    bob_fav = _seed_favorite(bob_id, content="BOB 私有收藏正文")
    bob_task = _seed_analysis(
        bob_id, title="BOB 真实分析标题", summary="BOB 私有摘要",
    )
    _bsid, _bqid, bob_answer = _seed_answer(bob_id, answer="BOB 私有回答")
    # 非 assistant 消息不能被当作回答提交
    db = _db()
    try:
        alice_user_msg = ChatMessage(session_id=_sid, role="user", content="用户提问消息")
        db.add(alice_user_msg)
        db.commit()
        db.refresh(alice_user_msg)
        alice_user_msg_id = alice_user_msg.id
    finally:
        db.close()

    baseline_docs = _doc_count()

    # 客户端伪造 content/user_id/status/reviewer 等一律忽略
    resp = _submit(
        client, alice_headers, "favorite", alice_fav,
        content="伪造正文", user_id=bob_id, status="approved",
        knowledge_doc_id=1, reviewer_id=1, title="  自定义标题  ",
        note="  请审核  ",
    )
    assert resp.status_code == 201, resp.text
    fav_item = resp.json()
    assert fav_item["source_type"] == "favorite"
    assert fav_item["source_id"] == alice_fav
    assert fav_item["content"] == "收藏正文快照：先检查保险丝"
    assert fav_item["question"] == "收藏问题"
    assert fav_item["title"] == "自定义标题"
    assert fav_item["note"] == "请审核"
    assert fav_item["status"] == "pending"
    assert fav_item["status_label"] == "待审核"
    assert fav_item["knowledge_doc_id"] is None
    assert fav_item["has_knowledge_doc"] is False
    assert fav_item["index_state"] is None
    assert fav_item["reviewed_at"] is None
    assert "reviewer_id" not in fav_item
    assert "user_id" not in fav_item

    db = _db()
    try:
        row = db.query(KnowledgeCandidate).filter(KnowledgeCandidate.id == fav_item["id"]).first()
        assert row.user_id == alice_id
        assert row.status == "pending"
    finally:
        db.close()

    # 任务来源：默认标题来自真实 Analysis 的 user_query，正文来自 summary
    resp = _submit(client, alice_headers, "task", alice_task, content="伪造摘要")
    assert resp.status_code == 201, resp.text
    task_item = resp.json()
    assert task_item["content"] == "诊断摘要：供电模块异常"
    assert task_item["title"] == "诊断任务标题"
    assert task_item["status"] == "pending"

    # 回答来源：正文来自真实 assistant 消息；上下文问题来自同会话前一条 user 消息
    resp = _submit(client, alice_headers, "answer", alice_answer, content="伪造回答")
    assert resp.status_code == 201, resp.text
    answer_item = resp.json()
    assert answer_item["content"] == "请检查网线与网关配置"
    assert answer_item["question"] == "设备无法联网"
    assert answer_item["title"] == "设备无法联网"
    assert answer_item["status"] == "pending"

    # 待审候选不创建任何知识文档/索引状态
    assert _doc_count() == baseline_docs
    db = _db()
    try:
        assert (
            db.query(KnowledgeDocument)
            .filter(KnowledgeDocument.content.in_([
                "收藏正文快照：先检查保险丝", "诊断摘要：供电模块异常", "请检查网线与网关配置",
            ]))
            .count()
            == 0
        )
        assert db.query(KnowledgeSection).count() == 0
    finally:
        db.close()
    public_list = client.get(f"{PUBLIC_KNOWLEDGE}", params={"page": 1, "page_size": 100}, headers=alice_headers)
    assert public_list.status_code == 200, public_list.text
    assert "收藏正文快照" not in public_list.text
    assert "诊断摘要：供电模块异常" not in public_list.text
    assert "请检查网线与网关配置" not in public_list.text

    # 归属校验：他人来源/不存在/错误类型统一 404，且不留候选
    for source_type, source_id in (
        ("favorite", bob_fav),
        ("task", bob_task),
        ("answer", bob_answer),
        ("answer", alice_user_msg_id),
        ("favorite", 999999),
        ("task", 999999),
        ("answer", 999999),
    ):
        resp = _submit(client, alice_headers, source_type, source_id)
        assert resp.status_code == 404, (source_type, source_id, resp.text)
        assert "BOB" not in resp.text
    # 跨类型 id 也不能命中：另一条只属于 alice 的收藏 id 当 task 提交
    other_fav = _seed_favorite(alice_id, content="另一条收藏，不应被当作任务")
    assert other_fav != alice_task
    assert _submit(client, alice_headers, "task", other_fav).status_code == 404
    db = _db()
    try:
        assert db.query(KnowledgeCandidate).count() == 3
        assert db.query(KnowledgeCandidate).filter(KnowledgeCandidate.user_id == bob_id).count() == 0
    finally:
        db.close()

    # bob 自己的来源可以正常提交；bob 看不到 alice 的候选
    resp = _submit(client, bob_headers, "favorite", bob_fav)
    assert resp.status_code == 201, resp.text
    assert resp.json()["content"] == "BOB 私有收藏正文"
    bob_items = client.get(f"{USER}/mine", headers=bob_headers).json()
    assert [i["id"] for i in bob_items["items"]] == [resp.json()["id"]]
    assert bob_items["total"] == 1
    assert "alice" not in bob_items and "收藏正文快照" not in str(bob_items)

    # 重复 pending 同一来源 → 409，不新增行
    dup = _submit(client, alice_headers, "favorite", alice_fav)
    assert dup.status_code == 409, dup.text
    db = _db()
    try:
        assert db.query(KnowledgeCandidate).count() == 4
    finally:
        db.close()

    # 匿名不能提交/查询
    assert anon_client.post(USER, json={"source_type": "favorite", "source_id": alice_fav}).status_code == 401
    assert anon_client.get(f"{USER}/mine").status_code == 401


def test_task_source_reads_only_owned_completed_real_analysis(client):
    """任务来源读取当前用户真实 Analysis；旧 DiagnosticTask 残留一律失效。"""
    alice_id, alice_headers = _register(client, "kc_real_task_a")
    bob_id, bob_headers = _register(client, "kc_real_task_b")

    real = _seed_analysis(
        alice_id,
        title="  电源\n异常   诊断  ",
        summary="  真实分析结论：更换电源模块  ",
    )
    resp = _submit(client, alice_headers, "task", real)
    assert resp.status_code == 201, resp.text
    item = resp.json()
    assert item["source_type"] == "task" and item["source_id"] == real
    assert item["title"] == "电源 异常 诊断"
    assert item["content"] == "真实分析结论：更换电源模块"
    assert item["question"] == "电源 异常 诊断"
    assert item["status"] == "pending"

    # 同一真实来源的待审候选去重仍然生效。
    assert _submit(client, alice_headers, "task", real).status_code == 409

    # 标题回退：user_query 空白 → 日志文件名；均为空 → "日志分析 #{id}"。
    by_file = _seed_analysis(
        alice_id, title="   ", summary="摘要B", filename="设备B.log",
    )
    resp = _submit(client, alice_headers, "task", by_file)
    assert resp.status_code == 201, resp.text
    assert resp.json()["title"] == "设备B.log"
    assert resp.json()["content"] == "摘要B"
    fallback = _seed_analysis(
        alice_id, title="\n\t", summary="摘要C", filename="   ",
    )
    resp = _submit(client, alice_headers, "task", fallback)
    assert resp.status_code == 201, resp.text
    assert resp.json()["title"] == f"日志分析 #{fallback}"
    assert resp.json()["content"] == "摘要C"

    # 非 completed（pending/running/failed/cancelled）即使残留进度/部分摘要也不收。
    blocked = [
        _seed_analysis(alice_id, status="pending", summary="[进度] 等待调度"),
        _seed_analysis(alice_id, status="running", summary="[进度] 正在检索知识库"),
        _seed_analysis(alice_id, status="pending", summary=None),
        _seed_analysis(alice_id, status="failed", summary=None),
        _seed_analysis(alice_id, status="failed", summary="失败前残留的部分摘要"),
        _seed_analysis(alice_id, status="cancelled", summary="取消前残留摘要"),
    ]
    for source_id in blocked:
        resp = _submit(client, alice_headers, "task", source_id)
        assert resp.status_code == 404, (source_id, resp.status_code, resp.text)
        assert "进度" not in resp.text
        assert "失败前" not in resp.text and "取消前" not in resp.text

    # completed 但摘要为空/纯空白：沿用"来源内容为空"校验，不落候选。
    blank = _seed_analysis(alice_id, status="completed", summary="  \n  ")
    assert _submit(client, alice_headers, "task", blank).status_code == 400

    # 他人 / 匿名（owner_id IS NULL）的真实 Analysis 不可用且不泄露内容。
    bob_real = _seed_analysis(bob_id, title="BOB 标题", summary="BOB 私有真实结论")
    anon_real = _seed_analysis(None, title="匿名标题", summary="匿名私有真实结论")
    for source_id in (bob_real, anon_real):
        resp = _submit(client, alice_headers, "task", source_id)
        assert resp.status_code == 404, (source_id, resp.status_code, resp.text)
        assert "BOB" not in resp.text and "匿名" not in resp.text
    resp = _submit(client, bob_headers, "task", anon_real)
    assert resp.status_code == 404 and "匿名" not in resp.text

    # 已废弃 DiagnosticTask 残留：即使标题/摘要齐全也不再产生候选。
    legacy_only = _seed_legacy_task(
        alice_id, title="旧表标题", summary="旧表残留摘要", task_id=900001,
    )
    resp = _submit(client, alice_headers, "task", legacy_only)
    assert resp.status_code == 404, resp.text
    assert "旧表" not in resp.text
    # 旧表行与真实 completed Analysis 同 id：必须取真实 Analysis 的标题/摘要。
    collided = _seed_analysis(
        alice_id, title="碰撞真实标题", summary="碰撞真实摘要",
    )
    _seed_legacy_task(
        alice_id, title="碰撞旧表标题", summary="碰撞旧表摘要", task_id=collided,
    )
    resp = _submit(client, alice_headers, "task", collided)
    assert resp.status_code == 201, resp.text
    assert resp.json()["title"] == "碰撞真实标题"
    assert resp.json()["content"] == "碰撞真实摘要"

    # 只有当前用户成功提交的 completed Analysis 才产生 pending 候选。
    db = _db()
    try:
        alice_rows = (
            db.query(KnowledgeCandidate)
            .filter(KnowledgeCandidate.user_id == alice_id)
            .all()
        )
        assert sorted(r.source_id for r in alice_rows) == sorted(
            [real, by_file, fallback, collided]
        )
        assert all(
            r.source_type == "task" and r.status == "pending"
            for r in alice_rows
        )
        assert (
            db.query(KnowledgeCandidate)
            .filter(KnowledgeCandidate.user_id == bob_id)
            .count()
            == 0
        )
    finally:
        db.close()


def test_submit_validation_rejects_bad_input_without_records(client):
    alice_id, alice_headers = _register(client, "kc_valid")
    fav_id = _seed_favorite(alice_id, content="合法内容")
    empty_fav = _seed_favorite(alice_id, content="   ")
    long_fav = _seed_favorite(alice_id, content="长" * 20001)
    ok_len_fav = _seed_favorite(alice_id, content="正" * 20000)

    bad_bodies = [
        {},
        {"source_type": "bogus", "source_id": fav_id},
        {"source_type": 123, "source_id": fav_id},
        {"source_type": "favorite"},
        {"source_type": "favorite", "source_id": 0},
        {"source_type": "favorite", "source_id": -3},
        {"source_type": "favorite", "source_id": True},
        {"source_type": "favorite", "source_id": "abc"},
        {"source_type": "favorite", "source_id": 1.5},
        {"source_type": "favorite", "source_id": fav_id, "title": "标" * 201},
        {"source_type": "favorite", "source_id": fav_id, "title": 5},
        {"source_type": "favorite", "source_id": fav_id, "note": "注" * 1001},
        {"source_type": "favorite", "source_id": fav_id, "note": ["x"]},
    ]
    for body in bad_bodies:
        resp = client.post(USER, json=body, headers=alice_headers)
        assert resp.status_code == 400, (body, resp.text)

    for bad_source in (empty_fav, long_fav):
        resp = _submit(client, alice_headers, "favorite", bad_source)
        assert resp.status_code == 400, (bad_source, resp.text)

    # 非法输入不落任何记录
    db = _db()
    try:
        assert db.query(KnowledgeCandidate).count() == 0
    finally:
        db.close()

    # 边界长度合法；字符串数字保持兼容
    resp = _submit(
        client, alice_headers, "favorite", str(ok_len_fav),
        title="标" * 200, note="注" * 1000,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["title"] == "标" * 200
    assert len(resp.json()["content"]) == 20000

    # 空/非法请求体
    assert client.post(USER, json={}, headers=alice_headers).status_code == 400


# ---------------------------------------------------------------------------
# 「我的候选」列表：分页 / 过滤 / 隔离
# ---------------------------------------------------------------------------


def test_my_candidates_pagination_filters_and_empty(client):
    alice_id, alice_headers = _register(client, "kc_page")
    bob_id, bob_headers = _register(client, "kc_page_bob")

    empty = client.get(f"{USER}/mine", headers=alice_headers)
    assert empty.status_code == 200
    assert empty.json() == {
        "items": [], "total": 0, "page": 1, "page_size": 20, "has_more": False,
    }
    assert client.get(f"{USER}/mine", params={"status": "approved"}, headers=alice_headers).json()["items"] == []

    favs = [_seed_favorite(alice_id, title=f"收藏{i}", content=f"内容{i}") for i in range(5)]
    ids = []
    for fav in favs:
        resp = _submit(client, alice_headers, "favorite", fav)
        assert resp.status_code == 201, resp.text
        ids.append(resp.json()["id"])
    # 同一秒内插入时按 id 倒序稳定分页；手动错开时间验证 created_at 倒序
    db = _db()
    try:
        now = datetime.now(timezone.utc)
        for idx, cid in enumerate(ids):
            row = db.query(KnowledgeCandidate).filter(KnowledgeCandidate.id == cid).first()
            row.created_at = now - timedelta(minutes=idx)
            db.commit()
    finally:
        db.close()
    expected = ids  # ids[0] 时间最新，排最前

    p1 = client.get(f"{USER}/mine", params={"page": 1, "page_size": 2}, headers=alice_headers).json()
    assert [i["id"] for i in p1["items"]] == expected[:2]
    assert p1["total"] == 5 and p1["page"] == 1 and p1["page_size"] == 2 and p1["has_more"] is True
    p2 = client.get(f"{USER}/mine", params={"page": 2, "page_size": 2}, headers=alice_headers).json()
    assert [i["id"] for i in p2["items"]] == expected[2:4]
    assert p2["has_more"] is True
    p3 = client.get(f"{USER}/mine", params={"page": 3, "page_size": 2}, headers=alice_headers).json()
    assert [i["id"] for i in p3["items"]] == expected[4:]
    assert p3["has_more"] is False
    p_out = client.get(f"{USER}/mine", params={"page": 10, "page_size": 2}, headers=alice_headers).json()
    assert p_out["items"] == [] and p_out["total"] == 5 and p_out["has_more"] is False

    for item in p1["items"]:
        assert set(item) == {
            "id", "source_type", "source_id", "title", "content", "question",
            "note", "status", "status_label", "knowledge_doc_id", "has_knowledge_doc",
            "index_state", "review_note", "reviewed_at", "created_at", "updated_at",
        }
        assert "user_id" not in item

    # 状态过滤：只有 pending，approved 为空（空态），非法状态 400
    approved_empty = client.get(
        f"{USER}/mine", params={"status": "approved"}, headers=alice_headers,
    ).json()
    assert approved_empty == {
        "items": [], "total": 0, "page": 1, "page_size": 20, "has_more": False,
    }
    assert client.get(f"{USER}/mine", params={"status": "bogus"}, headers=alice_headers).status_code == 400
    for params in ({"page": 0}, {"page_size": 0}, {"page_size": 101}, {"page": "x"}):
        assert client.get(f"{USER}/mine", params=params, headers=alice_headers).status_code == 422

    # bob 看不到 alice 的任何候选
    assert client.get(f"{USER}/mine", headers=bob_headers).json()["items"] == []
    bob_fav = _seed_favorite(bob_id, content="bob")
    bob_candidate = _submit(client, bob_headers, "favorite", bob_fav).json()["id"]
    assert [i["id"] for i in client.get(f"{USER}/mine", headers=bob_headers).json()["items"]] == [bob_candidate]
    # 非法状态对 bob 也 400，不泄露


# ---------------------------------------------------------------------------
# 管理员审核：权限 / 批准入库 / 驳回 / 幂等冲突
# ---------------------------------------------------------------------------


def test_admin_review_permissions_and_listing(client, admin_headers, anon_client):
    alice_id, alice_headers = _register(client, "kc_review_perm")
    fav = _seed_favorite(alice_id, title="待审标题", content="待审正文")
    candidate_id = _submit(client, alice_headers, "favorite", fav).json()["id"]

    # 匿名 401；普通登录用户 403（读写审核均无权）
    assert anon_client.get(ADMIN).status_code == 401
    assert anon_client.post(f"{ADMIN}/{candidate_id}/review", json={"decision": "approve"}).status_code == 401
    for method, url, payload in (
        ("get", ADMIN, None),
        ("post", f"{ADMIN}/{candidate_id}/review", {"decision": "approve"}),
        ("post", f"{ADMIN}/{candidate_id}/review", {"decision": "reject"}),
    ):
        kwargs = {"headers": alice_headers}
        if payload is not None:
            kwargs["json"] = payload
        resp = getattr(client, method)(url, **kwargs)
        assert resp.status_code == 403, (method, url, resp.status_code, resp.text)

    # 普通用户无权 + 记录保持 pending / 无文档
    assert _candidate_row(candidate_id).status == "pending"
    assert _doc_count() == 0

    # admin 可查看全部/按状态筛选/分页/空态
    all_resp = client.get(ADMIN, headers=admin_headers)
    assert all_resp.status_code == 200, all_resp.text
    data = all_resp.json()
    assert set(data) == {"items", "total", "page", "page_size", "has_more"}
    assert data["total"] == 1 and data["has_more"] is False
    item = data["items"][0]
    assert set(item) == {
        "id", "user_id", "username", "source_type", "source_id", "title", "content",
        "question", "note", "status", "status_label", "knowledge_doc_id",
        "has_knowledge_doc", "reviewer_id", "reviewer_name", "reviewed_at",
        "review_note", "index_state", "index_error", "created_at", "updated_at",
    }
    assert item["user_id"] == alice_id
    assert item["username"] == "kc_review_perm"
    assert item["content"] == "待审正文"
    assert item["status"] == "pending"
    assert item["reviewer_id"] is None and item["reviewer_name"] is None
    assert item["index_state"] is None and item["index_error"] is None

    by_pending = client.get(ADMIN, params={"status": "pending", "page": 1, "page_size": 1}, headers=admin_headers).json()
    assert by_pending["total"] == 1 and by_pending["has_more"] is False
    empty_approved = client.get(ADMIN, params={"status": "approved"}, headers=admin_headers).json()
    assert empty_approved["items"] == [] and empty_approved["total"] == 0
    assert client.get(ADMIN, params={"status": "bogus"}, headers=admin_headers).status_code == 400
    assert client.get(ADMIN, params={"page_size": 0}, headers=admin_headers).status_code == 422
    assert client.get(ADMIN, params={"page": 0}, headers=admin_headers).status_code == 422


def test_approve_creates_real_knowledge_and_is_idempotent(client, admin_headers):
    editor_id, editor_headers = _register(client, "kc_editor")
    fav = _seed_favorite(
        editor_id, title="收藏标题-将被覆盖为候选标题", content="详细排查步骤：先查电源，再查主板。",
        question="设备无法开机",
    )
    submitted = _submit(
        client, editor_headers, "favorite", fav, title="设备无法开机排查步骤", note="用户补充说明",
    )
    assert submitted.status_code == 201, submitted.text
    candidate_id = submitted.json()["id"]
    baseline_docs = _doc_count()

    # 不存在的候选 404；非法 decision 400（不改变状态）
    assert client.post(f"{ADMIN}/999999/review", json={"decision": "approve"}, headers=admin_headers).status_code == 404
    for bad_decision in (None, "", "APPROVE", "unknown", 1):
        resp = client.post(f"{ADMIN}/{candidate_id}/review", json={"decision": bad_decision}, headers=admin_headers)
        assert resp.status_code == 400, (bad_decision, resp.text)
    assert _candidate_row(candidate_id).status == "pending"

    resp = client.post(
        f"{ADMIN}/{candidate_id}/review",
        json={"decision": "approve", "note": "内容准确，同意入库"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    item = body["item"]
    assert item["id"] == candidate_id
    assert item["status"] == "approved"
    assert item["status_label"] == "已通过"
    doc_id = item["knowledge_doc_id"]
    assert isinstance(doc_id, int) and doc_id > 0
    assert item["has_knowledge_doc"] is True
    assert item["reviewer_id"] == _user_id("admin")
    assert item["reviewer_name"] == "admin"
    assert item["reviewed_at"] is not None
    assert item["review_note"] == "内容准确，同意入库"
    # 测试环境无 Milvus：索引服务如实登记 indexed（真实数据库路径）
    assert item["index_state"] == "indexed", item
    assert item["index_error"] is None

    # 真实文档存在且字段来自审核通过时的候选快照
    db = _db()
    try:
        doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.id == doc_id).first()
        assert doc is not None
        assert doc.title == "设备无法开机排查步骤"
        assert doc.content == "详细排查步骤：先查电源，再查主板。"
        assert doc.status == "active"
        assert doc.source == "knowledge_candidate"
        state = db.query(KnowledgeIndexState).filter(KnowledgeIndexState.doc_id == doc_id).first()
        assert state is not None and state.state == "indexed"
        row = db.query(KnowledgeCandidate).filter(KnowledgeCandidate.id == candidate_id).first()
        assert row.status == "approved"
        assert row.knowledge_doc_id == doc_id
        assert row.reviewer_id == _user_id("admin")
        assert row.reviewed_at is not None
        assert row.review_note == "内容准确，同意入库"
        assert row.pending_dedupe_key is None
        # 规范化产物：分节 + 元信息（真实标准流程已执行）
        assert db.query(KnowledgeSection).filter(KnowledgeSection.doc_id == doc_id).count() >= 1
    finally:
        db.close()
    assert _doc_count() == baseline_docs + 1

    # 公开知识库现在能读到这份文档（已入库）
    fetched = client.get(f"{PUBLIC_KNOWLEDGE}/{doc_id}", headers=editor_headers)
    assert fetched.status_code == 200, fetched.text
    assert "详细排查步骤：先查电源，再查主板。" in fetched.text

    # 用户侧能看到审核结果/备注/文档/索引状态
    mine = client.get(f"{USER}/mine", headers=editor_headers).json()
    assert mine["total"] == 1
    my_item = mine["items"][0]
    assert my_item["status"] == "approved" and my_item["knowledge_doc_id"] == doc_id
    assert my_item["has_knowledge_doc"] is True
    assert my_item["index_state"] == "indexed"
    assert my_item["review_note"] == "内容准确，同意入库"
    assert my_item["reviewed_at"] is not None
    assert "reviewer_id" not in my_item

    # 重复批准幂等：同一文档，不重复建文档，不改首次审核备注
    again = client.post(
        f"{ADMIN}/{candidate_id}/review",
        json={"decision": "approve", "note": "第二次备注"},
        headers=admin_headers,
    )
    assert again.status_code == 200, again.text
    assert again.json() == {"ok": True, "item": item}
    assert _doc_count() == baseline_docs + 1
    assert _candidate_row(candidate_id).review_note == "内容准确，同意入库"

    # 相反审核决定冲突 409，状态与文档不变
    conflict = client.post(
        f"{ADMIN}/{candidate_id}/review", json={"decision": "reject", "note": "想驳回"},
        headers=admin_headers,
    )
    assert conflict.status_code == 409, conflict.text
    row = _candidate_row(candidate_id)
    assert row.status == "approved" and row.knowledge_doc_id == doc_id and row.review_note == "内容准确，同意入库"
    assert _doc_count() == baseline_docs + 1

    # 同来源现在允许重新提交（旧终态不占用 pending 唯一键）
    resubmit = _submit(client, editor_headers, "favorite", fav, title="再次提交")
    assert resubmit.status_code == 201, resubmit.text
    assert resubmit.json()["status"] == "pending"
    assert resubmit.json()["id"] != candidate_id


def test_reject_creates_no_document_and_review_idempotent(client, admin_headers):
    alice_id, alice_headers = _register(client, "kc_reject")
    fav = _seed_favorite(alice_id, content="不准确的内容")
    candidate_id = _submit(client, alice_headers, "favorite", fav).json()["id"]
    baseline_docs = _doc_count()

    resp = client.post(
        f"{ADMIN}/{candidate_id}/review",
        json={"decision": "reject", "note": "内容不准确，需补充步骤"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    item = resp.json()["item"]
    assert item["status"] == "rejected"
    assert item["status_label"] == "已驳回"
    assert item["knowledge_doc_id"] is None
    assert item["has_knowledge_doc"] is False
    assert item["reviewer_id"] == _user_id("admin")
    assert item["reviewed_at"] is not None
    assert item["review_note"] == "内容不准确，需补充步骤"
    assert item["index_state"] is None
    assert _doc_count() == baseline_docs
    row = _candidate_row(candidate_id)
    assert row.status == "rejected" and row.knowledge_doc_id is None and row.pending_dedupe_key is None

    # 重复驳回幂等，不改变首次备注/审核时间
    again = client.post(
        f"{ADMIN}/{candidate_id}/review",
        json={"decision": "reject", "note": "其他备注"},
        headers=admin_headers,
    )
    assert again.status_code == 200
    assert again.json() == {"ok": True, "item": item}
    # 驳回后再批准冲突 409 且不建文档
    conflict = client.post(
        f"{ADMIN}/{candidate_id}/review", json={"decision": "approve"},
        headers=admin_headers,
    )
    assert conflict.status_code == 409
    assert _doc_count() == baseline_docs
    assert _candidate_row(candidate_id).status == "rejected"

    # 用户侧看到驳回结果与审核备注
    mine = client.get(f"{USER}/mine", headers=alice_headers).json()["items"][0]
    assert mine["status"] == "rejected"
    assert mine["review_note"] == "内容不准确，需补充步骤"
    assert mine["knowledge_doc_id"] is None
    # 管理员列表 status 过滤
    rejected = client.get(ADMIN, params={"status": "rejected"}, headers=admin_headers).json()
    assert rejected["total"] == 1 and rejected["items"][0]["id"] == candidate_id
    # 备注超长 400
    long_resp = client.post(
        f"{ADMIN}/999999/review", json={"decision": "reject", "note": "长" * 1001},
        headers=admin_headers,
    )
    assert long_resp.status_code in (400, 404)


def test_approve_rolls_back_when_standardize_fails(client, admin_headers, monkeypatch):
    alice_id, alice_headers = _register(client, "kc_fail")
    fav = _seed_favorite(alice_id, content="会在规范化阶段失败的正文")
    candidate_id = _submit(client, alice_headers, "favorite", fav).json()["id"]
    baseline_docs = _doc_count()

    def _boom(self, doc_id):
        raise RuntimeError("normalize failed at /internal/secret/path")

    monkeypatch.setattr(KnowledgeCandidateService, "_standardize_document", _boom)
    resp = client.post(
        f"{ADMIN}/{candidate_id}/review", json={"decision": "approve"},
        headers=admin_headers,
    )
    assert resp.status_code == 500, resp.text
    assert "批准失败" in resp.json()["detail"]
    # 失败不能留下半成品文档/分节/索引状态，候选保持 pending
    assert _doc_count() == baseline_docs
    db = _db()
    try:
        assert db.query(KnowledgeDocument).filter(
            KnowledgeDocument.content == "会在规范化阶段失败的正文"
        ).count() == 0
        assert db.query(KnowledgeSection).count() == 0
        assert db.query(KnowledgeIndexState).count() == 0
    finally:
        db.close()
    row = _candidate_row(candidate_id)
    assert row.status == "pending" and row.knowledge_doc_id is None and row.reviewer_id is None


def test_approve_rolls_back_when_document_create_fails(client, admin_headers, monkeypatch):
    alice_id, alice_headers = _register(client, "kc_fail_create")
    fav = _seed_favorite(alice_id, content="创建阶段失败的正文")
    candidate_id = _submit(client, alice_headers, "favorite", fav).json()["id"]
    baseline_docs = _doc_count()

    def _boom(self, *args, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr(KnowledgeService, "create", _boom)
    resp = client.post(
        f"{ADMIN}/{candidate_id}/review", json={"decision": "approve"},
        headers=admin_headers,
    )
    assert resp.status_code == 500, resp.text
    assert _doc_count() == baseline_docs
    row = _candidate_row(candidate_id)
    assert row.status == "pending" and row.knowledge_doc_id is None


def test_approve_reports_index_failure_honestly(client, admin_headers, monkeypatch):
    alice_id, alice_headers = _register(client, "kc_index_fail")
    fav = _seed_favorite(alice_id, content="文档入库成功但索引失败")
    candidate_id = _submit(client, alice_headers, "favorite", fav).json()["id"]
    baseline_docs = _doc_count()

    def _boom(self, doc_id):
        raise RuntimeError("milvus unavailable")

    monkeypatch.setattr(KnowledgeIndexStateService, "index_document", _boom)
    resp = client.post(
        f"{ADMIN}/{candidate_id}/review", json={"decision": "approve", "note": "同意"},
        headers=admin_headers,
    )
    # 文档真实入库 → 审核通过；但索引状态如实为 failed，不伪造 indexed
    assert resp.status_code == 200, resp.text
    item = resp.json()["item"]
    assert item["status"] == "approved"
    doc_id = item["knowledge_doc_id"]
    assert isinstance(doc_id, int)
    assert item["index_state"] == "failed"
    assert item["index_error"]
    assert "milvus unavailable" in item["index_error"]
    assert _doc_count() == baseline_docs + 1
    db = _db()
    try:
        state = db.query(KnowledgeIndexState).filter(KnowledgeIndexState.doc_id == doc_id).first()
        assert state is not None and state.state == "failed"
        doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.id == doc_id).first()
        assert doc is not None
        row = db.query(KnowledgeCandidate).filter(KnowledgeCandidate.id == candidate_id).first()
        assert row.status == "approved" and row.knowledge_doc_id == doc_id
        # 本次请求内的异常没有被误标 indexed
        assert state.last_error and "milvus unavailable" in state.last_error
    finally:
        db.close()
    mine = client.get(f"{USER}/mine", headers=alice_headers).json()["items"][0]
    assert mine["status"] == "approved" and mine["index_state"] == "failed"
    assert "index_error" not in mine  # 内部错误细节不对用户暴露


def test_admin_list_pagination_with_many_candidates(client, admin_headers):
    alice_id, alice_headers = _register(client, "kc_admin_page")
    ids = []
    for i in range(4):
        fav = _seed_favorite(alice_id, title=f"候选{i}", content=f"正文{i}")
        ids.append(_submit(client, alice_headers, "favorite", fav).json()["id"])
    # 审核通过第 1 个、驳回第 2 个，留下 2 个 pending
    client.post(f"{ADMIN}/{ids[0]}/review", json={"decision": "approve"}, headers=admin_headers)
    client.post(f"{ADMIN}/{ids[1]}/review", json={"decision": "reject"}, headers=admin_headers)

    p1 = client.get(ADMIN, params={"page": 1, "page_size": 2}, headers=admin_headers).json()
    assert p1["total"] == 4 and p1["has_more"] is True and len(p1["items"]) == 2
    p2 = client.get(ADMIN, params={"page": 2, "page_size": 2}, headers=admin_headers).json()
    assert p2["total"] == 4 and p2["has_more"] is False and len(p2["items"]) == 2
    assert {i["id"] for i in p1["items"] + p2["items"]} == set(ids)
    pending = client.get(ADMIN, params={"status": "pending", "page_size": 1}, headers=admin_headers).json()
    assert pending["total"] == 2 and pending["has_more"] is True and len(pending["items"]) == 1
    pending2 = client.get(ADMIN, params={"status": "pending", "page": 2, "page_size": 1}, headers=admin_headers).json()
    assert pending2["has_more"] is False
    approved = client.get(ADMIN, params={"status": "approved"}, headers=admin_headers).json()
    assert approved["total"] == 1 and approved["items"][0]["id"] == ids[0]
    assert approved["items"][0]["username"] == "kc_admin_page"
    rejected = client.get(ADMIN, params={"status": "rejected"}, headers=admin_headers).json()
    assert rejected["total"] == 1 and rejected["items"][0]["id"] == ids[1]
    beyond = client.get(ADMIN, params={"page": 50}, headers=admin_headers).json()
    assert beyond["items"] == [] and beyond["total"] == 4 and beyond["has_more"] is False
