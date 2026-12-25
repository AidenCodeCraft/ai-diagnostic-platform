"""AnalysisTaskService：流水线 usage 接入请求级 scope 并只记录真实上报。"""

import pytest

from app.models import Analysis, Log, TokenUsage, User
from app.services.diagnostics import analysis_task_service as task_module
from app.services.diagnostics import diagnosis_pipeline as pipeline_module
from app.services.diagnostics.analysis_task_service import AnalysisTaskService
from app.services.knowledge.provider_registry import ProviderRegistry
from app.services.providers.usage import report_usage


ACTUAL_MODEL = "actual-analysis-model"
ACTUAL_PROVIDER = "actual-analysis-provider"
REPORTED_USAGE = {
    "prompt_tokens": 21,
    "completion_tokens": 9,
    "total_tokens": 30,
    "prompt_tokens_details": {"cached_tokens": 4},
}


class _FakeProvider:
    name = ACTUAL_PROVIDER
    model = ACTUAL_MODEL


class _FakePipeline:
    """模拟流水线内 provider：通过同一 usage_scope 上报真实消耗。"""

    seen_models: list[str | None] = []
    reported_usages = [REPORTED_USAGE]

    def __init__(self, db, model=None):
        self.db = db
        self.model = model
        type(self).seen_models.append(model)

    def run(self, file_path, user_query="", on_stage=None):
        for usage in type(self).reported_usages:
            report_usage(usage)
        return {
            "summary": "分析完成",
            "root_cause": "USB 超时",
            "confidence": 0.82,
            "next_steps": ["检查线缆"],
            "support_missing": False,
        }


class _RecorderExecutor:
    def __init__(self):
        self.calls = []

    def submit(self, fn, *args):
        self.calls.append((fn, args))


@pytest.fixture(autouse=True)
def _fake_pipeline_and_provider(monkeypatch):
    _FakePipeline.seen_models = []
    _FakePipeline.reported_usages = [REPORTED_USAGE]
    monkeypatch.setattr(pipeline_module, "DiagnosisPipeline", _FakePipeline)
    monkeypatch.setattr(ProviderRegistry, "get_provider", lambda self, name: _FakeProvider())


def _make_user(db_session) -> User:
    user = User(username="analysis-usage-owner", password_hash="x", role="engineer")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_log(db_session, tmp_path) -> Log:
    path = tmp_path / "analysis-usage.log"
    path.write_text("boot ok\nusb timeout error\n", encoding="utf-8")
    log = Log(filename=path.name, file_path=str(path), size=path.stat().st_size, status="uploaded")
    db_session.add(log)
    db_session.commit()
    db_session.refresh(log)
    return log


def _single_analysis_usage(db_session, user_id: int) -> TokenUsage:
    rows = db_session.query(TokenUsage).filter(
        TokenUsage.scene == "analysis",
        TokenUsage.user_id == user_id,
    ).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.session_id is None
    assert row.provider == ACTUAL_PROVIDER
    assert row.model == ACTUAL_MODEL
    assert row.prompt_tokens == 21
    assert row.completion_tokens == 9
    assert row.total_tokens == 30
    assert row.cached_tokens == 4
    assert row.estimated is False
    return row


def test_sync_run_records_real_analysis_usage_with_pipeline_model(db_session, tmp_path):
    user = _make_user(db_session)
    log = _make_log(db_session, tmp_path)

    result = AnalysisTaskService(db_session).run_analysis(
        log.id, model=ACTUAL_MODEL, user_query="USB 超时", user_id=user.id,
    )

    assert result["status"] == "completed"
    assert result["model"] == ACTUAL_MODEL
    assert _FakePipeline.seen_models == [ACTUAL_MODEL]
    _single_analysis_usage(db_session, user.id)


def test_sync_run_without_reported_usage_does_not_estimate(db_session, tmp_path):
    user = _make_user(db_session)
    log = _make_log(db_session, tmp_path)
    _FakePipeline.reported_usages = []

    result = AnalysisTaskService(db_session).run_analysis(
        log.id, model=ACTUAL_MODEL, user_query="USB 超时", user_id=user.id,
    )

    assert result["status"] == "completed"
    assert _FakePipeline.seen_models == [ACTUAL_MODEL]
    rows = db_session.query(TokenUsage).filter(
        TokenUsage.scene == "analysis", TokenUsage.user_id == user.id,
    ).all()
    assert rows == []


def test_provider_retry_usage_is_merged_into_one_analysis_row(db_session, tmp_path):
    user = _make_user(db_session)
    log = _make_log(db_session, tmp_path)
    _FakePipeline.reported_usages = [
        REPORTED_USAGE,
        {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    ]

    result = AnalysisTaskService(db_session).run_analysis(
        log.id, model=ACTUAL_MODEL, user_query="USB 超时", user_id=user.id,
    )

    assert result["status"] == "completed"
    rows = db_session.query(TokenUsage).filter(
        TokenUsage.scene == "analysis", TokenUsage.user_id == user.id,
    ).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.provider == ACTUAL_PROVIDER
    assert row.model == ACTUAL_MODEL
    assert row.prompt_tokens == 31
    assert row.completion_tokens == 14
    assert row.total_tokens == 45
    assert row.cached_tokens == 4
    assert row.estimated is False


def test_async_run_records_real_analysis_usage_once(db_session, tmp_path, monkeypatch):
    user = _make_user(db_session)
    log = _make_log(db_session, tmp_path)
    recorder = _RecorderExecutor()
    monkeypatch.setattr(task_module, "_EXECUTOR", recorder)

    created = AnalysisTaskService(db_session).run_analysis_async(
        log.id,
        model=ACTUAL_MODEL,
        user_query="USB 超时",
        request_id="analysis-usage-async",
        user_id=user.id,
    )

    assert created["status"] == "pending"
    assert created["model"] == ACTUAL_MODEL
    assert len(recorder.calls) == 1
    execute, args = recorder.calls[0]
    assert args[1] == "USB 超时"
    execute(*args)

    db_session.expire_all()
    analysis = db_session.query(Analysis).filter(Analysis.id == created["id"]).one()
    assert analysis.status == "completed"
    assert analysis.owner_id == user.id
    assert analysis.model == ACTUAL_MODEL
    assert _FakePipeline.seen_models == [ACTUAL_MODEL]
    _single_analysis_usage(db_session, user.id)
