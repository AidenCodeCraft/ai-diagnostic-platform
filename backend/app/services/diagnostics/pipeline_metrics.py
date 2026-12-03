"""检索与预处理链的运维指标（P3 观测）。

设计原则：**只读数据库，不碰 broker / 不碰 Milvus 真实查询**，
这样运维接口本身不会成为故障源；向量侧状态单独走 vector_health()。

回答的问题：
  - 预处理链有没有积压、卡在哪个阶段、失败的都是谁；
  - 最近提问的检索质量信号（零命中率、耗时 P50/P95/P99、结论分布）；
  - 向量库是不是语义向量、维度对不对、schema 是否兼容；
  - 截图识别的钱花在哪个路径上、有没有失败在被静默计费；
  - token 花在哪个账号、哪个功能上。

**截断必须可见**：所有带 LIMIT 的统计都把上限与「是否被截断」一起返回，
否则「全部时间」下把采样条数当成总量会直接误导决策。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.models import AgentTask, ChatImageUpload, Log, RetrievalTrace, User
from app.worker.task_state import (
    MAX_ATTEMPTS,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_RUNNING,
    STATUS_SKIPPED,
    STATUS_SUCCEEDED,
)

DEFAULT_WINDOW_HOURS = 24
RECENT_LIMIT = 2000
# 失败任务列表单次展示上限（完整列表走 /logs/pipeline/failed-tasks 分页接口）
FAILED_LIST_LIMIT = 20
# 「全部时间」趋势按月聚合时展示的月份跨度
MONTH_SPAN = 12

STATUS_LABELS: Dict[str, str] = {
    STATUS_PENDING: "待处理",
    STATUS_RUNNING: "运行中",
    STATUS_SUCCEEDED: "成功",
    STATUS_FAILED: "失败",
    STATUS_SKIPPED: "已跳过",
}

# 预处理链阶段的中文名（与 worker.tasks 的阶段名一一对应）
STAGE_LABELS: Dict[str, str] = {
    "prepare": "准备",
    "parse": "解析",
    "template": "模板匹配",
    "compress": "压缩归档",
    "index": "向量入库",
    "finalize": "收尾",
    "unknown": "未标注",
}
STAGE_ORDER = ["prepare", "parse", "template", "compress", "index", "finalize"]

# 检索结论分支的中文名（retrieval_traces.conclusion）
CONCLUSION_LABELS: Dict[str, str] = {
    "answered": "已回答",
    "refused": "已拒答",
    "ask_slot": "需补槽位",
    "time_mismatch": "时间不匹配",
    "no_kb_entry": "知识库无条目",
    "unknown": "未归类",
}
# 「没真正回答用户」的结论分支
INEFFECTIVE_CONCLUSIONS = ("refused", "ask_slot", "no_kb_entry", "time_mismatch")

PATH_LABELS: Dict[str, str] = {
    "ocr": "OCR 文本提取",
    "vision": "图像理解",
    "ocr+vision": "OCR + 图像理解",
}


def _percentile(values: List[float], ratio: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return round(float(ordered[index]), 1)


def _as_utc(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


# 「当天」的时间窗取值：与前端下拉框的 24 小时选项一致
DAY_WINDOW_HOURS = 24


def _window_since(window_hours: int) -> Optional[datetime]:
    """时间窗起点；window_hours <= 0 表示「全部时间」，返回 None 表示不加时间过滤。

    「当天」不能按滚动 24 小时算，否则昨天下午的记录会被算进今天的统计
    （典型症状：今天一条对话都没有，检索质量却显示提问数 1、有效率 100%）。
    因此 24 小时窗口对齐到服务器本地自然日的 00:00，与界面上「当天」的
    语义、以及趋势轴 00:00~23:59 的固定刻度保持一致。
    """
    if window_hours <= 0:
        return None
    if window_hours == DAY_WINDOW_HOURS:
        return _hour_axis_since()
    return datetime.now(timezone.utc) - timedelta(hours=window_hours)


def _granularity(window_hours: int) -> str:
    """趋势粒度：当天/48h 内按小时，更长按天，「全部时间」按月。

    「全部时间」跨度可能跨年，按天会挤成上百根柱子，因此改按月聚合，
    横轴为月份（`YYYY-MM`），纵轴仍是 token 量与金额。
    """
    if window_hours <= 0:
        return "month"
    if window_hours <= 48:
        return "hour"
    return "day"


def _local(moment: datetime) -> datetime:
    """转成服务器本地时区的同一时刻（趋势图的 24 小时刻度按本地时间排）。"""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone()


def _hour_axis_since() -> datetime:
    """24 小时刻度轴的数据起点：服务器本地「今天 00:00」（转 UTC 便于比较）。

    趋势轴固定为 00:00 ~ 23:59 每个整点一格，只统计今天，避免昨天的数据
    落进今天的同一小时格里造成重复计数。
    """
    now_local = datetime.now().astimezone()
    midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc)


def _bucket_key(moment: datetime, granularity: str) -> str:
    local = _local(moment)
    if granularity == "hour":
        # 小时粒度统一用 24 小时制刻度（00:00 ~ 23:00），横轴固定、跨天不跳标签
        return local.strftime("%H:00")
    if granularity == "month":
        return local.strftime("%Y-%m")
    return local.strftime("%m-%d")


def _bucket_times(window_hours: int, granularity: str) -> List[str]:
    """按时间窗预生成桶标签（保证趋势图横轴连续，缺失桶补 0）。

    小时粒度固定产出 24 个刻度 `00:00 ~ 23:00`，与「当天」语义一致；
    天粒度按时间窗长度产出 `MM-DD`；月粒度固定产出最近 12 个月 `YYYY-MM`。
    """
    if granularity == "hour":
        return [f"{hour:02d}:00" for hour in range(24)]
    if granularity == "month":
        now_local = datetime.now().astimezone()
        year, month = now_local.year, now_local.month
        labels: List[str] = []
        for offset in range(MONTH_SPAN - 1, -1, -1):
            total = (year * 12 + (month - 1)) - offset
            labels.append(f"{total // 12:04d}-{total % 12 + 1:02d}")
        return labels
    now = datetime.now(timezone.utc)
    span = min(max(2, int(window_hours / 24) + 1), 31)
    return [
        _bucket_key(now - timedelta(days=offset), granularity)
        for offset in range(span - 1, -1, -1)
    ]


def _share(part: int, total: int) -> Optional[float]:
    if not total:
        return None
    return round(part / total, 4)


def _attempts(task: AgentTask) -> int:
    try:
        payload = json.loads(task.steps or "{}")
    except (TypeError, ValueError):
        return 0
    if not isinstance(payload, dict):
        return 0
    try:
        return int(payload.get("attempts") or 0)
    except (TypeError, ValueError):
        return 0


# 单价（元）：与 docs/16-Implementation/Chat-Image-Recognition-Design.md §6 一致
OCR_YUAN_PER_PAGE = 0.0015
VISION_YUAN_PER_INPUT_TOKEN = 2 / 1_000_000      # 高峰价，估算用
VISION_YUAN_PER_OUTPUT_TOKEN = 8 / 1_000_000


class PipelineMetrics:
    """预处理链 + 检索质量 + 向量库状态的只读快照。"""

    def __init__(self, db: Session, vector_service: Optional[Any] = None):
        self.db = db
        self._vector_service = vector_service

    # ------------------------------------------------------------------
    # 预处理链
    # ------------------------------------------------------------------

    def ingest_stats(self, window_hours: int = DEFAULT_WINDOW_HOURS) -> Dict[str, Any]:
        since = _window_since(window_hours)
        query = self.db.query(AgentTask)
        if since is not None:
            query = query.filter(AgentTask.created_at >= since)
        tasks = query.all()

        by_status: Dict[str, int] = {}
        by_stage: Dict[str, Dict[str, int]] = {}
        durations: Dict[str, List[float]] = {}
        all_durations: List[float] = []
        failed_tasks: List[AgentTask] = []
        now = datetime.now(timezone.utc)
        oldest_running: Optional[float] = None

        for task in tasks:
            by_status[task.status] = by_status.get(task.status, 0) + 1
            stage = str(task.state or "unknown")
            bucket = by_stage.setdefault(stage, {})
            bucket[task.status] = bucket.get(task.status, 0) + 1

            created = _as_utc(task.created_at)
            updated = _as_utc(task.updated_at)

            if task.status == STATUS_RUNNING:
                started = updated or created
                if started is not None:
                    age = (now - started).total_seconds()
                    oldest_running = age if oldest_running is None else max(oldest_running, age)

            if task.status == STATUS_SUCCEEDED and created is not None and updated is not None:
                elapsed = max(0.0, (updated - created).total_seconds())
                durations.setdefault(stage, []).append(elapsed)
                all_durations.append(elapsed)

            if task.status == STATUS_FAILED:
                failed_tasks.append(task)

        # ---- 失败任务明细（带日志文件名与尝试次数，便于直接定位）----
        failed_tasks.sort(key=lambda item: _as_utc(item.updated_at or item.created_at) or now, reverse=True)
        log_ids = {task.log_id for task in failed_tasks if task.log_id}
        names: Dict[int, str] = {}
        if log_ids:
            for log in self.db.query(Log).filter(Log.id.in_(log_ids)).all():
                names[log.id] = log.filename

        failed_payload = [
            {
                "task_id": task.task_id,
                "log_id": task.log_id,
                "log_filename": names.get(task.log_id) if task.log_id else None,
                "stage": str(task.state or "unknown"),
                "stage_label": STAGE_LABELS.get(str(task.state or "unknown"), str(task.state or "unknown")),
                "error": (task.error_message or "")[:200],
                "attempts": _attempts(task),
                "max_attempts": MAX_ATTEMPTS,
                "updated_at": (task.updated_at or task.created_at).isoformat()
                if (task.updated_at or task.created_at)
                else None,
            }
            for task in failed_tasks[:FAILED_LIST_LIMIT]
        ]

        # ---- 阶段明细：失败率 + 平均/P95 耗时 ----
        stage_keys = [key for key in STAGE_ORDER if key in by_stage]
        stage_keys += [key for key in by_stage if key not in STAGE_ORDER]
        stage_details = []
        for key in stage_keys:
            bucket = by_stage[key]
            total = sum(bucket.values())
            succeeded = bucket.get(STATUS_SUCCEEDED, 0)
            failed = bucket.get(STATUS_FAILED, 0)
            running = bucket.get(STATUS_RUNNING, 0)
            samples = durations.get(key, [])
            stage_details.append({
                "stage": key,
                "label": STAGE_LABELS.get(key, key),
                "total": total,
                "succeeded": succeeded,
                "failed": failed,
                "running": running,
                "pending": bucket.get(STATUS_PENDING, 0),
                "skipped": bucket.get(STATUS_SKIPPED, 0),
                "failure_rate": _share(failed, total),
                "avg_duration_seconds": round(sum(samples) / len(samples), 1) if samples else None,
                "p95_duration_seconds": _percentile(samples, 0.95),
            })

        # ---- 状态构成（堆叠条用）----
        status_breakdown = [
            {
                "status": key,
                "label": STATUS_LABELS.get(key, key),
                "count": by_status[key],
                "share": _share(by_status[key], len(tasks)),
            }
            for key in [STATUS_PENDING, STATUS_RUNNING, STATUS_SUCCEEDED, STATUS_FAILED, STATUS_SKIPPED]
            if key in by_status
        ]

        # ---- 失败趋势（按桶）----
        granularity = _granularity(window_hours)
        bucket_labels = _bucket_times(window_hours, granularity)
        hour_axis_since = _hour_axis_since()
        trend_map: Dict[str, Dict[str, int]] = {
            label: {"bucket": label, "total": 0, "failed": 0} for label in bucket_labels
        }
        for task in tasks:
            moment = _as_utc(task.created_at)
            if moment is None:
                continue
            # 24 小时刻度轴只统计最近 24 小时，避免「全部时间」把历史任务堆到今天的同一小时上
            if granularity == "hour" and moment < hour_axis_since:
                continue
            label = _bucket_key(moment, granularity)
            entry = trend_map.get(label)
            if entry is None:
                entry = {"bucket": label, "total": 0, "failed": 0}
                trend_map[label] = entry
            entry["total"] += 1
            if task.status == STATUS_FAILED:
                entry["failed"] += 1

        return {
            "total": len(tasks),
            "by_status": by_status,
            "status_breakdown": status_breakdown,
            "by_stage": by_stage,
            "stage_details": stage_details,
            "failed": failed_payload,
            "failed_total": len(failed_tasks),
            "failed_limit": FAILED_LIST_LIMIT,
            "failed_truncated": len(failed_tasks) > FAILED_LIST_LIMIT,
            "failed_max_attempts": MAX_ATTEMPTS,
            "running_oldest_seconds": round(oldest_running, 1) if oldest_running else None,
            "avg_duration_seconds": round(sum(all_durations) / len(all_durations), 1) if all_durations else None,
            "healthy": not failed_tasks,
            "trend": [trend_map[label] for label in bucket_labels if label in trend_map],
            "trend_granularity": granularity,
        }

    def failed_tasks(
        self,
        window_hours: int = DEFAULT_WINDOW_HOURS,
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """失败任务分页（完整列表，供「查看全部」下钻）。"""
        since = _window_since(window_hours)
        base = self.db.query(AgentTask).filter(AgentTask.status == STATUS_FAILED)
        if since is not None:
            base = base.filter(AgentTask.created_at >= since)

        total = base.count()
        page = max(1, page)
        page_size = min(max(1, page_size), 100)
        rows = (
            base.order_by(AgentTask.updated_at.desc(), AgentTask.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )

        log_ids = {row.log_id for row in rows if row.log_id}
        names: Dict[int, str] = {}
        if log_ids:
            for log in self.db.query(Log).filter(Log.id.in_(log_ids)).all():
                names[log.id] = log.filename

        items = [
            {
                "task_id": row.task_id,
                "log_id": row.log_id,
                "log_filename": names.get(row.log_id) if row.log_id else None,
                "stage": str(row.state or "unknown"),
                "stage_label": STAGE_LABELS.get(str(row.state or "unknown"), str(row.state or "unknown")),
                "error": (row.error_message or "")[:200],
                "attempts": _attempts(row),
                "max_attempts": MAX_ATTEMPTS,
                "updated_at": (row.updated_at or row.created_at).isoformat()
                if (row.updated_at or row.created_at)
                else None,
            }
            for row in rows
        ]
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    # ------------------------------------------------------------------
    # 检索质量
    # ------------------------------------------------------------------

    def retrieval_stats(self, window_hours: int = DEFAULT_WINDOW_HOURS) -> Dict[str, Any]:
        since = _window_since(window_hours)
        query = self.db.query(RetrievalTrace)
        if since is not None:
            query = query.filter(RetrievalTrace.created_at >= since)
        rows = query.order_by(RetrievalTrace.id.desc()).limit(RECENT_LIMIT).all()

        total_ms: List[float] = []
        zero_hit = 0
        conclusions: Dict[str, int] = {}
        zero_hit_samples: List[Dict[str, Any]] = []
        timings_sum: Dict[str, float] = {}
        timings_count = 0

        for row in rows:
            timings = row.timings or {}
            if isinstance(timings, dict):
                value = timings.get("total_ms")
                if isinstance(value, (int, float)):
                    total_ms.append(float(value))
                for key, slot in (("slot_ms", "slot"), ("kb_ms", "kb"),
                                  ("locate_ms", "locate"), ("first_token_ms", "first_token")):
                    slot_value = timings.get(key)
                    if isinstance(slot_value, (int, float)):
                        timings_sum[slot] = timings_sum.get(slot, 0.0) + float(slot_value)
                timings_count += 1

            kb = row.kb_candidates or {}
            candidates = kb.get("candidates") if isinstance(kb, dict) else None
            if not candidates:
                zero_hit += 1
                if len(zero_hit_samples) < 5:
                    zero_hit_samples.append({
                        "id": row.id,
                        "question": (row.question or "")[:160],
                        "conclusion": row.conclusion or "unknown",
                        "created_at": row.created_at.isoformat() if row.created_at else None,
                    })

            conclusion = row.conclusion or "unknown"
            conclusions[conclusion] = conclusions.get(conclusion, 0) + 1

        ineffective = sum(conclusions.get(key, 0) for key in INEFFECTIVE_CONCLUSIONS)
        conclusion_breakdown = [
            {
                "conclusion": key,
                "label": CONCLUSION_LABELS.get(key, key),
                "count": value,
                "share": _share(value, len(rows)),
                "ineffective": key in INEFFECTIVE_CONCLUSIONS,
            }
            for key, value in sorted(conclusions.items(), key=lambda item: item[1], reverse=True)
        ]

        # ---- 耗时趋势 + 零命中趋势 ----
        granularity = _granularity(window_hours)
        bucket_labels = _bucket_times(window_hours, granularity)
        hour_axis_since = _hour_axis_since()
        trend_map: Dict[str, Dict[str, Any]] = {
            label: {"bucket": label, "count": 0, "zero_hits": 0, "_ms": []}
            for label in bucket_labels
        }
        for row in rows:
            moment = _as_utc(row.created_at)
            if moment is None:
                continue
            if granularity == "hour" and moment < hour_axis_since:
                continue
            label = _bucket_key(moment, granularity)
            entry = trend_map.get(label)
            if entry is None:
                entry = {"bucket": label, "count": 0, "zero_hits": 0, "_ms": []}
                trend_map[label] = entry
            entry["count"] += 1
            kb = row.kb_candidates or {}
            candidates = kb.get("candidates") if isinstance(kb, dict) else None
            if not candidates:
                entry["zero_hits"] += 1
            timings = row.timings or {}
            if isinstance(timings, dict) and isinstance(timings.get("total_ms"), (int, float)):
                entry["_ms"].append(float(timings["total_ms"]))

        trend = []
        for label in bucket_labels:
            entry = trend_map.get(label)
            if entry is None:
                continue
            trend.append({
                "bucket": label,
                "count": entry["count"],
                "zero_hits": entry["zero_hits"],
                "zero_hit_rate": _share(entry["zero_hits"], entry["count"]),
                "p95": _percentile(entry["_ms"], 0.95),
            })

        count = len(rows)
        return {
            "window_hours": window_hours,
            "count": count,
            "sampled": count >= RECENT_LIMIT,
            "sample_limit": RECENT_LIMIT,
            "zero_hit_count": zero_hit,
            "zero_hit_rate": round(zero_hit / count, 4) if count else None,
            "ineffective_rate": round(ineffective / count, 4) if count else None,
            "latency_ms": {
                "p50": _percentile(total_ms, 0.50),
                "p95": _percentile(total_ms, 0.95),
                "p99": _percentile(total_ms, 0.99),
                "max": round(max(total_ms), 1) if total_ms else None,
            },
            "timings_ms": {
                key: round(value / timings_count, 1) if timings_count else None
                for key, value in timings_sum.items()
            },
            "conclusions": conclusions,
            "conclusion_breakdown": conclusion_breakdown,
            "zero_hit_samples": zero_hit_samples,
            "trend": trend,
            "trend_granularity": granularity,
        }

    def question_samples(
        self,
        window_hours: int = DEFAULT_WINDOW_HOURS,
        *,
        filter_kind: str = "all",
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """提问样本下钻：按结论分支 / 零命中筛选最近提问。

        filter_kind: all / zero_hit / 结论分支名（answered、refused、ask_slot ...）
        """
        since = _window_since(window_hours)
        base = self.db.query(RetrievalTrace)
        if since is not None:
            base = base.filter(RetrievalTrace.created_at >= since)
        if filter_kind and filter_kind not in ("all", "zero_hit"):
            base = base.filter(RetrievalTrace.conclusion == filter_kind)

        page = max(1, page)
        page_size = min(max(1, page_size), 100)

        if filter_kind == "zero_hit":
            rows = base.order_by(RetrievalTrace.id.desc()).limit(1000).all()
            rows = [
                row for row in rows
                if not ((row.kb_candidates or {}).get("candidates")
                        if isinstance(row.kb_candidates, dict) else None)
            ]
            total = len(rows)
            window = rows[(page - 1) * page_size: (page - 1) * page_size + page_size]
        else:
            total = base.count()
            window = (
                base.order_by(RetrievalTrace.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
                .all()
            )

        items = []
        for row in window:
            kb = row.kb_candidates or {}
            candidates = kb.get("candidates") if isinstance(kb, dict) else None
            timings = row.timings or {}
            items.append({
                "id": row.id,
                "session_id": row.session_id,
                "log_id": row.log_id,
                "question": (row.question or "")[:200],
                "conclusion": row.conclusion or "unknown",
                "conclusion_label": CONCLUSION_LABELS.get(row.conclusion or "unknown",
                                                          row.conclusion or "unknown"),
                "zero_hit": not bool(candidates),
                "candidate_count": len(candidates or []),
                "latency_ms": timings.get("total_ms") if isinstance(timings, dict) else None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            })
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "filter": filter_kind,
        }

    # ------------------------------------------------------------------
    # 向量库
    # ------------------------------------------------------------------

    def _resolve_vector_service(self):
        if self._vector_service is not None:
            return self._vector_service
        from app.services.knowledge.vector_service import get_vector_service

        self._vector_service = get_vector_service()
        return self._vector_service

    def vector_health(self) -> Dict[str, Any]:
        try:
            from app.services.knowledge.embedding import get_embedder

            embedder = get_embedder()
            provider = embedder.provider_name
            dimension = embedder.dimension
            semantic = not provider.startswith("Hashing")
        except Exception as exc:  # noqa: BLE001
            return {"error": f"embedding: {exc}"}

        info: Dict[str, Any] = {
            "embedding_provider": provider,
            "embedding_dimension": dimension,
            "is_semantic": semantic,
        }

        try:
            service = self._resolve_vector_service()
            info["collection"] = service.collection_name
            info["milvus_available"] = service.available
            info["schema_error"] = getattr(service, "schema_error", None)
            collection = getattr(service, "_collection", None)
            if collection is not None:
                try:
                    info["entities"] = int(collection.num_entities)
                except Exception:  # noqa: BLE001 - 老版本/未 flush 时读不到
                    info["entities"] = None
        except Exception as exc:  # noqa: BLE001
            info["milvus_error"] = str(exc)

        return info

    # ------------------------------------------------------------------
    # 截图识别成本（I5）
    # ------------------------------------------------------------------

    def image_cost_stats(self, window_hours: int = DEFAULT_WINDOW_HOURS) -> Dict[str, Any]:
        """按 usage 汇总 OCR/视觉消耗与估算费用。

        估算用高峰单价（宁可高估），避免"看起来便宜"导致预算失控；
        真实账单以服务商为准。
        """
        since = _window_since(window_hours)
        query = self.db.query(ChatImageUpload)
        if since is not None:
            query = query.filter(ChatImageUpload.created_at >= since)
        rows = query.all()

        by_status: Dict[str, int] = {}
        by_path: Dict[str, int] = {}
        ocr_pages = 0
        vision_in = 0
        vision_out = 0
        cached_reuses = 0
        path_stats: Dict[str, Dict[str, Any]] = {}
        account_stats: Dict[Optional[int], Dict[str, Any]] = {}
        daily: Dict[str, Dict[str, Any]] = {}
        granularity = _granularity(window_hours)
        hour_axis_since = _hour_axis_since()

        for row in rows:
            by_status[row.status] = by_status.get(row.status, 0) + 1
            usage = row.usage or {}
            is_cached = isinstance(usage, dict) and bool(usage.get("reused_from"))
            if is_cached:
                cached_reuses += 1

            row_pages = 0
            row_in = 0
            row_out = 0
            if isinstance(usage, dict):
                try:
                    row_pages = int(usage.get("ocr_pages") or 0)
                except (TypeError, ValueError):
                    row_pages = 0
                vision = usage.get("vision_usage") or {}
                if isinstance(vision, dict):
                    try:
                        row_in = int(vision.get("prompt_tokens") or 0)
                        row_out = int(vision.get("completion_tokens") or 0)
                    except (TypeError, ValueError):
                        row_in = row_out = 0

            ocr_pages += row_pages
            vision_in += row_in
            vision_out += row_out
            row_cost = (
                row_pages * OCR_YUAN_PER_PAGE
                + row_in * VISION_YUAN_PER_INPUT_TOKEN
                + row_out * VISION_YUAN_PER_OUTPUT_TOKEN
            )

            path = row.recognize_path
            if path:
                by_path[path] = by_path.get(path, 0) + 1
                bucket = path_stats.setdefault(path, {
                    "path": path,
                    "label": PATH_LABELS.get(path, path),
                    "count": 0,
                    "tokens": 0,
                    "cost_yuan": 0.0,
                })
                bucket["count"] += 1
                bucket["tokens"] += row_in + row_out
                bucket["cost_yuan"] += row_cost

            if row.user_id is not None or is_cached:
                account = account_stats.setdefault(row.user_id, {
                    "user_id": row.user_id,
                    "images": 0,
                    "tokens": 0,
                    "cost_yuan": 0.0,
                })
                account["images"] += 1
                account["tokens"] += row_in + row_out
                account["cost_yuan"] += row_cost

            moment = _as_utc(row.created_at)
            if moment is not None and not (granularity == "hour" and moment < hour_axis_since):
                label = _bucket_key(moment, granularity)
                day = daily.setdefault(label, {"bucket": label, "images": 0, "cost_yuan": 0.0})
                day["images"] += 1
                day["cost_yuan"] += row_cost

        cost = (
            ocr_pages * OCR_YUAN_PER_PAGE
            + vision_in * VISION_YUAN_PER_INPUT_TOKEN
            + vision_out * VISION_YUAN_PER_OUTPUT_TOKEN
        )

        # 账号名回填
        account_ids = [key for key in account_stats if key is not None]
        names: Dict[int, str] = {}
        if account_ids:
            for user in self.db.query(User).filter(User.id.in_(account_ids)).all():
                names[user.id] = user.username

        accounts = []
        for user_id, item in account_stats.items():
            accounts.append({
                "user_id": user_id,
                "username": names.get(user_id) if user_id is not None else "系统任务",
                "images": item["images"],
                "tokens": item["tokens"],
                "cost_yuan": round(item["cost_yuan"], 6),
            })
        accounts.sort(key=lambda item: item["cost_yuan"], reverse=True)

        path_details = []
        for item in sorted(path_stats.values(), key=lambda value: value["cost_yuan"], reverse=True):
            path_details.append({
                "path": item["path"],
                "label": item["label"],
                "count": item["count"],
                "tokens": item["tokens"],
                "avg_tokens": round(item["tokens"] / item["count"], 1) if item["count"] else None,
                "cost_yuan": round(item["cost_yuan"], 6),
                "cost_share": round(item["cost_yuan"] / cost, 4) if cost else None,
            })

        bucket_labels = _bucket_times(window_hours, granularity)
        daily_trend = [
            {
                "bucket": label,
                "images": daily.get(label, {}).get("images", 0),
                "cost_yuan": round(daily.get(label, {}).get("cost_yuan", 0.0), 6),
            }
            for label in bucket_labels
        ]

        succeeded = by_status.get(STATUS_SUCCEEDED, 0)
        return {
            "window_hours": window_hours,
            "images": len(rows),
            "by_status": by_status,
            "by_path": by_path,
            "success_rate": _share(succeeded, len(rows)),
            "failed_images": by_status.get(STATUS_FAILED, 0),
            "cached_reuses": cached_reuses,
            "cache_reuse_rate": _share(cached_reuses, len(rows)),
            "ocr_pages": ocr_pages,
            "vision_input_tokens": vision_in,
            "vision_output_tokens": vision_out,
            "estimated_cost_yuan": round(cost, 4),
            "avg_cost_yuan": round(cost / len(rows), 6) if rows else None,
            "avg_tokens_per_image": round((vision_in + vision_out) / len(rows), 1) if rows else None,
            "path_details": path_details,
            "accounts": accounts,
            "daily_trend": daily_trend,
            "trend_granularity": granularity,
            "unit_prices": {
                "ocr_per_page": OCR_YUAN_PER_PAGE,
                "vision_input_per_token": VISION_YUAN_PER_INPUT_TOKEN,
                "vision_output_per_token": VISION_YUAN_PER_OUTPUT_TOKEN,
            },
        }

    def snapshot(self, window_hours: int = DEFAULT_WINDOW_HOURS) -> Dict[str, Any]:
        from app.services.system.token_usage_service import TokenUsageService

        return {
            "ingest": self.ingest_stats(window_hours),
            "retrieval": self.retrieval_stats(window_hours),
            "vector": self.vector_health(),
            "image_cost": self.image_cost_stats(window_hours),
            "token_usage": TokenUsageService(self.db).summary(window_hours),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }


__all__ = [
    "PipelineMetrics",
    "STAGE_LABELS",
    "STATUS_LABELS",
    "CONCLUSION_LABELS",
    "PATH_LABELS",
    "FAILED_LIST_LIMIT",
]
