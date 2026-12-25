"""分析任务取消：真实取消、cancelled 重试、owner 隔离与迟到 worker 不回写。"""

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.models import Analysis, Log, User
from app.services.diagnostics import analysis_task_service as task_module
from app.services.diagnostics.analysis_task_service import AnalysisTaskService


class _RecorderExecutor:
    def __init__(self):
        self.calls = []

    def submit(self, fn, *args):
        self.calls.append((fn, args))


def _make_log(db_session, tmp_path) -> Log:
    path = tmp_path / "a.log"
    path.write_text("boot ok\nusb timeout error\n", encoding="utf-8")
    log = Log(filename="a.log", file_path=str(path), size=path.stat().st_size, status="uploaded")
    db_session.add(log)
    db_session.commit()
    db_session.refresh(log)
    return log


def _make_owner(db_session, username: str = "cancel_owner") -> User:
    user = User(username=username, password_hash="x", role="user", is_active=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_analysis(
    db_session, log, status: str, *, owner_id=None, run_token=None,
    user_query: str = "USB 反复掉盘",
) -> Analysis:
    analysis = Analysis(
        log_id=log.id,
        owner_id=owner_id,
        status=status,
        model="mock",
        run_token=run_token,
        user_query=user_query,
    )
    db_session.add(analysis)
    db_session.commit()
    db_session.refresh(analysis)
    return analysis


def _refreshed(db_session, analysis_id: int) -> Analysis:
    db_session.expire_all()
    row = db_session.query(Analysis).filter(Analysis.id == analysis_id).first()
    assert row is not None
    return row


class TestCancelAnalysis:
    def test_cancel_pending_task(self, db_session, tmp_path):
        owner = _make_owner(db_session)
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(db_session, log, "pending", owner_id=owner.id)

        result = AnalysisTaskService(db_session).cancel_analysis(
            int(analysis.id), user_id=int(owner.id),
        )

        assert result == {"id": int(analysis.id), "status": "cancelled"}
        row = _refreshed(db_session, int(analysis.id))
        assert row.status == "cancelled"
        assert row.run_token is None
        assert row.error_message == "用户已取消"
        assert row.result is None

    def test_cancel_running_task_clears_token(self, db_session, tmp_path):
        owner = _make_owner(db_session)
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(
            db_session, log, "running", owner_id=owner.id, run_token="running-token",
        )
        analysis.summary = "[进度] ③ 规则引擎匹配…"
        db_session.commit()

        result = AnalysisTaskService(db_session).cancel_analysis(
            int(analysis.id), user_id=int(owner.id),
        )

        assert result["status"] == "cancelled"
        row = _refreshed(db_session, int(analysis.id))
        assert row.status == "cancelled"
        assert row.run_token is None
        assert row.error_message == "用户已取消"

        # 再次取消（已终态）必须拒绝，且不覆盖既有取消信息
        with pytest.raises(ValueError, match="只有排队中或运行中的任务可以取消"):
            AnalysisTaskService(db_session).cancel_analysis(
                int(analysis.id), user_id=int(owner.id),
            )
        assert _refreshed(db_session, int(analysis.id)).status == "cancelled"

    @pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
    def test_cancel_rejects_terminal_tasks(self, db_session, tmp_path, status):
        owner = _make_owner(db_session)
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(db_session, log, status, owner_id=owner.id)

        with pytest.raises(ValueError, match="只有排队中或运行中的任务可以取消"):
            AnalysisTaskService(db_session).cancel_analysis(
                int(analysis.id), user_id=int(owner.id),
            )

        row = _refreshed(db_session, int(analysis.id))
        assert row.status == status
        assert row.error_message is None

    def test_cancel_is_owner_scoped(self, db_session, tmp_path):
        owner = _make_owner(db_session, "cancel_owner_a")
        other = _make_owner(db_session, "cancel_owner_b")
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(
            db_session, log, "pending", owner_id=owner.id, run_token="token-a",
        )

        with pytest.raises(ValueError, match="analysis not found"):
            AnalysisTaskService(db_session).cancel_analysis(
                int(analysis.id), user_id=int(other.id),
            )
        # 匿名范围（user_id=None）同样看不到有主任务
        with pytest.raises(ValueError, match="analysis not found"):
            AnalysisTaskService(db_session).cancel_analysis(int(analysis.id))

        row = _refreshed(db_session, int(analysis.id))
        assert row.status == "pending"
        assert row.run_token == "token-a"
        assert row.error_message is None


class TestRetryCancelled:
    def test_retry_cancelled_task_requeues_with_new_token(
        self, db_session, tmp_path, monkeypatch,
    ):
        owner = _make_owner(db_session)
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(
            db_session, log, "running", owner_id=owner.id, run_token="old-token",
        )
        service = AnalysisTaskService(db_session)
        service.cancel_analysis(int(analysis.id), user_id=int(owner.id))

        recorder = _RecorderExecutor()
        monkeypatch.setattr(task_module, "_EXECUTOR", recorder)

        result = AnalysisTaskService(db_session).retry_analysis(
            int(analysis.id), user_id=int(owner.id),
        )

        assert result["status"] == "pending"
        assert len(recorder.calls) == 1
        fn, args = recorder.calls[0]
        assert fn is AnalysisTaskService._execute_async
        assert args[0] == int(analysis.id)
        assert args[1] == "USB 反复掉盘"
        new_token = args[2]
        assert isinstance(new_token, str) and len(new_token) == 32
        assert new_token != "old-token"

        row = _refreshed(db_session, int(analysis.id))
        assert row.status == "pending"
        assert row.run_token == new_token
        assert row.error_message is None

    def test_retry_cancelled_owner_still_enforced(self, db_session, tmp_path, monkeypatch):
        owner = _make_owner(db_session, "retry_owner_a")
        other = _make_owner(db_session, "retry_owner_b")
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(db_session, log, "cancelled", owner_id=owner.id)
        analysis.error_message = "用户已取消"
        db_session.commit()
        recorder = _RecorderExecutor()
        monkeypatch.setattr(task_module, "_EXECUTOR", recorder)

        with pytest.raises(ValueError, match="analysis not found"):
            AnalysisTaskService(db_session).retry_analysis(
                int(analysis.id), user_id=int(other.id),
            )

        assert recorder.calls == []
        row = _refreshed(db_session, int(analysis.id))
        assert row.status == "cancelled"
        assert row.error_message == "用户已取消"


class TestStaleWorkerFencing:
    @pytest.mark.parametrize(
        "status,row_token,guard_token",
        [
            ("cancelled", None, "old-token"),
            ("pending", "new-token", "old-token"),
            ("running", "new-token", "old-token"),
            ("failed", "old-token", "old-token"),
            ("completed", "old-token", "old-token"),
        ],
    )
    def test_execute_analysis_rejects_invalidated_attempt(
        self, db_session, tmp_path, status, row_token, guard_token,
    ):
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(db_session, log, status, run_token=row_token)
        service = AnalysisTaskService(db_session)
        service._run_guard_token = guard_token

        with pytest.raises(RuntimeError, match="分析任务已失效"):
            service._execute_analysis(analysis, "q")

        row = _refreshed(db_session, int(analysis.id))
        assert row.status == status
        assert row.summary is None
        assert row.result is None

    def test_late_worker_cannot_overwrite_cancelled_task(
        self, db_session, tmp_path, monkeypatch,
    ):
        owner = _make_owner(db_session)
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(
            db_session, log, "pending", owner_id=owner.id, run_token="old-token",
        )
        analysis_id = int(analysis.id)
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def _slow(self, analysis, user_query="", on_progress=None):
            started.set()
            release.wait(5)
            if on_progress:
                on_progress("⑤ 迟到的进度")
            finished.set()
            return {"summary": "迟到的结果", "root_cause": "late", "confidence": 0.9}

        monkeypatch.setattr(AnalysisTaskService, "_execute_analysis", _slow)
        monkeypatch.setattr(task_module, "ANALYSIS_TIMEOUT_SECONDS", 30)
        thread = threading.Thread(
            target=AnalysisTaskService._execute_async,
            args=(analysis_id, "USB 反复掉盘", "old-token"),
            daemon=True,
        )
        thread.start()
        try:
            assert started.wait(5), "worker never started"
            assert _refreshed(db_session, analysis_id).status == "running"

            cancelled = AnalysisTaskService(db_session).cancel_analysis(
                analysis_id, user_id=int(owner.id),
            )
            assert cancelled["status"] == "cancelled"
            row = _refreshed(db_session, analysis_id)
            assert row.run_token is None
            assert row.error_message == "用户已取消"
        finally:
            release.set()
        assert finished.wait(5)
        thread.join(timeout=5)
        assert not thread.is_alive()
        time.sleep(0.1)

        row = _refreshed(db_session, analysis_id)
        assert row.status == "cancelled"
        assert row.run_token is None
        assert row.error_message == "用户已取消"
        assert row.summary is None
        assert row.result is None
        assert row.root_cause is None

    def test_old_worker_cannot_overwrite_retried_cancelled_task(
        self, db_session, tmp_path, monkeypatch,
    ):
        owner = _make_owner(db_session)
        log = _make_log(db_session, tmp_path)
        analysis = _make_analysis(
            db_session, log, "pending", owner_id=owner.id, run_token="old-token",
        )
        analysis_id = int(analysis.id)
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def _slow(self, analysis, user_query="", on_progress=None):
            started.set()
            release.wait(5)
            if on_progress:
                on_progress("⑤ 迟到的进度")
            finished.set()
            return {"summary": "迟到的结果", "root_cause": "late", "confidence": 0.9}

        monkeypatch.setattr(AnalysisTaskService, "_execute_analysis", _slow)
        monkeypatch.setattr(task_module, "ANALYSIS_TIMEOUT_SECONDS", 30)
        thread = threading.Thread(
            target=AnalysisTaskService._execute_async,
            args=(analysis_id, "USB 反复掉盘", "old-token"),
            daemon=True,
        )
        thread.start()
        try:
            assert started.wait(5), "worker never started"
            AnalysisTaskService(db_session).cancel_analysis(
                analysis_id, user_id=int(owner.id),
            )
            recorder = _RecorderExecutor()
            monkeypatch.setattr(task_module, "_EXECUTOR", recorder)
            retried = AnalysisTaskService(db_session).retry_analysis(
                analysis_id, user_id=int(owner.id),
            )
            assert retried["status"] == "pending"
            new_token = recorder.calls[0][1][2]
            row = _refreshed(db_session, analysis_id)
            assert row.status == "pending"
            assert row.run_token == new_token
            assert row.error_message is None
        finally:
            release.set()
        assert finished.wait(5)
        thread.join(timeout=5)
        assert not thread.is_alive()
        time.sleep(0.1)

        row = _refreshed(db_session, analysis_id)
        assert row.status == "pending"
        assert row.run_token == new_token
        assert row.error_message is None
        assert row.summary is None
        assert row.result is None
        assert row.root_cause is None
