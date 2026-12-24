"""黄金集 API 集成测试 —— 标注 → 按角色审核 → 导出。"""

from app.database import session as session_module
from app.models import User
from app.services import AuthService

BASE = "/api/v1/quality/golden-samples"


def _headers_for(role: str, username: str):
    """在测试库里建一个指定角色的用户并签发 token（client fixture 已初始化库）。"""
    db = session_module.create_session()
    try:
        user = User(username=username, role=role, is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        token = AuthService(db)._create_token(user)
        return {"Authorization": f"Bearer {token}"}, user.id
    finally:
        db.close()


def _create(client, headers, **overrides):
    payload = {
        "question": "L10 在 2026-08-02 14:22 黑屏，GPS 不上报",
        "slots": {
            "city": "深圳", "device": "L10", "phenomenon": "黑屏",
            "time_beijing": "2026-08-02 14:22:00", "has_attachment": True,
        },
        "kb_expected": [{"doc_id": 1, "section": "显示异常排查", "pk": "abc"}],
        "expected_conclusion": "answered",
        "category": "黑屏",
        "device_model": "L10",
    }
    payload.update(overrides)
    return client.post(BASE, json=payload, headers=headers)


def test_full_review_flow_over_api(client):
    dev_headers, _ = _headers_for("developer", "dev_api")
    admin_headers, _ = _headers_for("admin", "admin_api")
    engineer_headers, _ = _headers_for("engineer", "qa_api")

    created = _create(client, engineer_headers)
    assert created.status_code == 201, created.text
    sample = created.json()
    sample_id = sample["id"]
    assert sample["status"] == "in_review"
    assert sample["review_chain"] == ["developer", "admin"]
    assert sample["next_reviewer"] == "developer"

    # 研发不能抢先审（链首是 developer，此时 admin 无权）
    jump = client.post(f"{BASE}/{sample_id}/review", json={"approve": True}, headers=admin_headers)
    assert jump.status_code == 403

    first = client.post(f"{BASE}/{sample_id}/review", json={"approve": True}, headers=dev_headers)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "in_review"
    assert first.json()["review_step"] == 1
    assert first.json()["next_reviewer"] == "admin"

    second = client.post(f"{BASE}/{sample_id}/review", json={"approve": True}, headers=admin_headers)
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "approved"
    assert second.json()["approved_by"] is not None

    trail = client.get(f"{BASE}/{sample_id}/reviews", headers=admin_headers)
    assert [row["action"] for row in trail.json()["items"]] == ["submit", "approve", "approve"]


def test_admin_submission_is_approved_immediately(client):
    admin_headers, _ = _headers_for("admin", "admin_direct")

    created = _create(client, admin_headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "approved"
    assert body["review_chain"] == []
    assert body["next_reviewer"] is None


def test_reject_requires_reason_over_api(client):
    dev_headers, _ = _headers_for("developer", "dev_reject")
    engineer_headers, _ = _headers_for("engineer", "qa_reject")

    sample_id = _create(client, engineer_headers).json()["id"]

    bad = client.post(f"{BASE}/{sample_id}/review", json={"approve": False}, headers=dev_headers)
    assert bad.status_code == 400

    rejected = client.post(
        f"{BASE}/{sample_id}/review",
        json={"approve": False, "reason": "期望章节不是这一节"},
        headers=dev_headers,
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"


def test_pending_queue_returns_only_my_turn(client):
    dev_headers, _ = _headers_for("developer", "dev_queue")
    engineer_headers, _ = _headers_for("engineer", "qa_queue")

    sample_id = _create(client, engineer_headers).json()["id"]

    dev_pending = client.get(f"{BASE}/pending", headers=dev_headers)
    assert dev_pending.status_code == 200
    assert [row["id"] for row in dev_pending.json()["items"]] == [sample_id]

    engineer_pending = client.get(f"{BASE}/pending", headers=engineer_headers)
    # 测试角色的待审是「用户提交」的样本，测试自己提交的不该出现在自己队列里
    assert all(row["next_reviewer"] == "engineer" for row in engineer_pending.json()["items"])


def test_unauthenticated_is_rejected(anon_client):
    resp = anon_client.get(BASE)
    assert resp.status_code == 401


def test_pending_queue_paginates(client):
    """待我审核列表支持 page/page_size，翻页返回不同样本且 total 为全量。"""
    dev_headers, _ = _headers_for("developer", "dev_page")
    engineer_headers, _ = _headers_for("engineer", "qa_page")

    for idx in range(3):
        _create(client, engineer_headers, question=f"翻页样本 {idx}")

    first = client.get(f"{BASE}/pending", params={"page": 1, "page_size": 2}, headers=dev_headers)
    assert first.status_code == 200
    assert first.json()["total"] == 3
    assert len(first.json()["items"]) == 2

    second = client.get(f"{BASE}/pending", params={"page": 2, "page_size": 2}, headers=dev_headers)
    assert second.status_code == 200
    assert len(second.json()["items"]) == 1
    ids = {row["id"] for row in first.json()["items"]}
    assert second.json()["items"][0]["id"] not in ids


def test_list_filters_by_question_keyword(client):
    """按问题文本模糊搜索：大小写不敏感、部分词命中、无命中返回空。"""
    admin_headers, _ = _headers_for("admin", "admin_kw")

    _create(client, admin_headers, question="L10 在 2026-08-02 黑屏，GPS 不上报")
    _create(client, admin_headers, question="M20 蓝牙配对失败")
    _create(client, admin_headers, question="GPS 定位漂移")

    hit = client.get(BASE, params={"keyword": "gps"}, headers=admin_headers)
    assert hit.status_code == 200, hit.text
    body = hit.json()
    assert body["total"] == 2
    assert all("GPS" in row["question"] for row in body["items"])

    partial = client.get(BASE, params={"keyword": "黑屏"}, headers=admin_headers)
    assert partial.status_code == 200
    assert partial.json()["total"] == 1

    miss = client.get(BASE, params={"keyword": "不存在的关键词"}, headers=admin_headers)
    assert miss.status_code == 200
    assert miss.json()["total"] == 0
    assert miss.json()["items"] == []


def test_list_keyword_combines_with_status(client):
    """关键词与状态筛选是「与」关系，且关键词跨页统计 total。"""
    admin_headers, _ = _headers_for("admin", "admin_kw_status")

    _create(client, admin_headers, question="L10 黑屏 GPS 不上报")
    _create(client, admin_headers, question="L10 花屏")

    hit = client.get(BASE, params={"keyword": "L10", "status": "approved"}, headers=admin_headers)
    assert hit.status_code == 200, hit.text
    assert hit.json()["total"] == 2

    other_status = client.get(BASE, params={"keyword": "L10", "status": "rejected"}, headers=admin_headers)
    assert other_status.status_code == 200
    assert other_status.json()["total"] == 0


def test_mine_filter_and_creator_name(client):
    """mine=true 只返回当前登录用户创建的样本；每条响应都带创建人用户名。"""
    alice_headers, alice_id = _headers_for("engineer", "alice_mine")
    bob_headers, bob_id = _headers_for("engineer", "bob_mine")

    created = _create(client, alice_headers, question="我创建的样本").json()
    assert created["creator"] == "alice_mine"
    assert created["submitted_by"] == alice_id

    # 换一个用户创建
    _create(client, bob_headers, question="别人创建的样本")

    alice_mine = client.get(BASE, params={"mine": "true"}, headers=alice_headers)
    assert alice_mine.status_code == 200, alice_mine.text
    body = alice_mine.json()
    assert body["total"] == 1
    assert [row["id"] for row in body["items"]] == [created["id"]]

    bob_mine = client.get(BASE, params={"mine": "true"}, headers=bob_headers).json()
    assert bob_mine["total"] == 1
    assert bob_mine["items"][0]["question"] == "别人创建的样本"
    assert bob_mine["items"][0]["creator"] == "bob_mine"

    # 全部样本仍能看到两人的样本，且创建人各自对应
    admin_headers, _ = _headers_for("admin", "admin_mine_view")
    everything = client.get(BASE, params={"page_size": 50}, headers=admin_headers).json()
    by_creator = {row["submitted_by"]: row["creator"] for row in everything["items"]}
    assert by_creator.get(alice_id) == "alice_mine"
    assert by_creator.get(bob_id) == "bob_mine"

    # 单条详情同样带创建人用户名
    detail = client.get(f"{BASE}/{created['id']}", headers=admin_headers)
    assert detail.status_code == 200
    assert detail.json()["creator"] == "alice_mine"


def test_mine_filter_combines_with_status(client):
    """「我创建」按状态分类取数：同一用户不同状态、不同用户同状态互不串。"""
    alice_headers, _ = _headers_for("engineer", "alice_status")
    bob_headers, _ = _headers_for("engineer", "bob_status")

    draft = _create(client, alice_headers, question="alice 草稿", submit=False).json()
    assert draft["status"] == "draft"
    assert draft["creator"] == "alice_status"
    _create(client, alice_headers, question="alice 提交", submit=True)
    _create(client, bob_headers, question="bob 草稿", submit=False)

    alice_drafts = client.get(
        BASE, params={"mine": "true", "status": "draft"}, headers=alice_headers,
    ).json()
    assert [row["question"] for row in alice_drafts["items"]] == ["alice 草稿"]
    assert all(row["creator"] == "alice_status" for row in alice_drafts["items"])

    bob_drafts = client.get(
        BASE, params={"mine": "true", "status": "draft"}, headers=bob_headers,
    ).json()
    assert [row["question"] for row in bob_drafts["items"]] == ["bob 草稿"]
    assert all(row["creator"] == "bob_status" for row in bob_drafts["items"])

    alice_review = client.get(
        BASE, params={"mine": "true", "status": "in_review"}, headers=alice_headers,
    ).json()
    assert [row["question"] for row in alice_review["items"]] == ["alice 提交"]


def test_pending_queue_filters_by_keyword(client):
    """待我审核队列同样支持关键词过滤，且 total 为过滤后的全量。"""
    dev_headers, _ = _headers_for("developer", "dev_kw")
    engineer_headers, _ = _headers_for("engineer", "qa_kw")

    _create(client, engineer_headers, question="L10 黑屏 GPS 不上报")
    _create(client, engineer_headers, question="M20 蓝牙配对失败")

    filtered = client.get(f"{BASE}/pending", params={"keyword": "蓝牙"}, headers=dev_headers)
    assert filtered.status_code == 200, filtered.text
    body = filtered.json()
    assert body["total"] == 1
    assert body["items"][0]["question"] == "M20 蓝牙配对失败"

    unfiltered = client.get(f"{BASE}/pending", headers=dev_headers)
    assert unfiltered.json()["total"] == 2


def test_delete_superseded_sample_only(client):
    """只有已失效的样本能物理删除；其它状态 409，非管理员 403。"""
    admin_headers, _ = _headers_for("admin", "admin_del")
    dev_headers, _ = _headers_for("developer", "dev_del")

    approved_id = _create(client, admin_headers).json()["id"]

    blocked = client.delete(f"{BASE}/{approved_id}", headers=admin_headers)
    assert blocked.status_code == 409, blocked.text
    assert "已失效" in blocked.json()["detail"]

    # 标记失效后即可删除
    superseded = client.post(
        f"{BASE}/{approved_id}/supersede", json={"reason": "知识库已改版"}, headers=admin_headers,
    )
    assert superseded.status_code == 200, superseded.text
    assert superseded.json()["status"] == "superseded"

    forbidden = client.delete(f"{BASE}/{approved_id}", headers=dev_headers)
    assert forbidden.status_code == 403

    deleted = client.delete(f"{BASE}/{approved_id}", headers=admin_headers)
    assert deleted.status_code == 204, deleted.text

    gone = client.get(f"{BASE}/{approved_id}", headers=admin_headers)
    assert gone.status_code == 404


def test_delete_clears_review_trail(client):
    """删除样本时连带清理审核轨迹，避免 sample_reviews 外键挡住删除。"""
    admin_headers, _ = _headers_for("admin", "admin_del_trail")

    sample_id = _create(client, admin_headers).json()["id"]
    trail_before = client.get(f"{BASE}/{sample_id}/reviews", headers=admin_headers)
    assert len(trail_before.json()["items"]) >= 1

    client.post(
        f"{BASE}/{sample_id}/supersede", json={"reason": "过期"}, headers=admin_headers,
    )
    assert client.delete(f"{BASE}/{sample_id}", headers=admin_headers).status_code == 204

    from app.database import session as session_module
    from app.models import SampleReview

    db = session_module.create_session()
    try:
        assert db.query(SampleReview).filter(SampleReview.sample_id == sample_id).count() == 0
    finally:
        db.close()


def test_superseded_sample_can_be_edited_and_resubmitted(client):
    """已失效样本可以编辑，编辑后回到审核链起点重新审核（不会原地复效）。"""
    admin_headers, _ = _headers_for("admin", "admin_edit")
    dev_headers, _ = _headers_for("developer", "dev_edit")
    engineer_headers, _ = _headers_for("engineer", "eng_edit")

    sample_id = _create(client, engineer_headers).json()["id"]
    # 测试角色提交 → 开发审 → 管理员终审，走到已生效，再标记失效
    first = client.post(f"{BASE}/{sample_id}/review", json={"approve": True}, headers=dev_headers)
    assert first.status_code == 200, first.text
    second = client.post(f"{BASE}/{sample_id}/review", json={"approve": True}, headers=admin_headers)
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "approved"

    superseded = client.post(
        f"{BASE}/{sample_id}/supersede", json={"reason": "知识库改版"}, headers=admin_headers,
    )
    assert superseded.status_code == 200, superseded.text
    assert superseded.json()["status"] == "superseded"
    version_before = superseded.json()["sample_version"]

    edited = client.put(
        f"{BASE}/{sample_id}",
        json={"question": "L10 黑屏且 GPS 不上报（已修正表述）", "expected_conclusion": "refused"},
        headers=engineer_headers,
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["question"] == "L10 黑屏且 GPS 不上报（已修正表述）"
    assert body["expected_conclusion"] == "refused"
    # 版本号递增、状态回到审核链起点，而不是继续停留在 superseded
    assert body["sample_version"] == version_before + 1
    assert body["status"] == "in_review"
    assert body["review_step"] == 0
    assert body["approved_by"] is None
    assert body["approved_at"] is None


def test_edit_superseded_rejects_other_user(client):
    """非提交人且非管理员不能编辑别人的已失效样本。"""
    admin_headers, _ = _headers_for("admin", "admin_edit_own")
    engineer_headers, _ = _headers_for("engineer", "eng_edit_own")
    other_headers, _ = _headers_for("engineer", "eng_edit_other")

    sample_id = _create(client, engineer_headers).json()["id"]
    client.post(
        f"{BASE}/{sample_id}/supersede", json={"reason": "过期"}, headers=admin_headers,
    )

    denied = client.put(
        f"{BASE}/{sample_id}", json={"question": "别人改的"}, headers=other_headers,
    )
    assert denied.status_code == 403, denied.text


def test_list_endpoints_carry_snapshot_at(client):
    """列表与待审核队列都随响应返回快照时间，供页面左下角展示。"""
    admin_headers, _ = _headers_for("admin", "admin_snapshot")
    _create(client, admin_headers)

    listing = client.get(BASE, headers=admin_headers)
    assert listing.status_code == 200
    assert listing.json().get("snapshot_at")

    pending = client.get(f"{BASE}/pending", headers=admin_headers)
    assert pending.status_code == 200
    assert pending.json().get("snapshot_at")


def test_serializer_exposes_source_fields_for_manual_samples(client):
    """手工样本在创建/详情/列表/待审响应中都带来源字段：manual + 无反馈 id。"""
    admin_headers, _ = _headers_for("admin", "admin_src_manual")
    dev_headers, _ = _headers_for("developer", "dev_src_manual")
    engineer_headers, _ = _headers_for("engineer", "eng_src_manual")

    created = _create(client, admin_headers, question="手工来源样本")
    assert created.status_code == 201, created.text
    body = created.json()
    sample_id = body["id"]
    assert body["source_type"] == "manual"
    assert body["source_feedback_id"] is None

    detail = client.get(f"{BASE}/{sample_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["source_type"] == "manual"
    assert detail.json()["source_feedback_id"] is None

    listing = client.get(BASE, headers=admin_headers)
    assert listing.status_code == 200, listing.text
    row = next(item for item in listing.json()["items"] if item["id"] == sample_id)
    assert row["source_type"] == "manual"
    assert row["source_feedback_id"] is None

    # 待审队列与列表共用 _serialize_many，也必须带同一组字段。
    pending_id = _create(client, engineer_headers, question="待审来源样本").json()["id"]
    pending = client.get(f"{BASE}/pending", headers=dev_headers)
    assert pending.status_code == 200, pending.text
    pending_row = next(item for item in pending.json()["items"] if item["id"] == pending_id)
    assert pending_row["source_type"] == "manual"
    assert pending_row["source_feedback_id"] is None


def test_serializer_exposes_feedback_origin_and_legacy_null(client):
    """反馈转样本回传 feedback + 原反馈 id；旧/无来源属性对象回退 null。"""
    from app.api.quality.golden_samples import _serialize
    from app.models import GoldenSample

    admin_headers, _ = _headers_for("admin", "admin_src_feedback")
    db = session_module.create_session()
    try:
        legacy = GoldenSample(question="种子来源样本", status="approved", sample_version=1)
        db.add(legacy)
        db.commit()
        db.refresh(legacy)
        # 持久化的旧/种子行由列默认值来源为 manual，且没有原反馈 id。
        assert legacy.source_type == "manual"
        assert legacy.source_feedback_id is None
        legacy_id = legacy.id

        from_feedback = GoldenSample(
            question="反馈转化样本",
            status="approved",
            sample_version=1,
            source_type="feedback",
            source_feedback_id=9876,
        )
        db.add(from_feedback)
        db.commit()
        db.refresh(from_feedback)
        feedback_id = from_feedback.id
    finally:
        db.close()

    detail = client.get(f"{BASE}/{feedback_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["source_type"] == "feedback"
    assert detail.json()["source_feedback_id"] == 9876

    listing = client.get(BASE, headers=admin_headers).json()["items"]
    by_id = {item["id"]: item for item in listing}
    assert by_id[feedback_id]["source_type"] == "feedback"
    assert by_id[feedback_id]["source_feedback_id"] == 9876
    assert by_id[legacy_id]["source_type"] == "manual"
    assert by_id[legacy_id]["source_feedback_id"] is None

    # 未落库的旧对象（无 source_type/source_feedback_id 属性）序列化为 null，不抛错。
    in_memory_legacy = GoldenSample(question="旧对象", status="approved", sample_version=1)
    serialized = _serialize(in_memory_legacy)
    assert serialized["source_type"] is None
    assert serialized["source_feedback_id"] is None
