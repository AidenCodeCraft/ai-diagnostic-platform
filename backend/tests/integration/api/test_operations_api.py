"""运营看板 API 集成测试（本地 FastAPI app 挂载新路由）。"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.admin.operations import router as operations_router
from app.api.deps import get_db_session, require_auth
from app.models import (
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    GoldenSample,
    KnowledgeDocument,
    RegressionRun,
    RetrievalTrace,
    TokenUsage,
    User,
)
from app.services.system.operations_service import utc_now


@pytest.fixture
def ops_api(db_session):
    db = db_session
    admin = User(username="ops_api_admin", password_hash="x", role="admin", is_active=True)
    developer = User(username="ops_api_dev", password_hash="x", role="developer", is_active=True)
    engineer = User(username="ops_api_eng", password_hash="x", role="engineer", is_active=True)
    ops_reader = User(
        username="ops_api_reader",
        password_hash="x",
        role="engineer",
        is_active=True,
        permissions={"ops": {"read": True}},
    )
    revoked_admin = User(
        username="ops_api_revoked_admin",
        password_hash="x",
        role="admin",
        is_active=True,
        permissions={"ops": {"read": False}},
    )
    inactive_admin = User(
        username="ops_api_inactive_admin",
        password_hash="x",
        role="admin",
        is_active=False,
    )
    db.add_all([admin, developer, engineer, ops_reader, revoked_admin, inactive_admin])
    db.commit()

    state = {"user_id": admin.id}
    app = FastAPI()
    app.include_router(operations_router)
    app.dependency_overrides[get_db_session] = lambda: db
    app.dependency_overrides[require_auth] = lambda: state["user_id"]
    return {
        "db": db,
        "app": app,
        "client": TestClient(app),
        "state": state,
        "admin": admin,
        "developer": developer,
        "engineer": engineer,
        "ops_reader": ops_reader,
        "revoked_admin": revoked_admin,
        "inactive_admin": inactive_admin,
    }


def _seed(db):
    now = utc_now()
    doc = KnowledgeDocument(
        title="知识一",
        content="内容",
        category="故障",
        doc_type="manual",
        status="active",
        created_at=now,
        updated_at=now,
        last_verified_at=now,
    )
    db.add(doc)
    db.flush()

    good = ChatSession(title="正式会话", model="deepseek-chat", created_at=now)
    bad = ChatSession(title="Mock 会话", model="mock", created_at=now)
    other = ChatSession(title="其他模型", model="deepseek-reasoner", created_at=now)
    db.add_all([good, bad, other])
    db.flush()

    m_good = ChatMessage(
        session_id=good.id, role="assistant", content="回答", model="deepseek-chat", sources=[{"id": doc.id}], created_at=now
    )
    m_bad = ChatMessage(session_id=bad.id, role="assistant", content="Mock 回答", model="mock", created_at=now)
    m_other = ChatMessage(session_id=other.id, role="assistant", content="其他回答", model="deepseek-reasoner", created_at=now)
    db.add_all([m_good, m_bad, m_other])
    db.flush()

    db.add_all(
        [
            AnswerFeedback(
                session_id=good.id,
                message_id=m_good.id,
                source="answer",
                is_active=True,
                kind="helpful",
                status="approved",
                model="deepseek-chat",
                process_status="closed",
                knowledge_doc_id=doc.id,
                created_at=now,
            ),
            AnswerFeedback(
                session_id=good.id,
                message_id=m_good.id,
                source="platform",
                is_active=True,
                kind="not_helpful",
                status="approved",
                model="deepseek-chat",
                created_at=now,
            ),
            AnswerFeedback(
                session_id=other.id,
                message_id=m_other.id,
                source="answer",
                is_active=True,
                kind="not_helpful",
                status="pending",
                model="deepseek-reasoner",
                process_status="open",
                created_at=now,
            ),
            TokenUsage(
                session_id=good.id,
                provider="deepseek",
                model="deepseek-chat",
                prompt_tokens=60,
                completion_tokens=40,
                total_tokens=100,
                created_at=now,
            ),
            TokenUsage(
                session_id=bad.id,
                provider="mock",
                model="mock",
                prompt_tokens=10,
                completion_tokens=10,
                total_tokens=20,
                created_at=now,
            ),
            RetrievalTrace(
                session_id=good.id,
                message_id=m_good.id,
                question="如何登录",
                kb_candidates={"candidates": [{"doc_id": doc.id}]},
                created_at=now,
            ),
            RetrievalTrace(
                session_id=other.id,
                message_id=m_other.id,
                question="无答案",
                kb_candidates={"candidates": []},
                created_at=now,
            ),
            GoldenSample(question="样本一", status="approved", source_type="manual"),
            RegressionRun(
                run_id="api-run-1",
                status="passed",
                passed=1,
                failed=0,
                total_samples=1,
                started_at=now - timedelta(minutes=10),
                finished_at=now - timedelta(minutes=5),
            ),
        ]
    )
    db.commit()
    return {"doc": doc, "good": good, "other": other, "messages": (m_good, m_other)}


def test_overview_endpoint_shape_model_filter_and_auth(ops_api):
    app = ops_api["app"]
    client = ops_api["client"]
    _seed(ops_api["db"])

    resp = client.get("/admin/operations/overview", params={"days": 7})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {
        "generated_at",
        "window_days",
        "funnel",
        "rates",
        "feedback",
        "knowledge",
        "golden",
        "models",
        "daily",
        "alerts",
        "mock",
    }
    assert data["window_days"] == 7
    assert str(data["generated_at"]).endswith("Z")
    funnel = {item["key"]: item for item in data["funnel"]}
    assert funnel["sessions"]["count"] == 2
    assert funnel["answers"]["count"] == 2
    assert funnel["feedback"]["count"] == 2
    assert funnel["negative"]["count"] == 1
    assert funnel["pending"]["count"] == 1
    assert funnel["golden"]["count"] == 1
    assert funnel["regression"]["count"] == 1
    assert all({"key", "label", "count"} <= set(item) for item in data["funnel"])

    assert set(data["rates"]) == {"helpful_rate", "resolution_rate", "golden_pass_rate", "feedback_coverage"}
    assert data["rates"]["helpful_rate"] == 0.5
    assert data["rates"]["golden_pass_rate"] == 1.0
    assert data["feedback"]["helpful"] == 1
    assert data["feedback"]["not_helpful"] == 1
    assert data["feedback"]["total"] == 2
    assert data["feedback"]["pending_review"] == 1
    assert data["feedback"]["open"] == 1
    assert data["feedback"]["closed"] == 0

    # 文档由消息 sources 命中（+ 已审核 helpful 关联同一文档）
    assert data["knowledge"]["total"] == 1
    assert data["knowledge"]["cited_docs"] == 1
    assert data["knowledge"]["uncited_docs"] == 0
    assert data["knowledge"]["zero_hit_questions"] == 1
    assert data["knowledge"]["zero_hit_rate"] == 0.5
    assert data["golden"]["total"] == 1
    assert data["golden"]["approved"] == 1
    assert data["golden"]["last_run_status"] == "passed"
    assert data["golden"]["last_run_at"].endswith("Z")

    # 正式模型列表排除 mock；未定价 mock 不计成本
    models = {item["model"]: item for item in data["models"]}
    assert set(models) == {"deepseek-chat", "deepseek-reasoner"}
    assert models["deepseek-chat"]["sessions"] == 1
    assert models["deepseek-chat"]["answers"] == 1
    assert models["deepseek-chat"]["helpful"] == 1
    assert models["deepseek-chat"]["not_helpful"] == 0
    assert models["deepseek-chat"]["tokens"] == 100
    assert models["deepseek-chat"]["estimated_cost"] >= 0
    assert models["deepseek-reasoner"]["not_helpful"] == 1
    assert models["deepseek-reasoner"]["helpful_rate"] == 0.0
    for item in data["models"]:
        assert set(item) == {
            "model",
            "sessions",
            "answers",
            "helpful",
            "not_helpful",
            "helpful_rate",
            "tokens",
            "estimated_cost",
        }

    assert len(data["daily"]) == 7
    assert data["daily"][-1]["sessions"] == 2
    assert set(data["daily"][-1]) == {"date", "sessions", "answers", "helpful", "not_helpful"}
    assert data["mock"]["active"] is True
    assert data["mock"]["token"] == 20
    assert data["mock"]["sessions"] == 1
    alerts = {item["key"]: item for item in data["alerts"]}
    assert alerts["mock_mode"]["severity"] == "high"
    assert alerts["knowledge_zero_hit"]["severity"] == "medium"  # 0.5 不是 >0.5
    for alert in data["alerts"]:
        assert set(alert) == {"key", "severity", "title", "hint", "count", "route"}

    # model 过滤：只保留 deepseek-chat 的窗口指标
    resp = client.get("/admin/operations/overview", params={"days": 7, "model": "deepseek-chat"})
    assert resp.status_code == 200, resp.text
    filtered = resp.json()
    ffunnel = {item["key"]: item["count"] for item in filtered["funnel"]}
    assert ffunnel["sessions"] == 1
    assert ffunnel["answers"] == 1
    assert ffunnel["feedback"] == 1
    assert ffunnel["negative"] == 0
    assert ffunnel["pending"] == 0
    assert [item["model"] for item in filtered["models"]] == ["deepseek-chat"]
    assert filtered["rates"]["helpful_rate"] == 1.0
    assert filtered["rates"]["resolution_rate"] is None
    assert filtered["knowledge"]["zero_hit_questions"] == 0
    # deepseek-chat 仍有一条命中候选的轨迹 → 0 次零命中 / 1 条轨迹
    assert filtered["knowledge"]["zero_hit_rate"] == 0.0
    # model 过滤同样作用于 mock 活动明细：deepseek-chat 过滤下 mock 的 "mock" token 不计入
    assert filtered["mock"]["token"] == 0

    # 可选 /models 接口
    resp = client.get("/admin/operations/models", params={"days": 30})
    assert resp.status_code == 200, resp.text
    models_body = resp.json()
    assert set(models_body) == {"generated_at", "window_days", "models"}
    assert models_body["window_days"] == 30
    assert {item["model"] for item in models_body["models"]} == {"deepseek-chat", "deepseek-reasoner"}

    # 查询参数边界
    assert client.get("/admin/operations/overview", params={"days": 366}).status_code == 422
    assert client.get("/admin/operations/overview", params={"days": -1}).status_code == 422
    assert client.get("/admin/operations/overview", params={"days": 0}).status_code == 200

    # 未携带凭据 → 401（不覆盖 require_auth）
    anon_app = FastAPI()
    anon_app.include_router(operations_router)
    anon_app.dependency_overrides[get_db_session] = lambda: ops_api["db"]
    anon = TestClient(anon_app)
    assert anon.get("/admin/operations/overview").status_code == 401
    assert anon.get("/admin/operations/models").status_code == 401


def test_operations_read_requires_ops_module_permission(ops_api):
    """overview/models 按 ops.read 细粒度判权，而非任意登录用户可读。"""

    client = ops_api["client"]
    state = ops_api["state"]
    paths = ("/admin/operations/overview", "/admin/operations/models")

    # admin / developer 默认有 ops.read → 200
    for user in (ops_api["admin"], ops_api["developer"]):
        state["user_id"] = user.id
        for path in paths:
            assert client.get(path).status_code == 200, (user.role, path)

    # 普通 engineer 未加授 → 403（两个端点一致）
    state["user_id"] = ops_api["engineer"].id
    for path in paths:
        resp = client.get(path)
        assert resp.status_code == 403, (path, resp.text)
        assert resp.json()["detail"] == "没有该模块的操作权限"

    # 普通账号被单独加授 ops.read → 允许读取
    state["user_id"] = ops_api["ops_reader"].id
    for path in paths:
        assert client.get(path).status_code == 200, path

    # admin 的 ops.read 被显式收回 → 同样 403（以生效权限为准，不硬编码角色）
    state["user_id"] = ops_api["revoked_admin"].id
    for path in paths:
        assert client.get(path).status_code == 403, path

    # 已禁用管理员 / 不存在的用户 → 401
    for user_id in (ops_api["inactive_admin"].id, 987654):
        state["user_id"] = user_id
        for path in paths:
            assert client.get(path).status_code == 401, (user_id, path)


def test_full_app_operations_routes_enforce_ops_permission(
    client, admin_headers, engineer_headers, anon_client
):
    """走真实 app + router 注册（不覆盖依赖）验证权限落点。"""

    for path in (
        "/api/v1/admin/operations/overview",
        "/api/v1/admin/operations/models",
    ):
        admin_resp = client.get(path, headers=admin_headers)
        assert admin_resp.status_code == 200, (path, admin_resp.text)

        engineer_resp = client.get(path, headers=engineer_headers)
        assert engineer_resp.status_code == 403, (path, engineer_resp.text)

        anon_resp = anon_client.get(path)
        assert anon_resp.status_code == 401, (path, anon_resp.text)
