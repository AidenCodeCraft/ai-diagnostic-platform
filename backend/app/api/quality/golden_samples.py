"""黄金集标注与审核 API。

权限：登录用户即可提交标注；「谁能审」由提交人角色决定（见 review_policy），
服务层已校验，路由不再重复判断角色。
"""

from __future__ import annotations

import csv
import io
import json
import random
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db_session
from app.models import GoldenSample, RetrievalTrace, User
from app.models.quality.golden_sample import SAMPLE_STATUSES
from app.services.quality import GoldenSampleError, GoldenSampleService
from app.services.quality.review_policy import next_reviewer

router = APIRouter(prefix="/quality/golden-samples", tags=["quality"])


def _snapshot_time() -> str:
    """列表快照时间：与「运行监控」的 generated_at 同源同格式（UTC ISO 串）。

    每次列表请求现取当前时刻，前端统一按本地时区渲染成 YYYY-MM-DD HH:mm:ss。
    """
    return datetime.now(timezone.utc).isoformat()


def _has_signal(value: Any) -> bool:
    """判断一个字段值是否携带真实信息（字典视为有值，除非内部全空）。"""
    if isinstance(value, dict):
        return any(_has_signal(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_has_signal(item) for item in value)
    if isinstance(value, bool):
        # `attachment: False` 是「明确没有附件」而不是「填了附件」；
        # 布尔值只有在 True 时才算信号，否则空槽位掩码一样能骗过体检条。
        return value
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None


def _creator_names(db: Session, samples) -> Dict[int, str]:
    """批量取创建人用户名（submitted_by → username），避免列表逐行查库。"""
    ids = {s.submitted_by for s in samples if s.submitted_by is not None}
    if not ids:
        return {}
    rows = db.query(User.id, User.username).filter(User.id.in_(ids)).all()
    return {row.id: row.username for row in rows}


def _serialize(sample, creator: Optional[str] = None) -> Dict[str, Any]:
    return {
        "id": sample.id,
        "question": sample.question,
        "expected_answer": sample.expected_answer,
        "slots": sample.slots,
        "kb_expected": sample.kb_expected,
        "log_expected": sample.log_expected,
        "expected_conclusion": sample.expected_conclusion,
        "category": sample.category,
        "device_model": sample.device_model,
        "status": sample.status,
        # 来源与闭环追踪：旧/种子样本为 manual + source_feedback_id=null；
        # 反馈转样本为 feedback + 原反馈 id。缺失属性时按 null 返回，避免旧对象报错。
        "source_type": getattr(sample, "source_type", None),
        "source_feedback_id": getattr(sample, "source_feedback_id", None),
        "sample_version": sample.sample_version,
        "review_chain": sample.review_chain or [],
        "review_step": sample.review_step or 0,
        "next_reviewer": next_reviewer(sample.review_chain, sample.review_step or 0),
        "submitted_by": sample.submitted_by,
        "creator": creator,
        "submitted_at": sample.submitted_at,
        "approved_by": sample.approved_by,
        "approved_at": sample.approved_at,
        "trace_id": sample.trace_id,
        "replay_snapshot_ref": sample.replay_snapshot_ref,
        "pipeline_version": sample.pipeline_version,
        "kb_version": sample.kb_version,
        "prompt_version": sample.prompt_version,
        "note": sample.note,
        "created_at": sample.created_at,
        "updated_at": sample.updated_at,
    }


def _serialize_one(db: Session, sample) -> Dict[str, Any]:
    """单条样本序列化：带上创建人用户名。"""
    creator = _creator_names(db, [sample]).get(sample.submitted_by)
    return _serialize(sample, creator)


def _serialize_many(db: Session, samples) -> list[Dict[str, Any]]:
    """列表批量序列化：一次查出创建人用户名，避免 N+1 查询。"""
    creators = _creator_names(db, samples)
    return [_serialize(s, creators.get(s.submitted_by)) for s in samples]


def _handle(exc: GoldenSampleError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("", status_code=201)
def create_sample(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    service = GoldenSampleService(db)
    try:
        sample = service.create(
            question=body.get("question", ""),
            actor_id=user.id,
            actor_role=user.role,
            actor_name=user.username,
            expected_answer=body.get("expected_answer"),
            slots=body.get("slots"),
            kb_expected=body.get("kb_expected"),
            log_expected=body.get("log_expected"),
            expected_conclusion=body.get("expected_conclusion", "answered"),
            category=body.get("category"),
            device_model=body.get("device_model"),
            note=body.get("note"),
            trace_id=body.get("trace_id"),
            submit=bool(body.get("submit", True)),
        )
    except GoldenSampleError as exc:
        raise _handle(exc) from exc
    return _serialize_one(db, sample)


@router.get("")
def list_samples(
    status: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    device_model: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None, description="按问题文本模糊匹配"),
    mine: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    result = GoldenSampleService(db).list(
        status=status, category=category, device_model=device_model,
        submitted_by=user.id if mine else None,
        keyword=keyword,
        page=page, page_size=page_size,
    )
    return {
        "items": _serialize_many(db, result["items"]),
        "total": result["total"], "page": page, "page_size": page_size,
        "snapshot_at": _snapshot_time(),
    }


@router.get("/pending")
def pending_for_me(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    keyword: Optional[str] = Query(default=None, description="按问题文本模糊匹配"),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    result = GoldenSampleService(db).pending_for(
        user.role, page=page, page_size=page_size, keyword=keyword,
    )
    return {
        "items": _serialize_many(db, result["items"]),
        "total": result["total"], "page": page, "page_size": page_size,
        "snapshot_at": _snapshot_time(),
    }


@router.post("/recheck")
def flag_documents_changed(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """知识条目上线/改版后，把依赖它的 approved 样本标记为待复核。

    由知识审核通过时自动调用；也开放给管理员手动触发（批量整改场景）。
    """
    if user.role not in ("admin", "developer"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    doc_ids = body.get("doc_ids") or []
    if not isinstance(doc_ids, list) or not doc_ids:
        raise HTTPException(status_code=400, detail="doc_ids 不能为空")
    reason = (body.get("reason") or "知识条目变更").strip()
    affected = GoldenSampleService(db).flag_documents_changed(
        doc_ids, reason=reason, actor_id=user.id, actor_role=user.role,
        actor_name=user.username,
    )
    return {"affected": affected}


@router.get("/vocabulary")
def slot_vocabulary(
    user: User = Depends(get_current_user),  # noqa: ARG001 — 仅校验登录
) -> Dict[str, Any]:
    """槽位口径（键名、中文标签、城市白名单、现象词表）。

    前端下拉与校验共用这一份，避免出现「前端一套词表、后端另一套词表」。
    """
    from app.services.quality.golden_sample_authoring import slot_vocabulary as _vocab

    return _vocab()


@router.post("/validate")
def validate_sample(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """出题前的阻断式校验：不落库，只返回 blocking / warning 清单。

    前端在提交前先调本接口；有 blocking 项即禁止提交。之所以不把同样的规则
    塞进 create() 做硬校验：存量 47 条种子样本没有标准答案，硬校验会让它们
    在下次编辑时无法保存，也会挡住 seed 脚本。
    """
    from app.services.quality.golden_sample_authoring import validate_payload

    sample_id = body.get("sample_id")
    try:
        sample_id = int(sample_id) if sample_id is not None else None
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="sample_id 必须是整数")
    return validate_payload(db, payload=body, sample_id=sample_id)


@router.post("/prefill")
def prefill_sample(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """一句自然语言问题 → 预填草稿（槽位 + 候选章节 + 推断类别）。"""
    from app.services.quality.golden_sample_authoring import prefill

    question = (body.get("question") or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question 不能为空")
    try:
        limit = int(body.get("limit") or 5)
    except (TypeError, ValueError):
        limit = 5
    return prefill(
        db,
        question=question,
        expected_answer=body.get("expected_answer"),
        has_attachment=bool(body.get("has_attachment", False)),
        limit=max(1, min(limit, 20)),
    )


@router.get("/template")
def import_template(
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """导入模板（列名、别名、Markdown 示例）。

    放在 `/{sample_id}` 之前声明，否则会被当成 sample_id 解析。
    """
    from app.services.quality.golden_sample_authoring import import_template as _tpl

    return _tpl()


@router.post("/import")
async def import_samples(
    file: UploadFile = File(...),
    commit: bool = Form(False),
    submit: bool = Form(True),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """批量导入（Markdown 表 / CSV / JSONL）。

    `commit=false`（默认）只预演：返回逐行能否导入、错在哪、以及汇总；
    `commit=true` 才真正落库。分成两步是因为导入不可逆，先看清单再写库，
    比写进去以后再清理便宜。
    """
    from app.services.quality.golden_sample_authoring import import_file

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(content) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="导入文件不得超过 8MB")

    try:
        return import_file(
            db,
            content=content,
            filename=file.filename or "",
            actor_id=user.id,
            actor_role=user.role,
            actor_name=user.username,
            commit=commit,
            submit=submit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/export")
def export_samples(
    format: str = Query(default="jsonl", description="jsonl / json / md"),
    export_format: Optional[str] = Query(
        default=None, description="兼容别名：jsonl / csv / json / markdown（优先于 format）",
    ),
    include_answer: bool = Query(default=True, description="是否带标准答案正文"),
    include_internal: bool = Query(
        default=False, description="是否带审核等内部字段（管理员导出归档用）",
    ),
    status: Optional[str] = Query(
        default=None, description="按样本状态过滤；缺省 approved（兼容旧行为），all 表示全部",
    ),
    category: Optional[str] = Query(default=None, description="按现象类别精确过滤"),
    device_model: Optional[str] = Query(default=None, description="按设备型号精确过滤"),
    source_type: Optional[str] = Query(default=None, description="按样本来源精确过滤"),
    sample_ids: Optional[str] = Query(
        default=None, description="按样本 id 过滤，逗号分隔（如 1,3,5）",
    ),
    sample_size: Optional[int] = Query(
        default=None, ge=1, le=1000,
        description="可选抽样条数（1..1000）；先按 id 升序排序，再用稳定随机种子抽样",
    ),
    seed: int = Query(default=42, description="抽样随机种子，默认 42"),
    include_trace: bool = Query(default=False, description="是否关联 RetrievalTrace 摘要"),
    include_review_chain: Optional[bool] = Query(
        default=None, description="是否带审核链（增强格式默认 true）",
    ),
    include_expected: Optional[bool] = Query(
        default=None, description="是否带期望字段（默认 true；false 时隐藏 expected_answer/conclusion）",
    ),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Response:
    """导出 approved 样本。

    为什么默认带答案：不带答案的导出只有题目，拿去只能看检索命中率；带答案
    才能人工核对「答得对不对」——这正是黄金集作为考卷的意义。
    `include_internal` 关掉时剔除审核轨迹字段，避免把内部流转信息交给外部使用方。

    必须声明在 `/{sample_id}` 之前，否则 "export" 会被当成 sample_id。
    """
    fmt = (export_format or format or "jsonl").strip().lower()
    if fmt == "md":
        fmt = "markdown"
    if fmt == "ndjson":
        fmt = "jsonl"
    if fmt not in ("jsonl", "csv", "json", "markdown"):
        raise HTTPException(
            status_code=422,
            detail=f"不支持的导出格式：{fmt!r}（可选：jsonl/csv/json/markdown）",
        )

    # 旧调用（仅 format=json，且不带任何增强参数）继续返回旧的裸列表，
    # 避免破坏既有调用方；带增强参数或使用 export_format=json 时返回带
    # exported_at/count/filters/samples 的标准导出包。
    has_enhancement = (
        export_format is not None
        or status is not None
        or category is not None
        or device_model is not None
        or source_type is not None
        or sample_ids is not None
        or sample_size is not None
        or seed != 42
        or include_trace
        or include_review_chain is not None
        or include_expected is not None
    )
    if fmt == "json" and not has_enhancement:
        rows = GoldenSampleService(db).export_approved()
        if not include_answer:
            for row in rows:
                row["expected_answer"] = None
        payload = json.dumps(rows, ensure_ascii=False, indent=2, default=str)
        return Response(
            content=payload,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="golden_samples.json"'},
        )

    rows_out, filters = _build_export_rows(
        db,
        status=status,
        category=category,
        device_model=device_model,
        source_type=source_type,
        sample_ids=sample_ids,
        sample_size=sample_size,
        seed=seed,
        include_trace=include_trace,
        include_review_chain=True if include_review_chain is None else include_review_chain,
        include_expected=True if include_expected is None else include_expected,
        include_answer=include_answer,
        # 单次行数上限只约束 enhanced/新参数导出；仅用旧参数（format /
        # include_answer / include_internal）的默认 JSONL/CSV/markdown 导出
        # 保持旧行为，不会因 >5000 行被拒绝。
        enforce_row_limit=has_enhancement,
    )

    if fmt == "json":
        envelope = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "count": len(rows_out),
            "filters": filters,
            "samples": rows_out,
        }
        payload = json.dumps(envelope, ensure_ascii=False, indent=2, default=str)
        return Response(
            content=payload,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="golden_samples.json"'},
        )
    if fmt == "markdown":
        payload = _to_markdown(rows_out, include_answer=include_answer)
        return Response(
            content=payload,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="golden_samples.md"'},
        )
    if fmt == "csv":
        payload = _to_csv(rows_out, include_trace=include_trace, include_review_chain=filters["include_review_chain"])
        return Response(
            content=payload,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="golden_samples.csv"'},
        )
    body = "\n".join(json.dumps(row, ensure_ascii=False, default=str) for row in rows_out)
    if body:
        body += "\n"
    return Response(
        content=body,
        media_type="application/x-ndjson; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="golden_samples.jsonl"'},
    )


_EXPORT_MAX_ROWS = 5000
_CSV_BASE_COLUMNS = [
    "sample_id", "sample_version", "question", "expected_answer", "expected_conclusion",
    "category", "device_model", "status", "source_type", "source_feedback_id",
    "trace_id", "pipeline_version", "kb_version", "prompt_version", "replay_snapshot_ref",
]


def _parse_export_sample_ids(raw: Optional[str]) -> Optional[list[int]]:
    if raw is None:
        return None
    parts = [part.strip() for part in raw.split(",")]
    if not parts or any(not part for part in parts):
        raise HTTPException(status_code=422, detail="sample_ids 格式非法：应为逗号分隔的正整数")
    try:
        ids = [int(part) for part in parts]
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="sample_ids 格式非法：应为逗号分隔的正整数") from exc
    if any(value <= 0 for value in ids):
        raise HTTPException(status_code=422, detail="sample_ids 格式非法：样本 id 必须为正整数")
    return list(dict.fromkeys(ids))


def _trace_to_export(row: RetrievalTrace) -> Dict[str, Any]:
    """只导出白名单内的轨迹字段，不带 session/message/log 关联等内部标识。"""
    created_at = row.created_at.isoformat() if isinstance(row.created_at, datetime) else row.created_at
    return {
        "id": row.id,
        "conclusion": row.conclusion,
        "kb_candidates": row.kb_candidates,
        "log_patterns": row.log_patterns,
        "timings": row.timings,
        "pipeline_version": row.pipeline_version,
        "kb_version": row.kb_version,
        "prompt_version": row.prompt_version,
        "created_at": created_at,
    }


def _build_export_rows(
    db: Session,
    *,
    status: Optional[str],
    category: Optional[str],
    device_model: Optional[str],
    source_type: Optional[str],
    sample_ids: Optional[str],
    sample_size: Optional[int],
    seed: int,
    include_trace: bool,
    include_review_chain: bool,
    include_expected: bool,
    include_answer: bool,
    enforce_row_limit: bool,
) -> tuple[list[Dict[str, Any]], Dict[str, Any]]:
    status_filter = status if status is not None else "approved"
    if status_filter != "all" and status_filter not in SAMPLE_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"无效的 status：{status_filter!r}（可选：all 或 {'/'.join(SAMPLE_STATUSES)}）",
        )
    ids = _parse_export_sample_ids(sample_ids)

    query = db.query(GoldenSample)
    if status_filter != "all":
        query = query.filter(GoldenSample.status == status_filter)
    if category is not None:
        query = query.filter(GoldenSample.category == category)
    if device_model is not None:
        query = query.filter(GoldenSample.device_model == device_model)
    if source_type is not None:
        query = query.filter(GoldenSample.source_type == source_type)
    if ids is not None:
        query = query.filter(GoldenSample.id.in_(ids))
    samples = query.order_by(GoldenSample.id.asc()).all()

    if sample_size is not None:
        # 先按 id 升序固化全集，再用固定种子抽样；抽样结果仍按 id 升序输出，保证可复现。
        rng = random.Random(seed)
        picked = rng.sample(samples, k=min(sample_size, len(samples)))
        picked_ids = {item.id for item in picked}
        samples = [item for item in samples if item.id in picked_ids]
    if enforce_row_limit and len(samples) > _EXPORT_MAX_ROWS:
        raise HTTPException(
            status_code=422,
            detail=f"单次导出样本数超过上限 {_EXPORT_MAX_ROWS}，请使用筛选条件或 sample_size 缩小范围",
        )

    trace_map: Dict[int, RetrievalTrace] = {}
    if include_trace:
        trace_ids = {item.trace_id for item in samples if item.trace_id is not None}
        if trace_ids:
            traces = db.query(RetrievalTrace).filter(RetrievalTrace.id.in_(trace_ids)).all()
            trace_map = {trace.id: trace for trace in traces}

    rows: list[Dict[str, Any]] = []
    for sample in samples:
        expected_answer = sample.expected_answer
        expected_conclusion = sample.expected_conclusion
        if not include_expected:
            expected_answer = None
            expected_conclusion = None
        elif not include_answer:
            expected_answer = None
        row: Dict[str, Any] = {
            "sample_id": sample.id,
            # 旧 JSON/JSONL 调用方按 id 取值；保留别名以兼容旧导出脚本。
            "id": sample.id,
            "sample_version": sample.sample_version,
            "question": sample.question,
            "expected_answer": expected_answer,
            "expected_conclusion": expected_conclusion,
            "slots": sample.slots,
            "kb_expected": sample.kb_expected,
            "log_expected": sample.log_expected,
            "category": sample.category,
            "device_model": sample.device_model,
            "status": sample.status,
            "source_type": sample.source_type,
            "source_feedback_id": sample.source_feedback_id,
            "note": sample.note,
            "trace_id": sample.trace_id,
            "pipeline_version": sample.pipeline_version,
            "kb_version": sample.kb_version,
            "prompt_version": sample.prompt_version,
            "replay_snapshot_ref": sample.replay_snapshot_ref,
        }
        if include_review_chain:
            row["review_chain"] = sample.review_chain or []
        if include_trace:
            trace = trace_map.get(sample.trace_id) if sample.trace_id is not None else None
            row["trace"] = _trace_to_export(trace) if trace is not None else None
        rows.append(row)

    filters: Dict[str, Any] = {
        "status": status_filter,
        "category": category,
        "device_model": device_model,
        "source_type": source_type,
        "sample_ids": ids,
        "sample_size": sample_size,
        "seed": seed,
        "include_trace": include_trace,
        "include_review_chain": include_review_chain,
        "include_expected": include_expected,
        "include_answer": include_answer,
    }
    return rows, filters


def _to_csv(rows: list[Dict[str, Any]], *, include_trace: bool, include_review_chain: bool) -> str:
    """增强 CSV 导出：UTF-8 BOM（兼容 Excel），review_chain/trace 以 JSON 字符串落入单元格。"""
    columns = list(_CSV_BASE_COLUMNS)
    if include_review_chain:
        columns.append("review_chain")
    if include_trace:
        columns.append("trace")
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        values: list[Any] = []
        for column in columns:
            if column == "sample_id":
                values.append(row.get("sample_id"))
            elif column == "review_chain":
                values.append(json.dumps(row.get("review_chain", []), ensure_ascii=False, default=str))
            elif column == "trace":
                trace = row.get("trace")
                values.append(json.dumps(trace, ensure_ascii=False, default=str) if trace is not None else "")
            else:
                values.append(row.get(column))
        writer.writerow(["" if value is None else value for value in values])
    return "\ufeff" + buf.getvalue()


def _to_markdown(rows: list[Dict[str, Any]], *, include_answer: bool) -> str:
    """导出成 Markdown 表 —— 人工评审时可直接贴进文档。"""
    header = "| # | 问题 | 期望结论 | 类别 |"
    sep = "|---|---|---|---|"
    if include_answer:
        header = "| # | 问题 | 标准答案 | 期望结论 | 类别 |"
        sep = "|---|---|---|---|---|"
    lines = [header, sep]
    for row in rows:
        question = str(row.get("question") or "").replace("|", "\\|").replace("\n", " ")
        answer = str(row.get("expected_answer") or "—").replace("|", "\\|").replace("\n", " ")
        conclusion = str(row.get("expected_conclusion") or "")
        category = str(row.get("category") or "—")
        if include_answer:
            lines.append(f"| {row['id']} | {question} | {answer} | {conclusion} | {category} |")
        else:
            lines.append(f"| {row['id']} | {question} | {conclusion} | {category} |")
    return "\n".join(lines) + "\n"


@router.get("/stats")
def golden_stats(
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """黄金集体检数字 —— 供管理页顶部一屏看清「还差什么」。

    这些数字直接对应检查清单里的硬性项（标准答案覆盖率、负样本覆盖、
    溯源字段填充率），页面不自己算，避免前后端口径不一致。
    """
    rows = db.query(GoldenSample).all()
    total = len(rows)

    def _filled(attr: str) -> int:
        """算「真正有值」的条数。

        `slots` 是全校举字典，回填器会写出 `{"city": null, "device": null, ...}`
        —— 字典本身非空，但每个槽位都是空值。若只判断「不是 None / 空字典」，
        体检条会显示 53/53 已填满，实际一条监督信号都没有，属于最坏的那种谎报：
        数字好看、缺口被盖住。因此字典类型额外要求至少一个槽位有值。
        """
        filled = 0
        for row in rows:
            value = getattr(row, attr, None)
            if isinstance(value, dict):
                if not any(_has_signal(item) for item in value.values()):
                    continue
            elif not _has_signal(value):
                continue
            filled += 1
        return filled

    conclusion_counts: Dict[str, int] = {}
    category_counts: Dict[str, int] = {}
    status_counts: Dict[str, int] = {}
    for row in rows:
        conclusion_counts[row.expected_conclusion or "unknown"] = (
            conclusion_counts.get(row.expected_conclusion or "unknown", 0) + 1
        )
        key = row.category or "未分类"
        category_counts[key] = category_counts.get(key, 0) + 1
        status_counts[row.status or "unknown"] = status_counts.get(row.status or "unknown", 0) + 1

    approved_rows = [row for row in rows if row.status == "approved"]

    return {
        "total": total,
        "approved": len(approved_rows),
        "by_status": status_counts,
        "by_conclusion": conclusion_counts,
        "by_category": category_counts,
        "coverage": {
            "expected_answer": _filled("expected_answer"),
            "slots": _filled("slots"),
            "device_model": _filled("device_model"),
            "trace_id": _filled("trace_id"),
            "replay_snapshot_ref": _filled("replay_snapshot_ref"),
            "pipeline_version": _filled("pipeline_version"),
            "kb_version": _filled("kb_version"),
            "prompt_version": _filled("prompt_version"),
        },
        # 正向门槛：达标数 / 要求数，前端按此画进度条并提示还差多少
        "targets": {
            "with_answer": 20,
            "time_mismatch": 10,
        },
        "missing_conclusions": [
            name for name in ("time_mismatch", "no_kb_entry", "partially_answered")
            if conclusion_counts.get(name, 0) == 0
        ],
    }


@router.get("/{sample_id}/snapshot")
def read_snapshot(
    sample_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """读回该样本固化的证据快照（日志已过期时这是唯一的证据来源）。"""
    from app.services.quality.replay_snapshot import load_snapshot

    try:
        sample = GoldenSampleService(db).get(sample_id)
    except GoldenSampleError as exc:
        raise _handle(exc) from exc

    if not sample.replay_snapshot_ref:
        raise HTTPException(status_code=404, detail="该样本还没有证据快照")
    payload = load_snapshot(sample.replay_snapshot_ref)
    if payload is None:
        raise HTTPException(status_code=404, detail="快照引用存在但内容读不到")
    return {"reference": sample.replay_snapshot_ref, "snapshot": payload}


@router.post("/{sample_id}/snapshot")
def capture_snapshot(
    sample_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """重拍证据快照（样本内容改过、或旧快照丢失时用）。"""
    from app.services.quality.replay_snapshot import capture_for_sample

    service = GoldenSampleService(db)
    try:
        sample = service.get(sample_id)
    except GoldenSampleError as exc:
        raise _handle(exc) from exc

    reference = capture_for_sample(
        db,
        sample_id=sample.id,
        question=sample.question,
        kb_expected=sample.kb_expected,
        slots=sample.slots,
        trace_id=sample.trace_id,
    )
    if not reference:
        raise HTTPException(status_code=500, detail="快照写入失败（对象存储与本地均不可用）")
    sample.replay_snapshot_ref = reference
    db.commit()
    db.refresh(sample)
    return {"reference": reference, "sample": _serialize_one(db, sample)}


@router.get("/{sample_id}")
def get_sample(
    sample_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001 — 仅校验登录
) -> Dict[str, Any]:
    try:
        return _serialize_one(db, GoldenSampleService(db).get(sample_id))
    except GoldenSampleError as exc:
        raise _handle(exc) from exc


@router.get("/{sample_id}/reviews")
def list_reviews(
    sample_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    from app.models import SampleReview

    service = GoldenSampleService(db)
    try:
        sample = service.get(sample_id)
    except GoldenSampleError as exc:
        raise _handle(exc) from exc
    rows = (
        db.query(SampleReview)
        .filter(SampleReview.sample_id == sample.id)
        .order_by(SampleReview.id.asc())
        .all()
    )
    return {
        "items": [
            {
                "id": r.id, "sample_version": r.sample_version,
                "actor_id": r.actor_id, "actor_name": r.actor_name,
                "role": r.role, "action": r.action, "reason": r.reason,
                "created_at": r.created_at,
            }
            for r in rows
        ]
    }


@router.put("/{sample_id}")
def update_sample(
    sample_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        sample = GoldenSampleService(db).update(
            sample_id,
            actor_id=user.id, actor_role=user.role, actor_name=user.username,
            **{k: v for k, v in body.items() if v is not None},
        )
    except GoldenSampleError as exc:
        raise _handle(exc) from exc
    return _serialize_one(db, sample)


@router.post("/{sample_id}/submit")
def submit_sample(
    sample_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        sample = GoldenSampleService(db).submit_sample(
            sample_id, actor_id=user.id, actor_role=user.role, actor_name=user.username,
        )
    except GoldenSampleError as exc:
        raise _handle(exc) from exc
    return _serialize_one(db, sample)


@router.post("/{sample_id}/review")
def review_sample(
    sample_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    if "approve" not in body:
        raise HTTPException(status_code=400, detail="缺少 approve 字段")
    try:
        sample = GoldenSampleService(db).review(
            sample_id,
            actor_id=user.id, actor_role=user.role, actor_name=user.username,
            approve=bool(body["approve"]), reason=body.get("reason"),
        )
    except GoldenSampleError as exc:
        raise _handle(exc) from exc
    return _serialize_one(db, sample)


@router.post("/{sample_id}/confirm")
def confirm_still_valid(
    sample_id: int,
    body: Optional[Dict[str, Any]] = None,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """复核确认：期望仍成立，样本回到 approved 继续参与回归。"""
    try:
        sample = GoldenSampleService(db).confirm_still_valid(
            sample_id,
            actor_id=user.id, actor_role=user.role, actor_name=user.username,
            reason=(body or {}).get("reason"),
        )
    except GoldenSampleError as exc:
        raise _handle(exc) from exc
    return _serialize_one(db, sample)


@router.post("/{sample_id}/supersede")
def supersede_sample(
    sample_id: int,
    body: Optional[Dict[str, Any]] = None,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        sample = GoldenSampleService(db).supersede(
            sample_id,
            actor_id=user.id, actor_role=user.role, actor_name=user.username,
            reason=(body or {}).get("reason"),
        )
    except GoldenSampleError as exc:
        raise _handle(exc) from exc
    return _serialize_one(db, sample)


@router.delete("/{sample_id}", status_code=204, response_class=Response)
def delete_sample(
    sample_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> Response:
    """物理删除样本 —— 只允许删除已失效（superseded）的样本，由服务层校验。"""
    try:
        GoldenSampleService(db).delete(sample_id, actor_role=user.role)
    except GoldenSampleError as exc:
        raise _handle(exc) from exc
    return Response(status_code=204)
