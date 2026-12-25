from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models import Analysis, ChatMessage, Log, TaskReadReceipt
from app.services.knowledge.provider_registry import (
    ModelConfigurationError,
    is_mock_model_identifier,
    resolve_user_chat_model,
)
from app.services.inference import resolve_model_target
from app.services.providers.usage import normalize_usage, usage_scope
from app.services.system.token_usage_service import record_usage

logger = get_logger(__name__)

# 轻量线程池：避免长分析阻塞 HTTP 请求；生产可替换为 Celery/RQ
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="analysis")
# 真正执行分析的是可隔离超时的守护线程；该信号量限制其总数，避免反复超时后无限增线程
ANALYSIS_MAX_CONCURRENT_TASKS = 4
_RUN_SLOTS = threading.BoundedSemaphore(ANALYSIS_MAX_CONCURRENT_TASKS)

# 单个分析任务的硬性执行上限（看门狗超时）：
# 覆盖「重新解析大日志 + 规则/检索 + LLM 重试」的最坏情况，
# 超时任务标记 failed，避免永远停留在 running / pending。
ANALYSIS_TIMEOUT_SECONDS = 480


class AnalysisTaskService:
    """Unified service for managing analysis task lifecycle.

    Merges AnalysisService + AnalysisResultService into a single,
    coherent service with proper status tracking.
    """

    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------
    # Create / Start
    # ------------------------------------------------------------------

    def create_analysis(
        self, log_id: int, model: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Analysis:
        """Create a new analysis task for a given log."""
        log = self._get_log(log_id)
        resolved_model = resolve_user_chat_model(model)
        logger.info("Creating analysis: log_id=%d model=%s", log_id, resolved_model)

        analysis = Analysis(
            log_id=log.id,
            owner_id=int(user_id) if user_id is not None else None,
            status="pending",
            model=resolved_model,
        )
        self.db.add(analysis)
        self.db.commit()
        self.db.refresh(analysis)
        return analysis

    def run_analysis(
        self, log_id: int, model: Optional[str] = None,
        user_query: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Create and execute an analysis task end-to-end.

        Flow: pending → running → completed|failed
        
        Args:
            log_id: 日志ID
            model: LLM 模型名
            user_query: 用户的问题描述，用于引导分析方向
        """
        requested_model = (
            resolve_user_chat_model(model) if model is not None and str(model).strip() else None
        )
        # Create or reuse existing analysis
        analysis = self._scoped(
            self.db.query(Analysis).filter(Analysis.log_id == log_id),
            user_id,
        ).order_by(Analysis.created_at.desc()).first()

        if analysis is None:
            analysis = self.create_analysis(log_id, requested_model, user_id=user_id)
        else:
            chosen_model = requested_model or self._resolve_stored_model(analysis.model)
            if analysis.model != chosen_model:
                setattr(analysis, "model", chosen_model)

        # Set status to running
        setattr(analysis, 'status', "running")
        self.db.commit()
        self.db.refresh(analysis)

        try:
            result = self._execute_analysis(analysis, user_query=user_query or "")
            setattr(analysis, 'status', "completed")
            self.db.commit()
            self.db.refresh(analysis)
            result["status"] = analysis.status
            return result
        except Exception as exc:
            setattr(analysis, 'status', "failed")
            setattr(analysis, 'error_message', str(exc))
            self.db.commit()
            raise

    def run_analysis_async(
        self, log_id: int, model: Optional[str] = None,
        user_query: Optional[str] = None,
        request_id: Optional[str] = None,
        session_id: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """创建分析任务并在后台线程执行，立即返回 pending 状态。

        前端通过 GET /analyses/{id} 轮询状态，完成后取 /result。
        request_id 为客户端幂等键：同一次「上传 → 分析」重试时复用，
        已存在则直接返回原任务，不会重复创建。
        """
        resolved_model = resolve_user_chat_model(model)
        binding_session = self._get_binding_session(session_id, user_id)
        if request_id:
            existing = self.db.query(Analysis).filter(
                Analysis.request_id == request_id,
                self._owner_key(user_id),
            ).first()
            if existing is not None:
                self._require_real_existing_model(existing)
                self._bind_session(
                    session_id, existing.log_id, user_id, session=binding_session,
                )
                logger.info(
                    "[analysis] idempotent hit request_id=%s analysis=%s log=%s session=%s",
                    request_id, existing.id, existing.log_id, session_id,
                )
                return {
                    "id": int(existing.id),
                    "log_id": int(existing.log_id),
                    "status": existing.status,
                    "model": existing.model or resolved_model,
                    "request_id": request_id,
                }

        log = self._get_log(log_id)
        run_token = uuid.uuid4().hex
        analysis = Analysis(
            log_id=log.id,
            owner_id=int(user_id) if user_id is not None else None,
            status="pending",
            model=resolved_model,
            request_id=request_id,
            run_token=run_token,
            user_query=user_query or "",
        )
        self.db.add(analysis)
        try:
            self.db.commit()
        except IntegrityError:
            # 并发重试：唯一键冲突时回落到已存在任务
            self.db.rollback()
            existing = self.db.query(Analysis).filter(
                Analysis.request_id == request_id,
                self._owner_key(user_id),
            ).first()
            if existing is None:
                raise
            self._require_real_existing_model(existing)
            self._bind_session(
                session_id, existing.log_id, user_id, session=binding_session,
            )
            return {
                "id": int(existing.id),
                "log_id": int(existing.log_id),
                "status": existing.status,
                "model": existing.model or resolved_model,
                "request_id": request_id,
            }
        self.db.refresh(analysis)
        self._bind_session(
            session_id, int(log.id), user_id, session=binding_session,
        )

        analysis_id = int(analysis.id)
        logger.info(
            "[analysis] created id=%s log=%s session=%s request_id=%s",
            analysis_id, log.id, session_id, request_id,
        )
        _EXECUTOR.submit(
            self._execute_async, analysis_id, user_query or "", run_token,
        )
        return {
            "id": analysis_id,
            "log_id": log_id,
            "status": "pending",
            "model": resolved_model,
            "request_id": request_id,
        }

    def _get_binding_session(
        self, session_id: Optional[int], user_id: Optional[int],
    ) -> Any:
        """会话必须存在；带用户作用域时必须归属该用户，跨用户按不存在处理。"""
        if not session_id:
            return None
        from app.models import ChatSession

        query = self.db.query(ChatSession).filter(
            ChatSession.id == int(session_id),
        )
        if user_id is not None:
            query = query.filter(ChatSession.user_id == int(user_id))
        session = query.first()
        if session is None:
            raise ValueError("session not found")
        return session

    def _bind_session(
        self, session_id: Optional[int], log_id: Optional[int],
        user_id: Optional[int] = None, session: Any = None,
    ) -> None:
        """把本次分析对应的日志绑定到会话，供刷新后恢复轮询。"""
        if not session_id or not log_id:
            return
        if session is None:
            session = self._get_binding_session(session_id, user_id)
        if session.log_id != int(log_id):
            session.log_id = int(log_id)
            self.db.commit()

    def run_batch_async(
        self, log_ids: List[int], model: Optional[str] = None,
        user_query: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """批量创建异步分析任务（逐条提交，单条失败不影响其他）。"""
        items = []
        for log_id in log_ids:
            try:
                items.append(self.run_analysis_async(
                    log_id, model=model, user_query=user_query, user_id=user_id,
                ))
            except Exception as exc:  # noqa: BLE001 - 批量任务单条失败可接受
                items.append({
                    "log_id": log_id,
                    "status": "failed",
                    "error": str(exc)[:300],
                })
        return {"items": items, "total": len(items)}

    @classmethod
    def recover_interrupted(cls, db: Session, older_than_seconds: int = 600) -> int:
        """服务重启后把中断的 pending/running 任务标记为失败（避免永久卡住）。

        older_than_seconds: 只处理更新时间早于该阈值的任务，避免误伤其他进程的活跃任务。
        """
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        cutoff = now_naive - timedelta(seconds=older_than_seconds)
        count = (
            db.query(Analysis)
            .filter(
                Analysis.status.in_(["pending", "running"]),
                Analysis.updated_at < cutoff,
            )
            .update(
                {
                    Analysis.status: "failed",
                    Analysis.error_message: "任务被中断（服务重启），请重试",
                    Analysis.run_token: None,
                },
                synchronize_session=False,
            )
        )
        if count:
            db.commit()
        return int(count or 0)

    def retry_analysis(
        self, analysis_id: int, user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """重试失败/已完成/已取消的分析任务（重新提交后台执行）。"""
        analysis = self.get_analysis(analysis_id, user_id=user_id)
        if analysis.status not in ("failed", "completed", "cancelled"):
            raise ValueError("只有失败、已完成或已取消的任务可以重试")
        resolved_model = self._resolve_stored_model(analysis.model)
        run_token = uuid.uuid4().hex
        old_status = analysis.status
        count = (
            self.db.query(Analysis)
            .filter(
                Analysis.id == int(analysis.id),
                Analysis.status == old_status,
                self._owner_key(user_id),
            )
            .update(
                {
                    Analysis.status: "pending",
                    Analysis.error_message: None,
                    Analysis.run_token: run_token,
                    Analysis.model: resolved_model,
                },
                synchronize_session=False,
            )
        )
        if count != 1:
            self.db.rollback()
            raise ValueError("任务状态已变化，无法重试")
        self.db.commit()
        query = str(analysis.user_query or "")
        _EXECUTOR.submit(
            self._execute_async, int(analysis.id), query, run_token,
        )
        return {"id": int(analysis.id), "status": "pending"}

    def cancel_analysis(
        self, analysis_id: int, user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """取消排队中/运行中的分析任务。

        仅当任务仍处于 pending/running 时通过 CAS 置为 cancelled，并清空
        run_token 与错误信息；已在执行的旧线程因令牌不匹配无法再写回进度、
        结果或状态。取消是协作式的，不会强制终止已经发出的流水线/LLM 调用。
        """
        analysis = self.get_analysis(analysis_id, user_id=user_id)
        if analysis.status not in ("pending", "running"):
            raise ValueError("只有排队中或运行中的任务可以取消")
        count = (
            self.db.query(Analysis)
            .filter(
                Analysis.id == int(analysis.id),
                Analysis.status.in_(("pending", "running")),
                self._owner_key(user_id),
            )
            .update(
                {
                    Analysis.status: "cancelled",
                    Analysis.run_token: None,
                    Analysis.error_message: "用户已取消",
                },
                synchronize_session=False,
            )
        )
        if count != 1:
            self.db.rollback()
            raise ValueError("任务状态已变化，无法取消")
        self.db.commit()
        self.db.expire_all()
        return {"id": int(analysis.id), "status": "cancelled"}

    @staticmethod
    def _execute_async(
        analysis_id: int, user_query: str, run_token: Optional[str] = None,
    ) -> None:
        """后台执行入口：有界守护线程 + 每次尝试令牌隔离。

        - 看门狗超时只标记当前尝试 failed，不等待卡住的流水线线程退出；
        - 超时、恢复或重试后旧令牌失效，旧线程的进度和结果均无法回写；
        - 同时运行的真实任务受 ANALYSIS_MAX_CONCURRENT_TASKS 限制。
        """
        from app.database import session as session_module

        acquired = False
        db = session_module.create_session()
        try:
            token = run_token
            if token is None:
                # 兼容直接调用：从 pending/running 任务认领一次新尝试
                row = db.query(Analysis).filter(Analysis.id == analysis_id).first()
                if row is None or row.status not in ("pending", "running"):
                    return
                token = uuid.uuid4().hex
                count = (
                    db.query(Analysis)
                    .filter(
                        Analysis.id == analysis_id,
                        Analysis.status.in_(["pending", "running"]),
                    )
                    .update(
                        {Analysis.run_token: token},
                        synchronize_session=False,
                    )
                )
                if count != 1:
                    db.rollback()
                    return
                db.commit()

            claim_values = {
                Analysis.status: "running",
                Analysis.error_message: None,
            }
            if user_query:
                claim_values[Analysis.user_query] = user_query
            claimed = (
                db.query(Analysis)
                .filter(
                    Analysis.id == analysis_id,
                    Analysis.run_token == token,
                    Analysis.status == "pending",
                )
                .update(claim_values, synchronize_session=False)
            )
            if claimed != 1:
                db.rollback()
                logger.info(
                    "[AnalysisAsync] skip stale attempt id=%s", analysis_id,
                )
                return
            db.commit()
            analysis = db.query(Analysis).filter(Analysis.id == analysis_id).first()
            if analysis is None:
                return

            acquired = _RUN_SLOTS.acquire(blocking=False)
            if not acquired:
                error_text = "分析任务并发已满，请稍后重试"
                db.query(Analysis).filter(
                    Analysis.id == analysis_id,
                    Analysis.run_token == token,
                    Analysis.status == "running",
                ).update(
                    {
                        Analysis.status: "failed",
                        Analysis.error_message: error_text,
                        Analysis.run_token: None,
                    },
                    synchronize_session=False,
                )
                db.commit()
                return

            def _progress(text: str) -> None:
                """仅当前尝试且仍在运行时写入阶段进度。"""
                try:
                    pdb = session_module.create_session()
                    try:
                        pdb.query(Analysis).filter(
                            Analysis.id == analysis_id,
                            Analysis.run_token == token,
                            Analysis.status == "running",
                        ).update(
                            {Analysis.summary: f"[进度] {text}"},
                            synchronize_session=False,
                        )
                        pdb.commit()
                    finally:
                        pdb.close()
                except Exception:  # noqa: BLE001 - 进度上报失败不影响分析
                    logger.debug("[AnalysisAsync] progress update failed", exc_info=True)

            done = threading.Event()

            def _worker() -> None:
                wdb = None
                try:
                    wdb = session_module.create_session()
                    wservice = AnalysisTaskService(wdb)
                    wanalysis = (
                        wdb.query(Analysis).filter(Analysis.id == analysis_id).first()
                    )
                    if (
                        wanalysis is None
                        or wanalysis.run_token != token
                        or wanalysis.status != "running"
                    ):
                        return
                    wservice._run_guard_token = token  # type: ignore[attr-defined]
                    try:
                        wservice._execute_analysis(
                            wanalysis, user_query, _progress,
                        )
                    except Exception as exc:  # noqa: BLE001 - 后台任务需记录失败
                        wdb.rollback()
                        wdb.query(Analysis).filter(
                            Analysis.id == analysis_id,
                            Analysis.run_token == token,
                            Analysis.status == "running",
                        ).update(
                            {
                                Analysis.status: "failed",
                                Analysis.error_message: str(exc)[:2000],
                                Analysis.run_token: None,
                            },
                            synchronize_session=False,
                        )
                        wdb.commit()
                        logger.warning(
                            "[analysis] failed id=%s log=%s error=%s",
                            analysis_id, wanalysis.log_id, str(exc)[:300],
                        )
                        return
                    completed = (
                        wdb.query(Analysis)
                        .filter(
                            Analysis.id == analysis_id,
                            Analysis.run_token == token,
                            Analysis.status == "running",
                        )
                        .update(
                            {Analysis.status: "completed", Analysis.run_token: None},
                            synchronize_session=False,
                        )
                    )
                    wdb.commit()
                    if completed == 1:
                        logger.info(
                            "[analysis] completed id=%s log=%s",
                            analysis_id, wanalysis.log_id,
                        )
                except Exception:  # noqa: BLE001 - 超时后的隔离线程不得影响进程
                    logger.debug(
                        "[AnalysisAsync] detached worker stopped id=%s",
                        analysis_id, exc_info=True,
                    )
                finally:
                    if wdb is not None:
                        wdb.close()
                    _RUN_SLOTS.release()
                    done.set()

            worker_thread = threading.Thread(
                target=_worker,
                name=f"analysis-run-{analysis_id}",
                daemon=True,
            )
            try:
                worker_thread.start()
            except Exception:
                _RUN_SLOTS.release()
                acquired = False
                raise
            # 超时后协调线程直接返回并释放 _EXECUTOR；真实线程仍受信号量约束
            if not done.wait(timeout=ANALYSIS_TIMEOUT_SECONDS):
                error_text = (
                    f"分析超时（超过 {ANALYSIS_TIMEOUT_SECONDS} 秒未完成），"
                    "可能是日志过大或模型响应过慢，请精简日志后重试"
                )
                timed_out = (
                    db.query(Analysis)
                    .filter(
                        Analysis.id == analysis_id,
                        Analysis.run_token == token,
                        Analysis.status == "running",
                    )
                    .update(
                        {
                            Analysis.status: "failed",
                            Analysis.error_message: error_text,
                            Analysis.run_token: None,
                        },
                        synchronize_session=False,
                    )
                )
                db.commit()
                if timed_out == 1:
                    logger.warning(
                        "[analysis] timeout id=%s log=%s", analysis_id, analysis.log_id,
                    )
        finally:
            db.close()

    def _execute_analysis(
        self, analysis: Analysis, user_query: str = "",
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """Core analysis: verify → pipeline(parse → rules → RAG → LLM) → persist.

        on_progress: 阶段进度回调 fn(text)，由 run() 透传给流水线。
        """
        run_token = getattr(self, "_run_guard_token", None)
        if run_token is not None:
            current = (
                self.db.query(Analysis.run_token, Analysis.status)
                .filter(Analysis.id == int(analysis.id))
                .first()
            )
            if current is None or current[0] != run_token or current[1] != "running":
                raise RuntimeError("分析任务已失效（超时或被重试）")
        log = self._get_log(int(analysis.log_id))  # type: ignore[arg-type]

        from app.services.diagnostics.log_storage import LogStorage
        file_path = LogStorage().materialize(str(log.file_path))
        if not file_path.exists():
            raise FileNotFoundError(f"Log file not found: {log.file_path}")

        if log.status in ("uploaded", "parsing", "parsed"):
            setattr(log, 'status', "analyzing")
            self.db.commit()

        # Run full diagnostic pipeline (Rule Engine + RAG + LLM)
        from app.services.diagnostics.diagnosis_pipeline import DiagnosisPipeline
        pipeline_model = self._resolve_stored_model(analysis.model)
        pipeline = DiagnosisPipeline(self.db, model=pipeline_model)
        analysis_usage: List[Dict[str, Any]] = []
        with usage_scope(analysis_usage.append):
            result = pipeline.run(str(file_path), user_query=user_query or "", on_stage=on_progress)

        # 只记录流水线内 provider 真实上报的 usage；pipeline 未产生真实用量
        # （例如确定性答案或 mock provider）时不估算，避免虚增与重复计费。
        # provider 内部重试（如 DeepSeek/OpenAI）可能对同一次 run 上报多次真实
        # 消耗；归一后合并成一条记录，避免丢量，也避免把同一次上报重复落行。
        merged_usage: Optional[Dict[str, Any]] = None
        for raw_usage in analysis_usage:
            normalized = normalize_usage(raw_usage)
            if normalized is None:
                continue
            if merged_usage is None:
                merged_usage = {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "prompt_tokens_details": {"cached_tokens": 0},
                }
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                merged_usage[key] += normalized[key]
            merged_usage["prompt_tokens_details"]["cached_tokens"] += normalized["cached_tokens"]
        if merged_usage is not None:
            try:
                provider_label, model_label, _ = resolve_model_target(pipeline_model)
            except Exception:  # noqa: BLE001 - usage 落库不得破坏分析结果
                provider_label, model_label = pipeline_model, pipeline_model
            record_usage(
                self.db,
                user_id=analysis.owner_id,
                session_id=None,
                provider=provider_label,
                model=model_label,
                scene="analysis",
                usage=merged_usage,
            )

        # 无证据时，若缺少关键槽位则改为「反问引导」而非直接无结论
        if result.get("support_missing"):
            try:
                from app.services.chat.clarification import ClarificationService
                questions = ClarificationService(self.db).analyze(user_query or "")
                if questions:
                    query_prefix = f"针对您的问题「{user_query.strip()[:80]}」：" if user_query and user_query.strip() else ""
                    result["needs_clarification"] = True
                    result["questions"] = [q.to_dict() for q in questions]
                    result["summary"] = f"{query_prefix}信息不足，无法唯一匹配知识库案例；请补充关键信息后重新分析。"
                    result["root_cause"] = "需要补充设备/现场/版本等关键信息后才能给出结论。"
                    result["confidence"] = 0.0
            except Exception:
                logger.debug("[_execute_analysis] clarification skipped", exc_info=True)

        # Persist
        _confidence = result.get("confidence", 0.5)
        next_steps = result.get("next_steps", [])
        values = {
            "result": json.dumps(result),
            "summary": result.get("summary", ""),
            "root_cause": result.get("root_cause", ""),
            "confidence": float(_confidence if _confidence is not None else 0.5),
            "next_steps": json.dumps(self._normalize_next_steps(next_steps)),
            "model": pipeline_model,
        }
        if run_token is not None:
            # 带令牌的 CAS 写入：即使流水线刚刚返回，已超时/被重试的旧线程也不能改结果
            written = (
                self.db.query(Analysis)
                .filter(
                    Analysis.id == int(analysis.id),
                    Analysis.run_token == run_token,
                    Analysis.status == "running",
                )
                .update(values, synchronize_session=False)
            )
            if written != 1:
                self.db.rollback()
                raise RuntimeError("分析任务已失效（超时或被重试）")
            self.db.commit()
            self.db.refresh(analysis)
        else:
            for field, value in values.items():
                setattr(analysis, field, value)
            self.db.commit()
            self.db.refresh(analysis)

        created_at_raw = analysis.created_at  # type: ignore[assignment]
        return {
            "id": analysis.id,
            "log_id": analysis.log_id,
            "status": analysis.status,
            "summary": analysis.summary,
            "root_cause": analysis.root_cause,
            "confidence": analysis.confidence,
            "next_steps": self._normalize_next_steps(analysis.next_steps),
            "model": analysis.model,
            "needs_clarification": bool(result.get("needs_clarification", False)),
            "questions": result.get("questions", []) or [],
            "created_at": created_at_raw.isoformat() if created_at_raw is not None else None,
        }

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def get_analysis(
        self, analysis_id: int, user_id: Optional[int] = None,
    ) -> Analysis:
        analysis = self._scoped(
            self.db.query(Analysis).filter(Analysis.id == analysis_id),
            user_id,
        ).first()
        if not analysis:
            raise ValueError("analysis not found")
        return analysis

    def get_analysis_by_log(
        self, log_id: int, user_id: Optional[int] = None,
    ) -> Analysis:
        analysis = self._scoped(
            self.db.query(Analysis).filter(Analysis.log_id == log_id),
            user_id,
        ).first()
        if not analysis:
            raise ValueError("analysis not found")
        return analysis

    def list_analyses(
        self,
        page: int = 1,
        page_size: int = 20,
        status: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        query = self._scoped(self.db.query(Analysis), user_id)
        if status:
            query = query.filter(Analysis.status == status)

        total = query.count()
        items = (
            query.order_by(Analysis.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )

        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    def get_result(
        self, analysis_id: int, user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Return structured analysis result, including pre-formatted Markdown."""
        analysis = self.get_analysis(analysis_id, user_id=user_id)
        confidence_pct = ((analysis.confidence or 0) * 100)
        confidence_str = f"{confidence_pct:.0f}%"
        summary = str(analysis.summary or "")
        root_cause = str(analysis.root_cause or "")
        next_steps = self._normalize_next_steps(analysis.next_steps)

        # 解析原始结果 JSON（含证据 / 定位 / 无支撑标记）
        raw_result: Dict[str, Any] = {}
        if analysis.result:
            try:
                parsed = json.loads(str(analysis.result))
                if isinstance(parsed, dict):
                    raw_result = parsed
            except (json.JSONDecodeError, TypeError):
                raw_result = {}
        detections = raw_result.get("detections", []) or []
        evidence = raw_result.get("evidence", []) or []
        support_missing = bool(raw_result.get("support_missing", False))
        log_facts = raw_result.get("log_facts", []) or []
        needs_clarification = bool(raw_result.get("needs_clarification", False))
        questions = raw_result.get("questions", []) or []
        answer_markdown = str(raw_result.get("answer_markdown") or "").strip()
        sources = raw_result.get("sources", []) or []

        # Pre-compute the Markdown representation on backend
        if answer_markdown:
            # 知识优先模式自带简洁模板（问题解答 / 关键要点 / 结论 / 参考来源）
            diagnosis_markdown = answer_markdown
        elif needs_clarification and questions:
            clarify_lines: List[str] = ["## 需要补充信息", summary or "信息不足，请补充关键信息。", ""]
            for q in questions:
                options = "、".join(q.get("options") or [])
                hint = f"（{q.get('hint')}）" if q.get("hint") else ""
                clarify_lines.append(f"- **{q.get('label', '')}**{hint}：{options or '请补充'}")
            clarify_lines.append("")
            clarify_lines.append("补充以上信息后，请重新上传日志或补充说明以便继续分析。")
            diagnosis_markdown = "\n".join(clarify_lines)
        elif summary or root_cause:
            markdown_lines: List[str] = [
                "## 诊断结果",
                "",
                "### 诊断摘要",
                summary or "分析完成",
                "",
                "### 根因分析",
                root_cause or "根因待确认",
                "",
                f"诊断置信度：**{confidence_str}**",
                "",
            ]
            if support_missing:
                markdown_lines.append("> 知识库中暂无支撑，本结果未输出推测性诊断结论。")
                markdown_lines.append("")
            if evidence:
                markdown_lines.append("### 知识库证据")
                for d in evidence:
                    title = d.get("title", "")
                    parts = []
                    for m in (d.get("matched_lines") or [])[:10]:
                        sec = m.get("section")
                        parts.append(
                            f"《{title} · {sec} · L{m.get('line_no')}》" if sec
                            else f"《{title} · L{m.get('line_no')}》"
                        )
                    matched = "、".join(parts)
                    verdict_cn = {"hit": "命中", "partial": "部分命中", "miss": "未命中"}.get(
                        d.get("verdict"), ""
                    )
                    markdown_lines.append(f"- 判定：{verdict_cn}；证据：{matched or '无'}")
                markdown_lines.append("")
            if log_facts:
                markdown_lines.append("### 日志事实")
                markdown_lines.extend(str(f) for f in log_facts)
                markdown_lines.append("")
            markdown_lines.append("### 建议措施")
            for i, s in enumerate(next_steps):
                markdown_lines.append(f"{i + 1}. {s}")
            diagnosis_markdown = "\n".join(markdown_lines)
        else:
            diagnosis_markdown = ""

        created_at_raw = analysis.created_at  # type: ignore[assignment]
        updated_at_raw = analysis.updated_at  # type: ignore[assignment]
        return {
            "id": analysis.id,
            "log_id": analysis.log_id,
            "status": analysis.status,
            "summary": summary,
            "root_cause": root_cause,
            "confidence": analysis.confidence or 0.0,
            "next_steps": next_steps,
            "diagnosis_markdown": diagnosis_markdown,
            "detections": detections,
            "evidence": evidence,
            "sources": sources,
            "support_missing": support_missing,
            "log_facts": log_facts,
            "needs_clarification": needs_clarification,
            "questions": questions,
            "model": analysis.model or "",
            "error_message": analysis.error_message,
            "created_at": created_at_raw.isoformat() if created_at_raw is not None else None,
            "updated_at": updated_at_raw.isoformat() if updated_at_raw is not None else None,
        }

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------

    def delete_analysis(
        self, analysis_id: int, user_id: Optional[int] = None,
    ) -> None:
        analysis = self.get_analysis(analysis_id, user_id=user_id)
        try:
            # chat_messages.analysis_id / task_read_receipts.analysis_id 是逻辑引用
            # （模型与数据库均无 FK）：保留消息与会话，在同一事务里先清空引用，
            # 再删除 Analysis，最后统一提交，避免 PostgreSQL 下残留悬空引用。
            self.db.query(ChatMessage).filter(
                ChatMessage.analysis_id == analysis_id,
            ).update({ChatMessage.analysis_id: None}, synchronize_session=False)
            self.db.query(TaskReadReceipt).filter(
                TaskReadReceipt.analysis_id == analysis_id,
            ).delete(synchronize_session=False)
            self.db.delete(analysis)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_stored_model(stored_model: Optional[str]) -> str:
        """历史 Mock/空值任务在非测试运行时迁移到真实默认模型。"""
        if is_mock_model_identifier(stored_model):
            return resolve_user_chat_model(None)
        return resolve_user_chat_model(stored_model)

    @staticmethod
    def _require_real_existing_model(analysis: Analysis) -> None:
        """幂等命中历史 Mock 任务时拒绝冒充已有真实分析结果。"""
        if not is_mock_model_identifier(analysis.model):
            return
        try:
            resolve_user_chat_model(analysis.model)
        except ModelConfigurationError as exc:
            raise ModelConfigurationError(
                "该任务使用已下线的 Mock 演示模型，请重新发起分析。"
            ) from exc

    @staticmethod
    def _owner_key(user_id: Optional[int]) -> Any:
        if user_id is None:
            return Analysis.owner_id.is_(None)
        return Analysis.owner_id == int(user_id)

    @classmethod
    def _scoped(cls, query: Any, user_id: Optional[int]) -> Any:
        return query.filter(cls._owner_key(user_id))

    def _get_log(self, log_id: int) -> Log:
        log = self.db.query(Log).filter(Log.id == log_id).first()
        if not log:
            raise ValueError("log not found")
        return log

    @staticmethod
    def _normalize_payload(payload: Any) -> Dict[str, Any]:
        if isinstance(payload, dict):
            return payload
        if isinstance(payload, str):
            stripped = payload.strip()
            if not stripped:
                return {}
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                return {"summary": stripped}
        return {"summary": str(payload)}

    @staticmethod
    def _normalize_next_steps(value: Any) -> List[str]:
        if isinstance(value, list):
            return [str(item) for item in value]
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    return [str(item) for item in parsed]
            except json.JSONDecodeError:
                pass
            return [stripped]
        return []
