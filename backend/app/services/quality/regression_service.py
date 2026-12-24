"""回归门禁 — 把「跑过一次回归」变成一条可查询、可阻断的记录。

为什么要这张表而不是只看 pytest 的绿红：pytest 的结果留在 CI 日志里，几天之后
没人能回答「上次 recall@5 是多少、降到哪一步开始降的」。`regression_runs` 存在的
意义就是把每次回归固化成一行，让「指标什么时候开始掉」可被查询，而不只是可被回忆。

职责边界：
  - 本模块**只负责落库与判定**，跑不跑回归由 CI / 本地脚本决定；
  - 判定口径与 `tests/regression/*` 的门槛共用同一份常量（见 `DEFAULT_GATES`），
    避免「测试说过了、门禁说没过」这种两套标准；
  - 任何落库失败都不影响回归本身的判定结果（可观测性不该改变结论）。
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models.quality.golden_sample import RegressionRun
from app.services.quality.regression_evidence import attach_sample_evidence

logger = get_logger(__name__)

STATUS_RUNNING = "running"
STATUS_PASSED = "passed"
STATUS_FAILED = "failed"
STATUS_ERROR = "error"

# 门禁门槛 —— **单一事实来源**。tests/regression/conftest.py 的 fixtures
# 直接读这里作为默认值（环境变量可覆盖），不再各自写一份字面量，
# 否则两处靠注释「保持同值」的约定迟早漂移，届时 CI 绿而夜间任务红。
#
# 检索侧门槛可以贴近实测值，因为它是**确定性**的：同一批样本 + 同一份嵌入
# 模型，每次跑出的 recall/MRR 完全一样（无 LLM 采样）。生成侧则相反，真实
# provider 下结论分支受采样影响，留的余量必须更大。
#
# 定值依据（2026-12-11 实测 recall@5=1.000、MRR=0.9833，approved 40 条有效样本）：
#   0.95 = 实测值 − 约一个「单样本失效」的容差：40 条里有 2 条掉出前 5 仍算过，
#   第 3 条掉出即红。相比旧的 0.85（可容忍 6 条失效），这条闸门才真正具备
#   阻拦能力 —— 旧值远低于实测，等于没有约束力。
DEFAULT_GATES: Dict[str, float] = {
    # 检索侧
    "recall_at_5": 0.95,
    "mrr": 0.95,
    # 生成侧
    "conclusion_accuracy": 0.90,
    # 满分基线：负样本被误答的危害远大于少答对一条正样本，因此门槛写 1.0，
    # 任何一条负样本溜进 answered 都算退化（见 test_golden_generation.py 的说明）。
    "negative_rejection_accuracy": 1.0,
}

# 门槛的环境变量覆盖名 —— 仅供临时诊断（例如想知道「调到 0.98 会挂几条」）。
# 生产与 CI **不得**用它放宽门槛：`negative_rejection_accuracy` 更是刻意不在表里。
GATE_ENV_VARS: Dict[str, str] = {
    "recall_at_5": "REGRESSION_RECALL_AT_5",
    "mrr": "REGRESSION_MRR",
    "conclusion_accuracy": "REGRESSION_CONCLUSION_ACCURACY",
}


def gate_with_env_override(metric: str) -> float:
    """取某个门槛的生效值：默认 `DEFAULT_GATES`，可按 `GATE_ENV_VARS` 覆盖。

    抽成函数是为了让 `tests/regression/conftest.py` 不必再抄一份字面量 ——
    门槛曾分居两处、靠注释约定同值，而两处漂移的后果是「CI 绿、夜间任务红」。
    环境变量非法（非数字）时静默回落到默认值：门槛读错就报错会让整个回归
    因为一个笔误跑不起来，而不如按默认口径跑完再落库留痕。
    """
    default = DEFAULT_GATES[metric]
    env_name = GATE_ENV_VARS.get(metric)
    if not env_name:
        return default
    raw = os.getenv(env_name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("[regression] 环境变量 %s=%r 不是数值，按默认门槛 %s 判定", env_name, raw, default)
        return default


def golden_version(db: Session) -> Optional[str]:
    """approved 集合的版本指纹 —— 标尺本身变了，历史指标就不可比。

    取 (id, sample_version) 排序后哈希：样本内容改动会让 sample_version +1，
    从而改变指纹。这样「指标掉了」能立刻区分为「模型退化」还是「考卷换了一张」。
    """
    import hashlib

    from app.models.quality.golden_sample import GoldenSample

    try:
        rows = (
            db.query(GoldenSample.id, GoldenSample.sample_version)
            .filter(GoldenSample.status == "approved")
            .order_by(GoldenSample.id.asc())
            .all()
        )
    except Exception:  # noqa: BLE001
        logger.warning("[regression] golden fingerprint query failed", exc_info=True)
        return None

    if not rows:
        return None
    digest = hashlib.sha256()
    for sample_id, version in rows:
        digest.update(f"{sample_id}:{version};".encode("utf-8"))
    return f"g-{digest.hexdigest()[:16]}"


def evaluate(
    metrics: Dict[str, Any],
    gates: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """按门槛判定一次回归；返回 {status, failures:[...]}。"""
    active_gates = dict(gates or DEFAULT_GATES)
    failures: List[Dict[str, Any]] = []

    for name, gate in active_gates.items():
        actual = metrics.get(name)
        if actual is None:
            # 指标缺失不算通过：拿不到值就无法证明没退化，如实记 failed 更安全。
            failures.append({
                "metric": name,
                "expected": gate,
                "actual": None,
                "reason": "指标缺失",
            })
            continue
        try:
            value = float(actual)
        except (TypeError, ValueError):
            failures.append({
                "metric": name, "expected": gate, "actual": actual, "reason": "指标不是数值",
            })
            continue

        if value < gate:
            failures.append({
                "metric": name,
                "expected": gate,
                "actual": round(value, 4),
                "reason": f"低于门槛 {gate}",
            })

    return {
        "status": STATUS_FAILED if failures else STATUS_PASSED,
        "failures": failures,
        "gates": active_gates,
    }


def record_run(
    db: Session,
    *,
    metrics: Dict[str, Any],
    total_samples: int = 0,
    passed: Optional[int] = None,
    failed: Optional[int] = None,
    status: Optional[str] = None,
    run_id: Optional[str] = None,
    commit_sha: Optional[str] = None,
    triggered_by: str = "manual",
    failure_detail: Optional[List[Dict[str, Any]]] = None,
    report_ref: Optional[str] = None,
    gates: Optional[Dict[str, float]] = None,
    pipeline_version: Optional[str] = None,
    kb_version: Optional[str] = None,
    sample_results: Optional[List[Dict[str, Any]]] = None,
    evidence_scope: Optional[str] = None,
    tested_config: Optional[Dict[str, Any]] = None,
) -> Optional[RegressionRun]:
    """落一条回归记录；失败返回 None（不抛异常）。

    未显式传 status 时按门槛自动判定 —— 让「跑完就自动判定」成为默认行为，
    否则调用方很容易忘了传，表里就攒一堆 running 永不变更。
    """
    try:
        verdict = evaluate(metrics, gates)
        final_status = status or verdict["status"]

        detail = list(failure_detail or [])
        if verdict["failures"] and not detail:
            detail = verdict["failures"]

        row = RegressionRun(
            run_id=run_id or _new_run_id(),
            commit_sha=commit_sha or os.getenv("GIT_COMMIT_SHA") or None,
            triggered_by=triggered_by,
            golden_version=golden_version(db),
            pipeline_version=pipeline_version,
            kb_version=kb_version,
            total_samples=int(total_samples),
            passed=int(passed if passed is not None else max(0, int(total_samples) - len(detail))),
            failed=int(failed if failed is not None else len(detail)),
            metrics=dict(metrics or {}),
            status=final_status,
            failure_detail=detail,
            report_ref=report_ref,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
        )
        if sample_results is not None:
            # Stored inside the existing JSON metrics column; no schema change
            # is needed for databases that already contain regression_runs.
            attach_sample_evidence(
                db,
                row,
                sample_results,
                scope=evidence_scope or "",
                tested_config=tested_config or {},
            )
        with db.begin_nested():
            db.add(row)
        db.commit()
        db.refresh(row)
        return row
    except Exception:  # noqa: BLE001 - 记录失败不该影响回归结论
        logger.warning("[regression] record run failed", exc_info=True)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None


def _new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def summarize_for_gate(db: Session, limit: int = 5) -> Dict[str, Any]:
    """给 CI / 管理页用的门禁摘要：最近 N 次 + 是否连续失败。"""
    rows = (
        db.query(RegressionRun)
        .order_by(RegressionRun.id.desc())
        .limit(int(limit))
        .all()
    )
    return {
        "latest": [_serialize(row) for row in rows],
        "last_status": rows[0].status if rows else None,
        "consecutive_failures": _consecutive_failures(rows),
        "total": db.query(RegressionRun).count(),
    }


def _consecutive_failures(rows: List[RegressionRun]) -> int:
    count = 0
    for row in rows:
        if row.status == STATUS_FAILED:
            count += 1
        elif row.status == STATUS_PASSED:
            break
    return count


def _serialize(row: RegressionRun) -> Dict[str, Any]:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "commit_sha": row.commit_sha,
        "triggered_by": row.triggered_by,
        "golden_version": row.golden_version,
        "pipeline_version": row.pipeline_version,
        "kb_version": row.kb_version,
        "total_samples": row.total_samples,
        "passed": row.passed,
        "failed": row.failed,
        "metrics": row.metrics,
        "status": row.status,
        "failure_detail": row.failure_detail,
        "report_ref": row.report_ref,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
    }
