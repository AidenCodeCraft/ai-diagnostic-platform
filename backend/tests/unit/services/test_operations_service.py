"""OperationsService 聚合口径单测（SQLite 内存库）。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.config import settings
from app.models import (
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    GoldenSample,
    KnowledgeDocument,
    RegressionRun,
    RetrievalTrace,
    TokenUsage,
)
from app.services.system import model_pricing
from app.services.knowledge import provider_registry as registry_module
from app.services.system.operations_service import (
    OperationsService,
    candidate_doc_ids,
    message_doc_ids,
    utc_now,
)


@pytest.fixture(autouse=True)
def _isolate_admin_model_config(monkeypatch):
    """单测不读取开发机上的真实后台模型配置。"""

    monkeypatch.setattr(registry_module, "_load_admin_config", lambda: {})


def _session(db, model="deepseek-chat", *, deleted=False, created_at=None, title="会话"):
    row = ChatSession(
        title=title,
        model=model,
        is_deleted=deleted,
        created_at=created_at or utc_now(),
    )
    db.add(row)
    db.flush()
    return row


def _message(
    db,
    session_id,
    *,
    role="assistant",
    model=None,
    content="回答内容",
    sources=None,
    created_at=None,
):
    row = ChatMessage(
        session_id=session_id,
        role=role,
        content=content,
        model=model,
        sources=sources,
        created_at=created_at or utc_now(),
    )
    db.add(row)
    db.flush()
    return row


def _feedback(
    db,
    session_id,
    message_id,
    kind="not_helpful",
    status="approved",
    *,
    source="answer",
    is_active=True,
    model="deepseek-chat",
    process_status="open",
    golden_sample_id=None,
    knowledge_doc_id=None,
    created_at=None,
):
    row = AnswerFeedback(
        session_id=session_id,
        message_id=message_id,
        source=source,
        is_active=is_active,
        kind=kind,
        status=status,
        model=model,
        process_status=process_status,
        golden_sample_id=golden_sample_id,
        knowledge_doc_id=knowledge_doc_id,
        created_at=created_at or utc_now(),
    )
    db.add(row)
    db.flush()
    return row


def _doc(
    db,
    title,
    *,
    updated_at,
    created_at=None,
    last_verified_at=None,
    status="active",
    category="故障",
):
    row = KnowledgeDocument(
        title=title,
        content="内容",
        category=category,
        doc_type="manual",
        status=status,
        created_at=created_at or updated_at,
        updated_at=updated_at,
        last_verified_at=last_verified_at,
    )
    db.add(row)
    db.flush()
    return row


def _token(
    db,
    session_id,
    *,
    provider="deepseek",
    model="deepseek-chat",
    prompt=300,
    completion=200,
    total=None,
    cached=0,
    created_at=None,
):
    row = TokenUsage(
        session_id=session_id,
        provider=provider,
        model=model,
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total if total is not None else prompt + completion,
        cached_tokens=cached,
        created_at=created_at or utc_now(),
    )
    db.add(row)
    db.flush()
    return row


def _trace(db, session_id, message_id, *, question="问题", candidates=None, created_at=None):
    row = RetrievalTrace(
        session_id=session_id,
        message_id=message_id,
        question=question,
        kb_candidates=candidates,
        created_at=created_at or utc_now(),
    )
    db.add(row)
    db.flush()
    return row


def test_overview_funnel_rates_mock_snapshot_and_model_filter(db_session):
    db = db_session
    now = utc_now()

    # ---- sessions / messages ------------------------------------------
    s1 = _session(db, "deepseek-chat")
    s2 = _session(db, "deepseek-chat", deleted=True)
    s3 = _session(db, "mock")
    s4 = _session(db, "deepseek-chat", created_at=now - timedelta(days=10))
    s5 = _session(db, "deepseek-reasoner")

    m1 = _message(db, s1.id, model="deepseek-chat")
    # 用户消息不算回答
    _message(db, s1.id, role="user", model=None, content="用户提问")
    m3 = _message(db, s2.id, model="deepseek-chat")
    m4 = _message(db, s3.id, model="mock")
    m5 = _message(db, s4.id, model="deepseek-chat", created_at=now - timedelta(days=10))
    # 模型为空 → 回退到会话模型 deepseek-reasoner
    m6 = _message(db, s5.id, model=None)

    # ---- knowledge docs ------------------------------------------------
    doc_a = _doc(db, "被引用一", updated_at=now - timedelta(days=5), last_verified_at=now - timedelta(days=5))
    doc_b = _doc(db, "被引用二", updated_at=now - timedelta(days=2), last_verified_at=now - timedelta(days=40))
    doc_c = _doc(db, "陈旧未用", updated_at=now - timedelta(days=40), last_verified_at=None)
    doc_d = _doc(db, "新未用", updated_at=now - timedelta(days=2), last_verified_at=None)
    doc_e = _doc(db, "归档未用", updated_at=now - timedelta(days=40), last_verified_at=None, status="archived")

    # ---- golden samples / regression runs ------------------------------
    g1 = GoldenSample(question="已通过一", status="approved", source_type="manual")
    g2 = GoldenSample(question="已通过二", status="approved", source_type="manual")
    g3 = GoldenSample(question="草稿", status="draft", source_type="manual")
    g4 = GoldenSample(question="审核中", status="in_review", source_type="manual")
    g5 = GoldenSample(question="待复核", status="needs_recheck", source_type="manual")
    db.add_all([g1, g2, g3, g4, g5])
    db.flush()

    db.add_all(
        [
            RegressionRun(
                run_id="run-old",
                status="failed",
                passed=1,
                failed=4,
                total_samples=5,
                started_at=now - timedelta(days=2),
                finished_at=now - timedelta(days=2) + timedelta(minutes=10),
            ),
            RegressionRun(
                run_id="run-pass",
                status="passed",
                passed=4,
                failed=1,
                total_samples=5,
                started_at=now - timedelta(hours=2),
                finished_at=now - timedelta(hours=1),
            ),
            # 更新的 running / error 不得当成最近一次完成回归
            RegressionRun(
                run_id="run-running",
                status="running",
                passed=0,
                failed=0,
                total_samples=5,
                started_at=now,
            ),
            RegressionRun(
                run_id="run-error",
                status="error",
                passed=0,
                failed=5,
                total_samples=5,
                started_at=now - timedelta(minutes=10),
            ),
        ]
    )
    db.flush()

    # ---- tokens --------------------------------------------------------
    _token(db, s1.id, prompt=600, completion=400, total=1000, cached=100, created_at=now)
    _token(db, s1.id, prompt=300, completion=200, total=500, cached=0, created_at=now)
    _token(db, s3.id, provider="mock", model="mock", prompt=500, completion=499, total=999, created_at=now)
    _token(db, s2.id, prompt=150, completion=150, total=300, created_at=now)
    _token(db, s4.id, prompt=400, completion=300, total=700, created_at=now - timedelta(days=10))

    # ---- traces --------------------------------------------------------
    _trace(db, s1.id, m1.id, question="q1", candidates={"candidates": [{"doc_id": doc_a.id}]}, created_at=now)
    _trace(db, s5.id, m6.id, question="q2", candidates={"candidates": []}, created_at=now)
    _trace(db, s1.id, m1.id, question="q3", candidates=None, created_at=now)
    _trace(db, s3.id, m4.id, question="q-mock", candidates={"candidates": []}, created_at=now)
    _trace(db, s2.id, m3.id, question="q-deleted", candidates={"candidates": []}, created_at=now)
    _trace(
        db, s4.id, m5.id, question="q-old", candidates={"candidates": []}, created_at=now - timedelta(days=10)
    )

    # ---- feedback ------------------------------------------------------
    # 有帮助、已审核且关联文档 → 计入 cited_docs
    _feedback(
        db,
        s1.id,
        m1.id,
        kind="helpful",
        status="approved",
        model="deepseek-chat",
        process_status="closed",
        knowledge_doc_id=doc_b.id,
    )
    _feedback(db, s1.id, m1.id, kind="not_helpful", status="pending", model="deepseek-chat", process_status="open")
    _feedback(
        db,
        s5.id,
        m6.id,
        kind="not_helpful",
        status="approved",
        model="deepseek-reasoner",
        process_status="closed",
    )
    _feedback(
        db,
        s5.id,
        m6.id,
        kind="not_helpful",
        status="approved",
        model="deepseek-reasoner",
        process_status="verifying",
        golden_sample_id=g5.id,
    )
    # 平台快照来源 → 忽略
    _feedback(
        db,
        s1.id,
        m1.id,
        kind="not_helpful",
        status="approved",
        source="platform",
        model="deepseek-chat",
    )
    # 已撤回 → 仅 withdrawn 计数
    _feedback(db, s1.id, m1.id, kind="helpful", status="approved", is_active=False, model="deepseek-chat")
    # 会话已删除，但反馈快照独立统计
    _feedback(db, s2.id, m3.id, kind="not_helpful", status="approved", model="deepseek-chat", process_status="triaged")
    # Mock 反馈 → 不进正式
    _feedback(db, s3.id, m4.id, kind="not_helpful", status="approved", model="mock", process_status="open")
    # 窗口外
    _feedback(
        db,
        s4.id,
        m5.id,
        kind="not_helpful",
        status="approved",
        model="deepseek-chat",
        process_status="open",
        created_at=now - timedelta(days=10),
    )
    # 反馈 model 为空 → 回退到回答消息模型 deepseek-chat
    _feedback(db, s1.id, m1.id, kind="not_helpful", status="pending", model=None, process_status="open")
    db.commit()

    # 消息 sources 带重复 id/doc_id 只计一次
    m1.sources = [{"id": doc_a.id}, {"doc_id": str(doc_a.id)}]
    db.add(m1)
    db.commit()

    expected_cost = 0.0
    for prompt, completion, cached in ((600, 400, 100), (300, 200, 0)):
        resolved = model_pricing.resolve_price("deepseek", "deepseek-chat")
        assert resolved["source"] != "default"
        expected_cost += float(
            model_pricing.cost_yuan(
                resolved,
                prompt_tokens=prompt,
                completion_tokens=completion,
                cached_tokens=cached,
                moment=now,
            )
        )
    assert expected_cost > 0

    service = OperationsService(db)
    data = service.overview(days=7)

    assert data["window_days"] == 7
    assert str(data["generated_at"]).endswith("Z")
    assert [item["key"] for item in data["funnel"]] == [
        "sessions",
        "answers",
        "feedback",
        "negative",
        "pending",
        "golden",
        "regression",
    ]
    funnel = {item["key"]: item["count"] for item in data["funnel"]}
    assert funnel == {
        "sessions": 2,
        "answers": 2,
        "feedback": 6,
        "negative": 5,
        "pending": 4,
        "golden": 5,
        "regression": 4,
    }

    rates = data["rates"]
    assert rates["helpful_rate"] == pytest.approx(1 / 6, abs=1e-4)
    assert rates["resolution_rate"] == pytest.approx(2 / 5, abs=1e-4)
    assert rates["golden_pass_rate"] == pytest.approx(4 / 5, abs=1e-4)
    assert rates["feedback_coverage"] == pytest.approx(6 / 2, abs=1e-4)

    fb = data["feedback"]
    assert fb == {
        "helpful": 1,
        "not_helpful": 5,
        "total": 6,
        "helpful_rate": pytest.approx(1 / 6, abs=1e-4),
        "pending_review": 2,
        "open": 4,
        "closed": 1,
        "golden_converted": 1,
        "withdrawn": 1,
    }

    knowledge = data["knowledge"]
    assert knowledge["total"] == 5
    assert knowledge["active"] == 4
    assert knowledge["cited_docs"] == 2
    assert knowledge["uncited_docs"] == 3
    assert knowledge["zero_hit_questions"] == 2
    assert knowledge["zero_hit_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert knowledge["needs_recheck"] == 1
    assert knowledge["stale_unused"] == 2
    assert knowledge["verified"] == 1
    assert knowledge["unverified"] == 3
    assert knowledge["stale_unverified"] == 1

    golden = data["golden"]
    assert golden["total"] == 5
    assert golden["approved"] == 2
    assert golden["draft"] == 1
    assert golden["in_review"] == 1
    assert golden["needs_recheck"] == 1
    assert golden["pass_rate"] == pytest.approx(0.8, abs=1e-4)
    assert golden["last_run_status"] == "passed"
    assert str(golden["last_run_at"]).endswith("Z")

    models = {item["model"]: item for item in data["models"]}
    assert set(models) == {"deepseek-chat", "deepseek-reasoner"}
    chat = models["deepseek-chat"]
    assert chat["sessions"] == 1
    assert chat["answers"] == 1
    assert chat["helpful"] == 1
    assert chat["not_helpful"] == 3
    assert chat["helpful_rate"] == pytest.approx(0.25, abs=1e-4)
    assert chat["tokens"] == 1500
    assert chat["estimated_cost"] == pytest.approx(expected_cost, abs=1e-5)
    reasoner = models["deepseek-reasoner"]
    assert reasoner["sessions"] == 1
    assert reasoner["answers"] == 1
    assert reasoner["helpful"] == 0
    assert reasoner["not_helpful"] == 2
    assert reasoner["helpful_rate"] == 0.0
    assert reasoner["tokens"] == 0
    assert reasoner["estimated_cost"] == 0.0

    assert len(data["daily"]) == 7
    assert data["daily"][-1]["sessions"] == 2
    assert data["daily"][-1]["answers"] == 2
    assert data["daily"][-1]["helpful"] == 1
    assert data["daily"][-1]["not_helpful"] == 5
    assert sum(day["sessions"] for day in data["daily"]) == 2

    # ---- mock summary & alerts ----------------------------------------
    mock = data["mock"]
    assert mock["active"] is True
    assert mock["models"] == 1
    assert mock["sessions"] == 1
    assert mock["token"] == 999
    assert mock["cost"] == 0.0
    assert mock["alert"]

    alerts = {item["key"]: item for item in data["alerts"]}
    assert alerts["mock_mode"]["severity"] == "high"
    assert alerts["knowledge_zero_hit"]["severity"] == "high"
    assert alerts["model_negative:deepseek-chat"]["severity"] == "high"
    assert "model_negative:deepseek-reasoner" not in alerts
    assert "feedback_aging" not in alerts
    for alert in data["alerts"]:
        assert {"key", "severity", "title", "hint", "count", "route"} <= set(alert)

    # ---- model filter --------------------------------------------------
    filtered = service.overview(days=7, model="deepseek-reasoner")
    ffunnel = {item["key"]: item["count"] for item in filtered["funnel"]}
    assert ffunnel == {
        "sessions": 1,
        "answers": 1,
        "feedback": 2,
        "negative": 2,
        "pending": 1,
        "golden": 5,
        "regression": 4,
    }
    assert filtered["feedback"]["helpful"] == 0
    assert filtered["feedback"]["not_helpful"] == 2
    assert filtered["feedback"]["open"] == 1
    assert filtered["feedback"]["closed"] == 1
    assert filtered["feedback"]["pending_review"] == 0
    assert filtered["feedback"]["golden_converted"] == 1
    assert filtered["feedback"]["withdrawn"] == 0
    assert filtered["rates"]["helpful_rate"] == 0.0
    # f3(closed) 与 f4(golden_sample_id) 两条都算已解决 → 2/2
    assert filtered["rates"]["resolution_rate"] == pytest.approx(1.0, abs=1e-4)
    assert filtered["rates"]["feedback_coverage"] == pytest.approx(2.0, abs=1e-4)
    assert [item["model"] for item in filtered["models"]] == ["deepseek-reasoner"]
    # 过滤后仅剩一条 reasoner 轨迹且零命中
    assert filtered["knowledge"]["zero_hit_questions"] == 1
    assert filtered["knowledge"]["zero_hit_rate"] == 1.0
    # 文档 / 黄金存量是全局口径，不随模型过滤变化
    assert filtered["knowledge"]["cited_docs"] == 2
    assert filtered["golden"]["total"] == 5
    assert filtered["daily"][-1]["sessions"] == 1
    assert filtered["daily"][-1]["answers"] == 1
    assert filtered["daily"][-1]["not_helpful"] == 2
    falerts = {item["key"]: item for item in filtered["alerts"]}
    assert "model_negative:deepseek-chat" not in falerts
    assert "model_negative:deepseek-reasoner" not in falerts
    assert falerts["knowledge_zero_hit"]["severity"] == "high"

    # 可选 models 接口
    model_rows = service.models(days=7)
    assert [item["model"] for item in model_rows["models"]] == [item["model"] for item in data["models"]]
    assert model_rows["window_days"] == 7


def test_days_zero_unknown_pricing_and_validation(db_session):
    db = db_session
    now = utc_now()
    unknown = "zzz-unpriced-model-2026"
    old_s = _session(db, unknown, created_at=now - timedelta(days=10))
    new_s = _session(db, unknown)
    old_m = _message(db, old_s.id, model=unknown, created_at=now - timedelta(days=10))
    _message(db, new_s.id, model=unknown)
    _token(
        db,
        old_s.id,
        provider="zzz-provider",
        model=unknown,
        prompt=50,
        completion=30,
        total=120,
        created_at=now - timedelta(days=10),
    )
    _token(db, new_s.id, provider="zzz-provider", model=unknown, prompt=40, completion=40, total=80)
    _trace(db, old_s.id, old_m.id, question="旧问题", candidates={"candidates": []}, created_at=now - timedelta(days=10))
    db.commit()

    service = OperationsService(db)
    week = service.overview(days=7)
    week_models = {item["model"]: item for item in week["models"]}
    assert week_models[unknown]["answers"] == 1
    assert week_models[unknown]["tokens"] == 80
    assert week_models[unknown]["estimated_cost"] == 0.0
    assert {item["key"]: item["count"] for item in week["funnel"]}["sessions"] == 1

    all_time = service.overview(days=0)
    assert all_time["window_days"] == 0
    all_models = {item["model"]: item for item in all_time["models"]}
    assert all_models[unknown]["sessions"] == 2
    assert all_models[unknown]["answers"] == 2
    assert all_models[unknown]["tokens"] == 200
    # 未知供应商/模型不猜价格 → 0
    assert all_models[unknown]["estimated_cost"] == 0.0
    assert sum(day["sessions"] for day in all_time["daily"]) == 2
    assert len(all_time["daily"]) >= 11
    assert all_time["knowledge"]["zero_hit_questions"] == 1
    assert {item["key"]: item["count"] for item in all_time["funnel"]}["sessions"] == 2

    with pytest.raises(ValueError):
        service.overview(days=366)
    with pytest.raises(ValueError):
        service.overview(days=-1)


def test_doc_id_extraction_helpers():
    # trace 候选：int / str / dict（doc_id 或 id）并去重
    assert candidate_doc_ids({"candidates": [{"doc_id": 3}, {"doc_id": "3"}, {"id": 4}, 5, "6", None, {"x": 1}]}) == {3, 4, 5, 6}
    assert candidate_doc_ids({"candidates": []}) == set()
    assert candidate_doc_ids(None) == set()
    assert candidate_doc_ids({"doc_id": 7}) == {7}
    assert candidate_doc_ids([{"document_id": 8}]) == {8}

    # 消息 sources：同条消息同文档只计一次
    assert message_doc_ids([{"id": 3}, {"doc_id": "3"}, {"document_id": 9}, {"id": 0}, {"id": True}]) == {3, 9}
    assert message_doc_ids(None) == set()
    assert message_doc_ids({"sources": [{"id": 11}, {"id": 11}]}) == {11}


def test_runtime_mock_uses_admin_default_instead_of_stale_env(db_session, monkeypatch):
    """后台已配置并默认使用真实模型时，环境里的 LLM_PROVIDER=mock 不应触发演示警报。"""

    monkeypatch.setattr(
        registry_module,
        "_load_admin_config",
        lambda: {
            "llm": {
                "models": [
                    {
                        "model": "deepseek-v4-flash",
                        "provider": "deepseek",
                        "api_key": "sk-test",
                        "isDefault": True,
                    }
                ]
            }
        },
    )
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")

    data = OperationsService(db_session).overview(days=7)

    assert data["mock"] == {
        "active": False,
        "models": 0,
        "sessions": 0,
        "cost": 0.0,
        "token": 0,
        "alert": None,
        "provider": None,
        "model": None,
        "model_names": [],
        "feedback": 0,
    }
    assert "mock_mode" not in {item["key"] for item in data["alerts"]}
    assert "mock_activity" not in {item["key"] for item in data["alerts"]}


def test_runtime_mock_follows_admin_default_when_it_is_actually_mock(db_session, monkeypatch):
    """后台默认模型确实是 Mock 时仍保留高优先级模式提示。"""

    monkeypatch.setattr(
        registry_module,
        "_load_admin_config",
        lambda: {
            "llm": {
                "models": [
                    {
                        "model": "mock",
                        "provider": "mock",
                        "isDefault": True,
                    }
                ]
            }
        },
    )
    monkeypatch.setattr(settings, "LLM_PROVIDER", "deepseek")

    data = OperationsService(db_session).overview(days=7)

    assert data["mock"]["active"] is True
    assert "Mock" in data["mock"]["alert"]
    alerts = {item["key"]: item for item in data["alerts"]}
    assert alerts["mock_mode"]["severity"] == "high"


def test_runtime_mock_supports_legacy_admin_llm_config(db_session, monkeypatch):
    """兼容后台旧的 llm.provider/model 单模型配置。"""

    monkeypatch.setattr(
        registry_module,
        "_load_admin_config",
        lambda: {"llm": {"provider": "deepseek", "model": "deepseek-chat"}},
    )
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")

    data = OperationsService(db_session).overview(days=7)

    assert data["mock"]["active"] is False
    assert data["mock"]["alert"] is None
