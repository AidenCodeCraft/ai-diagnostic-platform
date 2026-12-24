"""Per-sample proof attached to regression runs (not aggregate pass counters)."""

from copy import deepcopy

from app.models import GoldenSample
from app.services.quality.regression_evidence import (
    EVIDENCE_METRICS_KEY,
    FAILURE_RERUN,
    FULL_REGRESSION,
    current_replay_config,
    verified_sample_evidence,
)
from app.services.quality.regression_service import golden_version, record_run


def _sample(db_session, question="设备无法开机", **overrides):
    values = {
        "question": question,
        "expected_answer": "检查电源",
        "expected_conclusion": "answered",
        "kb_expected": [{"doc_id": 1, "section": "开机异常排查"}],
        "status": "approved",
    }
    values.update(overrides)
    sample = GoldenSample(**values)
    db_session.add(sample)
    db_session.commit()
    db_session.refresh(sample)
    return sample


def _raw(sample, **overrides):
    values = {
        "sample_id": sample.id,
        "sample_version": sample.sample_version,
        "passed": True,
        "error": None,
        "stages": [
            {"stage": "retrieval", "passed": True},
            {"stage": "generation", "passed": True},
        ],
    }
    values.update(overrides)
    return values


def _record(db_session, samples, run_id, *, raw=None, scope=FULL_REGRESSION, config=None):
    samples = samples if isinstance(samples, list) else [samples]
    config = deepcopy(current_replay_config(db_session)) if config is None else config
    raw = [_raw(sample) for sample in samples] if raw is None else raw
    run = record_run(
        db_session,
        metrics={"recall_at_5": 1.0},
        total_samples=len(raw),
        passed=len(raw),
        failed=0,
        status="passed",
        run_id=run_id,
        pipeline_version=config.get("pipeline_version") if isinstance(config, dict) else None,
        kb_version=config.get("kb_version") if isinstance(config, dict) else None,
        sample_results=raw,
        evidence_scope=scope,
        tested_config=config,
    )
    assert run is not None
    return run


def test_full_run_round_trip_records_sample_and_real_harness_config(db_session):
    sample = _sample(db_session)
    run = _record(db_session, sample, "run-good")

    evidence = verified_sample_evidence(db_session, run, sample)
    assert evidence is not None
    assert evidence["run_id"] == "run-good"
    assert evidence["scope"] == FULL_REGRESSION
    assert evidence["tested_config"]["provider"] == "mock"
    assert evidence["tested_config"]["model"] == "mock"
    assert evidence["tested_config"]["replay_mode"] == "deterministic_conclusion_branch"
    assert evidence["tested_config"] == current_replay_config(db_session)
    assert run.golden_version == golden_version(db_session)
    # Old aggregate metrics stay intact and readable alongside additive evidence.
    assert run.metrics["recall_at_5"] == 1.0
    [record] = run.metrics[EVIDENCE_METRICS_KEY]["samples"]
    assert record["sample_id"] == sample.id
    assert record["sample_version"] == sample.sample_version
    assert record["passed"] is True
    assert [stage["stage"] for stage in record["stages"]] == ["retrieval", "generation"]


def test_aggregate_only_and_incomplete_sample_results_are_not_proof(db_session):
    sample = _sample(db_session)
    legacy = record_run(
        db_session, metrics={"recall_at_5": 1.0}, total_samples=1, passed=1, failed=0,
        status="passed", run_id="run-legacy",
    )
    assert verified_sample_evidence(db_session, legacy, sample) is None

    invalid_rows = {
        "wrong-version": _raw(sample, sample_version=sample.sample_version + 1),
        "failed-sample": _raw(sample, passed=False, error="conclusion mismatch"),
        "missing-generation": _raw(sample, stages=[{"stage": "retrieval", "passed": True}]),
        "missing-retrieval": _raw(sample, stages=[{"stage": "generation", "passed": True}]),
        "failed-stage": _raw(sample, stages=[
            {"stage": "retrieval", "passed": True},
            {"stage": "generation", "passed": False},
        ]),
    }
    for label, raw in invalid_rows.items():
        run = _record(db_session, sample, f"run-{label}", raw=[raw])
        assert run.status == "passed" and run.passed == 1
        assert verified_sample_evidence(db_session, run, sample) is None, label


def test_wrong_or_missing_sample_and_new_golden_set_are_rejected(db_session):
    target = _sample(db_session, "目标样本")
    other = _sample(db_session, "另一个已审核样本")
    evidence_for_other = _record(db_session, other, "run-other-sample")
    assert verified_sample_evidence(db_session, evidence_for_other, target) is None

    only_target = _record(db_session, target, "run-missing-approved-sample")
    assert verified_sample_evidence(db_session, only_target, target) is None

    both = _record(db_session, [target, other], "run-both")
    assert verified_sample_evidence(db_session, both, target) is not None
    assert verified_sample_evidence(db_session, both, other) is not None

    # A new approved sample changes the golden set; the old full run no longer covers it.
    _sample(db_session, "后来新增的已审核样本")
    assert verified_sample_evidence(db_session, both, target) is None


