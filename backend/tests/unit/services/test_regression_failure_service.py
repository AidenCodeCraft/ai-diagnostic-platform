"""PM-N3 回归失败归因工作台服务单测（fake 数据，不依赖真实回归执行）。"""

from __future__ import annotations

import pytest

from app.models import (
    ChatSession,
    GoldenSample,
    RegressionFailureCase,
    RegressionRun,
    RetrievalTrace,
    User,
)
from app.services.quality.regression_failure_service import (
    CAUSE_CODES,
    CAUSE_LABELS,
    FailureCaseError,
    RegressionFailureService,
)
import app.services.quality.regression_failure_service as rf_module


def _seed(db):
    admin = User(username="failure_admin", role="admin", is_active=True)
    db.add(admin)
    db.flush()

    session = ChatSession(title="回归会话", model="deepseek-chat")
    db.add(session)
    db.flush()

    trace = RetrievalTrace(
        session_id=session.id,
        question="设备无法开机怎么办",
        conclusion="检查电源适配器并长按复位",
        kb_candidates=[{"doc_id": 1, "title": "开机异常排查", "score": 0.91}],
        log_patterns={"matched": ["power_fail"]},
        timings={"retrieval_ms": 12.5, "generation_ms": 320},
        pipeline_version="p-2.0",
        kb_version="kb-7",
        prompt_version="prompt-v3",
    )
    db.add(trace)
    db.flush()

    sample = GoldenSample(
        question="设备无法开机怎么办",
        expected_answer="检查电源适配器并长按复位",
        expected_conclusion="answered",
        status="approved",
        category="电源",
        device_model="L10",
        sample_version=2,
        trace_id=trace.id,
        pipeline_version="sample-p",
        kb_version="sample-kb",
        prompt_version="sample-prompt",
        review_chain=["developer", "admin"],
        note="种子样本",
    )
    db.add(sample)
    db.flush()

    run = RegressionRun(
        run_id="run-001",
        triggered_by="manual",
        golden_version="g-abc",
        pipeline_version="p-2.0",
        kb_version="kb-7",
        total_samples=2,
        passed=1,
        failed=2,
        status="failed",
        failure_detail=[
            {"stage": "retrieval", "sample_id": sample.id, "question": sample.question, "rank": 4},
            {
                "stage": "generation",
                "sample_id": sample.id,
                "question": sample.question,
                "expected": "旧期望",
                "actual": "模型实际回答",
            },
            {
                "stage": "generation",
                "sample_id": 9999,
                "question": "已删除样本的问题",
                "expected": "E",
                "actual": "A",
            },
            # 纯门禁指标失败（无 sample_id）不是样本 case，不能入库成脏数据
            {"metric": "recall@5", "expected": 0.95, "actual": 0.5},
        ],
    )
    db.add(run)
    db.commit()
    return {"admin": admin, "sample": sample, "trace": trace, "session": session, "run": run}


