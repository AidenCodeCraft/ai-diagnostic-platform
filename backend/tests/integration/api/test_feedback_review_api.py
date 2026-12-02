"""内容审核 —— 通过 / 驳回 / 格式校验 / 批量（API 层）。

核心规则（用户明确要求）：点「通过」所选的知识库路径决定了目标文件类型，
内容必须符合该类型的格式才能通过；不符合就回传问题清单并拒绝通过。
"""

from app.database import session as session_module
from app.models import (
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    KnowledgeDiagnosisProfile,
    KnowledgeDocument,
)

CHAT = "/api/v1/feedbacks"
ADMIN = "/api/v1/admin/feedbacks"


def _seed_feedback(
    type_code="analysis_wrong",
    content="回答没有定位到供电不足",
    question="USB 插上没反应怎么办",
    answer="先确认供电是否正常。",
):
    db = session_module.create_session()
    try:
        record = AnswerFeedback(
            kind="not_helpful",
            type_code=type_code,
            type_label="分析错误",
            content=content,
            question=question,
            answer_excerpt=answer,
            status="pending",
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record.id
    finally:
        db.close()


def _seed_folder(title="设备诊断"):
    db = session_module.create_session()
    try:
        folder = KnowledgeDocument(title=title, content="", doc_type="folder", status="active")
        db.add(folder)
        db.commit()
        db.refresh(folder)
        return folder.id
    finally:
        db.close()


def test_knowledge_paths_only_returns_folders(client, admin_headers):
    folder_id = _seed_folder("USB 路径")
    db = session_module.create_session()
    try:
        db.add(KnowledgeDocument(title="普通文档", content="x", doc_type="case", status="active"))
        db.commit()
    finally:
        db.close()

    resp = client.get(f"{ADMIN}/knowledge-paths", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    titles = [node["title"] for node in resp.json()["tree"]]
    assert "USB 路径" in titles
    assert "普通文档" not in titles
    ids = [node["id"] for node in resp.json()["tree"]]
    assert folder_id in ids


def test_check_reports_missing_required_sections(client, admin_headers):
    item_id = _seed_feedback(content="", answer="")
    folder_id = _seed_folder()

    resp = client.post(
        f"{ADMIN}/fb-{item_id}/check",
        json={"parent_id": folder_id, "doc_type": "case"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is False
    assert body["doc_type"] == "case"
    # 原因 / 处理结果 为空 → 必填章节为空，属 error
    codes = {issue["code"] for issue in body["errors"]}
    assert "EMPTY_REQUIRED_SECTION" in codes


def test_approve_rejected_when_format_invalid(client, admin_headers):
    item_id = _seed_feedback(content="", answer="")
    folder_id = _seed_folder()

    resp = client.post(
        f"{ADMIN}/fb-{item_id}/approve",
        json={"parent_id": folder_id, "doc_type": "case"},
        headers=admin_headers,
    )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["ok"] is False
    assert detail["reason"] == "format_invalid"

    # 没有生成知识条目，记录仍是待审核
    queue = client.get(f"{ADMIN}?status=pending", headers=admin_headers).json()
    assert any(item["id"] == f"fb-{item_id}" for item in queue["items"])


def test_approve_creates_knowledge_doc_in_selected_folder(client, admin_headers):
    item_id = _seed_feedback()
    folder_id = _seed_folder("现场问题/USB")

    resp = client.post(
        f"{ADMIN}/fb-{item_id}/approve",
        json={
            "parent_id": folder_id,
            "doc_type": "case",
            "path_label": "现场问题 / USB",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    doc_id = body["doc_id"]

    db = session_module.create_session()
    try:
        doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.id == doc_id).first()
        assert doc is not None
        assert doc.parent_id == folder_id
        assert doc.doc_type == "case"
        assert doc.status == "active"
        assert "## 现象" in doc.content
        assert "USB 插上没反应怎么办" in doc.content

        record = db.query(AnswerFeedback).filter(AnswerFeedback.id == item_id).first()
        assert record.status == "approved"
        assert record.knowledge_doc_id == doc_id
        assert record.knowledge_parent_id == folder_id
        assert record.knowledge_path_label == "现场问题 / USB"
    finally:
        db.close()

    # 已通过的反馈不再出现在待审核列表
    pending = client.get(f"{ADMIN}?status=pending", headers=admin_headers).json()
    assert not any(item["id"] == f"fb-{item_id}" for item in pending["items"])


def test_approve_twice_is_rejected(client, admin_headers):
    item_id = _seed_feedback()
    folder_id = _seed_folder()
    payload = {"parent_id": folder_id, "doc_type": "case"}
    assert client.post(
        f"{ADMIN}/fb-{item_id}/approve", json=payload, headers=admin_headers,
    ).status_code == 200

    again = client.post(
        f"{ADMIN}/fb-{item_id}/approve", json=payload, headers=admin_headers,
    )
    assert again.status_code == 400, again.text


def test_reject_keeps_record_and_reason(client, admin_headers):
    item_id = _seed_feedback()

    resp = client.post(
        f"{ADMIN}/fb-{item_id}/reject",
        json={"reason": "内容重复"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text

    detail = client.get(f"{ADMIN}/fb-{item_id}", headers=admin_headers).json()
    assert detail["status"] == "rejected"
    assert detail["status_label"] == "已驳回"
    assert detail["reject_reason"] == "内容重复"


def test_edit_feedback_item_updates_type_and_content(client, admin_headers):
    item_id = _seed_feedback()

    resp = client.put(
        f"{ADMIN}/fb-{item_id}",
        json={"type_code": "device_type_wrong", "content": "设备型号识别错了"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["type_code"] == "device_type_wrong"
    assert resp.json()["type_label"] == "设备类型错误"
    assert resp.json()["content"] == "设备型号识别错了"


def test_distill_candidate_shares_review_queue(client, admin_headers):
    db = session_module.create_session()
    try:
        doc = KnowledgeDocument(
            title="[自进化候选] GPS 不上报",
            content=(
                "## 现象\n\nGPS 不上报\n\n## 特征点\n\n- 定位异常\n\n"
                "## 原因\n\n天线接触不良\n\n## 处理结果\n\n重新插拔天线并重启\n"
            ),
            doc_type="case",
            status="draft",
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)
        profile = KnowledgeDiagnosisProfile(
            doc_id=doc.id, symptom="GPS 不上报", status="draft",
            source="ai_candidate", log_keywords=["NMEA"], confidence=0.4,
        )
        db.add(profile)
        db.commit()
        db.refresh(profile)
        profile_id = profile.id
    finally:
        db.close()

    queue = client.get(ADMIN, headers=admin_headers).json()
    ids = [item["id"] for item in queue["items"]]
    assert f"kp-{profile_id}" in ids
    sources = {item["source"] for item in queue["items"]}
    assert sources == {"distill"}

    folder_id = _seed_folder()
    approved = client.post(
        f"{ADMIN}/kp-{profile_id}/approve",
        json={"parent_id": folder_id, "path_label": "GPS"},
        headers=admin_headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["ok"] is True


def test_batch_approve_reports_partial_failures(client, admin_headers):
    good_id = _seed_feedback()
    bad_id = _seed_feedback(content="", answer="")
    folder_id = _seed_folder()

    resp = client.post(
        f"{ADMIN}/batch/approve",
        json={
            "ids": [f"fb-{good_id}", f"fb-{bad_id}"],
            "parent_id": folder_id,
            "doc_type": "case",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is False
    assert body["succeeded"] == [f"fb-{good_id}"]
    assert [item["id"] for item in body["failed"]] == [f"fb-{bad_id}"]
    assert body["failed"][0]["issues"]


def test_batch_reject_all(client, admin_headers):
    first = _seed_feedback()
    second = _seed_feedback()

    resp = client.post(
        f"{ADMIN}/batch/reject",
        json={"ids": [f"fb-{first}", f"fb-{second}"], "reason": "重复反馈"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    assert len(resp.json()["succeeded"]) == 2


def _seed_distill_candidate(symptom="GPS 不上报"):
    db = session_module.create_session()
    try:
        doc = KnowledgeDocument(
            title=f"[自进化候选] {symptom}",
            content="## 现象\n\nGPS 不上报\n\n## 原因\n\n天线接触不良\n\n## 处理结果\n\n重新插拔天线\n",
            doc_type="case",
            status="draft",
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)
        profile = KnowledgeDiagnosisProfile(
            doc_id=doc.id, symptom=symptom, status="draft",
            source="ai_candidate", log_keywords=["NMEA"], confidence=0.4,
        )
        db.add(profile)
        db.commit()
        db.refresh(profile)
        return profile.id, doc.id
    finally:
        db.close()


def test_distill_reject_keeps_item_visible_as_rejected(client, admin_headers):
    """驳回不得让记录从审核列表消失：状态转 rejected，原因落库。"""
    profile_id, doc_id = _seed_distill_candidate()

    resp = client.post(
        f"{ADMIN}/kp-{profile_id}/reject",
        json={"reason": "证据不足"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True

    # 默认（不带 status）应能看到这条已驳回记录
    queue = client.get(ADMIN, headers=admin_headers, params={"source": "distill"}).json()
    row = next(item for item in queue["items"] if item["id"] == f"kp-{profile_id}")
    assert row["status"] == "rejected"
    assert row["status_label"] == "已驳回"
    assert row["reject_reason"] == "证据不足"

    # 按状态筛选也能取到，待审筛选则取不到
    rejected = client.get(
        ADMIN, headers=admin_headers,
        params={"source": "distill", "status": "rejected"},
    ).json()
    assert f"kp-{profile_id}" in [item["id"] for item in rejected["items"]]
    pending = client.get(
        ADMIN, headers=admin_headers,
        params={"source": "distill", "status": "pending"},
    ).json()
    assert f"kp-{profile_id}" not in [item["id"] for item in pending["items"]]

    # 详情同样回传已驳回状态
    detail = client.get(f"{ADMIN}/kp-{profile_id}", headers=admin_headers).json()
    assert detail["status"] == "rejected"
    assert detail["reject_reason"] == "证据不足"

    # 软删除：知识条目仍在库里，只是归档，且退出检索
    db = session_module.create_session()
    try:
        doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.id == doc_id).first()
        assert doc is not None
        assert doc.status == "archived"
    finally:
        db.close()


def test_rejected_distill_candidate_can_be_approved_again(client, admin_headers):
    """已驳回候选仍可二次通过（误驳回可纠正）。"""
    profile_id, doc_id = _seed_distill_candidate(symptom="蓝牙断连")
    client.post(
        f"{ADMIN}/kp-{profile_id}/reject",
        json={"reason": "先驳回"},
        headers=admin_headers,
    )
    folder_id = _seed_folder()
    resp = client.post(
        f"{ADMIN}/kp-{profile_id}/approve",
        json={"parent_id": folder_id, "path_label": "蓝牙"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True

    db = session_module.create_session()
    try:
        doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.id == doc_id).first()
        assert doc.status == "active"
        profile = (
            db.query(KnowledgeDiagnosisProfile)
            .filter(KnowledgeDiagnosisProfile.id == profile_id)
            .first()
        )
        # 再次通过需清除驳回痕迹，状态回到「已通过」
        assert profile.status == "active"
        assert profile.reject_reason is None
        assert profile.rejected_at is None
    finally:
        db.close()


def test_list_status_pending_excludes_rejected_feedback(client, admin_headers):
    """反馈侧驳回后默认列表（不传 status）仍可见，状态为已驳回。"""
    record_id = _seed_feedback()
    client.post(
        f"{ADMIN}/fb-{record_id}/reject",
        json={"reason": "内容重复"},
        headers=admin_headers,
    )
    queue = client.get(ADMIN, headers=admin_headers, params={"source": "feedback"}).json()
    row = next(item for item in queue["items"] if item["id"] == f"fb-{record_id}")
    assert row["status"] == "rejected"
    assert row["status_label"] == "已驳回"


def test_batch_requires_ids(client, admin_headers):
    resp = client.post(f"{ADMIN}/batch/approve", json={"ids": []}, headers=admin_headers)
    assert resp.status_code == 400


def test_unknown_item_returns_404(client, admin_headers):
    assert client.get(f"{ADMIN}/fb-9999", headers=admin_headers).status_code == 404
    assert client.post(
        f"{ADMIN}/fb-9999/approve", json={}, headers=admin_headers,
    ).status_code == 404
