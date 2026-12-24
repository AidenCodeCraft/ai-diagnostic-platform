"""跑黄金集回归并落一条 `regression_runs`。

为什么要有这个脚本：`pytest tests/regression` 的结论只留在终端与本地报告文件里，
「上周 recall@5 是多少、从哪次提交开始掉的」事后无人能答。本脚本把一次回归变成
一行可查询的记录，并顺带把判定口径统一到 `regression_service.DEFAULT_GATES`。

用法（在 backend/ 目录，需能连库与向量库）：
    python -m scripts.run_golden_regression                 # 跑并落库
    python -m scripts.run_golden_regression --no-record     # 只跑不落库
    python -m scripts.run_golden_regression --triggered-by nightly

退出码：0=全部门禁通过；1=有门禁未通过（可直接用于 CI 阻断）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = BACKEND_ROOT / "reports"
REPORT_FILES = (
    "golden_report.json",
    "golden_generation_report.json",
    "golden_negative_report.json",
)


def _run_pytest(extra: str = "") -> int:
    """跑回归目录；返回 pytest 退出码。"""
    args = [sys.executable, "-m", "pytest", "tests/regression", "-q", "--no-header"]
    if extra:
        args.extend(extra.split())
    proc = subprocess.run(args, cwd=str(BACKEND_ROOT))
    return proc.returncode


def _load_report(name: str) -> Optional[Dict[str, Any]]:
    path = REPORT_DIR / name
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def collect_metrics() -> Dict[str, Any]:
    """从回归报告文件汇总指标（报告由 pytest 用例写出）。"""
    metrics: Dict[str, Any] = {}
    retrieval = _load_report("golden_report.json") or {}
    generation = _load_report("golden_generation_report.json") or {}
    negative = _load_report("golden_negative_report.json") or {}

    metrics["recall_at_5"] = retrieval.get("recall_at_5")
    metrics["mrr"] = retrieval.get("mrr")
    metrics["conclusion_accuracy"] = generation.get("conclusion_accuracy")
    # 负样本准确率优先取独立报告，缺失时退回生成报告里的同名项
    metrics["negative_rejection_accuracy"] = (
        negative.get("negative_rejection_accuracy")
        if negative.get("negative_rejection_accuracy") is not None
        else generation.get("refusal_accuracy")
    )

    metrics["total_samples"] = retrieval.get("total") or generation.get("total") or 0
    metrics["details"] = {
        "retrieval_failures": len(retrieval.get("failures") or []),
        "generation_failures": len(generation.get("failures") or []),
        "pipeline_version": generation.get("pipeline_version") or "",
    }
    return metrics


def metrics_with_evidence_total(
    metrics: Dict[str, Any], sample_results: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Use the union of per-stage rows as the run's sample denominator.

    ``retrieval.total`` only counts samples with expected documents and
    ``generation.total`` excludes samples recorded as skipped/out-of-scope.
    Neither alone equals the number of distinct samples represented in
    ``sample_evidence``; keeping the old denominator would make even a clean
    full-suite run fail evidence cardinality checks.
    """
    normalized = dict(metrics)
    normalized["total_samples"] = len(sample_results)
    return normalized