def test_backfill_is_idempotent_and_enriches_context(db_session):
    seeded = _seed(db_session)
    service = RegressionFailureService(db_session)

    first = service.backfill()
    assert first == {"created": 3, "updated": 0}
    assert db_session.query(RegressionFailureCase).count() == 3

    second = service.backfill()
    assert second == {"created": 0, "updated": 0}
    assert db_session.query(RegressionFailureCase).count() == 3

    cases = (
        db_session.query(RegressionFailureCase)
        .filter(RegressionFailureCase.sample_id == seeded["sample"].id)
        .order_by(RegressionFailureCase.stage.asc())
        .all()
    )
    assert [c.stage for c in cases] == ["generation", "retrieval"]
    retrieval_case = cases[1]
    assert retrieval_case.status == "open"
    assert retrieval_case.cause_code is None
    assert retrieval_case.trace_id == seeded["trace"].id
    assert retrieval_case.model == "deepseek-chat"
    assert retrieval_case.provider == "deepseek"
    # 版本顺序：raw → trace → sample → run（retrieval 行无 raw，取 trace 优先于 sample）
    assert retrieval_case.pipeline_version == "p-2.0"
    assert retrieval_case.kb_version == "kb-7"
    assert retrieval_case.prompt_version == "prompt-v3"
    assert retrieval_case.hit_knowledge == seeded["trace"].kb_candidates

    generation_case = cases[0]
    assert generation_case.actual == "模型实际回答"
    assert generation_case.expected == "旧期望"

    deleted_case = (
        db_session.query(RegressionFailureCase)
        .filter(RegressionFailureCase.sample_id == 9999)
        .one()
    )
    assert deleted_case.question == "已删除样本的问题"
    assert deleted_case.model is None
    assert deleted_case.trace_id is None

    # 关联的列表接口首次调用也会回填；run_id 过滤只看该 run
    listed = service.list(run_id="run-001")
    assert listed["total"] == 3
    assert {item["run_id"] for item in listed["items"]} == {"run-001"}
    # 没有 failure_detail 的 run 不会生成 case
    db_session.add(RegressionRun(run_id="run-empty", total_samples=0, passed=0, failed=0))
    db_session.commit()
    assert service.backfill() == {"created": 0, "updated": 0}
    assert service.list(run_id="run-empty")["total"] == 0


def test_backfill_fills_late_context_without_overwriting_triage(db_session):
    seeded = _seed(db_session)
    service = RegressionFailureService(db_session)
    service.backfill()
    case = (
        db_session.query(RegressionFailureCase)
        .filter(
            RegressionFailureCase.sample_id == seeded["sample"].id,
            RegressionFailureCase.stage == "retrieval",
        )
        .one()
    )
    service.update(case.id, {"cause_code": "retrieval_error", "note": "人工归因"}, operator_id=seeded["admin"].id)

    # 模拟后续补齐 trace：只往空字段里填，不覆盖人工归因与已有实际回答
    seeded["trace"].conclusion = "新的结论"
    db_session.commit()
    result = service.backfill()
    assert result["created"] == 0
    db_session.refresh(case)
    assert case.cause_code == "retrieval_error"
    assert case.cause_note == "人工归因"
    assert case.status == "triaged"
    assert case.actual is None  # retrieval 行原始 detail 本就没有 actual，不会拿 trace 去冒充 actual


def test_get_detail_includes_sample_trace_session_and_versions(db_session):
    seeded = _seed(db_session)
    service = RegressionFailureService(db_session)
    service.backfill()
    case = (
        db_session.query(RegressionFailureCase)
        .filter(
            RegressionFailureCase.sample_id == seeded["sample"].id,
            RegressionFailureCase.stage == "retrieval",
        )
        .one()
    )

    detail = service.get(case.id)
    assert detail["question"] == "设备无法开机怎么办"
    assert detail["expected"] == "answered"  # expected_conclusion 优先于 expected_answer
    assert detail["actual"] is None
    assert detail["model"] == "deepseek-chat"
    assert detail["provider"] == "deepseek"
    assert detail["pipeline_version"] == "p-2.0"
    assert detail["kb_version"] == "kb-7"
    assert detail["prompt_version"] == "prompt-v3"
    assert detail["hit_knowledge"] == [
        {"doc_id": 1, "title": "开机异常排查", "score": 0.91}
    ]
    assert detail["sample"]["question"] == seeded["sample"].question
    assert detail["test_case"]["id"] == seeded["sample"].id
    assert detail["expected_answer"] == seeded["sample"].expected_answer
    assert detail["expected_conclusion"] == "answered"
    assert detail["actual_conclusion"] == seeded["trace"].conclusion
    assert detail["trace"]["id"] == seeded["trace"].id
    assert detail["trace"]["kb_candidates"] == seeded["trace"].kb_candidates
    assert detail["trace"]["conclusion"] == seeded["trace"].conclusion
    assert detail["session"] == {
        "id": seeded["session"].id, "model": "deepseek-chat", "title": "回归会话"
    }
    assert detail["run"]["run_id"] == "run-001"

    with pytest.raises(FailureCaseError) as exc:
        service.get(99999)
    assert exc.value.status_code == 404


