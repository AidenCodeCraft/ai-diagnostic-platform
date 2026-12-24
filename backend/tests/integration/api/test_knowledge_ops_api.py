"""知识库运营洞察与批量操作 API 集成测试（本地 FastAPI app 挂载新路由）。"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.admin.knowledge_ops import router as knowledge_ops_router
from app.api.deps import get_db_session, require_auth
from app.models import AdminAuditLog, KnowledgeDocument, User
from app.services.system.operations_service import utc_now


@pytest.fixture
def api_env(db_session):
    db = db_session
    admin = User(username="ops_admin", password_hash="x", role="admin", is_active=True)
    engineer = User(username="ops_eng", password_hash="x", role="engineer", is_active=True)
    developer = User(username="ops_dev", password_hash="x", role="developer", is_active=True)
    ops_reader = User(
        username="ops_reader",
        password_hash="x",
        role="engineer",
        is_active=True,
        permissions={"ops": {"read": True}},
    )
    db.add_all([admin, engineer, developer, ops_reader])
    db.commit()

    state = {"user_id": admin.id}
    app = FastAPI()
    app.include_router(knowledge_ops_router)
    app.dependency_overrides[get_db_session] = lambda: db
    app.dependency_overrides[require_auth] = lambda: state["user_id"]
    client = TestClient(app)
    return {
        "db": db,
        "app": app,
        "client": client,
        "state": state,
        "admin": admin,
        "engineer": engineer,
        "developer": developer,
        "ops_reader": ops_reader,
    }


def _doc(db, title, *, category=None, status="active", doc_type="manual", parent_id=None, updated_at=None, last_verified_at=None):
    now = utc_now()
    row = KnowledgeDocument(
        title=title,
        content="正文",
        category=category,
        doc_type=doc_type,
        status=status,
        parent_id=parent_id,
        created_at=now - timedelta(days=5),
        updated_at=updated_at or now,
        last_verified_at=last_verified_at,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_get_knowledge_ops_filters_folder_and_auth(api_env):
    db = api_env["db"]
    client = api_env["client"]
    state = api_env["state"]
    now = utc_now()
    formal = _doc(db, "登录失败", category="故障", updated_at=now - timedelta(hours=1))
    folder = _doc(db, "故障手册", category="故障", doc_type="folder", updated_at=now - timedelta(hours=2))
    child = _doc(db, "子文档", category="使用", parent_id=folder.id, updated_at=now - timedelta(hours=3))
    archived = _doc(db, "归档文档", category="归档", status="archived", updated_at=now - timedelta(days=40))

    resp = client.get("/admin/knowledge/ops", params={"sort": "updated_desc", "page_size": 10})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"items", "total", "page", "page_size", "summary", "zero_hit_questions", "days"}
    assert body["total"] == 4
    assert body["page"] == 1
    assert body["page_size"] == 10
    assert body["days"] == 30
    assert body["zero_hit_questions"] == []
    assert [item["id"] for item in body["items"]] == [formal.id, folder.id, child.id, archived.id]
    by_id = {item["id"]: item for item in body["items"]}
    assert by_id[folder.id]["doc_type"] == "folder"
    assert by_id[folder.id]["cited_count"] == 0
    assert by_id[folder.id]["citations_7d"] == 0
    assert by_id[folder.id]["negative_count"] == 0
    assert by_id[child.id]["parent_id"] == folder.id
    assert by_id[child.id]["doc_type"] == "manual"
    for key in ("is_pinned", "last_verified_at", "health_status", "health_label", "updated_at", "created_at"):
        assert key in by_id[formal.id]
    # summary 是全量摘要
    assert body["summary"]["total"] == 4
    assert body["summary"]["active"] == 3
    assert body["summary"]["archived"] == 1
    assert body["summary"]["cited"] == 0
    assert body["summary"]["uncited"] == 4

    # 子文档 parent_id 过滤
    resp = client.get("/admin/knowledge/ops", params={"parent_id": folder.id})
    assert resp.status_code == 200
    assert [item["id"] for item in resp.json()["items"]] == [child.id]
    # 根文档（parent_id=0）
    resp = client.get("/admin/knowledge/ops", params={"parent_id": 0})
    assert resp.status_code == 200
    assert {item["id"] for item in resp.json()["items"]} == {formal.id, folder.id, archived.id}
    # status=archived
    resp = client.get("/admin/knowledge/ops", params={"status": "archived"})
    assert [item["id"] for item in resp.json()["items"]] == [archived.id]
    # q + category
    resp = client.get("/admin/knowledge/ops", params={"q": "故障", "category": "故障", "status": "active"})
    assert resp.status_code == 200
    assert {item["id"] for item in resp.json()["items"]} == {formal.id, folder.id}
    # 分页
    resp = client.get("/admin/knowledge/ops", params={"page": 2, "page_size": 2, "sort": "updated_desc"})
    assert resp.status_code == 200
    page = resp.json()
    assert page["total"] == 4
    assert [item["id"] for item in page["items"]] == [child.id, archived.id]

    # 运营洞察按 ops.read 判权：developer / 被加授 ops.read 的普通账号可读
    state["user_id"] = api_env["developer"].id
    assert client.get("/admin/knowledge/ops").status_code == 200
    state["user_id"] = api_env["ops_reader"].id
    assert client.get("/admin/knowledge/ops").status_code == 200

    # 普通登录用户（engineer）未被加授 ops.read → 403，不能读跨平台运营洞察
    state["user_id"] = api_env["engineer"].id
    resp = client.get("/admin/knowledge/ops")
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "没有该模块的操作权限"

    # 参数校验（admin 下）
    state["user_id"] = api_env["admin"].id
    resp = client.get("/admin/knowledge/ops", params={"sort": "bogus"})
    assert resp.status_code == 400
    assert client.get("/admin/knowledge/ops", params={"page_size": 101}).status_code == 422
    assert client.get("/admin/knowledge/ops", params={"days": 366}).status_code == 422
    assert client.get("/admin/knowledge/ops", params={"page": 0}).status_code == 422

    # 未携带凭据 → 401（不覆盖 require_auth）
    anon_app = FastAPI()
    anon_app.include_router(knowledge_ops_router)
    anon_app.dependency_overrides[get_db_session] = lambda: db
    anon = TestClient(anon_app)
    assert anon.get("/admin/knowledge/ops").status_code == 401


def test_batch_admin_actions_and_audit(api_env):
    db = api_env["db"]
    client = api_env["client"]
    admin = api_env["admin"]
    a = _doc(db, "文档 A", category="旧分类")
    b = _doc(db, "文档 B", category="旧分类")
    missing_id = 999999

    # pin（含不存在的 id → skipped）
    resp = client.post("/admin/knowledge/batch", json={"ids": [a.id, b.id, missing_id], "action": "pin"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["updated"] == 2
    assert body["skipped"] == 1
    assert [item["id"] for item in body["items"]] == [a.id, b.id]
    assert all(item["is_pinned"] is True for item in body["items"])
    assert all(set(item) == {"id", "status", "is_pinned", "category"} for item in body["items"])
    db.expire_all()
    assert db.get(KnowledgeDocument, a.id).is_pinned is True
    assert db.get(KnowledgeDocument, b.id).is_pinned is True

    # unpin
    resp = client.post("/admin/knowledge/batch", json={"ids": [b.id], "action": "unpin"})
    assert resp.status_code == 200
    assert resp.json()["items"][0]["is_pinned"] is False
    assert resp.json()["updated"] == 1
    db.expire_all()
    assert db.get(KnowledgeDocument, a.id).is_pinned is True
    assert db.get(KnowledgeDocument, b.id).is_pinned is False

    # set_category（两端空白裁剪）
    resp = client.post(
        "/admin/knowledge/batch", json={"ids": [a.id], "action": "set_category", "category": "  运维  "}
    )
    assert resp.status_code == 200
    assert resp.json()["items"] == [
        {"id": a.id, "status": "active", "is_pinned": True, "category": "运维"}
    ]
    db.expire_all()
    assert db.get(KnowledgeDocument, a.id).category == "运维"
    assert db.get(KnowledgeDocument, b.id).category == "旧分类"

    # archive 批量
    resp = client.post("/admin/knowledge/batch", json={"ids": [a.id, b.id], "action": "archive"})
    assert resp.status_code == 200
    assert resp.json()["updated"] == 2
    assert all(item["status"] == "archived" for item in resp.json()["items"])
    db.expire_all()
    assert db.get(KnowledgeDocument, a.id).status == "archived"
    assert db.get(KnowledgeDocument, b.id).status == "archived"

    # activate
    resp = client.post("/admin/knowledge/batch", json={"ids": [a.id], "action": "activate"})
    assert resp.status_code == 200
    assert resp.json()["items"][0]["status"] == "active"
    db.expire_all()
    assert db.get(KnowledgeDocument, a.id).status == "active"
    assert db.get(KnowledgeDocument, b.id).status == "archived"

    # verify 更新 last_verified_at
    db.expire_all()
    assert db.get(KnowledgeDocument, a.id).last_verified_at is None
    resp = client.post("/admin/knowledge/batch", json={"ids": [a.id], "action": "verify"})
    assert resp.status_code == 200
    assert resp.json()["updated"] == 1
    db.expire_all()
    verified_doc = db.get(KnowledgeDocument, a.id)
    assert verified_doc.last_verified_at is not None

    # 审计记录：每次调用一条，含 operator / target / detail
    db.expire_all()
    logs = (
        db.query(AdminAuditLog)
        .filter(AdminAuditLog.action == "knowledge.batch_ops")
        .order_by(AdminAuditLog.id.asc())
        .all()
    )
    assert len(logs) == 6
    for log in logs:
        assert log.operator_id == admin.id
        assert log.operator_name == "ops_admin"
        assert log.target_type == "knowledge"
        assert log.result == "success"
        assert log.ip  # TestClient 有 client host
    details = [json.loads(log.detail) for log in logs]
    assert details[0] == {"action": "pin", "ids": [a.id, b.id, missing_id], "updated": 2}
    assert details[1] == {"action": "unpin", "ids": [b.id], "updated": 1}
    assert details[2] == {"action": "set_category", "ids": [a.id], "updated": 1, "category": "运维"}
    assert details[3] == {"action": "archive", "ids": [a.id, b.id], "updated": 2}
    assert details[4] == {"action": "activate", "ids": [a.id], "updated": 1}
    assert details[5] == {"action": "verify", "ids": [a.id], "updated": 1}


def test_batch_engineer_forbidden_and_validation(api_env):
    db = api_env["db"]
    client = api_env["client"]
    state = api_env["state"]
    doc = _doc(db, "文档 A", category="旧分类")

    # 普通用户（engineer）批量写 → 403，且不产生任何修改/审计
    state["user_id"] = api_env["engineer"].id
    resp = client.post("/admin/knowledge/batch", json={"ids": [doc.id], "action": "archive"})
    assert resp.status_code == 403
    db.expire_all()
    assert db.get(KnowledgeDocument, doc.id).status == "active"
    assert db.query(AdminAuditLog).count() == 0

    # 仅有 ops.read 的普通账号仍不能批量写（写端点要求 admin / developer）
    state["user_id"] = api_env["ops_reader"].id
    resp = client.post("/admin/knowledge/batch", json={"ids": [doc.id], "action": "pin"})
    assert resp.status_code == 403
    db.expire_all()
    assert db.get(KnowledgeDocument, doc.id).is_pinned is False
    assert db.query(AdminAuditLog).count() == 0

    # 不存在的用户 id → 401（要求 admin 依赖真实查库）
    state["user_id"] = 987654
    assert client.post("/admin/knowledge/batch", json={"ids": [doc.id], "action": "pin"}).status_code == 401

    # admin 下的参数校验
    state["user_id"] = api_env["admin"].id
    assert client.post("/admin/knowledge/batch", json={"ids": [doc.id], "action": "delete"}).status_code == 400
    assert client.post("/admin/knowledge/batch", json={"ids": [], "action": "pin"}).status_code == 400
    assert client.post("/admin/knowledge/batch", json={"ids": [0], "action": "pin"}).status_code == 400
    assert client.post("/admin/knowledge/batch", json={"ids": [doc.id], "action": "set_category"}).status_code == 400
    assert (
        client.post(
            "/admin/knowledge/batch", json={"ids": [doc.id], "action": "set_category", "category": "   "}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/admin/knowledge/batch", json={"ids": [doc.id], "action": "set_category", "category": "x" * 65}
        ).status_code
        == 400
    )
    assert (
        client.post("/admin/knowledge/batch", json={"ids": list(range(1, 202)), "action": "pin"}).status_code
        == 400
    )
    # 校验失败均不能改动数据，也不写审计
    db.expire_all()
    assert db.get(KnowledgeDocument, doc.id).status == "active"
    assert db.get(KnowledgeDocument, doc.id).category == "旧分类"
    assert db.query(AdminAuditLog).count() == 0

    # 全部不存在 → 200 updated=0 skipped=1，items 为空，仍记录审计
    resp = client.post("/admin/knowledge/batch", json={"ids": [999999], "action": "pin"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "updated": 0, "skipped": 1, "items": []}
    db.expire_all()
    logs = db.query(AdminAuditLog).all()
    assert len(logs) == 1
    assert json.loads(logs[0].detail) == {"action": "pin", "ids": [999999], "updated": 0}


def test_full_app_knowledge_ops_routes_permissions(
    client, admin_headers, engineer_headers, anon_client
):
    """走真实 app + router 注册验证：GET ops 需 ops.read，POST batch 需管理员。"""

    admin_get = client.get("/api/v1/admin/knowledge/ops", headers=admin_headers)
    assert admin_get.status_code == 200, admin_get.text
    engineer_get = client.get("/api/v1/admin/knowledge/ops", headers=engineer_headers)
    assert engineer_get.status_code == 403, engineer_get.text
    anon_get = anon_client.get("/api/v1/admin/knowledge/ops")
    assert anon_get.status_code == 401, anon_get.text

    body = {"ids": [999999], "action": "pin"}
    admin_post = client.post("/api/v1/admin/knowledge/batch", json=body, headers=admin_headers)
    assert admin_post.status_code == 200, admin_post.text
    assert admin_post.json()["skipped"] == 1
    engineer_post = client.post("/api/v1/admin/knowledge/batch", json=body, headers=engineer_headers)
    assert engineer_post.status_code == 403, engineer_post.text
    anon_post = anon_client.post("/api/v1/admin/knowledge/batch", json=body)
    assert anon_post.status_code == 401, anon_post.text
