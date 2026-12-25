"""回答反馈闭环（API 层）：收据 / 版本快照 / 幂等 / 修改撤回 / 管理聚合 / 黄金样本转化。"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

from app.database import session as session_module
from app.models import (
    AdminAuditLog,
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    GoldenSample,
    RegressionRun,
    User,
)
from app.services.quality.regression_evidence import (
    EVIDENCE_METRICS_KEY,
    FAILURE_RERUN,
    FULL_REGRESSION,
    current_replay_config,
)
from app.services.quality.regression_service import record_run

CHAT = "/api/v1/feedbacks"
ADMIN = "/api/v1/admin/feedbacks"


def _seed_conversation(
    model="deepseek-chat",
    assistant_model=None,
    versions=None,
    content="这是当前回答",
    title="USB 不识别",
    user_id=1,
):
    db = session_module.create_session()
    try:
        session = ChatSession(title=title, model=model, user_id=user_id)
        db.add(session)
        db.commit()
        db.refresh(session)
        question = ChatMessage(session_id=session.id, role="user", content="USB 插上没反应怎么办")
        db.add(question)
        db.commit()
        db.refresh(question)
        kwargs = {
            "session_id": session.id,
            "role": "assistant",
            "content": content,
            "model": assistant_model,
        }
        if versions is not None:
            kwargs["versions"] = versions
            kwargs["active_version"] = len(versions) - 1
        answer = ChatMessage(**kwargs)
        db.add(answer)
        db.commit()
        db.refresh(answer)
        return session.id, question.id, answer.id
    finally:
        db.close()


def _insert_feedback(**overrides):
    """直接落库，便于精确控制时间/状态/模型等聚合维度。"""
    db = session_module.create_session()
    try:
        data = {
            "kind": "not_helpful",
            "type_code": "analysis_wrong",
            "type_label": "分析错误",
            "content": "说明",
            "status": "pending",
            "source": "answer",
            "is_active": True,
            "process_status": "open",
            "created_at": datetime.now(timezone.utc).replace(tzinfo=None),
        }
        data.update(overrides)
        record = AnswerFeedback(**data)
        db.add(record)
        db.commit()
        db.refresh(record)
        return record.id
    finally:
        db.close()


def _get_feedback_db(feedback_id):
    db = session_module.create_session()
    try:
        return db.query(AnswerFeedback).filter(AnswerFeedback.id == feedback_id).first()
    finally:
        db.close()


def _record_full_run(
    sample_id, run_id, *, passed=True, tested_config=None, tested_version=None,
    scope=FULL_REGRESSION,
):
    """Record a full-regression run through the production service path."""
    db = session_module.create_session()
    try:
        sample = db.get(GoldenSample, sample_id)
        if tested_config is None:
            tested_config = current_replay_config(db)
        stages = [{"stage": "generation", "passed": passed}]
        if sample is not None and sample.kb_expected:
            stages.append({"stage": "retrieval", "passed": passed})
        row = record_run(
            db,
            metrics={
                "recall_at_5": 1.0, "mrr": 1.0,
                "conclusion_accuracy": 1.0, "negative_rejection_accuracy": 1.0,
            },
            total_samples=1, passed=1, failed=0, status="passed", run_id=run_id,
            pipeline_version=tested_config["pipeline_version"],
            kb_version=tested_config["kb_version"],
            sample_results=[{
                "sample_id": sample_id,
                "sample_version": sample.sample_version if tested_version is None else tested_version,
                "passed": passed,
                "error": None if passed else "conclusion branch mismatch",
                "stages": stages,
            }],
            evidence_scope=scope,
            tested_config=tested_config,
        )
        assert row is not None
        return row.id
    finally:
        db.close()


# ----------------------------------------------------------------------
# 用户侧：提交回执 / 版本快照 / 幂等 / 修改撤回 / 越权
# ----------------------------------------------------------------------


def test_submit_returns_receipt_with_version_snapshot_and_model_fallback(
    client, engineer_headers, admin_headers,
):
    versions = [
        {"content": "旧版本回答", "model": "deepseek-chat"},
        {"content": "最新版本回答", "model": "deepseek-chat"},
    ]
    session_id, _, message_id = _seed_conversation(
        model="deepseek-chat", assistant_model=None, versions=versions, content="最新版本回答",
        user_id=2,
    )
    resp = client.post(
        f"{CHAT}",
        json={
            "kind": "not_helpful",
            "session_id": session_id,
            "message_id": message_id,
            "type_code": "analysis_wrong",
            "content": " 回答没有定位到供电不足 ",
            "answer_version": 0,
        },
        headers=engineer_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["kind"] == "not_helpful"
    assert body["status"] == "pending"
    assert body["duplicate"] is False
    assert body["receipt_no"] == f"FB-{body['id']:06d}"
    assert body["created_at"]
    assert body["answer_excerpt"] == "旧版本回答"
    assert body["answer_version"] == 0
    assert body["model"] == "deepseek-chat"  # message.model 为空 → 回退会话 model
    assert body["source"] == "answer"
    assert body["is_active"] is True
    assert body["process_status"] == "open"
    assert body["content"] == "回答没有定位到供电不足"

    # 字符串版本条目按版本下标生效；显式 model 覆盖默认解析
    session2, _, message2 = _seed_conversation(
        model="qwen-plus", versions=["字符串旧版", "字符串新版"], content="字符串新版", title="第二会话",
        user_id=2,
    )
    resp2 = client.post(
        f"{CHAT}",
        json={
            "kind": "not_helpful",
            "session_id": session2,
            "message_id": message2,
            "type_code": "other",
            "answer_version": 0,
            "model": "explicit-model",
        },
        headers=engineer_headers,
    )
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert body2["answer_excerpt"] == "字符串旧版"
    assert body2["model"] == "explicit-model"

    # 收据列表：本人、倒序、按会话过滤
    receipts = client.get(f"{CHAT}/receipts", headers=engineer_headers)
    assert receipts.status_code == 200, receipts.text
    listed = receipts.json()
    assert listed["total"] == 2
    assert [item["id"] for item in listed["items"]] == [body2["id"], body["id"]]
    required_fields = {
        "id", "receipt_no", "kind", "status", "type_code", "type_label", "content",
        "question", "answer_excerpt", "session_id", "message_id", "answer_version",
        "model", "source", "is_active", "process_status", "golden_sample_id",
        "created_at", "updated_at",
    }
    assert required_fields <= set(listed["items"][1].keys())
    filtered = client.get(
        f"{CHAT}/receipts?session_id={session_id}", headers=engineer_headers,
    ).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["receipt_no"] == body["receipt_no"]

    # 收据号查询详情
    detail = client.get(f"{CHAT}/{body['receipt_no']}", headers=engineer_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == body["id"]
    assert detail.json()["question"] == "USB 插上没反应怎么办"

    # 管理员列表也能看到新字段
    queue = client.get(ADMIN, headers=admin_headers)
    assert queue.status_code == 200, queue.text
    item = next(i for i in queue.json()["items"] if i["raw_id"] == body["id"])
    assert item["source"] == "feedback"  # 兼容既有前端/断言
    assert item["feedback_source"] == "answer"
    assert item["receipt_no"] == body["receipt_no"]
    assert item["answer_version"] == 0
    assert item["model"] == "deepseek-chat"
    assert item["process_status"] == "open"
    assert item["is_active"] is True
    assert item["age_days"] == 0
    for key in (
        "assigned_to", "resolution_type", "resolution_note", "golden_sample_id",
        "resolved_at", "updated_at",
    ):
        assert key in item


def test_helpful_is_deduplicated_and_revived_after_withdraw(
    client, engineer_headers, admin_headers,
):
    session_id, _, message_id = _seed_conversation(user_id=2)
    payload = {"kind": "helpful", "session_id": session_id, "message_id": message_id}
    first = client.post(CHAT, json=payload, headers=engineer_headers).json()
    assert first["status"] == "approved"
    assert first["duplicate"] is False
    second = client.post(CHAT, json=payload, headers=engineer_headers).json()
    assert second["duplicate"] is True
    assert second["id"] == first["id"]
    assert second["status"] == "approved"

    withdrawn = client.delete(f"{CHAT}/{first['receipt_no']}", headers=engineer_headers)
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json() == {
        "ok": True, "id": first["id"], "receipt_no": first["receipt_no"], "status": "withdrawn",
    }
    revoked = client.get(f"{CHAT}/{first['id']}", headers=engineer_headers).json()
    assert revoked["is_active"] is False
    assert revoked["status"] == "withdrawn"
    assert revoked["withdrawn_at"] is not None

    # 已撤回不可修改
    patch = client.patch(
        f"{CHAT}/{first['id']}", json={"content": "撤回后改"}, headers=engineer_headers,
    )
    assert patch.status_code == 409, patch.text

    revived = client.post(CHAT, json=payload, headers=engineer_headers).json()
    assert revived["duplicate"] is True
    assert revived["id"] == first["id"]
    assert revived["status"] == "approved"
    assert revived["is_active"] is True
    assert revived["withdrawn_at"] is None

    receipts = client.get(f"{CHAT}/receipts", headers=engineer_headers).json()
    assert receipts["total"] == 1
    stats = client.get(f"{ADMIN}/stats?days=30", headers=admin_headers).json()
    assert stats["summary"]["helpful"] == 1
    assert stats["summary"]["not_helpful"] == 0


def test_not_helpful_same_content_is_idempotent_and_new_content_rejects_old(client, engineer_headers):
    session_id, _, message_id = _seed_conversation(user_id=2)
    base = {
        "kind": "not_helpful",
        "session_id": session_id,
        "message_id": message_id,
        "type_code": "analysis_wrong",
        "content": "定位不对",
        "answer_version": 1,
    }
    first = client.post(CHAT, json=base, headers=engineer_headers)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["duplicate"] is False

    repeat = client.post(CHAT, json=base, headers=engineer_headers)
    assert repeat.status_code == 200, repeat.text
    repeat_body = repeat.json()
    assert repeat_body["duplicate"] is True
    assert repeat_body["id"] == first_body["id"]
    assert repeat_body["receipt_no"] == first_body["receipt_no"]
    receipts = client.get(f"{CHAT}/receipts", headers=engineer_headers).json()
    assert receipts["total"] == 1

    changed = dict(base, content="定位不对，还漏了电源检查")
    second = client.post(CHAT, json=changed, headers=engineer_headers)
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["duplicate"] is False
    assert second_body["id"] != first_body["id"]
    assert _get_feedback_db(first_body["id"]).status == "rejected"
    assert _get_feedback_db(second_body["id"]).status == "pending"

    # 不同 answer_version 视为不同反馈
    version_changed = dict(changed, answer_version=3)
    third = client.post(CHAT, json=version_changed, headers=engineer_headers).json()
    assert third["duplicate"] is False
    assert third["id"] not in (first_body["id"], second_body["id"])


def test_user_can_modify_own_feedback_but_not_after_approved_or_by_other_user(
    client, engineer_headers, admin_headers,
):
    versions = [
        {"content": "旧回答"},
        {"content": "新回答"},
    ]
    session_id, _, message_id = _seed_conversation(
        versions=versions, content="新回答", user_id=2,
    )
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful",
            "session_id": session_id,
            "message_id": message_id,
            "type_code": "analysis_wrong",
            "content": "原始说明",
            "answer_version": 0,
        },
        headers=engineer_headers,
    ).json()
    feedback_id = created["id"]

    patched = client.patch(
        f"{CHAT}/{feedback_id}",
        json={"type_code": "other", "content": "补充后的说明", "answer_version": 1},
        headers=engineer_headers,
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["type_code"] == "other"
    assert body["type_label"] == "其他"
    assert body["content"] == "补充后的说明"
    assert body["answer_version"] == 1
    assert body["answer_excerpt"] == "新回答"
    assert body["status"] == "pending"

    bad_type = client.patch(
        f"{CHAT}/{feedback_id}", json={"type_code": "not_exists"}, headers=engineer_headers,
    )
    assert bad_type.status_code == 400, bad_type.text
    bad_version = client.patch(
        f"{CHAT}/{feedback_id}", json={"answer_version": -1}, headers=engineer_headers,
    )
    assert bad_version.status_code == 400, bad_version.text
    bad_field = client.patch(
        f"{CHAT}/{feedback_id}", json={"status": "approved"}, headers=engineer_headers,
    )
    assert bad_field.status_code == 400, bad_field.text

    # 越权：admin 不是反馈所有者，统一 404
    assert client.get(f"{CHAT}/{feedback_id}", headers=admin_headers).status_code == 404
    assert client.get(f"{CHAT}/FB-{feedback_id:06d}", headers=admin_headers).status_code == 404
    assert client.patch(
        f"{CHAT}/{feedback_id}", json={"content": "越权"}, headers=admin_headers,
    ).status_code == 404
    assert client.delete(f"{CHAT}/{feedback_id}", headers=admin_headers).status_code == 404
    assert client.get(f"{CHAT}/999999", headers=engineer_headers).status_code == 404
    assert client.get(f"{CHAT}/not-an-id", headers=engineer_headers).status_code == 404

    # 审核通过后不可修改
    db = session_module.create_session()
    try:
        record = db.query(AnswerFeedback).filter(AnswerFeedback.id == feedback_id).first()
        record.status = "approved"
        db.commit()
    finally:
        db.close()
    locked = client.patch(
        f"{CHAT}/{feedback_id}", json={"content": "通过后再改"}, headers=engineer_headers,
    )
    assert locked.status_code == 409, locked.text

    # 有帮助仅允许更新补充说明
    helpful = client.post(
        CHAT,
        json={"kind": "helpful", "session_id": session_id, "message_id": message_id},
        headers=engineer_headers,
    ).json()
    helpful_ok = client.patch(
        f"{CHAT}/{helpful['id']}", json={"content": "补充说明"}, headers=engineer_headers,
    )
    assert helpful_ok.status_code == 200, helpful_ok.text
    assert helpful_ok.json()["content"] == "补充说明"
    helpful_bad = client.patch(
        f"{CHAT}/{helpful['id']}", json={"type_code": "other"}, headers=engineer_headers,
    )
    assert helpful_bad.status_code == 400, helpful_bad.text


def test_withdraw_is_soft_and_idempotent_and_excluded_from_admin_default(
    client, engineer_headers, admin_headers,
):
    session_id, _, message_id = _seed_conversation(user_id=2)
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful",
            "session_id": session_id,
            "message_id": message_id,
            "type_code": "analysis_wrong",
            "content": "需要撤回",
        },
        headers=engineer_headers,
    ).json()
    feedback_id = created["id"]

    first = client.delete(f"{CHAT}/{feedback_id}", headers=engineer_headers)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["status"] == "withdrawn"
    assert first_body["ok"] is True
    second = client.delete(f"{CHAT}/fb-{feedback_id}", headers=engineer_headers)
    assert second.status_code == 200, second.text
    assert second.json() == first_body

    record = _get_feedback_db(feedback_id)
    assert record.is_active is False
    assert record.status == "withdrawn"
    assert record.withdrawn_at is not None
    assert record.updated_at is not None
    # 软撤回：记录仍在，可查收据
    detail = client.get(f"{CHAT}/{feedback_id}", headers=engineer_headers).json()
    assert detail["status"] == "withdrawn" and detail["is_active"] is False
    receipts = client.get(f"{CHAT}/receipts", headers=engineer_headers).json()
    assert receipts["total"] == 1
    assert receipts["items"][0]["status"] == "withdrawn"

    default_list = client.get(ADMIN, headers=admin_headers).json()
    assert default_list["total"] == 0
    withdrawn_list = client.get(f"{ADMIN}?status=withdrawn", headers=admin_headers).json()
    assert withdrawn_list["total"] == 1
    assert withdrawn_list["items"][0]["is_active"] is False


# ----------------------------------------------------------------------
# 管理侧：列表过滤 / 聚合 / 流程 / 黄金样本
# ----------------------------------------------------------------------


def test_admin_list_filters_and_exposes_new_fields(client, admin_headers):
    engineer_headers = admin_headers  # 该用例所有提交与后台操作均由管理员完成
    s1, _, m1 = _seed_conversation(model="deepseek-chat", title="会话一")
    s2, _, m2 = _seed_conversation(model="qwen-plus", title="会话二")
    answer_item = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": s1, "message_id": m1,
            "type_code": "analysis_wrong", "content": "answer 来源",
        },
        headers=engineer_headers,
    ).json()
    platform_item = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": s2, "message_id": m2,
            "type_code": "other", "content": "平台来源", "source": "platform",
        },
        headers=engineer_headers,
    ).json()
    helpful = client.post(
        CHAT,
        json={"kind": "helpful", "session_id": s1, "message_id": m1},
        headers=engineer_headers,
    ).json()
    # 一条进入 triaged 流程
    flow = client.patch(
        f"{ADMIN}/{answer_item['id']}/workflow",
        json={"process_status": "triaged", "assigned_to": 1},
        headers=engineer_headers,
    )
    assert flow.status_code == 200, flow.text

    all_items = client.get(f"{ADMIN}?page=1&page_size=50", headers=engineer_headers).json()
    assert all_items["total"] == 2
    assert all_items["page"] == 1 and all_items["page_size"] == 50
    assert all(item["kind"] == "not_helpful" for item in all_items["items"])

    by_source = client.get(f"{ADMIN}?source=platform", headers=engineer_headers).json()
    assert by_source["total"] == 1
    assert by_source["items"][0]["id"] == f"fb-{platform_item['id']}"
    assert by_source["items"][0]["feedback_source"] == "platform"

    by_model = client.get(f"{ADMIN}?model=qwen-plus", headers=engineer_headers).json()
    assert by_model["total"] == 1
    assert by_model["items"][0]["model"] == "qwen-plus"

    by_process = client.get(f"{ADMIN}?process_status=triaged", headers=engineer_headers).json()
    assert by_process["total"] == 1
    assert by_process["items"][0]["assigned_to"] == 1
    assert by_process["items"][0]["process_status"] == "triaged"

    by_process_open = client.get(f"{ADMIN}?process_status=open", headers=engineer_headers).json()
    assert [item["id"] for item in by_process_open["items"]] == [f"fb-{platform_item['id']}"]

    # 有帮助不进审核列表；平台记录也不污染 answer 统计
    assert all(item["id"] != f"fb-{helpful['id']}" for item in all_items["items"])
    stats = client.get(f"{ADMIN}/stats?days=30", headers=engineer_headers).json()
    assert stats["summary"]["not_helpful"] == 1
    # helpful 来自 answer 来源且 active，计入；平台来源的那条（not_helpful）不计入
    assert stats["summary"]["helpful"] == 1
    assert stats["summary"]["platform_total"] == 1

    # 时间范围筛选（与前端「反馈时间范围」一致，按滚动自然日）：把平台那条改到 10 天前
    db = session_module.create_session()
    try:
        old = db.query(AnswerFeedback).filter(AnswerFeedback.id == platform_item["id"]).first()
        old.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=10)
        db.commit()
    finally:
        db.close()
    recent_7 = client.get(f"{ADMIN}?days=7", headers=engineer_headers).json()
    assert recent_7["total"] == 1
    assert recent_7["items"][0]["id"] == f"fb-{answer_item['id']}"
    recent_30 = client.get(f"{ADMIN}?days=30", headers=engineer_headers).json()
    assert recent_30["total"] == 2
    all_time = client.get(f"{ADMIN}?days=0", headers=engineer_headers).json()
    assert all_time["total"] == 2


def test_admin_clusters_aggregates_active_answer_feedback(client, admin_headers):
    engineer_headers = admin_headers
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db = session_module.create_session()
    try:
        sample = GoldenSample(
            question="标准问题", status="draft", source_type="feedback", sample_version=1,
        )
        db.add(sample)
        db.commit()
        db.refresh(sample)
        sample_id = sample.id
    finally:
        db.close()

    helpful_id = _insert_feedback(
        kind="helpful", type_code=None, type_label=None, status="approved",
        model="deepseek-chat", message_id=10, process_status="open",
        created_at=now - timedelta(hours=1),
    )  # noqa: F841
    _insert_feedback(
        type_code="analysis_wrong", status="pending", model="deepseek-chat",
        message_id=10, process_status="open", created_at=now - timedelta(hours=1),
    )
    _insert_feedback(
        type_code="analysis_wrong", status="pending", model="qwen-plus",
        message_id=11, process_status="planned", created_at=now - timedelta(days=2),
    )
    _insert_feedback(
        type_code="device_wrong", status="approved", model="deepseek-chat",
        message_id=12, process_status="closed", created_at=now - timedelta(days=10),
        golden_sample_id=sample_id, resolution_type="regression_passed",
    )
    _insert_feedback(
        type_code="analysis_wrong", status="rejected", model=None,
        message_id=None, session_id=5, process_status="triaged",
        created_at=now - timedelta(days=5),
    )
    # 不计入：平台来源、已撤回
    _insert_feedback(
        type_code="analysis_wrong", source="platform", status="pending",
        model="deepseek-chat", message_id=10, created_at=now - timedelta(hours=1),
    )
    _insert_feedback(
        type_code="analysis_wrong", source="answer", status="withdrawn", is_active=False,
        model="deepseek-chat", message_id=10, created_at=now - timedelta(hours=1),
    )
    _insert_feedback(
        type_code="other", source="platform", status="approved", kind="helpful",
        type_label="其他", model="deepseek-chat", created_at=now - timedelta(hours=1),
    )

    resp = client.get(f"{ADMIN}/clusters?days=30&source=answer", headers=engineer_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["window_days"] == 30
    assert body["since"] is not None
    assert body["total"] == 5
    assert body["helpful_total"] == 1
    assert body["negative_total"] == 4

    clusters = {item["type_code"]: item for item in body["clusters"]}
    assert set(clusters.keys()) == {"analysis_wrong", "device_wrong"}
    analysis = clusters["analysis_wrong"]
    assert analysis["type_label"] == "分析错误"
    assert analysis["count"] == 3
    assert analysis["pending"] == 2
    assert analysis["approved"] == 0
    assert analysis["rejected"] == 1
    # pending/open 只认 process_status 恰为 open；planned/triaged 不算 open
    assert analysis["open"] == 1
    assert analysis["closed"] == 0
    assert analysis["top_model"] == "deepseek-chat"
    # 只计带 message_id 的反馈：analysis_wrong 为 message 10/11，两条；
    # 无 message_id 的 session 维度记录不计入消息影响面。
    assert analysis["affected_messages"] == 2
    assert analysis["delta_7d"] == 3
    device = clusters["device_wrong"]
    assert device["count"] == 1
    assert device["approved"] == 1
    assert device["closed"] == 1
    assert device["top_model"] == "deepseek-chat"
    assert device["delta_7d"] == -1  # 仅落在前 7 天

    by_model = {item["model"]: item for item in body["by_model"]}
    assert set(by_model.keys()) == {"deepseek-chat", "qwen-plus", "未知模型"}
    assert by_model["deepseek-chat"] == {
        "model": "deepseek-chat", "count": 3, "pending": 1, "helpful": 1, "negative": 2,
    }
    assert by_model["qwen-plus"] == {
        "model": "qwen-plus", "count": 1, "pending": 1, "helpful": 0, "negative": 1,
    }
    assert by_model["未知模型"]["count"] == 1

    by_status = {item["status"]: item["count"] for item in body["by_process_status"]}
    # 处置流程只统计无帮助反馈（helpful 没有闭环流程，不计入「待闭环」）
    assert by_status == {"open": 1, "planned": 1, "closed": 1, "triaged": 1}

    aging = {item["key"]: item["count"] for item in body["aging"]}
    assert aging == {"0-1d": 1, "1-3d": 1, "3-7d": 1, "7d+": 1}

    assert body["golden_linked"] == 1
    assert body["regression_linked"] == 1
    assert body["closed"] == 1
    assert body["affected_messages"] == 3  # message 10/11/12，不再把 session 5 当消息
    assert body["affected_sessions"] == 1
    assert body["recent_7d"] == 3
    assert body["previous_7d"] == 1
    assert body["delta_7d"] == 2
    assert [gap["type_code"] for gap in body["knowledge_gaps"]] == [
        "analysis_wrong", "device_wrong",
    ]

    # days=3 只保留近 3 天：A/B/C
    window = client.get(f"{ADMIN}/clusters?days=3", headers=engineer_headers).json()
    assert window["total"] == 3
    assert window["negative_total"] == 2
    assert window["golden_linked"] == 0
    # days=0：全部时间
    all_time = client.get(f"{ADMIN}/clusters?days=0", headers=engineer_headers).json()
    assert all_time["since"] is None
    assert all_time["total"] == 5
    # 仅支持 answer 来源聚合
    bad = client.get(f"{ADMIN}/clusters?source=platform", headers=engineer_headers)
    assert bad.status_code == 400, bad.text


def test_workflow_updates_status_audit_and_guards_close(client, admin_headers):
    engineer_headers = admin_headers
    session_id, _, message_id = _seed_conversation()
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_id, "message_id": message_id,
            "type_code": "analysis_wrong", "content": "流程测试",
        },
        headers=engineer_headers,
    ).json()
    item_id = created["id"]

    resp = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "triaged", "assigned_to": 1},
        headers=engineer_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["process_status"] == "triaged"
    assert body["assigned_to"] == 1
    assert body["resolved_at"] is None

    invalid = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "done"},
        headers=engineer_headers,
    )
    assert invalid.status_code == 400, invalid.text
    bad_assign = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"assigned_to": "abc"},
        headers=engineer_headers,
    )
    assert bad_assign.status_code == 400, bad_assign.text

    # ignored 必须带处理说明
    no_note = client.patch(
        f"{ADMIN}/{item_id}/workflow", json={"process_status": "ignored"}, headers=engineer_headers,
    )
    assert no_note.status_code == 400, no_note.text
    ignored = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "ignored", "resolution_note": "重复反馈，暂不处理"},
        headers=engineer_headers,
    )
    assert ignored.status_code == 200, ignored.text
    ignored_body = ignored.json()
    assert ignored_body["process_status"] == "ignored"
    assert ignored_body["resolution_note"] == "重复反馈，暂不处理"
    assert ignored_body["resolved_at"] is not None

    # 重新打开清空 resolved_at
    reopened = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "verifying"},
        headers=engineer_headers,
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["resolved_at"] is None
    assert reopened.json()["process_status"] == "verifying"

    # 新进入 closed 必须显式提交合法处置类型
    no_type = client.patch(
        f"{ADMIN}/{item_id}/workflow", json={"process_status": "closed"}, headers=engineer_headers,
    )
    assert no_type.status_code == 400, no_type.text
    empty_type = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "closed", "resolution_type": ""},
        headers=engineer_headers,
    )
    assert empty_type.status_code == 400, empty_type.text

    # 自报回归通过仍须真实强证据 → 409；人工关闭必须填写说明 → 400
    no_regression = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "closed", "resolution_type": "regression_passed"},
        headers=engineer_headers,
    )
    assert no_regression.status_code == 409, no_regression.text
    no_manual_note = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={
            "process_status": "closed", "resolution_type": "knowledge_updated",
            "resolution_note": "  ",
        },
        headers=engineer_headers,
    )
    assert no_manual_note.status_code == 400, no_manual_note.text

    # 人工类型 + 说明即可关闭，无黄金样本/回归证据不再阻断
    manual_closed = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={
            "process_status": "closed", "resolution_type": "knowledge_updated",
            "resolution_note": "已更新知识库并人工复核",
        },
        headers=engineer_headers,
    )
    assert manual_closed.status_code == 200, manual_closed.text
    manual_body = manual_closed.json()
    assert manual_body["process_status"] == "closed"
    assert manual_body["resolution_type"] == "knowledge_updated"
    assert manual_body["resolution_note"] == "已更新知识库并人工复核"
    assert manual_body["golden_sample_id"] is None
    assert manual_body["resolved_at"] is not None
    assert manual_body["regression_evidence"] is None

    # 重新打开后清空 resolved_at、保留历史说明；关闭结论不锁死后续维护
    reopened_manual = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "verifying"},
        headers=engineer_headers,
    )
    assert reopened_manual.status_code == 200, reopened_manual.text
    assert reopened_manual.json()["process_status"] == "verifying"
    assert reopened_manual.json()["resolved_at"] is None

    # 审计写入 feedback.workflow
    db = session_module.create_session()
    try:
        logs = db.query(AdminAuditLog).filter(AdminAuditLog.action == "feedback.workflow").all()
        assert len(logs) >= 3
        assert all(str(log.target_id) == str(item_id) for log in logs)
    finally:
        db.close()

    detail = client.get(f"{ADMIN}/{item_id}", headers=engineer_headers).json()
    assert detail["process_status"] == "verifying"
    assert detail["model"] == "deepseek-chat"
    assert detail["session_model"] == "deepseek-chat"
    assert "golden_sample" in detail


def test_convert_to_golden_sample_is_idempotent_and_sets_main_data(client, admin_headers):
    engineer_headers = admin_headers
    session_id, _, message_id = _seed_conversation(
        model="deepseek-chat", versions=[{"content": "错误回答 A"}, {"content": "错误回答 B"}],
        content="错误回答 B", title="黄金样本来源会话",
    )
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_id, "message_id": message_id,
            "type_code": "analysis_wrong", "content": "用户指出的错误",
            "answer_version": 1,
        },
        headers=engineer_headers,
    ).json()
    item_id = created["id"]

    resp = client.post(
        f"{ADMIN}/{item_id}/golden-sample",
        json={
            "expected_answer": "正确的标准答案", "category": "USB", "device_model": "Model-X",
        },
        headers=engineer_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["created"] is True
    sample = body["sample"]
    assert sample["question"] == "USB 插上没反应怎么办"
    assert sample["status"] == "draft"
    assert sample["sample_version"] == 1
    assert sample["source_type"] == "feedback"
    assert sample["source_feedback_id"] == item_id
    assert sample["expected_answer"] == "正确的标准答案"
    assert sample["category"] == "USB"
    assert sample["device_model"] == "Model-X"
    assert sample["trace_id"] is None
    feedback = body["feedback"]
    assert feedback["golden_sample_id"] == sample["id"]
    assert feedback["resolution_type"] == "golden_sample_created"
    assert feedback["process_status"] == "planned"
    assert feedback["answer_version"] == 1

    db = session_module.create_session()
    try:
        row = db.query(GoldenSample).filter(GoldenSample.id == sample["id"]).first()
        assert row is not None
        assert row.source_type == "feedback"
        assert row.source_feedback_id == item_id
        assert row.expected_answer == "正确的标准答案"
        assert row.expected_answer != created["answer_excerpt"]  # 不拿错误回答当标准答案
        assert row.question == "USB 插上没反应怎么办"
        assert row.status == "draft"
    finally:
        db.close()

    # 幂等：再次调用返回既有样本且不覆盖 main data
    again = client.post(
        f"{ADMIN}/{item_id}/golden-sample",
        json={"expected_answer": "试图覆盖的答案"},
        headers=engineer_headers,
    )
    assert again.status_code == 200, again.text
    again_body = again.json()
    assert again_body["created"] is False
    assert again_body["sample"]["id"] == sample["id"]
    assert again_body["sample"]["expected_answer"] == "正确的标准答案"
    assert again_body["feedback"]["golden_sample_id"] == sample["id"]
    db = session_module.create_session()
    try:
        assert db.query(GoldenSample).filter(
            GoldenSample.source_feedback_id == item_id,
        ).count() == 1
    finally:
        db.close()

    # 详情附带黄金样本摘要/关联
    detail = client.get(f"{ADMIN}/{item_id}", headers=engineer_headers).json()
    assert detail["golden_sample_id"] == sample["id"]
    assert detail["golden_sample_status"] == "draft"
    assert detail["golden_sample_version"] == 1
    assert detail["golden_sample"]["id"] == sample["id"]
    assert detail["session_model"] == "deepseek-chat"
    assert detail["trace_id"] is None

    # 已在 verifying 时二次转换不退回 planned
    moved = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "verifying"},
        headers=engineer_headers,
    )
    assert moved.status_code == 200, moved.text
    third = client.post(f"{ADMIN}/{item_id}/golden-sample", json={}, headers=engineer_headers).json()
    assert third["created"] is False
    assert third["feedback"]["process_status"] == "verifying"

    # 只有草稿样本、无真实通过回归记录时，自报 regression_passed 被拒
    no_evidence = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "closed", "resolution_type": "regression_passed"},
        headers=engineer_headers,
    )
    assert no_evidence.status_code == 409, no_evidence.text
    # 伪造一条失败回归也不能关闭
    db = session_module.create_session()
    try:
        sample_row = db.query(GoldenSample).filter(GoldenSample.id == sample["id"]).one()
        sample_time = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        sample_row.status = "approved"
        sample_row.approved_at = sample_time
        sample_row.updated_at = sample_time
        db.add(RegressionRun(
            run_id="reg-failed-before-close", status="failed", total_samples=1,
            passed=0, failed=1, started_at=sample_time, finished_at=sample_time,
            metrics={}, failure_detail=[{"sample_id": sample["id"]}],
        ))
        db.commit()
    finally:
        db.close()
    failed_evidence = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "closed", "resolution_type": "regression_passed"},
        headers=engineer_headers,
    )
    assert failed_evidence.status_code == 409, failed_evidence.text
    # 最新回归有该样本的逐样本证据，且发生在样本通过之后，才允许关闭
    _record_full_run(sample["id"], "reg-passed-close")
    closed = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "closed", "resolution_type": "regression_passed"},
        headers=engineer_headers,
    )
    assert closed.status_code == 200, closed.text
    closed_body = closed.json()
    assert closed_body["process_status"] == "closed"
    assert closed_body["resolved_at"] is not None
    assert closed_body["golden_sample_id"] == sample["id"]


def test_convert_without_expected_answer_does_not_use_wrong_answer(client, admin_headers):
    engineer_headers = admin_headers
    session_id, _, message_id = _seed_conversation(content="这是错误回答")
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_id, "message_id": message_id,
            "type_code": "analysis_wrong", "content": "没有帮助",
        },
        headers=engineer_headers,
    ).json()
    resp = client.post(f"{ADMIN}/{created['id']}/golden-sample", json={}, headers=engineer_headers)
    assert resp.status_code == 200, resp.text
    sample = resp.json()["sample"]
    assert sample["expected_answer"] in (None, "")
    assert sample["expected_answer"] != "这是错误回答"

    # 有帮助反馈不能转黄金样本
    helpful = client.post(
        CHAT,
        json={"kind": "helpful", "session_id": session_id, "message_id": message_id},
        headers=engineer_headers,
    ).json()
    bad = client.post(
        f"{ADMIN}/{helpful['id']}/golden-sample", json={}, headers=engineer_headers,
    )
    assert bad.status_code == 400, bad.text

    # 已撤回不可转
    client.delete(f"{CHAT}/{created['id']}", headers=engineer_headers)
    revoked = client.post(
        f"{ADMIN}/{created['id']}/golden-sample", json={}, headers=engineer_headers,
    )
    assert revoked.status_code == 409, revoked.text


# ----------------------------------------------------------------------
# 统计口径：仅 active answer，排除 mock 与平台/撤回
# ----------------------------------------------------------------------


def test_stats_only_counts_active_answer_and_excludes_mock(
    client, engineer_headers, admin_headers,
):
    # mock 会话：提交的反馈模型继承为 mock，应被统计排除
    mock_session, _, mock_msg = _seed_conversation(
        model="mock", title="演示会话", user_id=2,
    )
    for payload in (
        {"kind": "helpful", "session_id": mock_session, "message_id": mock_msg},
        {
            "kind": "not_helpful", "session_id": mock_session, "message_id": mock_msg,
            "type_code": "analysis_wrong", "content": "mock 无帮助",
        },
    ):
        r = client.post(CHAT, json=payload, headers=engineer_headers)
        assert r.status_code == 200, r.text
        assert r.json()["model"] == "mock"

    deepseek_session, _, deepseek_msg = _seed_conversation(
        model="deepseek-chat", title="真实会话", user_id=2,
    )
    for payload in (
        {"kind": "helpful", "session_id": deepseek_session, "message_id": deepseek_msg},
        {"kind": "helpful", "session_id": deepseek_session, "message_id": deepseek_msg},
        {
            "kind": "not_helpful", "session_id": deepseek_session, "message_id": deepseek_msg,
            "type_code": "analysis_wrong", "content": "真实无帮助",
        },
    ):
        r = client.post(CHAT, json=payload, headers=engineer_headers)
        assert r.status_code == 200, r.text

    # 撤回的一条真实反馈不计入
    session_extra, _, msg_extra = _seed_conversation(
        model="deepseek-chat", title="撤回会话", user_id=2,
    )
    to_withdraw = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_extra, "message_id": msg_extra,
            "type_code": "other", "content": "会被撤回",
        },
        headers=engineer_headers,
    ).json()
    client.delete(f"{CHAT}/{to_withdraw['id']}", headers=engineer_headers)

    # 平台来源反馈不计入 answer 统计，但计入 platform_total
    platform = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_extra, "message_id": msg_extra,
            "type_code": "other", "content": "平台评价", "source": "platform",
        },
        headers=engineer_headers,
    )
    assert platform.status_code == 200, platform.text

    qwen_session, _, qwen_msg = _seed_conversation(
        model="qwen-plus", title="通义会话", user_id=2,
    )
    client.post(
        CHAT,
        json={"kind": "helpful", "session_id": qwen_session, "message_id": qwen_msg},
        headers=engineer_headers,
    )

    # 历史 NULL model 记录保留在统计中（归入未知模型），不计入 excluded_mock
    _insert_feedback(
        kind="helpful", type_code=None, type_label=None, status="approved",
        model=None, source="answer", is_active=True,
    )

    resp = client.get(f"{ADMIN}/stats?days=30", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    summary = body["summary"]
    assert summary["helpful"] == 3  # deepseek + qwen + 历史 NULL
    assert summary["not_helpful"] == 1  # 仅 deepseek 的活跃无帮助
    assert summary["total"] == 4
    assert summary["helpful_rate"] == 0.75
    assert summary["pending_review"] == 1
    assert summary["excluded_mock_count"] == 2
    assert summary["platform_total"] == 1
    assert summary["open_feedback"] == 1
    assert summary["closed_feedback"] == 0
    assert summary["golden_converted"] == 0

    models = {item["model"]: item for item in body["model_breakdown"]}
    # 模型明细保留演示流量并标记 is_mock，供前端渲染「演示」；正式汇总仍排除它
    assert set(models.keys()) == {"deepseek-chat", "qwen-plus", "未知模型", "mock"}
    assert models["deepseek-chat"] == {
        "model": "deepseek-chat", "helpful": 1, "not_helpful": 1, "total": 2,
        "helpful_rate": 0.5, "pending_review": 1, "is_mock": False,
    }
    assert models["mock"] == {
        "model": "mock", "helpful": 1, "not_helpful": 1, "total": 2,
        "helpful_rate": 0.5, "pending_review": 1, "is_mock": True,
    }
    assert models["qwen-plus"]["helpful"] == 1
    assert models["qwen-plus"]["total"] == 1
    assert models["qwen-plus"]["is_mock"] is False
    assert models["未知模型"]["helpful"] == 1
    assert models["未知模型"]["is_mock"] is False

    types = {item["code"]: item["count"] for item in body["type_breakdown"]}
    assert types.get("analysis_wrong") == 1
    assert types.get("other", 0) == 0

    trend_sum = sum(item["helpful"] + item["not_helpful"] for item in body["trend"])
    assert trend_sum == 4
    assert body["recent_total"] == 4
    assert all(item.get("model") != "mock" for item in body["recent"])
    assert all(item.get("source") == "answer" for item in body["recent"])


# ----------------------------------------------------------------------
# 安全与状态机回归：会话归属 / 编辑锁定 / 回归证据 / 指派校验
# ----------------------------------------------------------------------


def test_submit_rejects_cross_user_and_mismatched_conversation(
    client, admin_headers, engineer_headers,
):
    owner_session, _, owner_message = _seed_conversation(user_id=2, title="工程师会话")
    other_session, _, other_message = _seed_conversation(user_id=1, title="管理员会话")

    # admin(id=1) 尝试借 engineer(id=2) 的会话/消息提交：有帮助与无帮助均 404
    for payload in (
        {"kind": "helpful", "session_id": owner_session, "message_id": owner_message},
        {
            "kind": "not_helpful", "session_id": owner_session,
            "message_id": owner_message, "type_code": "analysis_wrong",
            "content": "越权枚举",
        },
    ):
        resp = client.post(CHAT, json=payload, headers=admin_headers)
        assert resp.status_code == 404, resp.text
    # 反向：engineer(id=2) 尝试使用 admin(id=1) 的会话
    reverse = client.post(
        CHAT,
        json={"kind": "helpful", "session_id": other_session, "message_id": other_message},
        headers=engineer_headers,
    )
    assert reverse.status_code == 404, reverse.text
    # 会话属于自己但 message 不属于该 session（跨会话拼接）：404
    mismatched = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": other_session,
            "message_id": owner_message, "type_code": "other",
        },
        headers=admin_headers,
    )
    assert mismatched.status_code == 404, mismatched.text
    # 仅传 message_id（不传 session_id）也按消息所属会话校验归属
    message_only = client.post(
        CHAT,
        json={"kind": "helpful", "message_id": owner_message},
        headers=admin_headers,
    )
    assert message_only.status_code == 404, message_only.text
    db = session_module.create_session()
    try:
        assert db.query(AnswerFeedback).count() == 0
    finally:
        db.close()


def test_rejected_or_closed_review_item_cannot_be_patched_back_to_pending(
    client, engineer_headers, admin_headers,
):
    session_id, _, message_id = _seed_conversation(user_id=2)
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_id, "message_id": message_id,
            "type_code": "analysis_wrong", "content": "待驳回反馈",
        },
        headers=engineer_headers,
    ).json()
    rejected = client.post(
        f"{ADMIN}/{created['id']}/reject", json={"reason": "不属实"},
        headers=admin_headers,
    )
    assert rejected.status_code == 200, rejected.text
    assert _get_feedback_db(created["id"]).status == "rejected"

    patch = client.patch(
        f"{CHAT}/{created['id']}", json={"content": "驳回后自改"},
        headers=engineer_headers,
    )
    assert patch.status_code == 409, patch.text
    assert _get_feedback_db(created["id"]).status == "rejected"
    assert _get_feedback_db(created["id"]).content == "待驳回反馈"


def test_workflow_requires_real_regression_evidence_and_valid_staff(
    client, admin_headers, engineer_headers,
):
    session_id, _, message_id = _seed_conversation(user_id=1)
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_id, "message_id": message_id,
            "type_code": "analysis_wrong", "content": "需要回归证据",
        },
        headers=admin_headers,
    ).json()
    item_id = created["id"]

    # 不存在的用户 / 普通 user 角色不能作为处理人
    missing_assignee = client.patch(
        f"{ADMIN}/{item_id}/workflow", json={"assigned_to": 999999},
        headers=admin_headers,
    )
    assert missing_assignee.status_code == 400, missing_assignee.text
    db = session_module.create_session()
    try:
        plain = User(username="plain_feedback_user", role="user", is_active=True)
        db.add(plain)
        db.commit()
        db.refresh(plain)
        plain_id = plain.id
        engineer_id = db.query(User.id).filter(User.username == "engineer").scalar()
    finally:
        db.close()
    plain_assignee = client.patch(
        f"{ADMIN}/{item_id}/workflow", json={"assigned_to": plain_id},
        headers=admin_headers,
    )
    assert plain_assignee.status_code == 400, plain_assignee.text
    valid_assignee = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"assigned_to": engineer_id, "process_status": "triaged"},
        headers=admin_headers,
    )
    assert valid_assignee.status_code == 200, valid_assignee.text
    assert valid_assignee.json()["assigned_to"] == engineer_id

    # 非白名单处置类型拒绝
    invalid_resolution = client.patch(
        f"{ADMIN}/{item_id}/workflow", json={"resolution_type": "self_reported_fixed"},
        headers=admin_headers,
    )
    assert invalid_resolution.status_code == 400, invalid_resolution.text

    # 转草稿样本后，自报 regression_passed / closed 仍无证据 → 409
    converted = client.post(
        f"{ADMIN}/{item_id}/golden-sample", json={"expected_answer": "正确做法"},
        headers=admin_headers,
    )
    assert converted.status_code == 200, converted.text
    sample_id = converted.json()["sample"]["id"]
    self_report = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "closed", "resolution_type": "regression_passed"},
        headers=admin_headers,
    )
    assert self_report.status_code == 409, self_report.text
    assert _get_feedback_db(item_id).process_status != "closed"

    # 样本通过但最新回归仍是 failed：拒绝
    db = session_module.create_session()
    try:
        sample = db.query(GoldenSample).filter(GoldenSample.id == sample_id).one()
        approved_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
        sample.status = "approved"
        sample.approved_at = approved_at
        sample.updated_at = approved_at
        db.add(RegressionRun(
            run_id="reg-latest-failed", status="failed", total_samples=1,
            passed=0, failed=1, started_at=approved_at, finished_at=approved_at,
            metrics={}, failure_detail=[{"sample_id": sample_id}],
        ))
        db.commit()
    finally:
        db.close()
    failed_latest = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "closed", "resolution_type": "regression_passed"},
        headers=admin_headers,
    )
    assert failed_latest.status_code == 409, failed_latest.text

    # 最新回归有逐样本强证据（样本通过之后完成）才允许关闭
    _record_full_run(sample_id, "reg-latest-passed")
    closed = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"process_status": "closed", "resolution_type": "regression_passed"},
        headers=admin_headers,
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["process_status"] == "closed"
    assert closed.json()["resolved_at"] is not None


def test_workflow_rejects_mismatched_and_forged_sample_evidence(
    client, admin_headers,
):
    """Only evidence tied to this exact approved sample in a current, passing
    run that exercised the actual replay configuration can close the feedback."""
    session_id, _, message_id = _seed_conversation(user_id=1)
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_id, "message_id": message_id,
            "type_code": "analysis_wrong", "content": "必须绑定逐样本回归证据",
        },
        headers=admin_headers,
    ).json()
    item_id = created["id"]
    converted = client.post(
        f"{ADMIN}/{item_id}/golden-sample",
        json={"expected_answer": "正确的诊断结论"},
        headers=admin_headers,
    )
    assert converted.status_code == 200, converted.text
    sample_id = converted.json()["sample"]["id"]
    approved_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)

    def attempt_close():
        return client.patch(
            f"{ADMIN}/{item_id}/workflow",
            json={"process_status": "closed", "resolution_type": "regression_passed"},
            headers=admin_headers,
        )

    assert attempt_close().status_code == 409

    db = session_module.create_session()
    try:
        sample = db.get(GoldenSample, sample_id)
        sample.status = "approved"
        sample.approved_at = approved_at
        sample.updated_at = approved_at
        other = GoldenSample(
            question="另一条已审核样本", expected_answer="另一个结论",
            status="approved", approved_at=approved_at, updated_at=approved_at,
        )
        db.add(other)
        db.commit()
        other_id = other.id
    finally:
        db.close()

    # Aggregate says passed, but the run's per-sample result is for another sample.
    _record_full_run(other_id, "reg-wrong-sample")
    response = attempt_close()
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == (
        "缺少逐样本回归证据：关联黄金样本须已通过审核，最新回归须整体通过，"
        "且该样本在记录的运行/版本/配置下确实通过"
    )

    # Only this sample remains approved; all following runs cover the approved set.
    db = session_module.create_session()
    try:
        db.get(GoldenSample, other_id).status = "draft"
        db.commit()
    finally:
        db.close()

    # A different sample version cannot vouch for the current version.
    _record_full_run(sample_id, "reg-wrong-version", tested_version=2)
    assert attempt_close().status_code == 409

    # A different tested model/config cannot vouch for the harness's recorded config.
    db = session_module.create_session()
    try:
        wrong_config = current_replay_config(db)
    finally:
        db.close()
    wrong_config["model"] = "other-model"
    _record_full_run(sample_id, "reg-wrong-config", tested_config=wrong_config)
    assert attempt_close().status_code == 409

    # Per-sample failure with a forged aggregate "passed" still cannot close.
    _record_full_run(sample_id, "reg-sample-failed", passed=False)
    assert attempt_close().status_code == 409

    # Legacy aggregate-only runs remain readable but are not retroactively evidence.
    db = session_module.create_session()
    try:
        db.add(RegressionRun(
            run_id="reg-legacy-aggregate", status="passed", total_samples=1,
            passed=1, failed=0, started_at=approved_at, finished_at=approved_at,
            metrics={"details": [{"sample_id": sample_id, "passed": True}]},
            failure_detail=[],
        ))
        db.commit()
    finally:
        db.close()
    assert attempt_close().status_code == 409

    # Copying valid evidence and relabeling its run identity is detected.
    _record_full_run(sample_id, "reg-forged-source")
    db = session_module.create_session()
    try:
        row = db.query(RegressionRun).filter(
            RegressionRun.run_id == "reg-forged-source",
        ).one()
        forged_metrics = deepcopy(row.metrics)
        forged_metrics[EVIDENCE_METRICS_KEY]["run_id"] = "reg-forged-other"
        row.metrics = forged_metrics
        db.commit()
    finally:
        db.close()
    assert attempt_close().status_code == 409

    # A genuine old run cannot be used after this sample's approval/update time.
    _record_full_run(sample_id, "reg-before-reapproval")
    db = session_module.create_session()
    try:
        old_run = db.query(RegressionRun).filter(
            RegressionRun.run_id == "reg-before-reapproval",
        ).one()
        sample = db.get(GoldenSample, sample_id)
        sample.updated_at = old_run.finished_at + timedelta(minutes=1)
        db.commit()
    finally:
        db.close()
    assert attempt_close().status_code == 409

    # Restore the unchanged approved sample timestamps and verify normal API closure.
    db = session_module.create_session()
    try:
        sample = db.get(GoldenSample, sample_id)
        sample.approved_at = approved_at
        sample.updated_at = approved_at
        db.commit()
    finally:
        db.close()
    # A narrow rerun of only this passing sample is still not a full-suite
    # pass, even when its aggregate counters and sample evidence look valid.
    _record_full_run(sample_id, "reg-selective-only", scope=FAILURE_RERUN)
    assert attempt_close().status_code == 409

    _record_full_run(sample_id, "reg-final-valid")
    closed = attempt_close()
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert body["process_status"] == "closed"
    assert body["resolution_type"] == "regression_passed"
    evidence = body["regression_evidence"]
    assert evidence["run_id"] == "reg-final-valid"
    assert evidence["sample_id"] == sample_id
    assert evidence["sample_version"] == 1
    assert evidence["scope"] == FULL_REGRESSION
    assert evidence["original_answer_config_verified"] is False


def test_manual_close_without_sample_requires_type_and_note_then_converts_safely(
    client, admin_headers,
):
    session_id, _, message_id = _seed_conversation(user_id=1)
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_id, "message_id": message_id,
            "type_code": "analysis_wrong", "content": "人工核实已更新知识库，无需回归",
        },
        headers=admin_headers,
    )
    assert created.status_code == 200, created.text
    item_id = created.json()["id"]
    workflow_url = f"{ADMIN}/{item_id}/workflow"

    # 新进入 closed：缺类型、空类型、非法类型均为 400；自报回归通过仍 409。
    for payload, expected in (
        ({"process_status": "closed"}, 400),
        ({"process_status": "closed", "resolution_type": ""}, 400),
        ({"process_status": "closed", "resolution_type": "   "}, 400),
        ({"process_status": "closed", "resolution_type": "self_reported_fixed"}, 400),
        ({"process_status": "closed", "resolution_type": 123}, 400),
        ({"process_status": "closed", "resolution_type": None}, 400),
        ({"process_status": "closed", "resolution_type": "knowledge_updated"}, 400),
        ({
            "process_status": "closed", "resolution_type": "knowledge_updated",
            "resolution_note": " \t\n ",
        }, 400),
        ({
            "process_status": "closed", "resolution_type": "regression_passed",
            "resolution_note": "口头确认通过",
        }, 409),
    ):
        rejected = client.patch(workflow_url, json=payload, headers=admin_headers)
        assert rejected.status_code == expected, (payload, rejected.text)
    unchanged = _get_feedback_db(item_id)
    assert unchanged.process_status == "open"
    assert unchanged.resolution_type is None
    assert unchanged.resolved_at is None

    # 非 regression_passed 的人工类型 + 非空说明即可关闭，无黄金样本也无需回归。
    closed = client.patch(
        workflow_url,
        json={
            "process_status": "closed", "resolution_type": "knowledge_updated",
            "resolution_note": "已补充操作步骤并人工复核知识条目",
        },
        headers=admin_headers,
    )
    assert closed.status_code == 200, closed.text
    closed_body = closed.json()
    assert closed_body["process_status"] == "closed"
    assert closed_body["resolution_type"] == "knowledge_updated"
    assert closed_body["resolution_note"] == "已补充操作步骤并人工复核知识条目"
    assert closed_body["golden_sample_id"] is None
    assert closed_body["resolved_at"] is not None
    assert closed_body["regression_evidence"] is None
    resolved_at = closed_body["resolved_at"]

    # 新的人工关闭记录不允许把最终类型或说明清空，且失败请求不落库。
    assert client.patch(
        workflow_url, json={"resolution_type": ""}, headers=admin_headers,
    ).status_code == 400
    assert client.patch(
        workflow_url, json={"resolution_note": ""}, headers=admin_headers,
    ).status_code == 400
    assert client.patch(
        workflow_url, json={"resolution_note": "   "}, headers=admin_headers,
    ).status_code == 400

    # 关闭后补转黄金样本只增加关联，不覆盖人工最终处置、说明或关闭时间。
    converted = client.post(
        f"{ADMIN}/{item_id}/golden-sample",
        json={"expected_answer": "更新后的标准操作步骤"},
        headers=admin_headers,
    )
    assert converted.status_code == 200, converted.text
    converted_body = converted.json()
    assert converted_body["ok"] is True
    assert converted_body["created"] is True
    assert converted_body["sample"]["status"] == "draft"
    feedback = converted_body["feedback"]
    assert feedback["golden_sample_id"] == converted_body["sample"]["id"]
    assert feedback["process_status"] == "closed"
    assert feedback["resolution_type"] == "knowledge_updated"
    assert feedback["resolution_note"] == "已补充操作步骤并人工复核知识条目"
    assert feedback["resolved_at"] == resolved_at
    assert feedback["regression_evidence"] is None

    # 再次转换幂等；详情读取仍是人工关闭结论（草稿样本尚无有效回归证据）。
    again = client.post(
        f"{ADMIN}/{item_id}/golden-sample",
        json={"expected_answer": "不应重建的样本"},
        headers=admin_headers,
    )
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False
    assert again.json()["feedback"]["resolution_type"] == "knowledge_updated"
    assert again.json()["feedback"]["resolved_at"] == resolved_at
    detail = client.get(f"{ADMIN}/{item_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["golden_sample_id"] == converted_body["sample"]["id"]
    assert detail.json()["process_status"] == "closed"
    assert detail.json()["resolution_type"] == "knowledge_updated"
    assert detail.json()["regression_evidence"] is None


def test_legacy_closed_records_are_readable_and_maintainable_without_retro_gates(
    client, admin_headers,
):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db = session_module.create_session()
    try:
        admin_id = db.query(User.id).filter(User.username == "admin").scalar()
        sample = GoldenSample(
            question="旧回归关联的草稿样本", status="draft", source_type="feedback",
        )
        db.add(sample)
        db.commit()
        db.refresh(sample)
        sample_id = sample.id
    finally:
        db.close()

    # 两类历史存量：旧人工关闭（无类型/无说明）与旧回归关闭（证据已不足）。
    legacy_manual_id = _insert_feedback(
        status="approved", process_status="closed",
        created_at=now - timedelta(days=30), resolved_at=now - timedelta(days=25),
    )
    legacy_regression_id = _insert_feedback(
        status="approved", process_status="closed",
        resolution_type="regression_passed", resolution_note="旧版本回归关闭",
        golden_sample_id=sample_id, created_at=now - timedelta(days=20),
        resolved_at=now - timedelta(days=19),
    )
    manual_url = f"{ADMIN}/{legacy_manual_id}/workflow"
    regression_url = f"{ADMIN}/{legacy_regression_id}/workflow"

    manual_detail = client.get(f"{ADMIN}/{legacy_manual_id}", headers=admin_headers)
    assert manual_detail.status_code == 200, manual_detail.text
    manual_initial = manual_detail.json()
    assert manual_initial["process_status"] == "closed"
    assert manual_initial["resolution_type"] is None
    assert manual_initial["resolution_note"] is None
    assert manual_initial["golden_sample_id"] is None
    assert manual_initial["resolved_at"] is not None
    assert manual_initial["regression_evidence"] is None
    manual_resolved_at = manual_initial["resolved_at"]

    regression_detail = client.get(f"{ADMIN}/{legacy_regression_id}", headers=admin_headers)
    assert regression_detail.status_code == 200, regression_detail.text
    regression_initial = regression_detail.json()
    assert regression_initial["process_status"] == "closed"
    assert regression_initial["resolution_type"] == "regression_passed"
    assert regression_initial["golden_sample_id"] == sample_id
    assert regression_initial["resolved_at"] is not None
    assert regression_initial["regression_evidence"] is None
    regression_resolved_at = regression_initial["resolved_at"]

    # 旧人工关闭：只改负责人/备注（及旧客户端整包 null 类型）不被追溯阻断。
    manual_update = client.patch(
        manual_url,
        json={"assigned_to": admin_id, "resolution_note": "补充历史线下处理记录"},
        headers=admin_headers,
    )
    assert manual_update.status_code == 200, manual_update.text
    assert manual_update.json()["assigned_to"] == admin_id
    assert manual_update.json()["process_status"] == "closed"
    assert manual_update.json()["resolution_note"] == "补充历史线下处理记录"
    assert manual_update.json()["resolved_at"] == manual_resolved_at
    legacy_full_snapshot = client.patch(
        manual_url,
        json={
            "process_status": "closed", "resolution_type": None,
            "assigned_to": admin_id, "resolution_note": "整包回传保留历史无类型状态",
        },
        headers=admin_headers,
    )
    assert legacy_full_snapshot.status_code == 200, legacy_full_snapshot.text
    assert legacy_full_snapshot.json()["resolution_type"] is None
    assert legacy_full_snapshot.json()["resolved_at"] == manual_resolved_at
    assert client.patch(
        manual_url, json={"resolution_type": "not_a_real_type"}, headers=admin_headers,
    ).status_code == 400

    # 旧 regression_passed 即使样本仍草稿、无任何有效证据，也可备注维护且不丢类型。
    regression_update = client.patch(
        regression_url,
        json={"assigned_to": admin_id, "resolution_note": "保留旧结论，仅补充线下记录"},
        headers=admin_headers,
    )
    assert regression_update.status_code == 200, regression_update.text
    regression_updated = regression_update.json()
    assert regression_updated["process_status"] == "closed"
    assert regression_updated["resolution_type"] == "regression_passed"
    assert regression_updated["resolution_note"] == "保留旧结论，仅补充线下记录"
    assert regression_updated["resolved_at"] == regression_resolved_at
    assert regression_updated["regression_evidence"] is None
    regression_full_snapshot = client.patch(
        regression_url,
        json={
            "process_status": "closed", "resolution_type": "regression_passed",
            "assigned_to": admin_id, "resolution_note": "旧客户端整包回传同一结论",
        },
        headers=admin_headers,
    )
    assert regression_full_snapshot.status_code == 200, regression_full_snapshot.text
    assert regression_full_snapshot.json()["resolution_type"] == "regression_passed"
    assert regression_full_snapshot.json()["resolved_at"] == regression_resolved_at
    assert regression_full_snapshot.json()["regression_evidence"] is None

    # 已有最终类型时禁止清空或改成非法类型，失败不改变存量结论。
    assert client.patch(
        regression_url, json={"resolution_type": ""}, headers=admin_headers,
    ).status_code == 400
    assert client.patch(
        regression_url, json={"resolution_type": "self_reported_fixed"},
        headers=admin_headers,
    ).status_code == 400
    assert _get_feedback_db(legacy_regression_id).resolution_type == "regression_passed"

    # reopen 不校验旧证据；但之后重新进入 closed 并宣称回归通过须重新过门禁。
    reopened = client.patch(
        regression_url, json={"process_status": "verifying"}, headers=admin_headers,
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["resolved_at"] is None
    assert reopened.json()["resolution_type"] == "regression_passed"
    reclose = client.patch(
        regression_url,
        json={"process_status": "closed", "resolution_type": "regression_passed"},
        headers=admin_headers,
    )
    assert reclose.status_code == 409, reclose.text
    assert _get_feedback_db(legacy_regression_id).process_status == "verifying"


def test_manual_closed_detail_returns_optional_valid_evidence_and_none_when_invalid(
    client, admin_headers,
):
    session_id, _, message_id = _seed_conversation(user_id=1)
    created = client.post(
        CHAT,
        json={
            "kind": "not_helpful", "session_id": session_id, "message_id": message_id,
            "type_code": "analysis_wrong", "content": "人工关闭后补录了有效回归证据",
        },
        headers=admin_headers,
    ).json()
    item_id = created["id"]
    converted = client.post(
        f"{ADMIN}/{item_id}/golden-sample",
        json={"expected_answer": "正确的诊断结论"},
        headers=admin_headers,
    )
    assert converted.status_code == 200, converted.text
    sample_id = converted.json()["sample"]["id"]
    approved_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=3)
    db = session_module.create_session()
    try:
        sample = db.get(GoldenSample, sample_id)
        sample.status = "approved"
        sample.approved_at = approved_at
        sample.updated_at = approved_at
        db.commit()
    finally:
        db.close()
    _record_full_run(sample_id, "reg-manual-evidence-valid")

    # 最终处置类型是人工 knowledge_updated，不是 regression_passed。
    closed = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={
            "process_status": "closed", "resolution_type": "knowledge_updated",
            "resolution_note": "人工确认已修订知识库，另附有效回归作为佐证",
        },
        headers=admin_headers,
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["resolution_type"] == "knowledge_updated"
    evidence = closed.json()["regression_evidence"]
    assert evidence is not None
    assert evidence["run_id"] == "reg-manual-evidence-valid"
    assert evidence["sample_id"] == sample_id
    assert evidence["sample_version"] == 1
    assert evidence["scope"] == FULL_REGRESSION
    assert evidence["original_answer_config_verified"] is False
    assert set(evidence["tested_config"]) >= {"model", "pipeline_version", "kb_version"}

    detail = client.get(f"{ADMIN}/{item_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["resolution_type"] == "knowledge_updated"
    assert detail.json()["regression_evidence"] == evidence

    # 样本后来不再是 approved：旧证据不再有效，详情默认返回 None。
    db = session_module.create_session()
    try:
        sample = db.get(GoldenSample, sample_id)
        sample.status = "draft"
        sample.updated_at = approved_at
        db.commit()
    finally:
        db.close()
    invalidated_by_sample = client.get(f"{ADMIN}/{item_id}", headers=admin_headers)
    assert invalidated_by_sample.status_code == 200
    assert invalidated_by_sample.json()["resolution_type"] == "knowledge_updated"
    assert invalidated_by_sample.json()["regression_evidence"] is None

    # 样本恢复 approved，但最新全量回归中该样本失败：详情同样返回 None。
    db = session_module.create_session()
    try:
        sample = db.get(GoldenSample, sample_id)
        sample.status = "approved"
        sample.updated_at = approved_at
        db.commit()
    finally:
        db.close()
    _record_full_run(sample_id, "reg-manual-evidence-invalid", passed=False)
    invalidated_by_run = client.get(f"{ADMIN}/{item_id}", headers=admin_headers)
    assert invalidated_by_run.status_code == 200
    assert invalidated_by_run.json()["process_status"] == "closed"
    assert invalidated_by_run.json()["resolution_type"] == "knowledge_updated"
    assert invalidated_by_run.json()["regression_evidence"] is None

    # 可选证据失效不影响对既有人工关闭记录的维护读取/备注更新。
    note_update = client.patch(
        f"{ADMIN}/{item_id}/workflow",
        json={"resolution_note": "回归佐证已过期，人工处置结论与备注仍保留"},
        headers=admin_headers,
    )
    assert note_update.status_code == 200, note_update.text
    assert note_update.json()["resolution_type"] == "knowledge_updated"
    assert note_update.json()["regression_evidence"] is None


def test_feedback_stats_clusters_assignees_keep_ignored_out_of_open_and_closed(
    client, admin_headers,
):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db = session_module.create_session()
    try:
        admin_id = db.query(User.id).filter(User.username == "admin").scalar()
        sample = GoldenSample(
            question="指标口径用草稿样本", status="draft", source_type="feedback",
        )
        db.add(sample)
        db.commit()
        db.refresh(sample)
        sample_id = sample.id
    finally:
        db.close()

    # 同一批记录交叉校验 /stats、/clusters、/assignees 的待办与闭环口径。
    _insert_feedback(
        process_status="open", assigned_to=admin_id,
        created_at=now - timedelta(hours=1),
    )
    _insert_feedback(
        process_status="ignored", assigned_to=admin_id,
        created_at=now - timedelta(days=4),
    )
    # 仅关联草稿黄金样本、仍未关闭：计入 golden，但不算 closed/resolved。
    _insert_feedback(
        process_status="verifying", assigned_to=admin_id, golden_sample_id=sample_id,
        created_at=now - timedelta(hours=2),
    )
    # 人工关闭但没有任何黄金样本/回归：计入 closed，且不属于待办。
    _insert_feedback(
        process_status="closed", assigned_to=admin_id,
        resolution_type="product_fix", resolution_note="人工关闭，无关联样本",
        created_at=now - timedelta(hours=3),
    )
    # 非待办/非闭环记录（撤回）不进入这三项指标的活跃口径。
    _insert_feedback(
        process_status="open", status="withdrawn", is_active=False,
        assigned_to=admin_id, created_at=now - timedelta(hours=1),
    )

    stats = client.get(f"{ADMIN}/stats?days=30", headers=admin_headers)
    assert stats.status_code == 200, stats.text
    summary = stats.json()["summary"]
    assert summary["not_helpful"] == 4
    assert summary["open_feedback"] == 2
    assert summary["closed_feedback"] == 1
    assert summary["golden_converted"] == 1
    # ignored 不进 open 也不并入 closed：open + closed = 3 != not_helpful 4。
    assert summary["open_feedback"] + summary["closed_feedback"] == 3

    clusters = client.get(f"{ADMIN}/clusters?days=30&source=answer", headers=admin_headers)
    assert clusters.status_code == 200, clusters.text
    cluster_body = clusters.json()
    assert cluster_body["negative_total"] == 4
    assert cluster_body["closed"] == 1
    assert cluster_body["ignored"] == 1
    assert cluster_body["open_backlog"] == 2
    assert cluster_body["golden_linked"] == 1
    assert cluster_body["regression_linked"] == 0
    by_status = {
        item["status"]: item["count"] for item in cluster_body["by_process_status"]
    }
    assert by_status == {"open": 1, "ignored": 1, "verifying": 1, "closed": 1}
    # 待办桶仅 open 精确状态；open_backlog 还含 triaged/planned/verifying 等，
    # 但也不含 ignored/closed。ignored 在 by_process_status 中单独可见。
    assert cluster_body["open_backlog"] == summary["open_feedback"]
    assert cluster_body["closed"] == summary["closed_feedback"]
    assert cluster_body["golden_linked"] == summary["golden_converted"]

    assignees = client.get(f"{ADMIN}/assignees", headers=admin_headers)
    assert assignees.status_code == 200, assignees.text
    by_assignee = {item["id"]: item for item in assignees.json()["items"]}
    assert by_assignee[admin_id]["open_feedback_count"] == 2
    assert by_assignee[admin_id]["open_feedback_count"] == cluster_body["open_backlog"]