def test_list_filters_and_pagination(db_session):
    _seed(db_session)
    service = RegressionFailureService(db_session)
    service.backfill()
    cases = db_session.query(RegressionFailureCase).order_by(RegressionFailureCase.id.asc()).all()
    service.update(
        cases[0].id,
        {"cause_code": "sample_revision", "status": "ignored"},
        operator_id=1,
    )
    service.update(cases[1].id, {"cause_code": "knowledge_missing"}, operator_id=1)

    all_rows = service.list()
    assert all_rows["total"] == 3
    assert all_rows["page"] == 1 and all_rows["page_size"] == 20

    triaged = service.list(status="triaged")
    assert triaged["total"] == 1
    assert triaged["items"][0]["cause_label"] == "知识缺失"
    ignored = service.list(status="ignored")
    assert ignored["total"] == 1 and ignored["items"][0]["cause_label"] == "样本需修订"

    knowledge = service.list(cause_code="knowledge_missing")
    assert knowledge["total"] == 1
    assert knowledge["items"][0]["id"] == cases[1].id

    by_stage = service.list(stage="retrieval")
    assert by_stage["total"] == 1

    page1 = service.list(page=1, page_size=2)
    page2 = service.list(page=2, page_size=2)
    assert len(page1["items"]) == 2 and len(page2["items"]) == 1
    assert page1["total"] == 3 and page2["total"] == 3
    # 默认按 id 倒序，分页不重叠
    assert {r["id"] for r in page1["items"]}.isdisjoint({r["id"] for r in page2["items"]})

    with pytest.raises(FailureCaseError):
        service.list(status="bogus")
    with pytest.raises(FailureCaseError):
        service.list(cause_code="bogus")


def test_update_triage_validation_and_auto_status(db_session):
    seeded = _seed(db_session)
    service = RegressionFailureService(db_session)
    service.backfill()
    case = db_session.query(RegressionFailureCase).first()
    admin = seeded["admin"]

    updated = service.update(
        case.id,
        {
            "cause_code": "model_regression",
            "note": "  同题在旧模型通过，新模型答非所问  ",
            "assigned_to": admin.id,
        },
        operator_id=admin.id,
    )
    assert updated["cause_code"] == "model_regression"
    assert updated["cause_label"] == "模型缺陷"
    assert updated["cause_note"] == "同题在旧模型通过，新模型答非所问"
    assert updated["assigned_to"] == admin.id
    assert updated["status"] == "triaged"
    assert updated["status_label"] == "已归因"
    assert updated["updated_by"] == admin.id
    assert updated["updated_at"] is not None

    # 显式状态不会被自动 triaged 覆盖
    ignored = service.update(case.id, {"status": "ignored"}, operator_id=admin.id)
    assert ignored["status"] == "ignored"
    fixed = service.update(case.id, {"status": "fixed"}, operator_id=admin.id)
    assert fixed["status"] == "fixed"
    # 显式把 cause_code 清空（待重新归因）是允许的
    cleared = service.update(case.id, {"cause_code": None}, operator_id=admin.id)
    assert cleared["cause_code"] is None and cleared["cause_label"] is None
    assert set(CAUSE_CODES) == {
        "sample_revision", "knowledge_missing", "retrieval_error",
        "model_regression", "service_error", "unknown",
    }
    assert CAUSE_LABELS["service_error"] == "临时服务错误"

    for bad_payload in (
        {"cause_code": "not_a_cause"},
        {"status": "done"},
        {"assigned_to": 99999},
        {"assigned_to": "1"},
        {"note": 123},
        {"unknown_field": 1},
        {},
    ):
        with pytest.raises(FailureCaseError):
            service.update(case.id, bad_payload, operator_id=admin.id)
    with pytest.raises(FailureCaseError) as exc:
        service.update(99999, {"status": "ignored"}, operator_id=admin.id)
    assert exc.value.status_code == 404


