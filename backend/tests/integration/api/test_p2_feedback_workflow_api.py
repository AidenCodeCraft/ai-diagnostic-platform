"""P2 反馈工作流后端（M5 可指派负责人 + N1「我的反馈与处理结果」）。

覆盖：
- 管理员可指派人员仅返回启用员工（admin/engineer/developer），普通用户/禁用账号
  不出现；query 过滤、limit、未关闭反馈计数口径。
- 分配入口校验目标为可指派活跃员工，拒绝普通客户/禁用/不存在/非法值，且失败时
  原分配保持不变；清空分配保持兼容。
- 「我的反馈」严格按 JWT user_id 隔离，只输出安全白名单字段（不泄露内部审核备注、
  内部知识路径、分配人/审核人等）；分页/状态筛选/空态/非法参数；旧收据接口保留。
"""

from datetime import datetime, timedelta, timezone

from app.database import session as session_module
from app.models import AnswerFeedback, User

CHAT = "/api/v1/feedbacks"
ADMIN = "/api/v1/admin/feedbacks"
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


def _insert_feedback(**overrides):
    db = _db()
    try:
        now = datetime.now(timezone.utc)
        data = {
            "kind": "not_helpful",
            "type_code": "analysis_wrong",
            "type_label": "分析错误",
            "content": "说明",
            "status": "pending",
            "source": "answer",
            "is_active": True,
            "process_status": "open",
            "created_at": now,
            "updated_at": now,
        }
        data.update(overrides)
        record = AnswerFeedback(**data)
        db.add(record)
        db.commit()
        db.refresh(record)
        return record.id
    finally:
        db.close()


def _feedback_assigned_to(feedback_id):
    db = _db()
    try:
        record = db.query(AnswerFeedback).filter(AnswerFeedback.id == feedback_id).first()
        assert record is not None
        return record.assigned_to
    finally:
        db.close()


# ---------------------------------------------------------------------------
# M5 可指派负责人
# ---------------------------------------------------------------------------


