"""Sample-level evidence for quality regression runs.

The evidence lives in ``RegressionRun.metrics["sample_evidence"]`` rather than
in new columns: the project bootstraps existing databases with ``create_all``,
which does not add columns to tables that already exist.  Callers treat the
metrics block as an internal, versioned snapshot.

Evidence proves what the regression harness actually replayed.  The normal
golden suites drive the deterministic conclusion branch with the mock provider;
a selective/failure replay is narrower still.  Neither is proof that a user's
feedback was produced by a particular production LLM/model, so the evidence
records that real configuration explicitly (``provider``/``model``/``scope``).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.quality.golden_sample import GoldenSample, RegressionRun
from app.services.quality.versions import compute_kb_version, pipeline_version, prompt_version

EVIDENCE_SCHEMA_VERSION = 1
EVIDENCE_METRICS_KEY = "sample_evidence"
FULL_REGRESSION = "full_regression"
FAILURE_RERUN = "selective_failure_rerun"
ALLOWED_SCOPES = (FULL_REGRESSION, FAILURE_RERUN)

# These are the actual settings of the regression harness, not a claim about
# production chat configuration.  Both replay paths construct
# DiagnosticChatAgent(provider_name="mock"); MockProvider ignores model kwargs
# and reports its model as "mock".
REGRESSION_PROVIDER = "mock"
REGRESSION_MODEL = "mock"
REGRESSION_REPLAY_MODE = "deterministic_conclusion_branch"

REQUIRED_CONFIG_KEYS = (
    "pipeline_version",
    "kb_version",
    "prompt_version",
    "provider",
    "model",
    "replay_mode",
    "embedding_provider",
    "embedding_model",
    "reranker_enabled",
    "reranker_model",
)

# Fields that can change whether replaying this sample should pass.  Approvers,
# status and unrelated metadata are deliberately excluded.
_FINGERPRINT_FIELDS = (
    "id",
    "question",
    "expected_answer",
    "slots",
    "kb_expected",
    "log_expected",
    "expected_conclusion",
    "category",
    "device_model",
    "sample_version",
)


def sample_fingerprint(sample: Any) -> str:
    """Stable digest of the evaluated sample content at a specific version."""
    if isinstance(sample, Mapping):
        content = {field: sample.get(field) for field in _FINGERPRINT_FIELDS}
    else:
        content = {field: getattr(sample, field, None) for field in _FINGERPRINT_FIELDS}
    encoded = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _normalize_config(raw: Any) -> Optional[Dict[str, Any]]:
    """Return a fully-populated, JSON-storable configuration snapshot.

    Missing or malformed fields are not filled with defaults: an old aggregate
    run or a truncated report must remain unprovable rather than inherit the
    configuration that happens to be active now.
    """
    if not isinstance(raw, Mapping):
        return None
    if any(key not in raw for key in REQUIRED_CONFIG_KEYS):
        return None
    result: Dict[str, Any] = {}
    for key in ("pipeline_version", "prompt_version", "provider", "model", "replay_mode",
                "embedding_provider", "embedding_model", "reranker_model"):
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            return None
        result[key] = value.strip()
    kb_version = raw.get("kb_version")
    if kb_version is not None and (not isinstance(kb_version, str) or not kb_version.strip()):
        return None
    result["kb_version"] = kb_version.strip() if isinstance(kb_version, str) else None
    reranker_enabled = raw.get("reranker_enabled")
    if not isinstance(reranker_enabled, bool):
        return None
    result["reranker_enabled"] = reranker_enabled
    return {key: result[key] for key in REQUIRED_CONFIG_KEYS}


def current_replay_config(db: Session) -> Dict[str, Any]:
    """Configuration actually used by the deterministic regression harness."""
    config = _normalize_config({
        "pipeline_version": pipeline_version(),
        "kb_version": compute_kb_version(db),
        "prompt_version": prompt_version(),
        "provider": REGRESSION_PROVIDER,
        "model": REGRESSION_MODEL,
        "replay_mode": REGRESSION_REPLAY_MODE,
        "embedding_provider": settings.EMBEDDING_PROVIDER,
        "embedding_model": settings.EMBEDDING_MODEL,
        "reranker_enabled": settings.RERANKER_ENABLED,
        "reranker_model": settings.RERANKER_MODEL,
    })
    # Settings are typed, so this should always hold; failing loudly here is
    # preferable to writing an unprovable run during a configuration change.
    if config is None:
        raise ValueError("incomplete regression replay configuration")
    return config


def _normalize_stages(raw_stages: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_stages, list):
        return []
    stages: List[Dict[str, Any]] = []
    for item in raw_stages:
        if not isinstance(item, Mapping):
            continue
        stage = item.get("stage")
        passed = item.get("passed")
        if not isinstance(stage, str) or not stage.strip() or not isinstance(passed, bool):
            continue
        stages.append({"stage": stage.strip(), "passed": passed})
    return stages


def attach_sample_evidence(
    db: Session,
    run: RegressionRun,
    sample_results: Optional[Iterable[Mapping[str, Any]]],
    *,
    scope: str,
    tested_config: Mapping[str, Any],
) -> None:
    """Attach a per-sample snapshot to ``run.metrics``.

    ``sample_results`` is supplied by the real replay paths, not parsed from a
    public HTTP request.  Every row must name an existing sample and carry
    explicit stage results.  A result is marked passed only when the caller's
    verdict, all non-empty stages, and the tested sample version all agree.
    Samples that disappear are omitted (and therefore cannot close a feedback).
    """
    if not isinstance(sample_results, (list, tuple)) or scope not in ALLOWED_SCOPES:
        return
    config = _normalize_config(tested_config)
    samples_by_id: Dict[int, GoldenSample] = {}
    records: List[Dict[str, Any]] = []
    for raw in sample_results:
        if not isinstance(raw, Mapping):
            continue
        sample_id = raw.get("sample_id")
        if isinstance(sample_id, bool) or not isinstance(sample_id, int) or sample_id <= 0:
            continue
        sample = samples_by_id.get(sample_id)
        if sample is None:
            sample = db.get(GoldenSample, sample_id)
            if sample is None:
                continue
            samples_by_id[sample_id] = sample

        stages = _normalize_stages(raw.get("stages"))
        raw_version = raw.get("sample_version")
        if isinstance(raw_version, bool) or not isinstance(raw_version, int):
            # A replay path that knows the version it started with must declare
            # it.  The error text is useful in the stored evidence/debug log.
            version_matched = False
        else:
            version_matched = raw_version == sample.sample_version
        error = raw.get("error")
        stage_names = {stage["stage"] for stage in stages}
        if scope == FULL_REGRESSION:
            # A full run proves a sample only after every applicable suite ran.
            # In particular, a skipped generation replay cannot be closed just
            # because its retrieval stage happened to pass.
            required = {"generation"}
            if sample.kb_expected:
                required.add("retrieval")
            missing = sorted(required - stage_names)
            if missing and error is None:
                error = f"full regression missing stages: {', '.join(missing)}"
        passed = (
            raw.get("passed") is True
            and not (isinstance(error, str) and error.strip())
            and bool(stages)
            and all(stage["passed"] for stage in stages)
            and version_matched
            and (scope != FULL_REGRESSION or required.issubset(stage_names))
        )
        records.append({
            "sample_id": sample_id,
            "sample_version": sample.sample_version,
            "fingerprint": sample_fingerprint(sample),
            "passed": passed,
            "stages": stages,
            "error": error if isinstance(error, str) and error.strip() else (
                None if version_matched else "sample version did not match the tested snapshot"
            ),
        })

    metrics = dict(run.metrics or {})
    metrics[EVIDENCE_METRICS_KEY] = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "run_id": run.run_id,
        "golden_version": run.golden_version,
        "scope": scope,
        "tested_config": config,
        "samples": records,
    }
    # Assign a new dict so SQLAlchemy detects the JSON column change.
    run.metrics = metrics


def verified_sample_evidence(
    db: Session,
    run: RegressionRun,
    sample: GoldenSample,
) -> Optional[Dict[str, Any]]:
    """Return the sample-level evidence only if every strong proof holds.

    A passed aggregate run without the matching metrics snapshot is not proof.
    The caller still owns aggregate/latest/approval checks; this function checks
    the evidence's identity, scope/config, sample version/content and stage
    verdicts.
    """
    metrics = run.metrics if isinstance(run.metrics, Mapping) else {}
    evidence = metrics.get(EVIDENCE_METRICS_KEY)
    if not isinstance(evidence, Mapping):
        return None
    if evidence.get("schema_version") != EVIDENCE_SCHEMA_VERSION:
        return None
    if evidence.get("run_id") != run.run_id:
        return None
    if evidence.get("golden_version") is None or evidence.get("golden_version") != run.golden_version:
        return None
    if evidence.get("scope") not in ALLOWED_SCOPES:
        return None
    config = _normalize_config(evidence.get("tested_config"))
    if config is None or config != current_replay_config(db):
        return None
    if run.pipeline_version != config["pipeline_version"] or run.kb_version != config["kb_version"]:
        return None
    if run.status != "passed" or run.failed not in (None, 0):
        return None
    if not isinstance(run.total_samples, int) or isinstance(run.total_samples, bool) or run.total_samples <= 0:
        return None
    if run.passed != run.total_samples:
        return None
    from app.services.quality.regression_service import golden_version as current_golden_version

    # The run must describe the current approved golden set, not an older set
    # from before another sample was approved/revised.
    current_version = current_golden_version(db)
    if run.golden_version is None or run.golden_version != current_version:
        return None
    records = evidence.get("samples")
    if not isinstance(records, list) or len(records) != run.total_samples:
        return None
    by_id: Dict[int, Mapping[str, Any]] = {}
    for record in records:
        if not isinstance(record, Mapping):
            return None
        record_id = record.get("sample_id")
        if isinstance(record_id, bool) or not isinstance(record_id, int) or record_id in by_id:
            return None
        by_id[record_id] = record
    approved = db.query(GoldenSample).filter(GoldenSample.status == "approved").all()
    if evidence["scope"] == FULL_REGRESSION and set(by_id) != {item.id for item in approved}:
        return None
    if sample.id not in by_id:
        return None
    # A passing aggregate run may legitimately contain other failing or
    # out-of-scope samples.  They stay visible in the snapshot, but only the
    # feedback's own sample must have a clean, fully-applicable pass verdict.
    # Every record's identity still has to match the sample it names.
    for record_id, record in by_id.items():
        current = db.get(GoldenSample, record_id)
        if current is None or not isinstance(record.get("passed"), bool):
            return None
        if record.get("sample_version") != current.sample_version:
            return None
        if record.get("fingerprint") != sample_fingerprint(current):
            return None
        stages = _normalize_stages(record.get("stages"))
        if not stages or stages != record.get("stages"):
            return None
        if record_id == sample.id:
            if record.get("passed") is not True or record.get("error") not in (None, ""):
                return None
            if not all(stage["passed"] for stage in stages):
                return None
        if record_id == sample.id and evidence["scope"] == FULL_REGRESSION:
            names = {stage["stage"] for stage in stages}
            if "generation" not in names or (current.kb_expected and "retrieval" not in names):
                return None
    return dict(evidence)