def test_rerun_executes_selected_samples_and_writes_back(db_session, monkeypatch):
    seeded = _seed(db_session)
    sample = seeded["sample"]
    sample.kb_expected = [{"doc_id": 1, "section": "开机异常排查"}]
    db_session.commit()
    service = RegressionFailureService(db_session)
    service.backfill()
    cases = db_session.query(RegressionFailureCase).order_by(RegressionFailureCase.id.asc()).all()
    ids = [c.id for c in cases]
    calls = []

    def fake_execute(db, target_sample):
        calls.append(target_sample.id)
        return {
            "actual_conclusion": "answered",
            "references": [{"id": 1, "section": "开机异常排查", "title": "设备开机检查"}],
            "error": None,
        }

    monkeypatch.setattr(rf_module, "execute_sample_rerun", fake_execute)

    response = service.request_rerun(ids, operator_id=seeded["admin"].id)
    assert response["implemented"] is True
    assert response["executed"] is True
    # 样本 1 的 retrieval/generation 都通过；样本 9999 已不存在，整批记为 failed。
    assert response["status"] == "failed"
    assert response["total_samples"] == 2
    assert response["passed"] == 1 and response["failed"] == 1
    # 同一样本只真实执行一次（该样本有 retrieval + generation 两条 case）
    assert calls == [sample.id]
    assert response["requested_case_ids"] == ids
    assert response["requested_sample_ids"] == [sample.id, 9999]
    run_id = response["rerun_run_id"]
    assert run_id.startswith("rerun-")
    results_by_case = {r["case_id"]: r for r in response["results"]}
    assert results_by_case[ids[0]]["passed"] is True
    assert results_by_case[ids[1]]["passed"] is True
    assert results_by_case[ids[2]]["passed"] is False
    assert "无法重跑" in results_by_case[ids[2]]["error"]

    request_run = (
        db_session.query(RegressionRun).filter(RegressionRun.run_id == run_id).one()
    )
    assert request_run.status == "failed"
    assert request_run.finished_at is not None
    assert request_run.total_samples == 2
    assert request_run.passed == 1 and request_run.failed == 1
    assert request_run.triggered_by == f"failure_workbench:{seeded['admin'].id}"
    assert request_run.metrics["executed"] is True
    assert request_run.metrics["implemented"] is True
    assert request_run.metrics["request_type"] == "failure_rerun"
    assert request_run.metrics["requested_case_ids"] == ids
    assert request_run.metrics["requested_sample_ids"] == [sample.id, 9999]
    assert request_run.metrics["error_samples"] == 1
    assert len(request_run.metrics["case_results"]) == 3
    assert [d["sample_id"] for d in request_run.failure_detail] == [9999]
    assert request_run.metrics["replay_mode"] == "deterministic_conclusion_branch"
    evidence = request_run.metrics["sample_evidence"]
    assert evidence["scope"] == "selective_failure_rerun"
    assert evidence["run_id"] == run_id
    assert evidence["tested_config"]["provider"] == "mock"
    assert evidence["tested_config"]["model"] == "mock"
    assert evidence["tested_config"]["replay_mode"] == "deterministic_conclusion_branch"
    assert request_run.pipeline_version == evidence["tested_config"]["pipeline_version"]
    assert request_run.kb_version == evidence["tested_config"]["kb_version"]
    assert [row["sample_id"] for row in evidence["samples"]] == [sample.id]
    assert evidence["samples"][0]["sample_version"] == sample.sample_version
    assert evidence["samples"][0]["passed"] is True
    # Additive response metadata distinguishes this narrow mock replay from a
    # full regression or validation of the original production answer model.
    assert response["scope"] == "selective_failure_rerun"
    assert response["replay_mode"] == "deterministic_conclusion_branch"
    assert response["tested_provider"] == "mock"
    assert response["tested_model"] == "mock"
    assert response["original_answer_config_verified"] is False

    db_session.expire_all()
    after = db_session.query(RegressionFailureCase).order_by(RegressionFailureCase.id.asc()).all()
    for case in after:
        assert case.rerun_run_id == run_id
    assert [c.status for c in after] == ["fixed", "fixed", "open"]
    assert response["cases"][0]["rerun_run_id"] == run_id
    assert response["cases"][0]["status"] == "fixed"
    assert response["samples"][0]["sample_id"] == sample.id
    assert response["samples"][0]["passed"] is True
    assert response["samples"][1]["passed"] is False
    assert response["run"]["status"] == "failed"
    # 原 RegressionRun 未被改写
    original_run = db_session.query(RegressionRun).filter(RegressionRun.run_id == "run-001").one()
    assert original_run.failed == 2 and original_run.status == "failed"

    # 重复请求生成新的 run 记录并覆盖关联的最新 rerun_run_id；单样本通过 → passed
    second = service.request_rerun([ids[0], ids[0]], operator_id=1)
    assert second["requested_case_ids"] == [ids[0]]
    assert second["rerun_run_id"] != run_id
    assert second["status"] == "passed"
    assert second["passed"] == 1 and second["failed"] == 0
    assert len(calls) == 2
    db_session.expire_all()
    refreshed = db_session.query(RegressionFailureCase).filter(RegressionFailureCase.id == ids[0]).one()
    assert refreshed.rerun_run_id == second["rerun_run_id"]
    assert refreshed.status == "fixed"
    assert db_session.query(RegressionRun).filter(RegressionRun.run_id.like("rerun-%")).count() == 2

    for bad_ids in ([], None, "1", [True], [0], [{"id": 1}], [-3]):
        with pytest.raises(FailureCaseError):
            service.request_rerun(bad_ids, operator_id=1)
    with pytest.raises(FailureCaseError) as exc:
        service.request_rerun([99999], operator_id=1)
    assert exc.value.status_code == 404


