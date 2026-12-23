"""P1-7 证据快照 与 P2-10 回归门禁 的单测。

测什么、为什么这么测：
  - 快照的核心契约是「日志过期后仍能证明当时的判定依据」，因此重点测
    **知识库章节正文被冻结**与**日志不可用时的显式状态**，而不是文件好不好看；
  - 门禁的核心契约是「指标缺失不等于通过」，因为 CI 里最容易出现的假绿
    就是 pytest 因 skip 全绿而报告文件根本没生成；
  - 两者都必须「失败不致命」：快照挂了不能影响样本落库，门禁挂了不能中断回归。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.models import GoldenSample, KnowledgeDocument, KnowledgeSection, RegressionRun
from app.services.quality import regression_service, replay_snapshot

# ---------------------------------------------------------------------------
# 证据快照
# ---------------------------------------------------------------------------


def _make_doc(db, *, title="设备端日志", category="设备"):
    doc = KnowledgeDocument(
        title=title,
        category=category,
        content="整篇正文：这是知识库的一整篇内容。",
        doc_type="markdown",
        status="active",
    )
    db.add(doc)
    db.flush()
    return doc


def _make_section(db, doc, *, title="告警上报", key="告警上报", content="章节正文：告警每 30 秒上报一次。"):
    section = KnowledgeSection(
        doc_id=doc.id,
        section_key=key,
        title=title,
        level=1,
        start_line=1,
        end_line=10,
        content=content,
        position=0,
    )
    db.add(section)
    db.flush()
    return section


def test_build_snapshot_freezes_section_text(db_session):
    """期望章节的正文必须被抄进快照 —— 这是「日志过期后仍可复盘」的关键。

    只存 doc_id/section 名是不够的：知识库内容之后会被改写，那时拿着 ref
    回查会读到改了之后的正文，等于用未来的知识解释过去的问题。
    """
    doc = _make_doc(db_session)
    _make_section(db_session, doc)

    payload = replay_snapshot.build_snapshot(
        db_session,
        sample_id=None,
        question="告警怎么上报",
        kb_expected=[{"doc_id": doc.id, "section": "告警上报"}],
        slots=None,
        trace_id=None,
    )

    assert payload["schema"] == "golden-replay-snapshot/1"
    assert len(payload["kb_evidence"]) == 1
    evidence = payload["kb_evidence"][0]
    assert evidence["doc_id"] == doc.id
    assert evidence["section_title"] == "告警上报"
    assert "每 30 秒上报一次" in evidence["text"]
    # 附录版本信息：doc 的更新时间是判断「这份证据是不是同一版」的依据
    assert evidence["doc_updated_at"] is not None


def test_build_snapshot_falls_back_to_whole_doc(db_session):
    """章节名对不上时要退回整篇，而不是留下一段空证据。

    标注端写的章节名与知识库里的 title 不一定字面一致（人工抄写、改名）。
    留空会让人以为「知识库里没这段」，而实际上内容在整篇里。
    """
    doc = _make_doc(db_session, title="只有整篇的文档")

    payload = replay_snapshot.build_snapshot(
        db_session,
        sample_id=None,
        question="随便问问",
        kb_expected=[{"doc_id": doc.id, "section": "不存在的章节"}],
        slots=None,
        trace_id=None,
    )

    evidence = payload["kb_evidence"][0]
    assert evidence["section"] == "不存在的章节"
    assert "这是知识库的一整篇内容" in evidence["text"]


def test_build_snapshot_reports_missing_log_explicitly(db_session):
    """日志不可用要如实报状态，不能静默跳过。

    快照的价值就在「原始日志已经没了」这个场景：如果这时它悄悄返回空，
    事后的人无法区分「当时没有日志证据」和「快照没抓日志证据」。
    """
    payload = replay_snapshot.build_snapshot(
        db_session,
        sample_id=None,
        question="带了个不存在的日志",
        kb_expected=[],
        slots=None,
        trace_id=None,
    )
    # 没有 log_id 时没有 log_evidence 段；这里专测「有 log_id 但行不存在」
    assert payload["log_evidence"] is None

    missing = replay_snapshot._log_slice(db_session, 999999, None)
    assert missing["status"] == "log_row_missing"
    assert missing["log_id"] == 999999


def test_save_and_load_snapshot_roundtrip(db_session, monkeypatch, tmp_path):
    """写入再读出必须原样还原（MinIO 不可用时走本地回退）。"""
    monkeypatch.setattr(replay_snapshot, "_local_root", lambda: tmp_path)
    monkeypatch.setattr(replay_snapshot, "_client", lambda: None)

    payload = {"schema": "golden-replay-snapshot/1", "question": "往返测试", "kb_evidence": []}
    reference = replay_snapshot.save_snapshot(payload, sample_id=42)
    assert reference is not None
    # 引用必须是相对键而不是绝对路径：绝对路径会把「哪台机器、哪个目录」写死进
    # 样本，容器里读不到（宿主机回填踩过）。这里锁死口径，防止退回 str(path)。
    assert reference.startswith("local://")
    assert (tmp_path / reference[len("local://"):]).exists()

    loaded = replay_snapshot.load_snapshot(reference)
    assert loaded is not None
    assert loaded["question"] == "往返测试"


def test_snapshot_loader_rejects_unissued_and_escaping_references(monkeypatch, tmp_path):
    root = tmp_path / "snapshots"
    root.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text('{"secret": "do-not-read"}', encoding="utf-8")
    monkeypatch.setattr(replay_snapshot, "_local_root", lambda: root)
    monkeypatch.setattr(replay_snapshot, "_client", lambda: None)

    # 只有 save_snapshot 产生的 golden/<id>/<12位hash>.json 才是合法键。
    invalid_refs = [
        str(outside),
        "local://" + str(outside),
        "local://../outside.json",
        "local://golden/42/../../outside.json",
        "local://golden/42/not-a-digest.json",
        "local://golden/not-an-id/0123456789ab.json",
        "minio://other-bucket/golden/42/0123456789ab.json",
        "minio://replay-snapshots/../outside.json",
    ]
    for reference in invalid_refs:
        assert replay_snapshot.load_snapshot(reference) is None, reference

    # 即使键校验被放宽，resolve 后的根目录 containment 仍必须挡住越界。
    import re
    monkeypatch.setattr(replay_snapshot, "_SNAPSHOT_KEY_RE", re.compile(r".+"))
    assert replay_snapshot.load_snapshot("local://../outside.json") is None
    # 符号链接也必须按最终目标判断，不能借根目录内的链接逃逸。
    link = root / "escape-link.json"
    try:
        link.symlink_to(outside)
    except OSError:
        pass
    else:
        assert replay_snapshot.load_snapshot("local://escape-link.json") is None


def test_snapshot_loader_enforces_byte_limit_and_object_shape(monkeypatch, tmp_path):
    monkeypatch.setattr(replay_snapshot, "_local_root", lambda: tmp_path)
    monkeypatch.setattr(replay_snapshot, "_client", lambda: None)
    payload = {"schema": "golden-replay-snapshot/1", "question": "限长"}
    reference = replay_snapshot.save_snapshot(payload, sample_id=8)
    assert reference is not None
    assert replay_snapshot.load_snapshot(reference) == payload

    monkeypatch.setattr(replay_snapshot, "_MAX_SNAPSHOT_BYTES", 8)
    assert replay_snapshot.load_snapshot(reference) is None
    monkeypatch.undo()

    monkeypatch.setattr(replay_snapshot, "_local_root", lambda: tmp_path)
    monkeypatch.setattr(replay_snapshot, "_client", lambda: None)
    # 合法路径但 JSON 顶层不是对象：不能把列表/标量当快照返回。
    bad_key = "golden/8/0123456789ab.json"
    bad_path = tmp_path / bad_key
    bad_path.parent.mkdir(parents=True, exist_ok=True)
    bad_path.write_text("[1, 2, 3]", encoding="utf-8")
    assert replay_snapshot.load_snapshot(f"local://{bad_key}") is None
    bad_path.write_text("{not-json", encoding="utf-8")
    assert replay_snapshot.load_snapshot(f"local://{bad_key}") is None


def test_capture_for_sample_never_raises(db_session, monkeypatch):
    """快照失败必须只记日志 —— 它绝不能阻断样本落库。"""
    def boom(*args, **kwargs):
        raise RuntimeError("模拟对象存储爆炸")

    monkeypatch.setattr(replay_snapshot, "build_snapshot", boom)

    result = replay_snapshot.capture_for_sample(
        db_session, sample_id=1, question="q", kb_expected=None, slots=None, trace_id=None,
    )
    assert result is None


def test_capture_for_sample_writes_reference(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(replay_snapshot, "_local_root", lambda: tmp_path)
    monkeypatch.setattr(replay_snapshot, "_client", lambda: None)

    reference = replay_snapshot.capture_for_sample(
        db_session, sample_id=7, question="抓一份快照", kb_expected=None, slots={"city": "深圳"}, trace_id=None,
    )
    assert reference is not None
    assert reference.startswith("local://")
    saved = json.loads((tmp_path / reference[len("local://"):]).read_text(encoding="utf-8"))
    assert saved["sample_id"] == 7
    assert saved["slots"] == {"city": "深圳"}


def test_sample_create_attaches_snapshot(db_session, monkeypatch, tmp_path):
    """新建样本时自动固化快照 —— 这是「过了保留期还能重放」的唯一保障。"""
    from app.services.quality import GoldenSampleService

    monkeypatch.setattr(replay_snapshot, "_local_root", lambda: tmp_path)
    monkeypatch.setattr(replay_snapshot, "_client", lambda: None)

    sample = GoldenSampleService(db_session).create(
        question="创建时自动抓快照",
        actor_id=1,
        actor_role="admin",
    )
    assert sample.replay_snapshot_ref
    assert sample.replay_snapshot_ref.startswith("local://")
    key = sample.replay_snapshot_ref[len("local://"):]
    assert (tmp_path / key).exists()


def test_sample_revision_recaptures_snapshot(db_session, monkeypatch, tmp_path):
    """改题面/期望章节后必须重拍快照。

    旧快照抄的是改之前的正文，留着它比没有更糟：会让人以为证据对得上。
    """
    from app.services.quality import GoldenSampleService

    monkeypatch.setattr(replay_snapshot, "_local_root", lambda: tmp_path)
    monkeypatch.setattr(replay_snapshot, "_client", lambda: None)

    service = GoldenSampleService(db_session)
    sample = service.create(question="原始问题", actor_id=1, actor_role="admin")
    first_ref = sample.replay_snapshot_ref

    updated = service.update(
        sample.id,
        actor_id=1,
        actor_role="admin",
        question="改过的问题",
    )
    assert updated.replay_snapshot_ref
    # 内容变了 → 对象键里的指纹变了 → ref 必须跟着变
    assert updated.replay_snapshot_ref != first_ref


# ---------------------------------------------------------------------------
# 回归门禁
# ---------------------------------------------------------------------------


def test_evaluate_passes_when_all_metrics_meet_gates():
    verdict = regression_service.evaluate({
        "recall_at_5": 0.98,
        "mrr": 0.97,
        "conclusion_accuracy": 0.95,
        "negative_rejection_accuracy": 1.0,
    })
    assert verdict["status"] == regression_service.STATUS_PASSED
    assert verdict["failures"] == []


def test_evaluate_fails_on_missing_metric():
    """指标缺失必须判失败 —— 这是 CI 里最常见的假绿来源。

    pytest 因「暂无样本」整体 skip 时进程退出码是 0，但报告文件根本没生成；
    如果此时门禁判通过，等于「没跑也算过」。
    """
    verdict = regression_service.evaluate({"recall_at_5": 0.9})
    assert verdict["status"] == regression_service.STATUS_FAILED
    metrics = {item["metric"] for item in verdict["failures"]}
    assert "conclusion_accuracy" in metrics
    assert any(item["reason"] == "指标缺失" for item in verdict["failures"])


def test_evaluate_fails_below_gate():
    verdict = regression_service.evaluate({
        "recall_at_5": 0.5,
        "mrr": 0.8,
        "conclusion_accuracy": 0.95,
        "negative_rejection_accuracy": 1.0,
    })
    assert verdict["status"] == regression_service.STATUS_FAILED
    assert verdict["failures"][0]["metric"] == "recall_at_5"


def test_negative_rejection_gate_is_exactly_one():
    """负样本门槛必须是 1.0：放进去一条就是危害，不该被平均值稀释。"""
    assert regression_service.DEFAULT_GATES["negative_rejection_accuracy"] == 1.0

    verdict = regression_service.evaluate({
        "recall_at_5": 1.0,
        "mrr": 1.0,
        "conclusion_accuracy": 1.0,
        "negative_rejection_accuracy": 0.979,
    })
    assert verdict["status"] == regression_service.STATUS_FAILED


def test_gate_thresholds_are_single_source_of_truth(monkeypatch):
    """门槛只允许有一个出处：`DEFAULT_GATES` + `gate_with_env_override`。

    检索门槛曾分别写在 `DEFAULT_GATES` 与 `tests/regression/conftest.py`，
    靠注释约定「保持同值」。这种约定必然会漂移，而漂移的表现是「CI 绿、夜间
    任务红」——最难查的一类分歧。这里把「不设环境变量时返回值 == DEFAULT_GATES」
    钉成断言，谁再写回另一份字面量就会立刻红。
    """
    for env_name in regression_service.GATE_ENV_VARS.values():
        monkeypatch.delenv(env_name, raising=False)

    for metric in regression_service.GATE_ENV_VARS:
        assert regression_service.gate_with_env_override(metric) == regression_service.DEFAULT_GATES[metric]

    # 环境变量可覆盖（临时诊断用）
    monkeypatch.setenv("REGRESSION_MRR", "0.5")
    assert regression_service.gate_with_env_override("mrr") == 0.5

    # 非法值回落到默认值，而不是抛异常让整场回归跑不起来
    monkeypatch.setenv("REGRESSION_MRR", "not-a-number")
    assert regression_service.gate_with_env_override("mrr") == regression_service.DEFAULT_GATES["mrr"]

    # 负样本门槛刻意不在可覆盖表里
    assert "negative_rejection_accuracy" not in regression_service.GATE_ENV_VARS


def test_retrieval_gates_are_tight_enough_to_actually_block():
    """门槛必须高于「随便跑跑就能过」的水平，否则它只是装饰。

    历史教训：recall@5 门槛 0.85 时，40 条样本里允许 6 条检索失败仍判通过，
    而实测一直是 1.000 —— 这条闸门从未拦住过任何东西。把下限定在 0.95 意味着
    40 条里最多容忍 2 条失效，第 3 条就红。
    """
    gates = regression_service.DEFAULT_GATES
    assert gates["recall_at_5"] >= 0.95
    assert gates["mrr"] >= 0.95

    # 0.85 时代能过、现在必须红的具体样例
    legacy_pass = {"recall_at_5": 0.875, "mrr": 0.80, "conclusion_accuracy": 0.95,
                   "negative_rejection_accuracy": 1.0}
    verdict = regression_service.evaluate(legacy_pass)
    assert verdict["status"] == regression_service.STATUS_FAILED
    assert {f["metric"] for f in verdict["failures"]} == {"recall_at_5", "mrr"}


def test_record_run_persists_and_judges(db_session):
    row = regression_service.record_run(
        db_session,
        metrics={
            "recall_at_5": 0.98,
            "mrr": 0.97,
            "conclusion_accuracy": 0.93,
            "negative_rejection_accuracy": 1.0,
        },
        total_samples=52,
        triggered_by="unit-test",
        pipeline_version="p-test",
    )
    assert row is not None
    assert row.status == regression_service.STATUS_PASSED
    assert row.passed == 52
    assert row.triggered_by == "unit-test"
    assert db_session.query(RegressionRun).count() == 1


def test_record_run_never_raises(db_session, monkeypatch):
    """落库失败不该影响回归本身的结论。"""
    def boom(*args, **kwargs):
        raise RuntimeError("模拟数据库爆炸")

    monkeypatch.setattr(db_session, "commit", boom)
    row = regression_service.record_run(
        db_session, metrics={"recall_at_5": 1.0}, total_samples=1,
    )
    assert row is None


def test_golden_version_changes_with_sample_content(db_session):
    """标尺版本要能反映样本内容变化，否则「指标掉了」无法归因为模型退化。"""
    from app.services.quality import GoldenSampleService

    version_before = regression_service.golden_version(db_session)

    sample = GoldenSampleService(db_session).create(
        question="会改变指纹的问题", actor_id=1, actor_role="admin",
    )
    version_after = regression_service.golden_version(db_session)
    assert version_after != version_before
    assert version_after.startswith("g-")

    GoldenSampleService(db_session).update(
        sample.id, actor_id=1, actor_role="admin", question="改过之后",
    )
    version_revised = regression_service.golden_version(db_session)
    assert version_revised != version_after
