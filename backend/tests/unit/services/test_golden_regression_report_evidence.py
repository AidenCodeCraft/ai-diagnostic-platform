"""The report collector is the producer of full-regression proof."""

import json

from app.models import GoldenSample
from app.services.quality.regression_evidence import (
    FULL_REGRESSION,
    current_replay_config,
    verified_sample_evidence,
)
from app.services.quality.regression_service import record_run
from scripts import run_golden_regression as regression_script


def _write_reports(tmp_path, config, *, retrieval=None, generation=None, negative=None):
    reports = {
        "golden_report.json": {
            "config": config, "total": 2,
            "details": retrieval if retrieval is not None else [
                {"sample_id": 1, "sample_version": 1, "rank": 1},
                {"sample_id": 2, "sample_version": 1, "rank": 3},
            ],
        },
        "golden_generation_report.json": {
            "config": config, "total": 2,
            "details": generation if generation is not None else [
                {"sample_id": 1, "sample_version": 1, "matched": True},
                {"sample_id": 2, "sample_version": 1, "matched": True},
            ],
        },
        "golden_negative_report.json": {
            "config": config,
            "details": negative if negative is not None else [
                {"sample_id": 1, "sample_version": 1, "strict": True},
                {"sample_id": 2, "sample_version": 1, "strict": True},
            ],
        },
    }
    for name, payload in reports.items():
        (tmp_path / name).write_text(json.dumps(payload), encoding="utf-8")


def _approved_samples(db_session):
    samples = [
        GoldenSample(
            id=1, question="问题一", expected_answer="答案一", expected_conclusion="answered",
            kb_expected=[{"doc_id": 1, "section": "章节"}], status="approved",
        ),
        GoldenSample(
            id=2, question="问题二", expected_answer="答案二", expected_conclusion="refused",
            kb_expected=[{"doc_id": 2, "section": "章节"}], status="approved",
        ),
    ]
    db_session.add_all(samples)
    db_session.commit()
    return samples


def _record_from_reports(db_session, raw, config, *, run_id="run-from-reports"):
    run = record_run(
        db_session,
        metrics={"recall_at_5": 1.0, "mrr": 1.0},
        total_samples=2, passed=2, failed=0, status="passed",
        run_id=run_id,
        pipeline_version=config.get("pipeline_version"),
        kb_version=config.get("kb_version"),
        sample_results=raw, evidence_scope=FULL_REGRESSION, tested_config=config,
    )
    assert run is not None
    return run


def test_golden_reports_produce_verifiable_full_regression_evidence(
    db_session, tmp_path, monkeypatch,
):
    samples = _approved_samples(db_session)
    config = current_replay_config(db_session)
    _write_reports(tmp_path, config)
    monkeypatch.setattr(regression_script, "REPORT_DIR", tmp_path)

    raw, tested_config = regression_script.collect_sample_evidence()
    assert tested_config == config
    by_id = {row["sample_id"]: row for row in raw}
    assert set(by_id) == {sample.id for sample in samples}
    for row in raw:
        assert row["passed"] is True
        assert row["sample_version"] == 1
        assert {stage["stage"] for stage in row["stages"]} == {"retrieval", "generation"}
        assert all(stage["passed"] for stage in row["stages"])

    run = _record_from_reports(db_session, raw, tested_config)
    for sample in samples:
        evidence = verified_sample_evidence(db_session, run, sample)
        assert evidence is not None
        assert evidence["scope"] == FULL_REGRESSION
    assert run.golden_version is not None and run.pipeline_version == config["pipeline_version"]
    assert run.kb_version == config["kb_version"]


def test_golden_reports_do_not_prove_run_when_configs_disagree_or_stage_fails(
    db_session, tmp_path, monkeypatch,
):
    _approved_samples(db_session)
    config = current_replay_config(db_session)
    monkeypatch.setattr(regression_script, "REPORT_DIR", tmp_path)

    # All rows say passed, but a report from another configuration makes the
    # run's actual tested config unknowable: it must not become evidence.
    other_config = dict(config)
    other_config["embedding_model"] = "another-embedding-model"
    _write_reports(
        tmp_path, config,
        negative=[{"sample_id": 1, "sample_version": 1, "strict": True}],
    )
    path = tmp_path / "golden_generation_report.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["config"] = other_config
    path.write_text(json.dumps(payload), encoding="utf-8")

    raw, tested_config = regression_script.collect_sample_evidence()
    assert tested_config == {}
    run = _record_from_reports(db_session, raw, tested_config)
    assert verified_sample_evidence(db_session, run, db_session.get(GoldenSample, 1)) is None

    # A single failed negative gate taints that sample's proof; the target
    # sample's independently passed stages remain valid.
    _write_reports(
        tmp_path, config,
        negative=[
            {"sample_id": 1, "sample_version": 1, "strict": True},
            {"sample_id": 2, "sample_version": 1, "strict": False},
        ],
    )
    raw, tested_config = regression_script.collect_sample_evidence()
    by_id = {row["sample_id"]: row for row in raw}
    assert by_id[1]["passed"] is True
    assert by_id[2]["passed"] is False
    run = _record_from_reports(db_session, raw, tested_config, run_id="run-from-reports-failed")
    assert verified_sample_evidence(db_session, run, db_session.get(GoldenSample, 1)) is not None
    assert verified_sample_evidence(db_session, run, db_session.get(GoldenSample, 2)) is None


def test_run_total_samples_is_the_union_of_stage_rows_not_one_report_subtotal(
    db_session, tmp_path, monkeypatch,
):
    _approved_samples(db_session)
    config = current_replay_config(db_session)
    _write_reports(tmp_path, config, generation=[
        {"sample_id": 1, "sample_version": 1, "matched": True},
        {"sample_id": 2, "sample_version": 1, "matched": True},
    ])
    # retrieval.total=2; generation.total excludes a skipped/out-of-scope row,
    # while the evidence union still has three distinct samples (1, 2, 3).
    skipped = {
        "sample_id": 3, "sample_version": 1, "matched": False,
        "reason": "out of replay scope",
    }
    generation_path = tmp_path / "golden_generation_report.json"
    generation = json.loads(generation_path.read_text(encoding="utf-8"))
    generation["total"] = 2
    generation["skipped_out_of_scope"] = [skipped]
    generation_path.write_text(json.dumps(generation), encoding="utf-8")
    monkeypatch.setattr(regression_script, "REPORT_DIR", tmp_path)

    metrics = regression_script.collect_metrics()
    assert metrics["total_samples"] == 2
    raw, tested_config = regression_script.collect_sample_evidence()
    assert len(raw) == 3
    normalized = regression_script.metrics_with_evidence_total(metrics, raw)
    assert normalized["total_samples"] == 3
    assert metrics["total_samples"] == 2
    assert tested_config["provider"] == "mock"
