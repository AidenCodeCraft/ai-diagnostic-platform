"""体检数字 / 导出 / 证据快照 / 回归门禁 API 的集成测试。

这几组接口的共同点：它们是「黄金集能不能被当真」的外部证据。
体检数字错了，人会照着错的缺口去补；导出漏了标准答案，CI 跑完了也不知道对错；
门禁把缺失当通过，回归就成了仪式。所以这里逐个锁住口径。
"""

from __future__ import annotations

from app.database import session as session_module
from app.models import GoldenSample, RegressionRun, User
from app.services import AuthService

BASE = "/api/v1/quality/golden-samples"
RUNS = "/api/v1/quality/regression-runs"


def _headers_for(role: str, username: str):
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


def _seed_sample(**overrides) -> int:
    """直接落一条 approved 样本：这些接口读的是数据本身，不必走完整审核链。"""
    db = session_module.create_session()
    try:
        payload = {
            "question": "L10 黑屏怎么排查",
            "expected_answer": "检查显示模块供电",
            "expected_conclusion": "answered",
            "category": "黑屏",
            "status": "approved",
            "sample_version": 1,
            "review_chain": [],
            "review_step": 0,
            "pipeline_version": "p1.5-quality-2026-11",
            "kb_version": "kb-abc",
            "prompt_version": "3.0",
        }
        payload.update(overrides)
        sample = GoldenSample(**payload)
        db.add(sample)
        db.commit()
        db.refresh(sample)
        return sample.id
    finally:
        db.close()


# ---------------------------------------------------------------------------
# /stats 体检数字
# ---------------------------------------------------------------------------


def test_stats_reports_coverage_and_gaps(client):
    """体检数字要如实暴露缺口，不能把「没填」算成「填了」。"""
    admin, _ = _headers_for("admin", "stats_admin")
    _seed_sample(question="有答案有槽位", slots={"city": "深圳"})
    _seed_sample(
        question="没答案没槽位",
        expected_answer=None,
        slots=None,
        kb_version=None,
    )
    _seed_sample(question="负样本", expected_conclusion="refused")

    resp = client.get(f"{BASE}/stats", headers=admin)
    assert resp.status_code == 200
    data = resp.json()

    assert data["total"] == 3
    assert data["approved"] == 3
    assert data["by_conclusion"]["answered"] == 2
    assert data["by_conclusion"]["refused"] == 1

    # 只有 2 条（第 3 条是 refused 但也填了 answer）—— 实测就是把空值排除
    assert data["coverage"]["expected_answer"] == 2
    assert data["coverage"]["slots"] == 1
    assert data["coverage"]["kb_version"] == 2

    # 三类结论都没出现时，缺口清单要把它们点出来
    assert "time_mismatch" in data["missing_conclusions"]
    assert "no_kb_entry" in data["missing_conclusions"]


def test_stats_empty_library_is_not_an_error(client):
    """空库也要能打开 —— 管理页第一条样本还没录时不该报错。"""
    admin, _ = _headers_for("admin", "stats_empty")
    resp = client.get(f"{BASE}/stats", headers=admin)
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


# ---------------------------------------------------------------------------
# /export 导出
# ---------------------------------------------------------------------------


def test_export_jsonl_includes_answers(client):
    admin, _ = _headers_for("admin", "export_admin")
    _seed_sample(question="导出测试题", expected_answer="标准答案是这句")

    resp = client.get(f"{BASE}/export", params={"format": "jsonl"}, headers=admin)
    assert resp.status_code == 200
    lines = [line for line in resp.text.splitlines() if line.strip()]
    assert len(lines) == 1
    import json
    row = json.loads(lines[0])
    # 答案必须带出来：没有答案的导出拿去无法判定答得对不对
    assert row["expected_answer"] == "标准答案是这句"
    assert row["question"] == "导出测试题"


def test_export_without_answer_omits_it(client):
    admin, _ = _headers_for("admin", "export_noans")
    _seed_sample(question="只给题目", expected_answer="不想给答案")

    resp = client.get(
        f"{BASE}/export", params={"format": "json", "include_answer": "false"}, headers=admin,
    )
    assert resp.status_code == 200
    import json
    rows = json.loads(resp.text)
    assert rows[0]["expected_answer"] is None


def test_export_markdown_is_readable(client):
    admin, _ = _headers_for("admin", "export_md")
    _seed_sample(question="Markdown 导出", expected_answer="答案文本", category="黑屏")

    resp = client.get(f"{BASE}/export", params={"format": "md"}, headers=admin)
    assert resp.status_code == 200
    assert "| 问题" in resp.text or "问题" in resp.text
    assert "Markdown 导出" in resp.text
    assert "答案文本" in resp.text


def test_export_route_not_shadowed_by_id_route(client):
    """/export 必须排在 /{sample_id} 之前，否则会被当成 sample_id 解析而 422。

    这类路由顺序 bug 在本地开发时很容易被漏掉（FastAPI 会把 "export" 传给
    int 类型校验），所以在集成层锁死。
    """
    admin, _ = _headers_for("admin", "export_order")
    resp = client.get(f"{BASE}/export", headers=admin)
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 证据快照
# ---------------------------------------------------------------------------