def test_revised_sample_invalidates_prior_evidence_by_version_or_content(db_session):
    sample = _sample(db_session)
    old_run = _record(db_session, sample, "run-before-revision")
    assert verified_sample_evidence(db_session, old_run, sample) is not None

    sample.sample_version += 1
    db_session.commit()
    assert verified_sample_evidence(db_session, old_run, sample) is None

    fresh_run = _record(db_session, sample, "run-after-version")
    assert verified_sample_evidence(db_session, fresh_run, sample) is not None
    sample.question = "内容变了但版本没变"
    db_session.commit()
    assert verified_sample_evidence(db_session, fresh_run, sample) is None


def test_evidence_and_aggregate_tampering_fails_closed(db_session):
    sample = _sample(db_session)
    run = _record(db_session, sample, "run-bound")
    original_metrics = deepcopy(run.metrics)
    original_values = (
        run.run_id, run.golden_version, run.pipeline_version, run.kb_version,
        run.status, run.passed, run.failed, run.total_samples,
    )

    def mutate_evidence(label, mutation):
        run.metrics = deepcopy(original_metrics)
        mutation(run.metrics[EVIDENCE_METRICS_KEY])
        assert verified_sample_evidence(db_session, run, sample) is None, label

    mutate_evidence("schema", lambda e: e.__setitem__("schema_version", 2))
    mutate_evidence("run-id", lambda e: e.__setitem__("run_id", "run-another"))
    mutate_evidence("golden-version", lambda e: e.__setitem__("golden_version", "g-old"))
    mutate_evidence("scope", lambda e: e.__setitem__("scope", "unknown_scope"))
    mutate_evidence("config", lambda e: e["tested_config"].__setitem__("model", "other-model"))
    mutate_evidence("config-key", lambda e: e["tested_config"].__setitem__("provider", "deepseek"))
    mutate_evidence("empty-records", lambda e: e.__setitem__("samples", []))
    mutate_evidence("duplicate-sample", lambda e: e["samples"].append(deepcopy(e["samples"][0])))
    mutate_evidence("bool-sample-id", lambda e: e["samples"][0].__setitem__("sample_id", True))
    mutate_evidence("sample-version", lambda e: e["samples"][0].__setitem__("sample_version", 9))
    mutate_evidence("fingerprint", lambda e: e["samples"][0].__setitem__("fingerprint", "0" * 64))
    mutate_evidence("sample-passed", lambda e: e["samples"][0].__setitem__("passed", 1))
    mutate_evidence("error", lambda e: e["samples"][0].__setitem__("error", "failed"))
    mutate_evidence("failed-stage", lambda e: e["samples"][0]["stages"][1].__setitem__("passed", False))
    mutate_evidence("missing-stage", lambda e: e["samples"][0].__setitem__(
        "stages", [{"stage": "generation", "passed": True}],
    ))
    mutate_evidence("stage-extra-shape", lambda e: e["samples"][0]["stages"][0].__setitem__("note", "x"))

    run.metrics = deepcopy(original_metrics)
    aggregate_mutations = [
        ("run-id", {"run_id": "run-another"}),
        ("golden-version", {"golden_version": "g-old"}),
        ("pipeline-version", {"pipeline_version": "other-pipeline"}),
        ("kb-version", {"kb_version": "other-kb"}),
        ("status", {"status": "failed"}),
        ("passed-count", {"passed": 0}),
        ("failed-count", {"failed": 1}),
        ("total-count", {"total_samples": 2}),
    ]
    for label, changes in aggregate_mutations:
        for key, value in changes.items():
            setattr(run, key, value)
        assert verified_sample_evidence(db_session, run, sample) is None, label
        (run.run_id, run.golden_version, run.pipeline_version, run.kb_version,
         run.status, run.passed, run.failed, run.total_samples) = original_values

    run.metrics = deepcopy(original_metrics)
    db_session.commit()
    assert verified_sample_evidence(db_session, run, sample) is not None


def test_selective_rerun_is_labeled_and_only_proves_its_selected_sample(db_session):
    target = _sample(db_session, "目标样本")
    other = _sample(db_session, "另一个已审核样本")
    raw = _raw(target, stages=[{"stage": "generation", "passed": True}])
    rerun = _record(db_session, target, "run-selective", raw=[raw], scope=FAILURE_RERUN)

    evidence = verified_sample_evidence(db_session, rerun, target)
    assert evidence is not None
    assert evidence["scope"] == FAILURE_RERUN
    assert evidence["tested_config"]["provider"] == "mock"
    assert evidence["tested_config"]["replay_mode"] == "deterministic_conclusion_branch"
    assert [row["sample_id"] for row in evidence["samples"]] == [target.id]
    assert verified_sample_evidence(db_session, rerun, other) is None


def test_other_samples_failure_or_scope_exclusion_does_not_erase_target_pass(db_session):
    target = _sample(db_session, "目标样本")
    other = _sample(db_session, "另一个已审核样本")
    raw = [
        _raw(target),
        _raw(other, passed=False, error="outside supported replay scope", stages=[
            {"stage": "retrieval", "passed": True},
        ]),
    ]
    run = _record(db_session, [target, other], "run-partial-other", raw=raw)

    assert verified_sample_evidence(db_session, run, target) is not None
    assert verified_sample_evidence(db_session, run, other) is None