def test_assignees_only_active_staff_with_open_counts(client, admin_headers):
    admin_id = _user_id("admin")
    engineer_id = _user_id("engineer")
    customer_id, customer_headers = _register(client, "normalcustomer")

    resp = client.post(
        "/api/v1/users",
        json={
            "username": "disabled_eng",
            "password": STRONG_PW,
            "role": "engineer",
            "is_active": False,
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    disabled_id = resp.json()["id"]

    db = _db()
    try:
        developer = User(
            username="dev_ops",
            email="dev-ops@example.com",
            password_hash="x",
            role="developer",
            is_active=True,
        )
        db.add(developer)
        db.commit()
        db.refresh(developer)
        developer_id = developer.id
    finally:
        db.close()

    base = datetime.now(timezone.utc) - timedelta(hours=2)
    # 计入未关闭数：pending/triaged 且 kind=not_helpful、active、未撤回
    _insert_feedback(
        assigned_to=engineer_id, kind="not_helpful", status="pending",
        process_status="open", is_active=True, user_id=customer_id, created_at=base,
    )
    _insert_feedback(
        assigned_to=engineer_id, kind="not_helpful", status="pending",
        process_status="triaged", is_active=True, user_id=customer_id, created_at=base,
    )
    # 不计入：已关闭/暂不处理/已撤回/有帮助/未分配
    _insert_feedback(
        assigned_to=engineer_id, kind="not_helpful", status="pending",
        process_status="closed", is_active=True, user_id=customer_id, created_at=base,
    )
    _insert_feedback(
        assigned_to=engineer_id, kind="not_helpful", status="pending",
        process_status="ignored", is_active=True, user_id=customer_id, created_at=base,
    )
    _insert_feedback(
        assigned_to=engineer_id, kind="not_helpful", status="withdrawn",
        process_status="open", is_active=False, user_id=customer_id, created_at=base,
    )
    _insert_feedback(
        assigned_to=engineer_id, kind="helpful", status="pending",
        process_status="open", is_active=True, user_id=customer_id, created_at=base,
    )
    _insert_feedback(
        assigned_to=None, kind="not_helpful", status="pending",
        process_status="open", is_active=True, user_id=customer_id, created_at=base,
    )

    resp = client.get(f"{ADMIN}/assignees", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    by_id = {item["id"]: item for item in data["items"]}
    assert set(by_id) == {admin_id, engineer_id, developer_id}
    assert data["total"] == 3
    assert customer_id not in by_id
    assert disabled_id not in by_id
    assert by_id[engineer_id] == {
        "id": engineer_id,
        "username": "engineer",
        "display_name": "engineer",
        "role": "engineer",
        "role_label": "工程师",
        "open_feedback_count": 2,
    }
    assert by_id[admin_id]["open_feedback_count"] == 0
    assert by_id[developer_id] == {
        "id": developer_id,
        "username": "dev_ops",
        "display_name": "dev_ops",
        "role": "developer",
        "role_label": "开发者",
        "open_feedback_count": 0,
    }

    # query：用户名/邮箱子串，大小写不敏感；禁用账号与普通用户不匹配
    resp = client.get(f"{ADMIN}/assignees", params={"query": "ENG"}, headers=admin_headers)
    assert resp.status_code == 200
    assert [i["id"] for i in resp.json()["items"]] == [engineer_id]
    assert resp.json()["total"] == 1
    resp = client.get(
        f"{ADMIN}/assignees", params={"query": "dev-ops@example.com"}, headers=admin_headers,
    )
    assert [i["id"] for i in resp.json()["items"]] == [developer_id]
    resp = client.get(f"{ADMIN}/assignees", params={"query": "normalcustomer"}, headers=admin_headers)
    assert resp.json() == {"items": [], "total": 0}
    # LIKE 通配符按字面处理，不泄露全部员工
    resp = client.get(f"{ADMIN}/assignees", params={"query": "%"}, headers=admin_headers)
    assert resp.json() == {"items": [], "total": 0}

    # limit 只截断 items，total 仍为匹配总数
    resp = client.get(f"{ADMIN}/assignees", params={"limit": 1}, headers=admin_headers)
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1
    assert resp.json()["total"] == 3
    assert client.get(f"{ADMIN}/assignees", params={"limit": 0}, headers=admin_headers).status_code == 422
    assert client.get(f"{ADMIN}/assignees", params={"limit": 201}, headers=admin_headers).status_code == 422

    # 普通用户无权查询可指派人员
    denied = client.get(f"{ADMIN}/assignees", headers=customer_headers)
    assert denied.status_code == 403


def test_workflow_assignment_rejects_non_assignable_and_clears(client, admin_headers):
    admin_id = _user_id("admin")
    engineer_id = _user_id("engineer")
    customer_id, _ = _register(client, "assignee_customer")

    resp = client.post(
        "/api/v1/users",
        json={
            "username": "disabled_assignee",
            "password": STRONG_PW,
            "role": "engineer",
            "is_active": False,
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    disabled_id = resp.json()["id"]

    feedback_id = _insert_feedback(user_id=admin_id)
    url = f"{ADMIN}/fb-{feedback_id}/workflow"

    # 兼容旧逻辑：合法员工 + 流程字段一起更新
    resp = client.patch(
        url,
        json={"assigned_to": engineer_id, "process_status": "triaged"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["assigned_to"] == engineer_id
    assert resp.json()["process_status"] == "triaged"
    assert _feedback_assigned_to(feedback_id) == engineer_id

    # 合法字符串数字也沿用旧行为
    resp = client.patch(
        url, json={"assigned_to": str(admin_id)}, headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["assigned_to"] == admin_id
    assert _feedback_assigned_to(feedback_id) == admin_id

    # 非员工/不存在/禁用 → 明确拒绝且原分配不变
    for bad in (customer_id, disabled_id, 999999):
        resp = client.patch(url, json={"assigned_to": bad}, headers=admin_headers)
        assert resp.status_code == 400, (bad, resp.text)
        assert "处理人员" in resp.json()["detail"]
        assert _feedback_assigned_to(feedback_id) == admin_id
    # 非法类型/非法 ID → 沿用旧校验语义并拒绝
    for bad in (0, -1, True, "abc", [1]):
        resp = client.patch(url, json={"assigned_to": bad}, headers=admin_headers)
        assert resp.status_code == 400, (bad, resp.text)
        assert "管理员用户" in resp.json()["detail"]
        assert _feedback_assigned_to(feedback_id) == admin_id

    # 清空分配保持兼容
    resp = client.patch(url, json={"assigned_to": None}, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["assigned_to"] is None
    assert _feedback_assigned_to(feedback_id) is None

    resp = client.patch(url, json={"assigned_to": engineer_id}, headers=admin_headers)
    assert resp.status_code == 200
    resp = client.patch(url, json={"assigned_to": ""}, headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["assigned_to"] is None
    assert _feedback_assigned_to(feedback_id) is None


# ---------------------------------------------------------------------------
# N1「我的反馈与处理结果」
# ---------------------------------------------------------------------------

ALLOWED_MINE_KEYS = {
    "id",
    "receipt_no",
    "kind",
    "type_code",
    "type_label",
    "content",
    "question",
    "answer_excerpt",
    "session_id",
    "message_id",
    "answer_version",
    "model",
    "source",
    "is_active",
    "status",
    "status_label",
    "process_status",
    "process_label",
    "resolution_type",
    "resolution_label",
    "resolution_note",
    "resolved_at",
    "created_at",
    "updated_at",
    "withdrawn_at",
}

FORBIDDEN_MINE_KEYS = {
    "assigned_to",
    "reviewed_by",
    "reviewed_at",
    "reject_reason",
    "knowledge_doc_id",
    "knowledge_parent_id",
    "knowledge_path_label",
    "golden_sample_id",
    "golden_sample",
    "trace_id",
    "regression_evidence",
    "user_id",
    "username",
    "email",
    "password_hash",
    "session_title",
    "session_model",
}


def _assert_safe_payload(obj):
    if isinstance(obj, dict):
        assert not (set(obj) & FORBIDDEN_MINE_KEYS), set(obj) & FORBIDDEN_MINE_KEYS
        for value in obj.values():
            _assert_safe_payload(value)
    elif isinstance(obj, list):
        for value in obj:
            _assert_safe_payload(value)
    elif obj is not None:
        text = str(obj)
        for sentinel in (
            "内部审核备注-机密",
            "内部/路径/secret",
            "BOB机密反馈内容",
            "BOB问题",
            "admin-only-internal-note",
        ):
            assert sentinel not in text, (sentinel, text)


def test_my_feedback_projection_isolated_and_safe(client):
    alice_id, alice_headers = _register(client, "alice_feedback")
    bob_id, bob_headers = _register(client, "bob_feedback")
    engineer_id = _user_id("engineer")
    now = datetime.now(timezone.utc)

    processed_id = _insert_feedback(
        user_id=alice_id,
        kind="not_helpful",
        status="approved",
        type_code="analysis_wrong",
        type_label="分析错误",
        content="用户可见的补充说明",
        question="设备无法启动",
        answer_excerpt="请先检查供电",
        session_id=11,
        message_id=22,
        answer_version=1,
        model="deepseek-chat",
        source="answer",
        is_active=True,
        process_status="closed",
        resolution_type="knowledge_updated",
        resolution_note="已更新知识库",
        resolved_at=now,
        assigned_to=engineer_id,
        reviewed_by=1,
        reviewed_at=now,
        reject_reason="内部审核备注-机密",
        knowledge_doc_id=777,
        knowledge_parent_id=42,
        knowledge_path_label="内部/路径/secret",
        golden_sample_id=99,
        created_at=now - timedelta(minutes=1),
        updated_at=now,
    )
    pending_id = _insert_feedback(
        user_id=alice_id,
        status="pending",
        process_status="open",
        content="待审说明",
        created_at=now - timedelta(minutes=2),
        updated_at=now - timedelta(minutes=2),
    )
    withdrawn_id = _insert_feedback(
        user_id=alice_id,
        status="withdrawn",
        is_active=False,
        process_status="closed",
        content="撤回说明",
        withdrawn_at=now,
        created_at=now - timedelta(minutes=3),
        updated_at=now - timedelta(minutes=3),
    )
    bob_feedback_id = _insert_feedback(
        user_id=bob_id,
        status="pending",
        process_status="open",
        content="BOB机密反馈内容",
        question="BOB问题",
        created_at=now,
        updated_at=now,
    )

    resp = client.get(f"{CHAT}/mine", headers=alice_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"items", "total", "page", "page_size", "has_more"}
    assert data["total"] == 3
    assert data["page"] == 1
    assert data["page_size"] == 20
    assert data["has_more"] is False
    assert [item["id"] for item in data["items"]] == [processed_id, pending_id, withdrawn_id]
    for item in data["items"]:
        assert set(item) == ALLOWED_MINE_KEYS, set(item) ^ ALLOWED_MINE_KEYS
    _assert_safe_payload(data)

    processed, pending, withdrawn = data["items"]
    assert processed["receipt_no"] == f"FB-{processed_id:06d}"
    assert processed["kind"] == "not_helpful"
    assert processed["type_label"] == "分析错误"
    assert processed["content"] == "用户可见的补充说明"
    assert processed["status"] == "approved"
    assert processed["status_label"] == "已通过"
    assert processed["process_status"] == "closed"
    assert processed["process_label"] == "已关闭"
    assert processed["resolution_type"] == "knowledge_updated"
    assert processed["resolution_label"] == "知识库已更新"
    assert processed["resolution_note"] == "已更新知识库"
    assert processed["resolved_at"] is not None
    assert processed["session_id"] == 11 and processed["message_id"] == 22

    assert pending["status_label"] == "待审核"
    assert pending["process_label"] == "待处理"
    assert pending["resolution_type"] is None and pending["resolution_label"] is None
    assert pending["resolution_note"] is None
    assert withdrawn["status_label"] == "已撤回"
    assert withdrawn["is_active"] is False
    assert withdrawn["withdrawn_at"] is not None

    # 状态筛选
    approved = client.get(f"{CHAT}/mine", params={"status": "approved"}, headers=alice_headers)
    assert approved.status_code == 200
    assert [i["id"] for i in approved.json()["items"]] == [processed_id]
    assert approved.json()["total"] == 1
    filtered_pending = client.get(
        f"{CHAT}/mine", params={"status": "pending"}, headers=alice_headers,
    ).json()
    assert [i["id"] for i in filtered_pending["items"]] == [pending_id]
    filtered_withdrawn = client.get(
        f"{CHAT}/mine", params={"status": "withdrawn"}, headers=alice_headers,
    ).json()
    assert [i["id"] for i in filtered_withdrawn["items"]] == [withdrawn_id]
    assert client.get(f"{CHAT}/mine", params={"status": ""}, headers=alice_headers).json()["total"] == 3

    # 详情按数字 id 与收据号，投影与列表一致
    detail = client.get(f"{CHAT}/mine/{processed_id}", headers=alice_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json() == processed
    by_receipt = client.get(f"{CHAT}/mine/FB-{processed_id:06d}", headers=alice_headers)
    assert by_receipt.status_code == 200
    assert by_receipt.json() == processed
    _assert_safe_payload(detail.json())

    # 跨用户隔离：alice 取 bob 的、bob 取 alice 的都 404，且不回显内容
    for identifier in (bob_feedback_id, 999999, "not-an-id"):
        resp = client.get(f"{CHAT}/mine/{identifier}", headers=alice_headers)
        assert resp.status_code == 404, identifier
        assert "BOB" not in resp.text
    resp = client.get(f"{CHAT}/mine/{processed_id}", headers=bob_headers)
    assert resp.status_code == 404
    assert "已更新知识库" not in resp.text

    # bob 的列表只有自己的记录
    bob_data = client.get(f"{CHAT}/mine", headers=bob_headers).json()
    assert [i["id"] for i in bob_data["items"]] == [bob_feedback_id]
    assert bob_data["total"] == 1
    assert bob_data["items"][0]["content"] == "BOB机密反馈内容"
    assert bob_data["items"][0]["status_label"] == "待审核"
    assert bob_data["items"][0]["process_label"] == "待处理"

    # 旧收据接口保持原形状（含管理字段），不被 /mine 改写
    legacy = client.get(f"{CHAT}/{processed_id}", headers=alice_headers)
    assert legacy.status_code == 200, legacy.text
    legacy_data = legacy.json()
    assert legacy_data["assigned_to"] == engineer_id
    assert legacy_data["golden_sample_id"] == 99


def test_my_feedback_pagination_empty_and_validation(client):
    _, carol_headers = _register(client, "carol_page")
    empty = client.get(f"{CHAT}/mine", headers=carol_headers)
    assert empty.status_code == 200
    assert empty.json() == {
        "items": [], "total": 0, "page": 1, "page_size": 20, "has_more": False,
    }
    empty_filtered = client.get(
        f"{CHAT}/mine", params={"status": "approved"}, headers=carol_headers,
    )
    assert empty_filtered.status_code == 200
    assert empty_filtered.json()["items"] == []
    assert empty_filtered.json()["total"] == 0

    alice_id, alice_headers = _register(client, "alice_page")
    now = datetime.now(timezone.utc)
    ids = [
        _insert_feedback(
            user_id=alice_id,
            content=f"条目{i}",
            created_at=now - timedelta(minutes=i),
            updated_at=now - timedelta(minutes=i),
        )
        for i in range(5)
    ]

    page1 = client.get(
        f"{CHAT}/mine", params={"page": 1, "page_size": 2}, headers=alice_headers,
    )
    assert page1.status_code == 200
    p1 = page1.json()
    assert [i["id"] for i in p1["items"]] == ids[:2]
    assert p1["total"] == 5 and p1["page"] == 1 and p1["page_size"] == 2
    assert p1["has_more"] is True

    p2 = client.get(
        f"{CHAT}/mine", params={"page": 2, "page_size": 2}, headers=alice_headers,
    ).json()
    assert [i["id"] for i in p2["items"]] == ids[2:4]
    assert p2["has_more"] is True

    p3 = client.get(
        f"{CHAT}/mine", params={"page": 3, "page_size": 2}, headers=alice_headers,
    ).json()
    assert [i["id"] for i in p3["items"]] == ids[4:]
    assert p3["has_more"] is False

    p_out = client.get(
        f"{CHAT}/mine", params={"page": 9, "page_size": 2}, headers=alice_headers,
    ).json()
    assert p_out["items"] == [] and p_out["total"] == 5 and p_out["has_more"] is False

    # 状态筛选后 total / has_more 按筛选结果计算
    filtered = client.get(
        f"{CHAT}/mine",
        params={"status": "approved", "page": 1, "page_size": 2},
        headers=alice_headers,
    ).json()
    assert filtered["items"] == [] and filtered["total"] == 0 and filtered["has_more"] is False

    # 非法状态 400；非法分页 422
    assert client.get(f"{CHAT}/mine", params={"status": "bogus"}, headers=alice_headers).status_code == 400
    for params in (
        {"page": 0},
        {"page": -1},
        {"page": "abc"},
        {"page_size": 0},
        {"page_size": 101},
        {"page_size": "abc"},
    ):
        assert client.get(f"{CHAT}/mine", params=params, headers=alice_headers).status_code == 422, params


def test_my_feedback_and_assignees_require_auth(anon_client):
    assert anon_client.get(f"{CHAT}/mine").status_code == 401
    assert anon_client.get(f"{CHAT}/mine/1").status_code == 401
    assert anon_client.get(f"{ADMIN}/assignees").status_code == 401