def collect_sample_evidence() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """从本次 pytest 刚写出的报告提取逐样本结果与实际测试配置。

    只认带 sample_version 的明细；配置以两份生成/检索报告一致为准，缺失或
    不一致时返回空配置，由证据层拒绝将其当作强证明。旧报告在运行前清空，
    不会被拿来补齐本次结果。
    """
    reports = [
        _load_report("golden_report.json") or {},
        _load_report("golden_generation_report.json") or {},
        _load_report("golden_negative_report.json") or {},
    ]
    retrieval, generation, negative = reports
    configs = [report.get("config") for report in reports]
    tested_config: Dict[str, Any] = (
        dict(configs[0])
        if all(isinstance(config, dict) for config in configs)
        and all(config == configs[0] for config in configs)
        else {}
    )
    by_sample: Dict[int, Dict[str, Any]] = {}

    def _add(row: Any, stage: str, passed: bool, error: Optional[str]) -> None:
        if not isinstance(row, dict):
            return
        sample_id = row.get("sample_id")
        if isinstance(sample_id, bool) or not isinstance(sample_id, int) or sample_id <= 0:
            return
        entry = by_sample.setdefault(sample_id, {
            "sample_id": sample_id,
            "sample_version": row.get("sample_version"),
            "passed": True,
            "error": None,
            "stages": [],
        })
        # A sample changing version mid-suite makes the whole record stale.
        if row.get("sample_version") != entry["sample_version"]:
            entry["sample_version"] = None
        existing = next((item for item in entry["stages"] if item["stage"] == stage), None)
        if existing is None:
            entry["stages"].append({"stage": stage, "passed": bool(passed)})
        else:
            existing["passed"] = existing["passed"] and bool(passed)
        entry["passed"] = entry["passed"] and bool(passed)
        if not passed and entry["error"] is None:
            entry["error"] = error

    for row in retrieval.get("details") or []:
        rank = row.get("rank") if isinstance(row, dict) else None
        passed = isinstance(rank, int) and not isinstance(rank, bool) and 1 <= rank <= 5
        _add(row, "retrieval", passed, None if passed else f"retrieval rank={rank!r}")
    for row in generation.get("details") or []:
        passed = isinstance(row, dict) and row.get("matched") is True
        _add(row, "generation", passed, None if passed else "conclusion branch mismatch")
    for row in generation.get("skipped_out_of_scope") or []:
        _add(row, "generation", False, str(row.get("reason") or "out of replay scope"))
    for row in negative.get("details") or []:
        # Generation details cover the overall match; the independent negative
        # gate adds its stricter exact-branch requirement for the same stage.
        passed = isinstance(row, dict) and row.get("strict") is True
        _add(row, "generation", passed, None if passed else "negative rejection gate failed")
    return list(by_sample.values()), tested_config


def _failure_detail() -> list:
    """把两次报告里的失败样本拼成可读的失败清单。"""
    detail = []
    retrieval = _load_report("golden_report.json") or {}
    for row in retrieval.get("failures") or []:
        detail.append({
            "stage": "retrieval",
            "sample_id": row.get("sample_id"),
            "question": row.get("question"),
            "rank": row.get("rank"),
        })
    generation = _load_report("golden_generation_report.json") or {}
    for row in generation.get("failures") or []:
        detail.append({
            "stage": "generation",
            "sample_id": row.get("sample_id"),
            "question": row.get("question"),
            "expected": row.get("expected"),
            "actual": row.get("actual"),
        })
    return detail


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="跑黄金集回归并记录结果")
    parser.add_argument("--no-record", action="store_true", help="只跑不落库")
    parser.add_argument("--triggered-by", default="manual", help="触发来源：manual / nightly / ci")
    parser.add_argument("--commit", default=None, help="提交 sha（缺省读 GIT_COMMIT_SHA）")
    parser.add_argument("--pytest-args", default="", help="透传给 pytest 的额外参数")
    args = parser.parse_args(argv)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    for name in REPORT_FILES:
        try:
            (REPORT_DIR / name).unlink()
        except FileNotFoundError:
            pass
    exit_code = _run_pytest(args.pytest_args)

    if args.no_record:
        print(f"pytest 退出码={exit_code}（未落库）")
        return 0 if exit_code == 0 else 1

    metrics = collect_metrics()
    detail = _failure_detail()
    sample_results, tested_config = collect_sample_evidence()
    metrics = metrics_with_evidence_total(metrics, sample_results)

    from app.database.session import SessionLocal
    from app.services.quality.regression_evidence import FULL_REGRESSION
    from app.services.quality.regression_service import record_run

    db = SessionLocal()
    try:
        row = record_run(
            db,
            metrics=metrics,
            total_samples=int(metrics.get("total_samples") or 0),
            failed=len(detail),
            status="failed" if exit_code != 0 else None,
            commit_sha=args.commit or os.getenv("GIT_COMMIT_SHA"),
            triggered_by=args.triggered_by,
            failure_detail=detail,
            report_ref=str(REPORT_DIR),
            pipeline_version=metrics.get("details", {}).get("pipeline_version") or None,
            kb_version=tested_config.get("kb_version"),
            sample_results=sample_results,
            evidence_scope=FULL_REGRESSION,
            tested_config=tested_config,
        )
    finally:
        db.close()

    if row is None:
        print("回归已跑完，但落库失败（见日志）；仍按 pytest 结果返回。", file=sys.stderr)
        return 0 if exit_code == 0 else 1

    print(f"已记录回归 run_id={row.run_id} status={row.status} "
          f"metrics={json.dumps(row.metrics, ensure_ascii=False)}")

    # 退出码以「门禁判定」为准而非 pytest：pytest 可能因 skip 而绿，
    # 但指标缺失时门禁会判 failed —— 那种情况不该放过。
    return 0 if row.status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
