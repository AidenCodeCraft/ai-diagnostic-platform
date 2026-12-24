"""黄金集回归失败归因服务（PM-N3 工作台）。

职责：
  - 从 ``RegressionRun.failure_detail`` 幂等回填失败 case，并关联 GoldenSample /
    RetrievalTrace / ChatSession 以补齐上下文；
  - 列表 / 详情 / 人工归因（cause_code/status/assigned_to/cause_note）；
  - 对选中的失败 case 按样本同步执行选择性重跑（复现回归套件的确定性分支管道），
    落一条新的 RegressionRun 并回写 case 状态（通过→fixed，已 fixed 再失败→重开）。

选择性重跑口径：
  ``execute_sample_rerun`` 用 ``DiagnosticChatAgent(db, provider_name="mock")`` 调
  ``enrich_messages``，与 tests/regression/test_golden_generation.py::_replay /
  test_golden_retrieval.py 一致：只重放规则分析 + 真实知识检索的结论分支
  （不调用 LLM 生成答案、不落 ChatMessage）。generation 阶段比较
  expected_conclusion（answered/partially_answered 互通、refused 可用 no_kb_entry
  满足）；retrieval 阶段比较 kb_expected 的 doc_id+section 是否进入前 5 条引用。
  依赖真实 Milvus/embedding 的召回在不可用时会被记录为样本执行错误（不伪造通过）。
  这是**真实**的选择性回归重跑，不是完整 ChatService 回答生成/LLM 质量评判。
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    ChatSession,
    GoldenSample,
    RegressionFailureCase,
    RegressionRun,
    RetrievalTrace,
    User,
)
from app.services.quality.regression_evidence import (
    FAILURE_RERUN,
    REGRESSION_MODEL,
    REGRESSION_PROVIDER,
    REGRESSION_REPLAY_MODE,
    attach_sample_evidence,
    current_replay_config,
)

CAUSE_CODES: Tuple[str, ...] = (
    "sample_revision",      # 样本需修订
    "knowledge_missing",    # 知识缺失
    "retrieval_error",      # 检索错误
    "model_regression",     # 模型缺陷/回归
    "service_error",        # 临时服务错误
    "unknown",
)
CAUSE_LABELS: Dict[str, str] = {
    "sample_revision": "样本需修订",
    "knowledge_missing": "知识缺失",
    "retrieval_error": "检索错误",
    "model_regression": "模型缺陷",
    "service_error": "临时服务错误",
    "unknown": "未知/待定",
}
CASE_STATUSES: Tuple[str, ...] = ("open", "triaged", "fixed", "ignored")
STATUS_LABELS: Dict[str, str] = {
    "open": "待归因",
    "triaged": "已归因",
    "fixed": "已修复",
    "ignored": "已忽略",
}
MAX_RERUN_CASES = 200


class FailureCaseError(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == {} or value == []


def _to_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


_NEGATIVE_OR_ASK_CONCLUSIONS = {"refused", "ask_slot", "no_kb_entry"}
_ANSWER_CONCLUSIONS = {"answered", "partially_answered"}


def _conclusion_matches(expected: str, actual: Optional[str]) -> bool:
    """与回归套件一致的结论匹配口径。"""
    if actual is None:
        return False
    expected = (expected or "answered").strip() or "answered"
    if expected in _ANSWER_CONCLUSIONS:
        return actual in _ANSWER_CONCLUSIONS
    if expected == "refused":
        return actual in {"refused", "no_kb_entry"}
    return actual == expected


def _reference_matches_expected(reference: Dict[str, Any], sample: GoldenSample) -> bool:
    for entry in sample.kb_expected or []:
        if not isinstance(entry, dict) or entry.get("doc_id") is None:
            continue
        try:
            ref_id = int(reference.get("id") or 0)
            doc_id = int(entry["doc_id"])
        except (TypeError, ValueError):
            continue
        if ref_id != doc_id:
            continue
        section = str(entry.get("section") or "").strip()
        if not section:
            return True
        haystack = f"{reference.get('section') or ''} {reference.get('title') or ''}"
        if section in haystack:
            return True
    return False


def execute_sample_rerun(db: Session, sample: GoldenSample) -> Dict[str, Any]:
    """真实执行单个样本的确定性回归重放（可由测试 monkeypatch 替换）。"""
    question = (sample.question or "").strip()
    if not question:
        return {"actual_conclusion": None, "references": [], "error": "样本缺少 question"}
    try:
        from app.services.chat.diagnostic_chat_agent import DiagnosticChatAgent

        agent = DiagnosticChatAgent(db, provider_name=REGRESSION_PROVIDER)
        _messages, direct_reply = agent.enrich_messages(
            session_id=0, user_message=question, existing_messages=[],
        )
        references = [
            {"id": r.get("id"), "section": r.get("section"), "title": r.get("title")}
            for r in (getattr(agent, "references", None) or [])[:5]
        ]
        return {
            "actual_conclusion": agent.conclusion,
            "references": references,
            "direct_reply": direct_reply,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 - 单样本错误写入结果，不中断整批
        return {
            "actual_conclusion": None,
            "references": [],
            "error": f"{type(exc).__name__}: {str(exc)[:500]}",
        }
class RegressionFailureService:
    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------
    # 回填
    # ------------------------------------------------------------------

    def backfill(self, *, run_id: Optional[str] = None) -> Dict[str, int]:
        """从 RegressionRun.failure_detail 幂等补齐 case；返回 created/updated 数。"""
        run_query = self.db.query(RegressionRun).filter(RegressionRun.failure_detail.isnot(None))
        if run_id:
            run_query = run_query.filter(RegressionRun.run_id == run_id)
        runs = run_query.order_by(RegressionRun.id.asc()).all()
        if not runs:
            return {"created": 0, "updated": 0}

        run_ids = [r.run_id for r in runs]
        existing_cases = (
            self.db.query(RegressionFailureCase)
            .filter(RegressionFailureCase.run_id.in_(run_ids))
            .all()
        )
        by_key: Dict[Tuple[str, Optional[int], str], RegressionFailureCase] = {
            (c.run_id, c.sample_id, c.stage or "unknown"): c for c in existing_cases
        }

        sample_cache: Dict[int, Optional[GoldenSample]] = {}
        trace_cache: Dict[int, Optional[RetrievalTrace]] = {}
        session_cache: Dict[int, Optional[ChatSession]] = {}

        def _sample(sample_id: int) -> Optional[GoldenSample]:
            if sample_id not in sample_cache:
                sample_cache[sample_id] = (
                    self.db.query(GoldenSample).filter(GoldenSample.id == sample_id).first()
                )
            return sample_cache[sample_id]

        def _trace(trace_id: Optional[int]) -> Optional[RetrievalTrace]:
            if trace_id is None:
                return None
            if trace_id not in trace_cache:
                trace_cache[trace_id] = (
                    self.db.query(RetrievalTrace).filter(RetrievalTrace.id == trace_id).first()
                )
            return trace_cache[trace_id]

        def _session(session_id: Optional[int]) -> Optional[ChatSession]:
            if session_id is None:
                return None
            if session_id not in session_cache:
                session_cache[session_id] = (
                    self.db.query(ChatSession).filter(ChatSession.id == session_id).first()
                )
            return session_cache[session_id]

        created = 0
        updated = 0
        for run in runs:
            detail = run.failure_detail
            if not isinstance(detail, list):
                continue
            for raw in detail:
                if not isinstance(raw, dict):
                    continue
                # 仅处理「样本级」失败；纯门禁指标失败（metric/actual 无 sample）不是样本 case。
                sample_id = _to_int(raw.get("sample_id"))
                if sample_id is None:
                    continue
                stage = str(raw.get("stage") or "unknown").strip() or "unknown"
                key = (run.run_id, sample_id, stage)
                case = by_key.get(key)
                sample = _sample(sample_id)
                raw_trace_id = _to_int(raw.get("trace_id"))
                trace_id = raw_trace_id if raw_trace_id is not None else (
                    sample.trace_id if sample is not None else None
                )
                trace = _trace(trace_id)
                session = _session(trace.session_id if trace is not None else None)

                if case is None:
                    case = RegressionFailureCase(
                        run_id=run.run_id,
                        sample_id=sample_id,
                        stage=stage,
                        status="open",
                    )
                    changed = self._fill_empty_fields(case, run, raw, sample, trace, session)
                    self.db.add(case)
                    by_key[key] = case
                    created += 1
                    # changed 忽略：新行必然写入
                    _ = changed
                else:
                    changed = self._fill_empty_fields(case, run, raw, sample, trace, session)
                    if changed:
                        updated += 1

        if created or updated:
            try:
                self.db.commit()
            except IntegrityError:
                # 并发回填撞唯一约束：回滚后本次请求仍可读到对方写入的数据。
                self.db.rollback()
                return {"created": 0, "updated": 0}
        return {"created": created, "updated": updated}

    @staticmethod
    def _fill_empty_fields(
        case: RegressionFailureCase,
        run: RegressionRun,
        raw: Dict[str, Any],
        sample: Optional[GoldenSample],
        trace: Optional[RetrievalTrace],
        session: Optional[ChatSession],
    ) -> bool:
        """只填空白字段，不覆盖人工归因/已存在的上下文。"""
        changed = False

        def _fill(attr: str, value: Any) -> None:
            nonlocal changed
            if _is_empty(value):
                return
            if _is_empty(getattr(case, attr, None)):
                setattr(case, attr, value)
                changed = True

        _fill("question", raw.get("question") or (sample.question if sample else None))
        expected = raw.get("expected")
        if _is_empty(expected):
            if sample is not None and not _is_empty(sample.expected_conclusion):
                expected = sample.expected_conclusion
            elif sample is not None:
                expected = sample.expected_answer
        _fill("expected", expected)
        _fill("actual", raw.get("actual"))

        if _is_empty(case.trace_id) and sample is not None and sample.trace_id is not None:
            case.trace_id = sample.trace_id
            changed = True
        if _is_empty(case.trace_id) and raw.get("trace_id") is not None:
            case.trace_id = _to_int(raw.get("trace_id"))
            changed = True

        model = (session.model if session is not None else None) or raw.get("model")
        _fill("model", model)
        provider = raw.get("provider")
        if _is_empty(provider) and model:
            # 模型名的常见前缀即 provider：deepseek-chat / openai/gpt-4o / mock:xxx
            if re.search(r"[/:\-]", str(model)):
                provider = re.split(r"[/:\-]", str(model), maxsplit=1)[0] or None
        _fill("provider", provider)

        _fill(
            "pipeline_version",
            raw.get("pipeline_version")
            or (trace.pipeline_version if trace is not None else None)
            or (sample.pipeline_version if sample is not None else None)
            or run.pipeline_version,
        )
        _fill(
            "kb_version",
            raw.get("kb_version")
            or (trace.kb_version if trace is not None else None)
            or (sample.kb_version if sample is not None else None)
            or run.kb_version,
        )
        _fill(
            "prompt_version",
            raw.get("prompt_version")
            or (trace.prompt_version if trace is not None else None)
            or (sample.prompt_version if sample is not None else None),
        )
        hit_knowledge = raw.get("hit_knowledge")
        if _is_empty(hit_knowledge) and trace is not None:
            hit_knowledge = trace.kb_candidates
        _fill("hit_knowledge", hit_knowledge)
        return changed

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_case(case: RegressionFailureCase) -> Dict[str, Any]:
        return {
            "id": case.id,
            "run_id": case.run_id,
            "sample_id": case.sample_id,
            "stage": case.stage,
            "question": case.question,
            "expected": case.expected,
            "actual": case.actual,
            "trace_id": case.trace_id,
            "model": case.model,
            "provider": case.provider,
            "pipeline_version": case.pipeline_version,
            "kb_version": case.kb_version,
            "prompt_version": case.prompt_version,
            "hit_knowledge": case.hit_knowledge,
            "cause_code": case.cause_code,
            "cause_label": CAUSE_LABELS.get(case.cause_code or ""),
            "cause_note": case.cause_note,
            "status": case.status,
            "status_label": STATUS_LABELS.get(case.status or ""),
            "assigned_to": case.assigned_to,
            "rerun_run_id": case.rerun_run_id,
            "created_by": case.created_by,
            "updated_by": case.updated_by,
            "created_at": case.created_at,
            "updated_at": case.updated_at,
        }

    def list(
        self,
        *,
        run_id: Optional[str] = None,
        status: Optional[str] = None,
        cause_code: Optional[str] = None,
        stage: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        self.backfill(run_id=run_id)

        query = self.db.query(RegressionFailureCase)
        if run_id:
            query = query.filter(RegressionFailureCase.run_id == run_id)
        if status:
            if status not in CASE_STATUSES:
                raise FailureCaseError(f"无效的 status：{status}（可选：{', '.join(CASE_STATUSES)}）")
            query = query.filter(RegressionFailureCase.status == status)
        if cause_code:
            # 支持按 cause_code=null/untriaged 筛未归因？这里严格按枚举校验，防注入/笔误。
            if cause_code not in CAUSE_CODES:
                raise FailureCaseError(
                    f"无效的 cause_code：{cause_code}（可选：{', '.join(CAUSE_CODES)}）"
                )
            query = query.filter(RegressionFailureCase.cause_code == cause_code)
        if stage:
            query = query.filter(RegressionFailureCase.stage == stage)

        total = query.count()
        rows = (
            query.order_by(RegressionFailureCase.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return {
            "items": [self._serialize_case(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    def _get_row(self, case_id: int) -> RegressionFailureCase:
        case = (
            self.db.query(RegressionFailureCase)
            .filter(RegressionFailureCase.id == case_id)
            .first()
        )
        if case is None:
            raise FailureCaseError("失败归因记录不存在", status_code=404)
        return case

    def get(self, case_id: int) -> Dict[str, Any]:
        case = self._get_row(case_id)
        sample = None
        if case.sample_id is not None:
            sample = (
                self.db.query(GoldenSample)
                .filter(GoldenSample.id == case.sample_id)
                .first()
            )
        trace = None
        if case.trace_id is not None:
            trace = (
                self.db.query(RetrievalTrace)
                .filter(RetrievalTrace.id == case.trace_id)
                .first()
            )
        session = None
        if trace is not None and trace.session_id is not None:
            session = (
                self.db.query(ChatSession)
                .filter(ChatSession.id == trace.session_id)
                .first()
            )
        run = (
            self.db.query(RegressionRun)
            .filter(RegressionRun.run_id == case.run_id)
            .first()
        )

        data = self._serialize_case(case)
        data["sample"] = self._serialize_sample(sample) if sample is not None else None
        data["test_case"] = data["sample"]
        data["trace"] = self._serialize_trace(trace) if trace is not None else None
        data["session"] = (
            {"id": session.id, "model": session.model, "title": session.title}
            if session is not None
            else None
        )
        data["run"] = self._serialize_run(run) if run is not None else None
        data["expected_answer"] = sample.expected_answer if sample is not None else None
        data["expected_conclusion"] = (
            sample.expected_conclusion if sample is not None else None
        )
        data["actual_conclusion"] = trace.conclusion if trace is not None else None
        return data

    @staticmethod
    def _serialize_sample(sample: GoldenSample) -> Dict[str, Any]:
        return {
            "id": sample.id,
            "question": sample.question,
            "expected_answer": sample.expected_answer,
            "expected_conclusion": sample.expected_conclusion,
            "category": sample.category,
            "device_model": sample.device_model,
            "status": sample.status,
            "sample_version": sample.sample_version,
            "kb_expected": sample.kb_expected,
            "log_expected": sample.log_expected,
            "slots": sample.slots,
            "trace_id": sample.trace_id,
            "replay_snapshot_ref": sample.replay_snapshot_ref,
            "pipeline_version": sample.pipeline_version,
            "kb_version": sample.kb_version,
            "prompt_version": sample.prompt_version,
            "review_chain": sample.review_chain,
        }

    @staticmethod
    def _serialize_trace(trace: RetrievalTrace) -> Dict[str, Any]:
        return {
            "id": trace.id,
            "session_id": trace.session_id,
            "message_id": trace.message_id,
            "question": trace.question,
            "slots": trace.slots,
            "conclusion": trace.conclusion,
            "kb_candidates": trace.kb_candidates,
            "log_patterns": trace.log_patterns,
            "timings": trace.timings,
            "pipeline_version": trace.pipeline_version,
            "kb_version": trace.kb_version,
            "prompt_version": trace.prompt_version,
            "created_at": trace.created_at,
        }

    @staticmethod
    def _serialize_run(run: RegressionRun) -> Dict[str, Any]:
        return {
            "id": run.id,
            "run_id": run.run_id,
            "commit_sha": run.commit_sha,
            "triggered_by": run.triggered_by,
            "golden_version": run.golden_version,
            "pipeline_version": run.pipeline_version,
            "kb_version": run.kb_version,
            "total_samples": run.total_samples,
            "passed": run.passed,
            "failed": run.failed,
            "metrics": run.metrics,
            "status": run.status,
            "report_ref": run.report_ref,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
        }

    # ------------------------------------------------------------------
    # 归因更新
    # ------------------------------------------------------------------

    def update(self, case_id: int, payload: Any, *, operator_id: int) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise FailureCaseError("请求体必须是对象")
        case = self._get_row(case_id)
        allowed = {"cause_code", "note", "cause_note", "assigned_to", "status"}
        unknown = sorted(set(payload.keys()) - allowed)
        if unknown:
            raise FailureCaseError(f"不支持的字段：{', '.join(unknown)}")
        if not any(k in payload for k in allowed):
            raise FailureCaseError("没有可更新的字段")

        if "cause_code" in payload:
            value = payload.get("cause_code")
            if value is not None:
                if not isinstance(value, str) or value not in CAUSE_CODES:
                    raise FailureCaseError(
                        f"无效的 cause_code：{value!r}（可选：{', '.join(CAUSE_CODES)}）"
                    )
            case.cause_code = value

        if "note" in payload or "cause_note" in payload:
            value = payload["note"] if "note" in payload else payload.get("cause_note")
            if value is not None and not isinstance(value, str):
                raise FailureCaseError("note 必须是字符串")
            case.cause_note = value.strip() if isinstance(value, str) else value

        if "assigned_to" in payload:
            value = payload.get("assigned_to")
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                    raise FailureCaseError("assigned_to 必须是用户 id 整数或 null")
                user = self.db.query(User).filter(User.id == value).first()
                if user is None:
                    raise FailureCaseError(f"assigned_to 用户不存在：{value}")
            case.assigned_to = value

        if "status" in payload:
            value = payload.get("status")
            if not isinstance(value, str) or value not in CASE_STATUSES:
                raise FailureCaseError(
                    f"无效的 status：{value!r}（可选：{', '.join(CASE_STATUSES)}）"
                )
            case.status = value
        elif case.cause_code and case.status == "open":
            # 首次归因自动从 open 流转到 triaged。
            case.status = "triaged"

        case.updated_by = operator_id
        case.updated_at = _utcnow()
        self.db.commit()
        return self.get(case_id)

    # ------------------------------------------------------------------
    # 选择性失败重跑：真实同步执行 + RegressionRun / case 回写
    # ------------------------------------------------------------------

    def request_rerun(self, ids: Any, *, operator_id: int) -> Dict[str, Any]:
        if not isinstance(ids, list) or not ids:
            raise FailureCaseError("ids 必须是非空的失败归因记录 id 数组")
        clean_ids: List[int] = []
        seen = set()
        for raw in ids:
            if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
                raise FailureCaseError("ids 必须为正整数数组")
            if raw not in seen:
                seen.add(raw)
                clean_ids.append(raw)
        if len(clean_ids) > MAX_RERUN_CASES:
            raise FailureCaseError(f"单次最多选择 {MAX_RERUN_CASES} 条失败记录重跑")

        cases = (
            self.db.query(RegressionFailureCase)
            .filter(RegressionFailureCase.id.in_(clean_ids))
            .all()
        )
        by_id = {c.id: c for c in cases}
        missing = [i for i in clean_ids if i not in by_id]
        if missing:
            raise FailureCaseError(f"失败归因记录不存在：{missing}", status_code=404)
        ordered = [by_id[i] for i in clean_ids]

        now = _utcnow()
        new_run_id = f"rerun-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        requested_sample_ids: List[int] = []
        for case in ordered:
            if case.sample_id is not None and case.sample_id not in requested_sample_ids:
                requested_sample_ids.append(case.sample_id)

        from app.services.quality.regression_service import golden_version

        replay_config = current_replay_config(self.db)
        samples = {
            s.id: s
            for s in self.db.query(GoldenSample)
            .filter(GoldenSample.id.in_(requested_sample_ids))
            .all()
        } if requested_sample_ids else {}
        tested_versions = {sample_id: sample.sample_version for sample_id, sample in samples.items()}
        initial_failure_detail = [
            {
                "case_id": c.id,
                "run_id": c.run_id,
                "sample_id": c.sample_id,
                "stage": c.stage,
                "cause_code": c.cause_code,
                "question": c.question,
                "expected": c.expected,
                "actual": c.actual,
            }
            for c in ordered
        ]
        request_run = RegressionRun(
            run_id=new_run_id,
            commit_sha=None,
            triggered_by=f"failure_workbench:{operator_id}",
            golden_version=golden_version(self.db),
            pipeline_version=replay_config["pipeline_version"],
            kb_version=replay_config["kb_version"],
            total_samples=len(requested_sample_ids),
            passed=0,
            failed=0,
            metrics={
                "request_type": "failure_rerun",
                "executed": False,
                "implemented": True,
                "requested_by": operator_id,
                "requested_case_ids": clean_ids,
                "requested_sample_ids": requested_sample_ids,
                "message": "选择性重跑执行中",
            },
            status="running",
            failure_detail=initial_failure_detail,
            report_ref=None,
            started_at=now,
            finished_at=None,
        )
        self.db.add(request_run)
        self.db.flush()
        for case in ordered:
            case.rerun_run_id = new_run_id
            case.updated_by = operator_id
            case.updated_at = now
        self.db.commit()

        # --- 对选中的唯一样本真实执行一次（同一样本多个 case 复用结果） ---
        sample_results: Dict[int, Dict[str, Any]] = {}
        for sample_id in requested_sample_ids:
            sample = samples.get(sample_id)
            if sample is None:
                sample_results[sample_id] = {
                    "actual_conclusion": None, "references": [], "error": "关联样本不存在",
                }
                continue
            try:
                result = execute_sample_rerun(self.db, sample)
                if not isinstance(result, dict):
                    raise TypeError("重跑执行器返回了非字典结果")
                sample_results[sample_id] = result
            except Exception as exc:  # noqa: BLE001 - 单样本错误不中断整批
                sample_results[sample_id] = {
                    "actual_conclusion": None,
                    "references": [],
                    "error": f"{type(exc).__name__}: {str(exc)[:500]}",
                }

        # --- 按 case 判定并回写 case 状态 ---
        case_results: List[Dict[str, Any]] = []
        for case in ordered:
            error: Optional[str] = None
            sample = samples.get(case.sample_id) if case.sample_id is not None else None
            sample_result = sample_results.get(case.sample_id) if case.sample_id is not None else None
            actual: Any = None
            expected: Any = case.expected

            if sample is None:
                passed = False
                error = "失败记录未关联存在的样本，无法重跑"
            elif sample_result is None:
                passed = False
                error = "未获得样本重跑结果"
            elif sample_result.get("error"):
                passed = False
                error = str(sample_result.get("error"))[:500]
            elif case.stage == "retrieval":
                expected_kb = sample.kb_expected or []
                refs = sample_result.get("references") or []
                expected = [
                    {"doc_id": e.get("doc_id"), "section": e.get("section")}
                    for e in expected_kb if isinstance(e, dict)
                ]
                actual = [
                    {"doc_id": r.get("id"), "section": r.get("section"), "title": r.get("title")}
                    for r in refs[:5] if isinstance(r, dict)
                ]
                if not expected_kb:
                    passed = False
                    error = "样本缺少 kb_expected，无法判定 retrieval"
                else:
                    passed = any(_reference_matches_expected(r, sample) for r in refs[:5])
            else:
                expected = sample.expected_conclusion or case.expected or "answered"
                actual = sample_result.get("actual_conclusion")
                passed = _conclusion_matches(str(expected), actual)
                if actual is None:
                    error = "未得到结论分支"

            case_results.append({
                "case_id": case.id,
                "sample_id": case.sample_id,
                "stage": case.stage,
                "passed": bool(passed),
                "expected": expected,
                "actual": actual,
                "error": error,
            })
            finished_case_at = _utcnow()
            if passed:
                # ignored 是人工终态，不被重跑自动改写；其余通过即视为修复。
                if case.status != "ignored":
                    case.status = "fixed"
            elif case.status == "fixed":
                # 已修复项再次失败：自动重开，已有归因则保留 triaged。
                case.status = "triaged" if case.cause_code else "open"
            case.updated_by = operator_id
            case.updated_at = finished_case_at
            case.rerun_run_id = new_run_id

        # --- 样本级汇总 ---
        sample_out: List[Dict[str, Any]] = []
        for sample_id in requested_sample_ids:
            sr = sample_results.get(sample_id) or {}
            related = [r for r in case_results if r["sample_id"] == sample_id]
            ok = bool(related) and all(r["passed"] for r in related) and not sr.get("error")
            first_error = sr.get("error") or next((r["error"] for r in related if r.get("error")), None)
            sample_out.append({
                "sample_id": sample_id,
                "passed": ok,
                "actual_conclusion": sr.get("actual_conclusion"),
                "references": sr.get("references") or [],
                "error": first_error,
            })

        passed_samples = sum(1 for s in sample_out if s["passed"])
        failed_samples = len(sample_out) - passed_samples
        error_samples = sum(1 for s in sample_out if s.get("error"))
        run_status = (
            "passed"
            if sample_out and passed_samples == len(sample_out)
            and not any(r.get("error") for r in case_results)
            else "failed"
        )
        failed_case_detail = [
            {
                "case_id": case.id,
                "run_id": new_run_id,
                "rerun_of_run_id": case.run_id,
                "rerun_of_case_id": case.id,
                "sample_id": case.sample_id,
                "stage": case.stage,
                "cause_code": case.cause_code,
                "question": case.question,
                "expected": result["expected"],
                "actual": result["actual"],
                "error": result["error"],
            }
            for case, result in zip(ordered, case_results)
            if not result["passed"]
        ]
        finished_at = _utcnow()
        message = (
            f"选择性重跑完成：{len(sample_out)} 个样本，通过 {passed_samples}，"
            f"失败 {failed_samples}，执行错误 {error_samples}；"
            f"{len(case_results)} 条失败记录已回写。"
        )
        request_run.status = run_status
        request_run.total_samples = len(sample_out)
        request_run.passed = passed_samples
        request_run.failed = failed_samples
        request_run.failure_detail = failed_case_detail
        request_run.metrics = {
            "request_type": "failure_rerun",
            "executed": True,
            "implemented": True,
            "requested_by": operator_id,
            "requested_case_ids": clean_ids,
            "requested_sample_ids": requested_sample_ids,
            "sample_count": len(sample_out),
            "passed_samples": passed_samples,
            "failed_samples": failed_samples,
            "error_samples": error_samples,
            "case_results": case_results,
            "sample_results": sample_out,
            "replay_mode": REGRESSION_REPLAY_MODE,
            "message": message,
        }
        # Only the selected samples/cases executed above are covered.  Record
        # the harness configuration that was active when the replay started;
        # it is the mock deterministic branch, not the original answer's model.
        attach_sample_evidence(
            self.db,
            request_run,
            [
                {
                    "sample_id": sample_id,
                    "sample_version": tested_versions.get(sample_id),
                    "passed": bool(next(s["passed"] for s in sample_out if s["sample_id"] == sample_id)),
                    "error": next(s["error"] for s in sample_out if s["sample_id"] == sample_id),
                    "stages": [
                        {"stage": result["stage"], "passed": result["passed"]}
                        for result in case_results
                        if result["sample_id"] == sample_id
                    ],
                }
                for sample_id in requested_sample_ids
            ],
            scope=FAILURE_RERUN,
            tested_config=replay_config,
        )
        request_run.finished_at = finished_at
        self.db.commit()

        return {
            "implemented": True,
            "executed": True,
            "status": run_status,
            "message": message,
            "replay_mode": REGRESSION_REPLAY_MODE,
            "scope": FAILURE_RERUN,
            "tested_config": replay_config,
            "tested_provider": REGRESSION_PROVIDER,
            "tested_model": REGRESSION_MODEL,
            "original_answer_config_verified": False,
            "limitations": (
                "仅重放所选样本的确定性结论分支（规则分析 + 检索 + generation/retrieval "
                "断言），不调用 LLM 生成完整回答；依赖的真实检索不可用时记为执行错误。"
            ),
            "rerun_run_id": new_run_id,
            "regression_run_id": request_run.id,
            "total_samples": len(sample_out),
            "passed": passed_samples,
            "failed": failed_samples,
            "requested_case_ids": clean_ids,
            "requested_sample_ids": requested_sample_ids,
            "results": case_results,
            "samples": sample_out,
            "cases": [self._serialize_case(by_id[i]) for i in clean_ids],
            "run": self._serialize_run(request_run),
        }