def test_rerun_reopens_fixed_case_when_still_failing(db_session, monkeypatch):
    seeded = _seed(db_session)
    service = RegressionFailureService(db_session)
    service.backfill()
    case = (
        db_session.query(RegressionFailureCase)
        .filter(
            RegressionFailureCase.sample_id == seeded["sample"].id,
            RegressionFailureCase.stage == "generation",
        )
        .one()
    )
    case.status = "fixed"
    case.cause_code = "model_regression"
    db_session.commit()

    def fake_execute(db, sample):
        return {"actual_conclusion": "refused", "references": [], "error": None}

    monkeypatch.setattr(rf_module, "execute_sample_rerun", fake_execute)
    response = service.request_rerun([case.id], operator_id=seeded["admin"].id)
    assert response["status"] == "failed"
    assert response["passed"] == 0
    db_session.expire_all()
    refreshed = db_session.query(RegressionFailureCase).filter(RegressionFailureCase.id == case.id).one()
    assert refreshed.status == "triaged"
    assert refreshed.cause_code == "model_regression"


def test_rerun_counts_executor_exception_as_sample_error(db_session, monkeypatch):
    seeded = _seed(db_session)
    service = RegressionFailureService(db_session)
    service.backfill()
    case = (
        db_session.query(RegressionFailureCase)
        .filter(
            RegressionFailureCase.sample_id == seeded["sample"].id,
            RegressionFailureCase.stage == "generation",
        )
        .one()
    )

    def fake_execute(db, sample):
        raise RuntimeError("provider down")

    monkeypatch.setattr(rf_module, "execute_sample_rerun", fake_execute)
    response = service.request_rerun([case.id], operator_id=seeded["admin"].id)
    assert response["status"] == "failed"
    assert response["total_samples"] == 1 and response["failed"] == 1
    assert "RuntimeError: provider down" in response["samples"][0]["error"]
    db_session.expire_all()
    refreshed = db_session.query(RegressionFailureCase).filter(RegressionFailureCase.id == case.id).one()
    assert refreshed.status != "fixed"
