"""黄金集存量回填 — 三版本溯源 + 证据快照 + 槽位/设备型号。

为什么必须回填而不是等下次编辑：这三个字段是「回归报告能不能用」的前提。
存量 47 条 approved 样本如果一直空着，跑出来的任何指标都说不清是哪一版跑出来的，
样本过了日志 30 天保留期也无法再重放。

做三件事（都可重复执行，已填的不覆盖）：
  1. `trace_id` / `pipeline_version` / `kb_version` / `prompt_version`：
     优先从同名问题的最近一条 `retrieval_traces` 继承；没有轨迹就落当前快照。
  2. `replay_snapshot_ref`：拍证据快照并写回引用。
  3. `slots` / `device_model`：从问题文本按生产口径（`slot_gate.extract_slots`）
     回填；设备型号取槽位里的 device。

用法（容器内或本地 venv 均可）：
    python -m scripts.backfill_golden_samples            # 预演，只打印将要做什么
    python -m scripts.backfill_golden_samples --commit   # 真正写库
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Dict, List, Optional

from sqlalchemy import or_

from app.database.session import SessionLocal
from app.models import GoldenSample, RetrievalTrace
from app.models.quality.golden_sample import EXPECTED_CONCLUSIONS
from app.services.chat.slot_gate import extract_slots
from app.services.quality.replay_snapshot import capture_for_sample
from app.services.quality.versions import version_stamp

# 只回填有评测价值的样本：draft / rejected 还没定稿，改了也白改
_TARGET_STATUSES = ("approved", "needs_recheck")


def _best_trace(db, question: str) -> Optional[RetrievalTrace]:
    """找该问题最近一条有 pipeline_version 的轨迹。"""
    if not (question or "").strip():
        return None
    return (
        db.query(RetrievalTrace)
        .filter(RetrievalTrace.question == question.strip())
        .filter(RetrievalTrace.pipeline_version.isnot(None))
        .order_by(RetrievalTrace.id.desc())
        .first()
    )


def _slots_for(
    sample: GoldenSample,
    *,
    resync: bool = False,
) -> Dict[str, Any]:
    """按生产口径从问题文本抽槽位；已有值不覆盖，只补缺。

    `has_attachment` 取现有 slots 里的 attachment（存量样本多为日志类提问，
    业务上确实带附件），缺省 False —— 宁可标「无附件」也不替用户假设。

    `resync=True` 时不信任已有槽位值、按当前规则整条重算。只在确认该行
    「槽位是人填的」为假时使用：存量 52 条的 `updated_at` 完全一致（同一批
    脚本一次写入），故其中「已有值」全部是旧规则产出，不是人工标注 ——
    旧规则把「车辆偏离线路」抽成 phenomenon=离线、「进入具体限速区域」
    抽成 city=具体限速，靠补缺永远洗不掉这两条脏值。
    """
    existing = dict(sample.slots or {})
    attached = bool(existing.get("attachment", False))
    extraction = extract_slots(sample.question or "", has_attachment=attached)
    merged = dict(extraction.slots)
    if resync:
        return merged
    # 已有非空值优先（人填的比规则抽的准）
    for key, value in existing.items():
        if value not in (None, "", []):
            merged[key] = value
    if "time" not in merged and existing.get("time"):
        merged["time"] = existing["time"]
    return merged


def _is_empty_slot(value: Any) -> bool:
    """单个槽位值是否算「空」。

    坑一：`{"city": null, ...}` 这样的全校举空壳是非空字典，`if not slots` 为 False。
    坑二：`attachment` 是布尔，`False not in (None, "", [], {})` 居然为 True ——
    因为 `False == 0` 但 `False == None` 不成立、`False == ""` 不成立，于是 False
    被当成「有值」。早期统计因此把 47 条全空样本报成「47/47 已填充」。
    所以必须显式把 `False` 也判为空。
    """
    if value is None or value is False:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return not value
    return False


def _has_real_slot_value(slots: Optional[Dict[str, Any]]) -> bool:
    """槽位字典「有值」的判据是**内有实值**，不是字典非空。"""
    if not isinstance(slots, dict):
        return False
    return any(not _is_empty_slot(value) for value in slots.values())


def backfill(
    commit: bool = False,
    limit: Optional[int] = None,
    resync_slots: bool = False,
) -> List[Dict[str, Any]]:
    db = SessionLocal()
    report: List[Dict[str, Any]] = []
    try:
        query = (
            db.query(GoldenSample)
            .filter(GoldenSample.status.in_(_TARGET_STATUSES))
            .order_by(GoldenSample.id.asc())
        )
        if limit:
            query = query.limit(int(limit))
        samples = query.all()

        current = version_stamp(db)

        for sample in samples:
            changes: Dict[str, Any] = {}

            # ── 1. 溯源四字段 ─────────────────────────────
            trace = None
            if sample.trace_id:
                trace = db.query(RetrievalTrace).filter(RetrievalTrace.id == sample.trace_id).first()
            if trace is None:
                trace = _best_trace(db, sample.question)
                if trace is not None and sample.trace_id != trace.id:
                    changes["trace_id"] = trace.id

            stamp = (
                {
                    "pipeline_version": trace.pipeline_version,
                    "kb_version": trace.kb_version,
                    "prompt_version": trace.prompt_version,
                }
                if trace is not None and trace.pipeline_version
                else current
            )
            for key, value in stamp.items():
                if getattr(sample, key, None) in (None, "") and value:
                    changes[key] = value

            # ── 2. 槽位与设备型号 ─────────────────────────
            if resync_slots:
                # 整条重算，和现值不同才写（避免无意义 diff 刷 updated_at）
                candidate = _slots_for(sample, resync=True)
                if candidate != (sample.slots or {}):
                    changes["slots"] = candidate
            elif not _has_real_slot_value(sample.slots):
                slots = _slots_for(sample)
                if _has_real_slot_value(slots):
                    changes["slots"] = slots
            if not sample.device_model or resync_slots:
                device = (
                    (changes.get("slots") or {}).get("device")
                    or (sample.slots or {}).get("device")
                    or _slots_for(sample).get("device")
                )
                if device and device != sample.device_model:
                    changes["device_model"] = device

            # ── 3. 证据快照 ───────────────────────────────
            if not sample.replay_snapshot_ref:
                reference = capture_for_sample(
                    db,
                    sample_id=sample.id,
                    question=sample.question,
                    kb_expected=sample.kb_expected,
                    slots=changes.get("slots") or sample.slots,
                    trace_id=changes.get("trace_id", sample.trace_id),
                )
                if reference:
                    changes["replay_snapshot_ref"] = reference

            # ── 4. 结论枚举合法性（历史数据里可能有已下线取值） ──
            if sample.expected_conclusion not in EXPECTED_CONCLUSIONS:
                changes["expected_conclusion"] = "answered"

            report.append({
                "id": sample.id,
                "question": (sample.question or "")[:40],
                "changes": sorted(changes.keys()),
                "trace_id": changes.get("trace_id", sample.trace_id),
            })

            if commit and changes:
                for key, value in changes.items():
                    setattr(sample, key, value)
                # 回填不改内容语义，因此不动 sample_version、也不重走审核链
        if commit:
            db.commit()
        return report
    finally:
        db.close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="黄金集存量回填（溯源/快照/槽位）")
    parser.add_argument("--commit", action="store_true", help="真正写库；缺省只预演")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 条（排障用）")
    parser.add_argument(
        "--resync-slots",
        action="store_true",
        help="按当前抽取规则整条重算 slots（用于洗掉旧规则写下的脏值）",
    )
    args = parser.parse_args(argv)

    report = backfill(commit=args.commit, limit=args.limit, resync_slots=args.resync_slots)
    total_changed = sum(1 for row in report if row["changes"])
    print(f"{'已写入' if args.commit else '预演'}：扫描 {len(report)} 条，需变更 {total_changed} 条")
    for row in report:
        if row["changes"]:
            print(f"  #{row['id']} {row['question']} -> {', '.join(row['changes'])}")
    if not args.commit:
        print("\n以上为预演结果；确认后加 --commit 执行。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