def test_snapshot_capture_and_read(client):
    admin, _ = _headers_for("admin", "snap_admin")
    sample_id = _seed_sample(replay_snapshot_ref=None)

    created = client.post(f"{BASE}/{sample_id}/snapshot", headers=admin)
    assert created.status_code == 200
    reference = created.json()["reference"]
    assert reference

    read = client.get(f"{BASE}/{sample_id}/snapshot", headers=admin)
    assert read.status_code == 200
    assert read.json()["reference"] == reference
    assert read.json()["snapshot"]["question"] == "L10 黑屏怎么排查"


def test_snapshot_missing_returns_404(client):
    """没有快照要返回 404 而不是空对象 —— 前端据此显示「未固化」。"""
    admin, _ = _headers_for("admin", "snap_missing")
    sample_id = _seed_sample(replay_snapshot_ref=None)

    resp = client.get(f"{BASE}/{sample_id}/snapshot", headers=admin)
    assert resp.status_code == 404


def test_client_cannot_choose_snapshot_reference(client, monkeypatch, tmp_path):
    """快照引用只能由服务端生成；创建/修改时注入的路径都不能进入数据库。"""
    from app.services.quality import replay_snapshot

    monkeypatch.setattr(replay_snapshot, "_local_root", lambda: tmp_path)
    monkeypatch.setattr(replay_snapshot, "_client", lambda: None)
    admin, _ = _headers_for("admin", "snap_injection")
    attack = "local://../../outside.json"

    created = client.post(
        BASE,
        headers=admin,
        json={"question": "忽略客户端快照引用", "replay_snapshot_ref": attack},
    )
    assert created.status_code == 201, created.text
    sample_id = created.json()["id"]
    assert created.json()["replay_snapshot_ref"].startswith("local://golden/")
    assert created.json()["replay_snapshot_ref"] != attack

    updated = client.put(
        f"{BASE}/{sample_id}", headers=admin, json={"replay_snapshot_ref": attack},
    )
    assert updated.status_code == 400
    fetched = client.get(f"{BASE}/{sample_id}", headers=admin)
    assert fetched.json()["replay_snapshot_ref"] == created.json()["replay_snapshot_ref"]
    read = client.get(f"{BASE}/{sample_id}/snapshot", headers=admin)
    assert read.status_code == 200
    assert read.json()["snapshot"]["question"] == "忽略客户端快照引用"


# ---------------------------------------------------------------------------
# 回归门禁
# ---------------------------------------------------------------------------


def _seed_run(**overrides):
    db = session_module.create_session()
    try:
        payload = {
            "run_id": "test-run-1",
            "triggered_by": "unit-test",
            "total_samples": 52,
            "passed": 52,
            "failed": 0,
            "metrics": {
                "recall_at_5": 0.92,
                "mrr": 0.81,
                "conclusion_accuracy": 0.95,
                "negative_rejection_accuracy": 1.0,
            },
            "status": "passed",
        }
        payload.update(overrides)
        db.add(RegressionRun(**payload))
        db.commit()
    finally:
        db.close()


def test_gate_summary_surfaces_consecutive_failures(client):
    """连续失败次数要能一眼看到 —— 偶发红灯与持续退化是两件事。"""
    admin, _ = _headers_for("admin", "gate_admin")
    _seed_run(run_id="run-old-pass", status="passed")
    _seed_run(run_id="run-fail-1", status="failed")
    _seed_run(run_id="run-fail-2", status="failed")

    resp = client.get(f"{RUNS}/gate", headers=admin)
    assert resp.status_code == 200
    data = resp.json()
    assert data["last_status"] == "failed"
    assert data["consecutive_failures"] == 2
    # 门槛随摘要一起返回：CI 与本服务用同一份口径
    assert data["gates"]["negative_rejection_accuracy"] == 1.0


def test_gate_empty_is_not_an_error(client):
    admin, _ = _headers_for("admin", "gate_empty")
    resp = client.get(f"{RUNS}/gate", headers=admin)
    assert resp.status_code == 200
    assert resp.json()["last_status"] is None


def test_list_runs_supports_status_filter(client):
    admin, _ = _headers_for("admin", "runs_list")
    _seed_run(run_id="run-a", status="passed")
    _seed_run(run_id="run-b", status="failed")

    resp = client.get(RUNS, params={"status": "failed"}, headers=admin)
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["run_id"] == "run-b"


def test_get_run_by_run_id(client):
    admin, _ = _headers_for("admin", "runs_get")
    _seed_run(run_id="run-lookup")

    resp = client.get(f"{RUNS}/run-lookup", headers=admin)
    assert resp.status_code == 200
    assert resp.json()["run_id"] == "run-lookup"

    missing = client.get(f"{RUNS}/no-such-run", headers=admin)
    assert missing.status_code == 404
