"""Chat session service — persistence + AI chat with diagnostic agent."""

from __future__ import annotations

import json
import logging
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.models import (
    AnswerFeedback,
    ChatSession,
    ChatMessage,
    ChatImageUpload,
    GoldenSample,
    RetrievalTrace,
    TokenUsage,
)
from app.services.chat.diagnostic_chat_agent import DiagnosticChatAgent
from app.services.chat.context_manager import ContextManager
from app.services.chat.title_generator import should_generate_title
from app.services.knowledge.provider_registry import ProviderRegistry
from app.services.providers.usage import usage_scope
from app.services.system.token_usage_service import record_usage

logger = logging.getLogger(__name__)


class ChatService:
    def __init__(self, db: Session, model: Optional[str] = None):
        self.db = db
        self.model = model
        self.context_manager = ContextManager(model=model)

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------

    def create_session(
        self, title: Optional[str] = None, user_id: Optional[int] = None,
        log_id: Optional[int] = None, model: Optional[str] = None,
    ) -> ChatSession:
        session = ChatSession(
            title=title, user_id=user_id, log_id=log_id,
            model=model or "mock",
        )
        self.db.add(session)
        self.db.commit()
        self.db.refresh(session)
        return session

    def get_session(
        self, session_id: int, user_id: Optional[int] = None,
        include_deleted: bool = False,
    ) -> ChatSession:
        """读取会话；提供 user_id 时校验归属（非本人的会话按不存在处理）。

        软删除（弃用）的会话默认按不存在处理，只有管理端需要查看时才显式
        include_deleted=True。
        """
        query = self.db.query(ChatSession).filter(ChatSession.id == session_id)
        if not include_deleted:
            query = query.filter(ChatSession.is_deleted.is_(False))
        if user_id is not None:
            query = query.filter(ChatSession.user_id == user_id)
        s = query.first()
        if not s:
            raise ValueError("session not found")
        return s

    def list_sessions(
        self, user_id: Optional[int] = None, page: int = 1, page_size: int = 20,
        include_deleted: bool = False,
    ) -> Dict[str, Any]:
        query = self.db.query(ChatSession)
        if user_id:
            query = query.filter(ChatSession.user_id == user_id)
        if not include_deleted:
            query = query.filter(ChatSession.is_deleted.is_(False))
        total = query.count()
        items = query.order_by(
            ChatSession.is_pinned.desc(), ChatSession.updated_at.desc(),
        ).offset((page - 1) * page_size).limit(page_size).all()
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def update_session(self, session_id: int, title: Optional[str] = None, context: Optional[Dict[str, Any]] = None, is_pinned: Optional[bool] = None, user_id: Optional[int] = None, model: Optional[str] = None) -> ChatSession:
        s = self.get_session(session_id, user_id)
        if title is not None:
            setattr(s, 'title', title)
        if is_pinned is not None:
            setattr(s, 'is_pinned', bool(is_pinned))
        if model is not None:
            # chat_sessions.model 是 String(50)：会话绑定只接受短模型标识；
            # 空字符串在路由层视为“未提供”，这里只校验真正要落库的值。
            if not isinstance(model, str):
                raise ValueError("模型标识必须是字符串")
            if not model.strip():
                raise ValueError("模型标识不能为空")
            normalized_model = model.strip()
            if len(normalized_model) > 50:
                raise ValueError("模型标识长度不能超过50个字符")
            setattr(s, 'model', normalized_model)
        if context is not None:
            # 必须赋新 dict：SQLAlchemy 的 JSON 列不追踪原地修改，直接 update 会丢更新
            existing = dict(s.context or {})
            existing.update(context)
            setattr(s, 'context', existing)
        self.db.commit()
        self.db.refresh(s)
        return s

    def delete_session(self, session_id: int, user_id: Optional[int] = None) -> None:
        """用户在对话界面「删除会话」：只做软删除（置为弃用），不物理删除。

        保留消息、附件与检索记录，供后台管理「日志」页回溯。
        物理删除只允许后台管理在系统参数允许时调用 hard_delete_session。
        """
        s = self.get_session(session_id, user_id)
        s.is_deleted = True
        s.deleted_at = datetime.now(timezone.utc)
        self.db.commit()

    def hard_delete_session(self, session_id: int) -> None:
        """物理删除会话及其从属数据（后台管理，受系统参数控制）。

        历史部署的外键都没有 ON DELETE 规则，必须先摘掉"外部引用"再删本会话数据，
        否则会因外键违约返回 500：
        - ``golden_samples.trace_id`` → ``retrieval_traces.id``：黄金集是评测资产，
          保留样本本身，只把指向已删轨迹的引用置空；
        - ``answer_feedbacks.session_id`` / ``message_id``：反馈行自带问题与回答
          快照，保留用于质量统计与审核追溯，同样只置空引用；
        - ``retrieval_traces.message_id`` / ``answer_feedbacks.message_id``
          → ``chat_messages.id``：先删轨迹再删消息。
        """
        s = self.get_session(session_id, include_deleted=True)

        trace_ids = [
            row[0]
            for row in self.db.query(RetrievalTrace.id)
            .filter(RetrievalTrace.session_id == session_id)
            .all()
        ]
        message_ids = [
            row[0]
            for row in self.db.query(ChatMessage.id)
            .filter(ChatMessage.session_id == session_id)
            .all()
        ]

        if trace_ids:
            # 黄金集样本保留，仅断开对即将删除的检索轨迹的引用
            self.db.query(GoldenSample).filter(
                GoldenSample.trace_id.in_(trace_ids)
            ).update({GoldenSample.trace_id: None}, synchronize_session=False)

        if message_ids:
            # 反馈记录自带 question / answer_excerpt 快照，保留用于统计与审核追溯
            self.db.query(AnswerFeedback).filter(
                AnswerFeedback.message_id.in_(message_ids)
            ).update(
                {AnswerFeedback.message_id: None}, synchronize_session=False
            )
        self.db.query(AnswerFeedback).filter(
            AnswerFeedback.session_id == session_id
        ).update({AnswerFeedback.session_id: None}, synchronize_session=False)

        self.db.query(RetrievalTrace).filter(
            RetrievalTrace.session_id == session_id,
        ).delete(synchronize_session=False)
        self.db.query(ChatMessage).filter(
            ChatMessage.session_id == session_id
        ).delete(synchronize_session=False)
        self.db.query(ChatImageUpload).filter(
            ChatImageUpload.session_id == session_id,
        ).delete(synchronize_session=False)
        self.db.query(TokenUsage).filter(
            TokenUsage.session_id == session_id
        ).delete(synchronize_session=False)
        self.db.delete(s)
        self.db.commit()

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    def add_message(
        self, session_id: int, role: str, content: str,
        sources: Optional[List[Dict[str, Any]]] = None,
        thinking: Optional[Dict[str, Any]] = None,
        user_id: Optional[int] = None,
        versions: Optional[List[Dict[str, Any]]] = None,
        active_version: Optional[int] = None,
        image_ids: Optional[List[int]] = None,
        status: str = "ok",
        error_message: Optional[str] = None,
        analysis_id: Optional[int] = None,
        log_id: Optional[int] = None,
        request_id: Optional[str] = None,
        model: Optional[str] = None,
    ) -> ChatMessage:
        session = self.get_session(session_id, user_id)  # 归属校验
        msg = ChatMessage(
            session_id=session_id, role=role, content=content,
            sources=sources, thinking=thinking,
            versions=versions, active_version=active_version,
            image_ids=image_ids or None,
            status=status or "ok", error_message=error_message,
            analysis_id=analysis_id, log_id=log_id,
            request_id=request_id,
            model=model,
        )
        self.db.add(msg)
        # 会话更新时间随消息刷新，侧栏「最近对话」按此倒序排列
        session.updated_at = datetime.now(timezone.utc)
        self.db.commit()
        self.db.refresh(msg)
        return msg

    def update_message(
        self, session_id: int, message_id: int, fields: Optional[Dict[str, Any]] = None,
        user_id: Optional[int] = None,
    ) -> ChatMessage:
        """更新消息的可编辑字段（编辑重发：content / sources / thinking / versions / active_version）。"""
        self.get_session(session_id, user_id)  # 归属校验
        msg = (
            self.db.query(ChatMessage)
            .filter(ChatMessage.id == message_id, ChatMessage.session_id == session_id)
            .first()
        )
        if not msg:
            raise ValueError("message not found")
        allowed = {
            "content", "sources", "thinking", "versions", "active_version",
            "image_ids", "status", "error_message", "analysis_id", "log_id",
            "request_id", "model",
        }
        clearable = {"error_message"}
        for key, value in (fields or {}).items():
            if key in allowed and (value is not None or key in clearable):
                setattr(msg, key, value)
        session = self.get_session(session_id, user_id)
        session.updated_at = datetime.now(timezone.utc)
        self.db.commit()
        self.db.refresh(msg)
        return msg

    def get_messages(self, session_id: int, user_id: Optional[int] = None) -> List[ChatMessage]:
        self.get_session(session_id, user_id)  # 归属校验
        return self.db.query(ChatMessage).filter(
            ChatMessage.session_id == session_id
        ).order_by(ChatMessage.created_at.asc()).all()

    # ------------------------------------------------------------------
    # AI Chat
    # ------------------------------------------------------------------

    def _resolve_log_analysis(
        self, session_id: int, log_analysis: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """Resolve log_analysis: use passed-in value, else fall back to session context."""
        if log_analysis:
            return log_analysis
        session = self.get_session(session_id)
        ctx = session.context or {}
        return ctx.get("last_analysis")

    def _check_log_slots(self, session_id: int, content: str) -> Optional[str]:
        """附日志提问的槽位闸门（P1 步骤 1）。

        缺项时返回追问文本，并把已抽到的槽位暂存到会话上下文，便于补答时合并；
        齐全时清空暂存并写入 `active_slots` 供后续时间轴/定位阶段使用。

        注意：**不允许**默认「现在」充当时间点——那会让日志定位范围发散。
        """
        from app.services.chat.slot_gate import (
            build_slot_clarification,
            extract_slots,
            merge_slots,
        )

        session = self.get_session(session_id)
        pending = (session.context or {}).get("pending_slots") or {}
        extraction = extract_slots(content, has_attachment=True)
        merged = merge_slots(pending, extraction.slots)

        required = ("city", "device", "phenomenon", "time", "attachment")
        missing = [key for key in required if not merged.get(key)]
        if missing:
            self.update_session(session_id, context={"pending_slots": merged})
            return build_slot_clarification(missing)

        self.update_session(
            session_id, context={"pending_slots": {}, "active_slots": merged},
        )
        return None

    def _check_time_window(self, session_id: int) -> Optional[Dict[str, Any]]:
        """时间点是否落在日志覆盖范围内（P1 步骤 3）。

        不在范围内时返回 {reply, options}，并把候选时段暂存到上下文，
        供下一轮「用户选时段」时续跑。
        """
        from app.services.chat.time_gate import check_time_window

        session = self.get_session(session_id)
        context = session.context or {}
        result = check_time_window(
            context.get("active_slots") or {},
            context.get("last_analysis") or {},
        )
        if result:
            self.update_session(session_id, context={
                "pending_time_choice": result.get("options"),
                "asked_time": result.get("asked"),
            })
        return result

    def _record_time_mismatch_trace(self, session_id: int, content: str) -> None:
        """时间不在日志范围的轨迹（conclusion=time_mismatch）。"""
        try:
            from app.services.quality.trace_service import (
                CONCLUSION_TIME_MISMATCH, record_trace,
            )

            record_trace(
                self.db,
                session_id=session_id,
                question=content,
                clarification=[{"slot": "time_range"}],
                conclusion=CONCLUSION_TIME_MISMATCH,
            )
        except Exception:  # noqa: BLE001
            logger.debug("[chat] record time-mismatch trace failed", exc_info=True)

    def _build_log_context(self, session_id: int) -> Optional[Dict[str, Any]]:
        """为本次提问装配日志时间窗与片段（无日志/无时间窗时返回 None）。

        日志引用优先取分析结果里的字段；分析结果通常不含存储引用，
        因此回退到会话绑定的 Log.file_path（上传时写入的 minio:// 或本地路径）。
        """
        try:
            from app.services.chat.log_context import build_log_context

            session = self.get_session(session_id)
            context = session.context or {}
            analysis = dict(context.get("last_analysis") or {})

            if not any(analysis.get(key) for key in ("reference", "file_path", "stored_path")):
                log_id = getattr(session, "log_id", None)
                if log_id:
                    from app.models import Log

                    log = self.db.query(Log).filter(Log.id == log_id).first()
                    if log and log.file_path:
                        analysis["reference"] = str(log.file_path)

            log_context = build_log_context(
                context.get("active_slots") or {}, analysis, context,
            )
            payload = log_context.to_dict() if log_context else None

            # 会话内截图（对话界面粘贴/上传）的识别文本，作为现场证据并列注入
            images = self._session_image_evidence(session_id)
            if images:
                payload = dict(payload or {})
                payload["image_evidence"] = images
            return payload
        except Exception:  # noqa: BLE001
            logger.debug("[chat] build log context failed", exc_info=True)
            return None

    def _session_image_evidence(self, session_id: int) -> List[Dict[str, Any]]:
        """最近成功的截图识别文本（失败静默返回空——证据是增强项）。"""
        try:
            from app.services.vision.image_service import ChatImageService

            return ChatImageService(self.db).texts_for_session(session_id)
        except Exception:  # noqa: BLE001
            logger.debug("[chat] load image evidence failed", exc_info=True)
            return []

    def _record_gate_trace(self, session_id: int, content: str) -> None:
        """槽位缺失追问的轨迹（结论分支 ask_slot），便于黄金集统计负样本。"""
        try:
            from app.services.quality.trace_service import CONCLUSION_ASK_SLOT, record_trace

            record_trace(
                self.db,
                session_id=session_id,
                question=content,
                clarification=[{"slot": "log_slots"}],
                conclusion=CONCLUSION_ASK_SLOT,
            )
        except Exception:  # noqa: BLE001 - 观测附产物
            logger.debug("[chat] record slot-gate trace failed", exc_info=True)

    def _build_messages(self, session_id: int) -> List[Dict[str, str]]:
        history = self.get_messages(session_id)
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": DiagnosticChatAgent.SYSTEM_BASE}
        ]
        
        # 构建完整历史消息
        history_messages = []
        for m in history:
            history_messages.append({"role": m.role, "content": m.content})
        
        # 应用上下文管理（自动摘要压缩）
        if self.context_manager.should_compress(history_messages):
            history_messages = self.context_manager.manage_context(
                history_messages,
                DiagnosticChatAgent.SYSTEM_BASE
            )
        
        messages.extend(history_messages)
        return messages

    def _auto_title(self, session_id: int, content: str = "") -> None:
        """智能生成对话标题（基于 LLM 而非简单截取）。"""
        session = self.get_session(session_id)
        messages = self.get_messages(session_id)
        
        session_title_raw: Optional[str] = session.title  # type: ignore[assignment]
        if not should_generate_title(session_title_raw, len(messages)):
            return
        
        try:
            # 构建消息历史供标题生成使用
            history_messages = []
            for m in messages:
                history_messages.append({"role": m.role, "content": m.content})
            
            # 使用同步方式生成标题
            provider_name_raw = str(session.model or "deepseek")
            title = self._generate_title_sync(
                history_messages,
                provider_name=provider_name_raw,
                session_id=session_id,
                user_id=getattr(session, "user_id", None),
            )
            
            setattr(session, 'title', title)
            self.db.commit()
        except Exception:
            # 失败回退：使用简单截取
            current_title: Optional[str] = session.title  # type: ignore[assignment]
            if not current_title or current_title == "新对话":
                title = content[:30].strip()
                if len(content) > 30:
                    title += "…"
                setattr(session, 'title', title)
                self.db.commit()

    def _generate_title_sync(
        self,
        messages: List[Dict[str, str]],
        provider_name: str,
        session_id: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> str:
        """同步版本的标题生成。"""
        from app.services.chat.title_generator import generate_title_prompt
        
        if not messages:
            return "新对话"
        
        # 至少要有一条用户消息
        user_messages = [m for m in messages if m.get("role") == "user"]
        if not user_messages:
            return "新对话"
        
        # 如果只有一条消息，直接使用前 20 字
        if len(messages) == 1:
            first_content = messages[0].get("content", "")[:20].strip()
            return first_content if first_content else "新对话"
        
        try:
            # 构建 prompt
            prompt = generate_title_prompt(messages)
            
            # 调用 LLM
            provider = self._get_provider(provider_name)
            collected: List[Dict[str, Any]] = []
            title_messages = [{"role": "user", "content": prompt}]
            with usage_scope(collected.append):
                title = provider.chat(title_messages)
            self._record_token_usage(
                collected, session_id=session_id, user_id=user_id,
                provider=provider_name, model=provider_name, scene="title",
                messages=title_messages, reply=title,
            )
            
            # 清理标题
            title = title.strip().replace('"', '').replace("'", '').replace('：', '').replace(':', '')
            
            # 限制长度
            if len(title) > 30:
                title = title[:30]
            
            # 如果生成失败，回退到简单截取
            if not title or len(title) < 3:
                first_user = user_messages[0].get("content", "")[:20].strip()
                return first_user if first_user else "新对话"
            
            return title
            
        except Exception:
            # 失败回退：使用第一条用户消息的前 20 字
            first_user = user_messages[0].get("content", "")[:20].strip()
            return first_user if first_user else "新对话"

    def _record_retrieval_trace(
        self, session_id: int, content: str, agent, direct_reply: Optional[str],
    ) -> None:
        """把本次检索轨迹落库（失败不影响对话）。"""
        try:
            from app.services.quality.trace_service import record_trace, resolve_conclusion

            clarification = getattr(agent, "clarification_questions", None)
            evidence = getattr(agent, "log_evidence", None) or {}
            # 前置闸门的裁决明细挂到 timings 里，而不是新开一列：
            # 轨迹表不为「为什么被拒答」再长一列，且这段信息只用于回溯定位。
            gate = getattr(agent, "gate_decision", None)
            record_trace(
                self.db,
                session_id=session_id,
                question=content,
                references=getattr(agent, "references", None),
                clarification=clarification,
                conclusion=resolve_conclusion(
                    direct_reply, clarification,
                    explicit=getattr(agent, "conclusion", None),
                ),
                timings={"gate": gate} if gate else None,
                log_id=getattr(agent, "log_id", None),
                log_patterns={"patterns": evidence.get("patterns") or []} if evidence else None,
                log_blocks=(evidence.get("locate") or None) if evidence else None,
            )
        except Exception:  # noqa: BLE001 - 观测附产物，绝不影响主流程
            logger.debug("[chat] record retrieval trace failed", exc_info=True)

    def send_message(
        self,
        session_id: int,
        content: str,
        model: Optional[str] = None,
        log_analysis: Optional[Dict[str, Any]] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Send a user message and get an AI reply (non-streaming, with diagnostic context)."""
        session = self.get_session(session_id, user_id)
        base_model = str(model or session.model or "mock")
        provider_name = base_model
        self.add_message(session_id, "user", content, user_id=user_id)
        messages = self._build_messages(session_id)

        # Resolve log_analysis from session context if not explicitly provided
        resolved_analysis = self._resolve_log_analysis(session_id, log_analysis)
        # Persist to session context for multi-turn inheritance
        if log_analysis:
            self.update_session(session_id, context={"last_analysis": log_analysis})

        # 附日志提问：先过槽位闸门，缺项直接追问（不检索、不调 LLM）
        if resolved_analysis:
            gate_reply = self._check_log_slots(session_id, content)
            if gate_reply:
                self.add_message(session_id, "assistant", gate_reply, user_id=user_id)
                self._record_gate_trace(session_id, content)
                return {"reply": gate_reply, "model": provider_name}

            mismatch = self._check_time_window(session_id)
            if mismatch:
                self.add_message(session_id, "assistant", mismatch["reply"], user_id=user_id)
                self._record_time_mismatch_trace(session_id, content)
                return {
                    "reply": mismatch["reply"], "model": provider_name,
                    "time_options": mismatch.get("options") or [],
                }

        route = self._resolve_experiment_route(
            session, base_model, user_id, "log_diagnosis" if resolved_analysis else "knowledge_qa",
        )
        provider_name = str(route.get("model") or base_model)
        is_routed = bool(route.get("experiment_id") or route.get("adoption_id"))
        provider_key = str(route.get("provider") or base_model) if is_routed else base_model
        explicit_provider = (
            str(route["provider"])
            if is_routed and route.get("provider")
            else None
        )

        # Enrich with diagnostic context（按会话所属项目过滤知识）
        agent = DiagnosticChatAgent(
            self.db, provider_name,
            log_context=self._build_log_context(session_id),
        )
        messages, direct_reply = agent.enrich_messages(session_id, content, messages, resolved_analysis)
        self._record_retrieval_trace(session_id, content, agent, direct_reply)

        if direct_reply is not None:
            reply = direct_reply
        else:
            collected: List[Dict[str, Any]] = []
            try:
                with usage_scope(collected.append):
                    reply = self._get_provider(provider_name, explicit_provider).chat(messages)
            except Exception as e:
                reply = f"[AI 服务暂时不可用: {e}]"
            self._record_token_usage(
                collected, session_id=session_id, user_id=user_id,
                provider=provider_key, model=provider_name, scene="chat_sync",
                messages=messages, reply=reply,
            )

        self.add_message(
            session_id, "assistant", reply, user_id=user_id, model=provider_name,
        )
        self._auto_title(session_id, content)
        return {
            "reply": reply, "model": provider_name,
            "experiment_id": route.get("experiment_id"),
            "traffic_route": route.get("reason"),
        }

    def send_message_stream(
        self,
        session_id: int,
        content: str,
        model: Optional[str] = None,
        log_analysis: Optional[Dict[str, Any]] = None,
        user_id: Optional[int] = None,
    ):
        """Stream AI reply with diagnostic context injection.

        log_analysis: if provided, persists to session context for multi-turn inheritance.
        Subsequent messages in the same session will auto-inherit via session.context.last_analysis.
        """
        session = self.get_session(session_id, user_id)
        base_model = str(model or session.model or "mock")
        provider_name = base_model
        # 用户消息由前端 saveMessage 统一持久化，后端不再重复保存
        messages = self._build_messages(session_id)

        # Resolve log_analysis: passed-in value takes priority, else fall back to session context
        resolved_analysis = self._resolve_log_analysis(session_id, log_analysis)
        # Persist to session context so subsequent messages auto-inherit
        if log_analysis:
            self.update_session(session_id, context={"last_analysis": log_analysis})

        # 附日志提问：先过槽位闸门，缺项直接追问（不检索、不调 LLM）
        if resolved_analysis:
            gate_reply = self._check_log_slots(session_id, content)
            if gate_reply:
                self._record_gate_trace(session_id, content)
                for char in gate_reply:
                    yield f"data: {json.dumps({'token': char}, ensure_ascii=False)}\n\n"
                yield f"data: {json.dumps({'done': True, 'model': provider_name})}\n\n"
                return

            mismatch = self._check_time_window(session_id)
            if mismatch:
                self._record_time_mismatch_trace(session_id, content)
                yield f"data: {json.dumps({'time_options': mismatch.get('options') or []}, ensure_ascii=False)}\n\n"
                for char in mismatch["reply"]:
                    yield f"data: {json.dumps({'token': char}, ensure_ascii=False)}\n\n"
                yield f"data: {json.dumps({'done': True, 'model': provider_name})}\n\n"
                return

        route = self._resolve_experiment_route(
            session, base_model, user_id, "log_diagnosis" if resolved_analysis else "knowledge_qa",
        )
        provider_name = str(route.get("model") or base_model)
        is_routed = bool(route.get("experiment_id") or route.get("adoption_id"))
        provider_key = str(route.get("provider") or base_model) if is_routed else base_model
        explicit_provider = (
            str(route["provider"])
            if is_routed and route.get("provider")
            else None
        )

        # Enrich with diagnostic context (knowledge search + analysis)
        try:
            agent = DiagnosticChatAgent(
                self.db, provider_name,
                log_context=self._build_log_context(session_id),
            )
            messages, direct_reply = agent.enrich_messages(session_id, content, messages, resolved_analysis)
            self._record_retrieval_trace(session_id, content, agent, direct_reply)
            if agent.references:
                yield f"data: {json.dumps({'sources': agent.references}, ensure_ascii=False)}\n\n"
            if getattr(agent, "clarification_questions", None):
                yield f"data: {json.dumps({'clarification': agent.clarification_questions}, ensure_ascii=False)}\n\n"

            # 如果 enrich_messages 已生成直接回复（如主动追问），直接流式输出，不调 LLM
            if direct_reply is not None:
                logger.debug(
                    "[send_message_stream] session_id=%s direct_reply from enrich_messages, skipping LLM",
                    session_id,
                )
                # 模拟流式输出：逐字符发送
                for char in direct_reply:
                    yield f"data: {json.dumps({'token': char}, ensure_ascii=False)}\n\n"
                try:
                    self._auto_title(session_id, content)
                except Exception as e:
                    logger.warning("[send_message_stream] session_id=%s auto_title failed: %s", session_id, e)
                yield f"data: {json.dumps({'done': True, 'model': provider_name})}\n\n"
                return
        except Exception as e:
            logger.error(
                "[send_message_stream] session_id=%s enrich_messages failed: %s\n%s",
                session_id, e, traceback.format_exc(),
            )
            yield f"data: {json.dumps({'error': f'知识检索异常: {e}'})}\n\n"
            return

        full_reply = ""
        stream_iter = None
        collected_usage: List[Dict[str, Any]] = []
        scope = usage_scope(collected_usage.append)
        scope.__enter__()
        try:
            provider = self._get_provider(provider_name, explicit_provider)
            stream_iter = provider.chat_stream(messages)
            for chunk in stream_iter:
                if isinstance(chunk, dict):
                    reasoning = chunk.get("reasoning", "")
                    if reasoning:
                        yield f"data: {json.dumps({'reasoning': reasoning}, ensure_ascii=False)}\n\n"
                    if chunk.get("truncated"):
                        yield f"data: {json.dumps({'truncated': True}, ensure_ascii=False)}\n\n"
                    continue
                full_reply += chunk
                yield f"data: {json.dumps({'token': chunk}, ensure_ascii=False)}\n\n"
        except GeneratorExit:
            # 客户端断开连接导致 generator 退出，正常流程
            logger.debug("[send_message_stream] session_id=%s GeneratorExit (client disconnected)", session_id)
            return
        except Exception as e:
            logger.error(
                "[send_message_stream] session_id=%s provider chat_stream failed: %s\n%s",
                session_id, e, traceback.format_exc(),
            )
            full_reply = f"[AI 服务暂时不可用: {e}]"
            yield f"data: {json.dumps({'token': full_reply})}\n\n"
        finally:
            scope.close()
            # 客户端停止/断开时显式关闭上游 LLM 流（含 HTTP 连接），不依赖 GC
            if stream_iter is not None:
                close = getattr(stream_iter, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:  # noqa: BLE001 - 关闭失败不影响响应
                        pass
            self._record_token_usage(
                collected_usage, session_id=session_id, user_id=user_id,
                provider=provider_key, model=provider_name, scene="chat",
                messages=messages, reply=full_reply,
            )

        try:
            self._auto_title(session_id, content)
        except Exception as e:
            logger.warning("[send_message_stream] session_id=%s auto_title failed: %s", session_id, e)

        # 注意：assistant 消息由前端 saveMessage 统一持久化（含 thinking/sources），
        # 后端不再重复保存，避免 message 重复。
        yield f"data: {json.dumps({'done': True, 'model': provider_name, 'experiment_id': route.get('experiment_id'), 'traffic_route': route.get('reason')}, ensure_ascii=False)}\n\n"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _resolve_experiment_route(
        self, session: ChatSession, base_model: str, user_id: Optional[int], scene: str,
    ) -> Dict[str, Any]:
        """按场景+用户/会话身份分桶选择灰度模型；任何解析异常均回落默认模型。"""
        fallback = {
            "model": base_model, "provider": None,
            "experiment_id": None, "variant_id": None,
            "adoption_id": None, "source": "default",
            "reason": "resolution_error",
        }
        try:
            from app.services.quality.experiment_service import resolve_routed_model

            uid = user_id if user_id is not None else getattr(session, "user_id", None)
            identity = f"user:{uid}" if uid is not None else f"session:{getattr(session, 'id', 'anonymous')}"
            return resolve_routed_model(
                self.db, scene, identity, {"model": base_model},
            )
        except Exception:  # noqa: BLE001 - 灰度解析失败不能阻断聊天
            logger.warning("[chat] resolve routed model failed; fallback to default", exc_info=True)
            return fallback

    def _record_token_usage(
        self,
        collected: List[Dict[str, Any]],
        *,
        session_id: Optional[int],
        user_id: Optional[int],
        provider: str,
        model: str,
        scene: str,
        messages: Any = None,
        reply: Any = None,
    ) -> None:
        """把一次调用的 usage 落库（provider 未上报时按字符数估算）。"""
        usage = collected[0] if collected else None
        record_usage(
            self.db,
            user_id=user_id,
            session_id=session_id,
            provider=provider,
            model=model,
            scene=scene,
            usage=usage,
            messages=messages,
            reply=reply,
        )

    # 模块级单例 ProviderRegistry（避免每次调用重新读取 system_config.json）
    _provider_registry: ProviderRegistry | None = None

    @classmethod
    def _get_provider(cls, name: str, provider: Optional[str] = None):
        """解析实际调用的 provider；实验灰度需同时尊重 provider 与 model。

        未命中灰度时保持既有模型名路由。命中后 variant 显式指定的 provider
        不能在注册表里被吞掉（canonical 名字会退回该 provider 的默认模型）。
        """
        if provider:
            from app.services.quality.experiment_service import get_provider

            return get_provider(provider, model=name)
        if cls._provider_registry is None:
            cls._provider_registry = ProviderRegistry()
        return cls._provider_registry.get_provider(name)
