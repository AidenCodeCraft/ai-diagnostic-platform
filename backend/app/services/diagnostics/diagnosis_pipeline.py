"""Diagnosis Pipeline — 标准化诊断流水线 + RAG 边界约束。

完整链路：
  Stage 1: 日志解析 → 结构化事件
  Stage 2: 日志裁剪 → 基于错误事件精准提取关键片段
  Stage 3: 规则引擎 → 确定性模式匹配
  Stage 4: RAG 知识检索 → 私域知识库强制检索
  Stage 5: 构建精确 Prompt → 用户问题 + 裁剪日志 + 规则 + 知识（标记来源）
  Stage 6: Agent 综合分析 → LLM 合成诊断报告（严格来源标注）

RAG 约束：
  - 知识库内容标记为「唯一外部参考」，LLM 不得引用知识库外的信息
  - 日志分析 + 规则引擎结果标记为「本地分析」，LLM 可基于此推理
"""

from __future__ import annotations

import json
import os
import re as _re_module
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging_config import get_logger
from app.services.knowledge.knowledge_service import KnowledgeService
from app.services.knowledge.profile_service import KnowledgeProfileService
from app.services.knowledge.document_meta_service import KnowledgeSectionService
from app.services.infrastructure.llm_service import LLMService
from app.services.diagnostics.parser_service import LogParserService
from app.services.diagnostics.knowledge_log_locator import KnowledgeLogLocator
from app.services.diagnostics.keyword_context_locator import KeywordContextLocator
from app.services.system.rule_engine import RuleEngine

logger = get_logger(__name__)

# 错误行附近的上下文行数（前后各取多少行）
ERROR_CONTEXT_LINES = 8
# 裁剪后的日志最大字符数（防止 token 超限）
MAX_TRIMMED_LOG_CHARS = 4000
# 原始日志读取上限（用于回退）
MAX_RAW_LOG_BYTES = 20000


class DiagnosisPipeline:
    """标准化诊断流水线。

    Stage 1 → 日志裁剪：提取错误行及其上下文，禁止将完整原始日志直接喂给 AI
    Stage 2 → 规则引擎：确定性规则匹配已知错误模式
    Stage 3 → RAG 检索：基于用户问题 + 规则命中搜索知识库
    Stage 4 → AI 综合分析：LLM 综合前三阶段信息生成诊断报告
    """

    DIAGNOSIS_PROMPT = (
        "你是一名资深的嵌入式系统与设备诊断工程师。"
        "请严格依据知识库证据与日志证据给出可追溯的诊断结论。\n\n"
        "## 数据来源与约束（最高优先级）\n"
        "1. 【知识库证据】是唯一结论来源：任何结论必须引用某条知识库条目"
        "及其在日志中命中的行号（如 L12）。\n"
        "2. 【日志证据】用于确认/补充事实；日志与知识库冲突时以日志为准并标注冲突。\n"
        "3. 若【知识库证据】显示未命中或不存在，必须明确说明无法给出诊断结论，"
        "禁止推测、禁止编造。\n"
        "4. 输出必须使用中文，且为合法的 JSON 格式（不要用 markdown 代码块包裹）。\n"
        "5. 置信度要考虑知识库剧本的置信度、命中行数量与错误事件严重性。\n\n"
        "## 输入信息\n\n"
    )

    def __init__(self, db: Session, model: Optional[str] = None):
        self.db = db
        self.model = model
        self.parser = LogParserService()
        self.rule_engine = RuleEngine()
        self.knowledge = KnowledgeService(db)
        self.profile_service = KnowledgeProfileService(db)
        self.section_service = KnowledgeSectionService(db)
        self.locator = KnowledgeLogLocator()

    # ==================================================================
    # Public API
    # ==================================================================

    def run(
        self,
        file_path: str,
        user_query: str = "",
        on_stage: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """执行标准化诊断流水线。

        Args:
            on_stage: 阶段进度回调 fn(text)，供上层实时展示 Agent 处理进度。

        Returns:
            dict: summary, root_cause, confidence, next_steps,
                  rule_hits, knowledge_hits, event_count, error_count,
                  trimmed_log (裁剪后的日志), pipeline_stages (阶段信息)
        """
        filename = Path(file_path).name
        logger.info(
            "[Pipeline] Stage 0 — 开始: file=%s query=%s",
            filename, user_query[:80] if user_query else "(无)",
        )

        def notify(text: str) -> None:
            try:
                if on_stage is not None:
                    on_stage(text)
            except Exception:  # noqa: BLE001 - 进度回调失败不影响分析
                logger.debug("[Pipeline] on_stage callback failed", exc_info=True)

        # ═══════════════════════════════════════════════════════════
        # 知识优先路径：问题 → 知识库关键字 → 日志上下文片段
        # 大日志（~100MB）不应先做全量解析；只有定位不到关键字时才回退。
        # ═══════════════════════════════════════════════════════════
        knowledge_first = self._knowledge_first(file_path, user_query, notify)
        if knowledge_first is not None:
            return knowledge_first

        # 大日志没有命中知识库关键字时也不做全量解析：解析百兆日志既慢又容易拖垮
        # 分析线程，改为返回可操作的提示。
        try:
            size_bytes = os.path.getsize(file_path)
        except OSError:
            size_bytes = 0
        large_mb = int(getattr(settings, "LARGE_LOG_MB", 32) or 0)
        if large_mb and size_bytes > large_mb * 1024 * 1024:
            logger.info(
                "[Pipeline] 大日志跳过全量解析: file=%s size=%d (>%dMB)",
                filename, size_bytes, large_mb,
            )
            notify("日志较大，仅按知识库关键字定位，不做全量解析")
            return self._large_log_result(user_query, size_bytes, large_mb)

        # ═══════════════════════════════════════════════════════════
        # Stage 1: 日志解析 → 结构化事件
        # ═══════════════════════════════════════════════════════════
        logger.info("[Pipeline] Stage 1 — 日志解析")
        notify("① 解析日志并提取结构化事件…")
        raw_events = self.parser.parse_structured(file_path)
        events = [e.to_dict() for e in raw_events]
        error_events = [e for e in events if e.get("is_error")]
        logger.info(
            "[Pipeline] Stage 1 完成: 总事件=%d 错误事件=%d",
            len(events), len(error_events),
        )

        # ═══════════════════════════════════════════════════════════
        # Stage 2: 日志智能裁剪 — 提取关键错误片段
        # ═══════════════════════════════════════════════════════════
        logger.info("[Pipeline] Stage 2 — 日志裁剪")
        notify("② 提取关键错误片段…")
        trimmed_log = self._trim_log(file_path, error_events, user_query)
        logger.info(
            "[Pipeline] Stage 2 完成: 裁剪后 %d 字符 (原始上限 %d 字节)",
            len(trimmed_log), MAX_RAW_LOG_BYTES,
        )

        # ═══════════════════════════════════════════════════════════
        # Stage 3: 规则引擎 — 确定性模式匹配
        # ═══════════════════════════════════════════════════════════
        logger.info("[Pipeline] Stage 3 — 规则引擎")
        notify("③ 规则引擎匹配已知错误模式…")
        rule_suggestions = self.rule_engine.generate_suggestions(raw_events)
        rule_summary = self._format_rule_results(rule_suggestions)
        logger.info("[Pipeline] Stage 3 完成: %d 条规则命中", len(rule_suggestions))

        # ═══════════════════════════════════════════════════════════
        # Stage 4: RAG 知识检索 — 向量搜索 + 关键词回退
        # ═══════════════════════════════════════════════════════════
        logger.info("[Pipeline] Stage 4 — RAG 知识检索")
        notify("④ 知识库检索相关案例…")
        knowledge_results = self._search_knowledge(user_query, rule_suggestions, events)
        knowledge_summary = self._format_knowledge_results(knowledge_results)
        logger.info("[Pipeline] Stage 4 完成: %d 条知识命中", len(knowledge_results))

        # ═══════════════════════════════════════════════════════════
        # Stage 4.5: 知识驱动日志定位 — 用剧本在日志中定位证据
        # ═══════════════════════════════════════════════════════════
        logger.info("[Pipeline] Stage 4.5 — 知识驱动日志定位")
        notify("⑤ 用知识库剧本校验日志证据…")
        detections = self._locate_by_knowledge(knowledge_results, file_path, user_query)
        self._annotate_detection_sections(detections)
        evidence = [d.to_dict() for d in detections if d.verdict in ("hit", "partial")]
        logger.info(
            "[Pipeline] Stage 4.5 完成: detections=%d evidence=%d",
            len(detections), len(evidence),
        )

        # 强约束：无知识库证据 → 不产出结论（不调 LLM 自由发挥）
        if not evidence:
            logger.info("[Pipeline] 知识库无支撑 — 返回无结论结果")
            return self._no_support_result(
                events, error_events, detections, knowledge_results, rule_suggestions,
                user_query=user_query,
            )

        # ═══════════════════════════════════════════════════════════
        # Stage 5: 构建精确 Prompt（含知识库证据）
        # ═══════════════════════════════════════════════════════════
        prompt = self._build_prompt(
            events=events,
            error_events=error_events,
            rule_summary=rule_summary,
            knowledge_summary=knowledge_summary,
            trimmed_log=trimmed_log,
            user_query=user_query,
            detections=detections,
        )

        # ═══════════════════════════════════════════════════════════
        # Stage 6: Agent 综合分析 — LLM 合成诊断报告
        # ═══════════════════════════════════════════════════════════
        logger.info("[Pipeline] Stage 5 — Agent 综合分析 (模型: %s)", self.model)
        notify("⑥ AI 综合分析生成诊断结论…")
        try:
            llm_result = LLMService(model=self.model).generate_summary(
                log_content=prompt, events=events, prompt_built=True,
            )
            logger.info(
                "[Pipeline] Stage 5 完成: confidence=%.2f",
                llm_result.get("confidence", 0),
            )
        except Exception as exc:
            logger.warning(
                "[Pipeline] LLM 失败 — 返回无结论结果: %s", exc,
            )
            return self._llm_failure_result(
                events, error_events, detections, knowledge_results,
                user_query=user_query,
            )

        # ═══════════════════════════════════════════════════════════
        # Stage 7: 结果规范化
        # ═══════════════════════════════════════════════════════════
        payload = self._normalize(llm_result)
        return {
            "summary": payload.get("summary", "分析完成") or "分析完成",
            "root_cause": payload.get("root_cause", "证据不足，无法确认") or "证据不足，无法确认",
            "confidence": float(payload.get("confidence", 0.5) or 0.5),
            "next_steps": self._normalize_list(payload.get("next_steps", [])),
            "rule_hits": len(rule_suggestions),
            "knowledge_hits": len(knowledge_results),
            "event_count": len(events),
            "error_count": len(error_events),
            "trimmed_log": trimmed_log,
            "detections": [d.to_dict() for d in detections],
            "evidence": evidence,
            "support_missing": False,
            "pipeline_stages": {
                "parsed_events": len(events),
                "error_events": len(error_events),
                "rule_hits": len(rule_suggestions),
                "knowledge_hits": len(knowledge_results),
                "detections": len(detections),
                "evidence": len(evidence),
            },
        }

    # ==================================================================
    # 知识优先：知识库 → 关键字 → 日志上下文（大日志不先全量解析）
    # ==================================================================

    _KNOWLEDGE_STOPWORDS = {
        "日志", "设备", "平台", "分析", "问题", "错误", "版本", "关键字",
        "搜索", "查看", "说明", "示例", "其中", "进行", "出现", "the",
        "and", "for", "log", "error", "info", "warn",
    }
    _VERSION_NUMBER_RE = _re_module.compile(
        r"\b(\d+(?:\.\d+){2,3})(?:[._-][A-Za-z0-9]+)*\b"
    )

    def _knowledge_first(
        self, file_path: str, user_query: str, notify,
    ) -> Optional[Dict[str, Any]]:
        query = (user_query or "").strip()
        if len(query) < 2:
            return None
        try:
            items = self.knowledge.search(query, page_size=5).get("items", [])
        except Exception as exc:  # noqa: BLE001 - 检索失败时回退旧流程
            logger.warning("[Pipeline] 知识检索失败，回退全量流程: %s", exc)
            return None
        if not items:
            logger.info("[Pipeline] 知识库无命中，回退全量流程")
            return None

        profile_items = []
        for item in items:
            profile = None
            doc_id = item.get("id")
            if doc_id is not None:
                try:
                    profile = self.profile_service.get(int(doc_id))
                except Exception:  # noqa: BLE001
                    profile = None
            profile_items.append((item, profile))

        keywords = self._collect_keywords(profile_items)
        if not keywords:
            logger.info("[Pipeline] 知识库未给出可定位关键字，回退全量流程")
            return None

        notify("① 已检索知识库，按关键字定位日志上下文…")
        if self._VERSION_QUERY_RE.search(query):
            # 版本号一般出现在上传响应/启动段，先只扫文件开头，避免大日志全文扫描；
            # 找不到再退回全文件关键字定位。
            head = KeywordContextLocator().locate(
                file_path,
                ["master_start", "pri:", "版本号", "firmware", "version"],
                before=True,
                limit_bytes=8 * 1024 * 1024,
            )
            if head.hit_count:
                version_result = self._answer_version_directly(items, head, [])
                if version_result is not None:
                    notify("② 已从日志开头读取程序版本号")
                    return version_result

        located = KeywordContextLocator().locate(file_path, keywords)
        if not located.hit_count:
            logger.info("[Pipeline] 日志未命中知识库关键字，回退全量流程")
            return None

        notify("② 已定位日志片段，结合知识库判断现象…")
        detections = self._build_evidence_detections(profile_items, located)

        if self._VERSION_QUERY_RE.search(query):
            version_result = self._answer_version_directly(items, located, detections)
            if version_result is not None:
                notify("③ 已从日志中读取程序版本号")
                return version_result

        return self._answer_with_evidence(query, items, located, detections)

    def _collect_keywords(self, profile_items: list) -> List[str]:
        """从知识库命中项与诊断剧本中收集可定位日志的关键字。"""
        raw: List[str] = []
        for item, profile in profile_items:
            if profile is not None:
                for keyword in profile.log_keywords or []:
                    raw.append(str(keyword))
            text = " ".join(
                str(item.get(key) or "") for key in ("title", "section", "snippet")
            )
            raw.extend(_re_module.findall(r"`([^`]{2,60})`", text))
            raw.extend(_re_module.findall(r"[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+", text))

        cleaned: List[str] = []
        for keyword in raw:
            token = keyword.strip().strip("`").lower()
            if len(token) < 3 or token in self._KNOWLEDGE_STOPWORDS:
                continue
            if any(ch in token for ch in "[](){}|*+?\\^$"):
                continue
            if token not in cleaned:
                cleaned.append(token)
            if len(cleaned) >= 30:
                break
        return cleaned

    def _build_evidence_detections(
        self, profile_items: list, located,
    ) -> List[Dict[str, Any]]:
        detections: List[Dict[str, Any]] = []
        for item, profile in profile_items:
            keys = {
                str(keyword).lower()
                for keyword in (getattr(profile, "log_keywords", None) or [])
            }
            matched: List[Dict[str, Any]] = []
            for snippet in (located.snippets if keys else []):
                lowered = snippet.lower()
                if not any(key in lowered for key in keys):
                    continue
                match = _re_module.match(r"\[行(\d+)\]", snippet)
                matched.append({
                    "line_no": int(match.group(1)) if match else 0,
                    "text": snippet[:240],
                    "via": "keyword",
                    "section": str(item.get("section") or ""),
                })
                if len(matched) >= 10:
                    break
            detections.append({
                "doc_id": int(item.get("id") or 0),
                "title": str(item.get("title") or ""),
                "supported": bool(matched),
                "verdict": "hit" if matched else "miss",
                "matched_lines": matched,
                "keyword_hits": len(matched),
                "pattern_hits": 0,
                "expected": str(getattr(profile, "expected", "") or ""),
                "root_cause": str(getattr(profile, "root_cause", "") or ""),
                "solution": str(getattr(profile, "solution", "") or ""),
                "confidence": float(getattr(profile, "confidence", 0.0) or 0.0),
            })
        return detections

    def _answer_version_directly(
        self, items: list, located, detections: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """版本类问题：直接从命中的版本行取值，不让 LLM 猜。"""
        best: Optional[tuple[str, str]] = None
        for snippet in located.snippets:
            lowered = snippet.lower()
            # 只认 MASTER_Start 版本行；其它带 pri: 的日志行（如 AT 命令回显）
            # 里的数字/IP 不是程序版本号。
            if "master_start" not in lowered:
                continue
            match = self._VERSION_NUMBER_RE.search(snippet)
            if match:
                best = (match.group(1), snippet)
                break
        if best is None:
            return None

        version, line = best
        line_no_match = _re_module.search(r"\[行(\d+)\]", line)
        line_no = line_no_match.group(1) if line_no_match else ""
        field_match = _re_module.search(r"pri:\s*([^\s`]+)", line)
        version_field = field_match.group(1) if field_match else version

        sources = self._build_sources(items)
        kw_source = self._pick_source(sources, "关键字解释", exclude=True) or (sources[0] if sources else None)
        exp_source = self._pick_source(sources, "关键字解释") or kw_source
        # 若「关键字」来源其实是概述/作者类章节，退回带关键字解释的设备端章节
        if kw_source and exp_source:
            kw_text = str(kw_source.get("section") or "")
            if "关键字" not in kw_text and "日志搜索版本号" not in kw_text:
                kw_source = exp_source
        kw_num = int(kw_source.get("num") or 1) if kw_source else 1
        exp_num = int(exp_source.get("num") or kw_num) if exp_source else kw_num
        kw_anchor = self._anchor(str(kw_source.get("section") or "")) if kw_source else ""
        exp_anchor = self._anchor(str(exp_source.get("section") or "")) if exp_source else ""
        doc_id = kw_source.get("id") if kw_source else ""
        doc_title = str((kw_source or {}).get("title") or "设备端")

        summary = (
            "## 问题解答\n\n"
            f"查询日志中的程序版本号，使用的关键字是 `master_start`"
            f" [{kw_num}](ref://{kw_num}#{kw_anchor})。\n\n"
            "日志中该关键字命中如下内容：\n\n"
            "```\n"
            f"{line[:300]}\n"
            "```\n\n"
            f"其中 `{version_field}` 表示版本号 `{version}`"
            f" [{exp_num}](ref://{exp_num}#{exp_anchor})。\n\n"
            "## 关键要点\n\n"
            "- **关键字**：`master_start`\n"
            f"- **命中行**：第 {line_no or '?'} 行\n"
            f"- **版本字段**：`{version_field}`\n\n"
            "## 结论\n\n"
            f"**当前日志中的程序版本号为：{version}**\n\n"
            f"参考来源：知识库\"[{doc_title}](ref://{doc_id})\"文档中"
            f"\"[{kw_source.get('section') if kw_source else '1. 日志搜索版本号 > 关键字'}]"
            f"(ref://{doc_id}#{kw_anchor})\"部分"
        )
        if exp_source and exp_source is not kw_source:
            summary += (
                f"\n参考来源：知识库\"[{doc_title}](ref://{exp_source.get('id')})\"文档中"
                f"\"[{exp_source.get('section')}]"
                f"(ref://{exp_source.get('id')}#{exp_anchor})\"部分"
            )

        root_cause = (
            f"日志版本行的实际值为 {version}；知识库中的 2.6.7.1G 只是格式示例，"
            "不能当作本次结果。"
        )
        return self._knowledge_result(
            summary, root_cause, 0.95,
            [
                "如需交叉核对，可在设备启动日志中再次搜索 master_start。",
                "若同一启动存在多条版本行，以启动阶段最后一条为准。",
            ],
            located, detections, len(items),
            answer_markdown=summary, sources=sources,
        )

    def _answer_with_evidence(
        self, query: str, items: list, located, detections: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        prompt = self._evidence_prompt(query, items, located)
        try:
            llm_result = LLMService(model=self.model).generate_summary(
                log_content=prompt, events=[], prompt_built=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Pipeline] 证据模式 LLM 失败: %s", exc)
            llm_result = {}
        payload = self._normalize(llm_result or {})
        answer = str(payload.get("answer") or payload.get("summary") or
                     "已定位相关日志片段，但不足以判断现象。").strip()
        conclusion = str(
            payload.get("conclusion") or payload.get("root_cause") or "证据不足，无法确认。"
        ).strip()
        key_points = self._normalize_list(payload.get("key_points") or [])
        try:
            confidence = float(payload.get("confidence") or 0.3)
        except (TypeError, ValueError):
            confidence = 0.3

        sources = self._build_sources(items)
        lines = ["## 问题解答", "", answer, "", "## 关键要点", ""]
        if key_points:
            lines.extend(f"- {point}" for point in key_points[:5])
        else:
            lines.append(f"- 依据：知识库《{str((items[0] if items else {}).get('section') or '相关条目')}》")
        lines.extend(["", "## 结论", "", f"**{conclusion}**"])
        for src in sources[:2]:
            anchor = self._anchor(str(src.get("section") or ""))
            lines.append("")
            lines.append(
                f"参考来源：知识库\"[{src.get('title')}](ref://{src.get('id')})\"文档中"
                f"\"[{src.get('section')}](ref://{src.get('id')}#{anchor})\"部分"
            )
        answer_markdown = "\n".join(lines)
        return self._knowledge_result(
            answer, conclusion, confidence,
            self._normalize_list(payload.get("next_steps") or []),
            located, detections, len(items),
            answer_markdown=answer_markdown, sources=sources,
        )

    @staticmethod
    def _build_sources(items: list) -> List[Dict[str, Any]]:
        sources: List[Dict[str, Any]] = []
        for index, item in enumerate(items, start=1):
            sources.append({
                "id": item.get("id"),
                "num": index,
                "title": str(item.get("title") or ""),
                "source": "知识库",
                "section": str(item.get("section") or ""),
                "excerpt": str(item.get("content") or item.get("snippet") or "")[:300],
            })
        return sources

    @staticmethod
    def _pick_source(sources: List[Dict[str, Any]], needle: str,
                     *, exclude: bool = False,
                     prefer: str = "日志搜索版本号") -> Optional[Dict[str, Any]]:
        candidates = [
            src for src in sources
            if (needle in str(src.get("section") or "")) != exclude
        ]
        for src in candidates:
            if prefer and prefer in str(src.get("section") or ""):
                return src
        return candidates[0] if candidates else None

    @staticmethod
    def _anchor(section: str) -> str:
        return section.replace("%", "%25").replace(" ", "%20").replace(">", "%3E")

    @staticmethod
    def _evidence_prompt(query: str, items: list, located) -> str:
        knowledge_lines = []
        for item in items:
            knowledge_lines.append(
                f"### {item.get('title', '')} · {item.get('section', '')}\n"
                f"{str(item.get('snippet') or '')[:600]}"
            )
        return (
            "你是设备日志诊断助手。请只依据下面的知识库现象描述与日志关键字上下文，"
            "判断当前现象并给出结论；不要假设自己看过整份日志。\n\n"
            f"## 用户问题\n{query}\n\n"
            "## 知识库命中（现象描述/处理方法）\n"
            + "\n".join(knowledge_lines)
            + "\n\n## 日志关键字上下文（仅命中行及前后几行，不是全文）\n"
            + located.text[:12000]
            + "\n\n要求：\n"
            "1. 结论必须能对应到上面的日志行；上下文不足时明确说明缺什么。\n"
            "2. 不要编造日志中不存在的关键字或版本号。\n"
            "3. 语言精炼：answer 最多 3 句，key_points 最多 3 条，conclusion 一句话。\n"
            "4. 只输出合法 JSON：{\"answer\": \"...\", \"key_points\": [\"...\"], "
            "\"conclusion\": \"...\", \"confidence\": 0.0, \"next_steps\": [\"...\"]}。"
        )

    def _large_log_result(
        self, query: str, size_bytes: int, limit_mb: int,
    ) -> Dict[str, Any]:
        """大日志未命中知识库关键字时的兜底：不解析全文，返回可操作提示。"""
        size_mb = max(1, round(size_bytes / (1024 * 1024)))
        summary = (
            "## 未做全量解析\n"
            f"该日志约 {size_mb}MB，超过 {limit_mb}MB 的全量解析阈值。"
            "为避免卡顿或内存占用过高，本次只按知识库关键字在日志中定位相关片段，"
            "没有解析整份日志。\n\n"
            "可以把问题描述得更具体（现象、报错文本、模块名或时间点），"
            "我会重新用知识库关键字定位日志上下文后再判断。"
        )
        return {
            "summary": summary,
            "root_cause": "",
            "confidence": 0.2,
            "next_steps": [
                "补充具体现象或报错关键字后重试。",
                "如需全量解析，可在日志详情页手动触发解析（耗时较长）。",
            ],
            "rule_hits": 0,
            "knowledge_hits": 0,
            "event_count": 0,
            "error_count": 0,
            "trimmed_log": "",
            "detections": [],
            "evidence": [],
            "support_missing": True,
            "pipeline_stages": {
                "mode": "large_log_skipped",
                "hits": 0,
                "size_bytes": size_bytes,
                "limit_mb": limit_mb,
                "query": (query or "")[:120],
            },
        }

    @staticmethod
    def _knowledge_result(
        summary: str, root_cause: str, confidence: float, next_steps: List[str],
        located, detections: List[Dict[str, Any]], knowledge_hits: int,
        answer_markdown: str = "", sources: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        evidence = [d for d in detections if d.get("verdict") in ("hit", "partial")]
        return {
            "summary": summary,
            "root_cause": root_cause,
            "confidence": confidence,
            "next_steps": next_steps,
            "answer_markdown": answer_markdown,
            "sources": sources or [],
            "rule_hits": 0,
            "knowledge_hits": knowledge_hits,
            "event_count": 0,
            "error_count": 0,
            "trimmed_log": located.text,
            "detections": detections,
            "evidence": evidence,
            "support_missing": False,
            "pipeline_stages": {
                "mode": "knowledge_first",
                "hits": located.hit_count,
                "scanned_lines": located.scanned_lines,
                "keywords": located.matched_keywords[:10],
            },
        }

    # ==================================================================
    # Stage 2: 日志智能裁剪
    # ==================================================================

    def _trim_log(
        self, file_path: str, error_events: list, user_query: str,
    ) -> str:
        """智能日志裁剪：基于错误事件提取关键片段。

        策略：
        1. 定位所有错误行号
        2. 对每个错误，提取前后各 ERROR_CONTEXT_LINES 行
        3. 合并重叠区间
        4. 如果用户提到了特定关键词，额外提取相关行
        5. 控制总长度不超过 MAX_TRIMMED_LOG_CHARS
        """
        try:
            from app.core.config import settings
            from app.services.parser.log_reader import LogReader
            text, _truncated = LogReader().read_all_capped(
                file_path, max_lines=settings.MAX_PARSE_LINES,
            )
            all_lines = text.splitlines()
        except Exception:
            return "(无法读取日志文件)"

        if not error_events:
            # 无错误事件：返回日志的头部 + 尾部摘要
            head = all_lines[:20]
            tail = all_lines[-10:] if len(all_lines) > 30 else []
            base = "\n".join(head + (["..."] if tail else []) + tail)
            return self._append_version_lines(base, all_lines, user_query)

        # 收集所有错误行号
        error_lines: set[int] = set()
        for evt in error_events:
            line_no = evt.get("line_no", 0)
            if line_no > 0:
                error_lines.add(line_no)

        if not error_lines:
            head = all_lines[:30]
            return self._append_version_lines("\n".join(head), all_lines, user_query)

        # 为每个错误行扩展上下文窗口
        total_lines = len(all_lines)
        windows: list[tuple[int, int]] = []
        for line_no in sorted(error_lines):
            start = max(0, line_no - ERROR_CONTEXT_LINES - 1)
            end = min(total_lines, line_no + ERROR_CONTEXT_LINES)
            windows.append((start, end))

        # 合并重叠窗口
        merged: list[tuple[int, int]] = []
        for start, end in windows:
            if merged and start <= merged[-1][1] + 2:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))

        # 提取片段
        fragments: list[str] = []
        prev_end = -1
        for start, end in merged:
            if prev_end >= 0:
                fragments.append(f"... (跳过 {start - prev_end} 行) ...")
            chunk = all_lines[start:end]
            fragments.extend(chunk)
            prev_end = end

        result = "\n".join(fragments)

        # 如果用户有具体关键词，尝试定位相关行
        if user_query:
            result = self._enrich_with_keyword_lines(
                result, all_lines, user_query, fragments,
            )

        # 问版本/固件时，版本串所在行通常不含「版本」二字，单独补扫
        result = self._append_version_lines(result, all_lines, user_query)

        # 最终长度限制
        if len(result) > MAX_TRIMMED_LOG_CHARS:
            result = result[:MAX_TRIMMED_LOG_CHARS] + (
                f"\n\n... (日志已裁剪，原始共 {total_lines} 行 "
                f"{len(error_events)} 个错误事件) ..."
            )

        return result

    def _enrich_with_keyword_lines(
        self, result: str, all_lines: list, user_query: str,
        existing_fragments: list,
    ) -> str:
        """如果用户问题中有特定关键词，追加相关行的上下文。"""
        # 提取用户问题中的中文/英文关键词（过滤通用词汇）
        stop_words = {"的", "是", "了", "在", "和", "有", "这个", "那个",
                       "什么", "怎么", "为什么", "如何", "帮我", "分析",
                       "一下", "这个", "问题", "the", "a", "an", "is",
                       "to", "of", "in", "for", "and"}
        # 用正则提取中文词（2+ 字）和英文词（3+ 字母）
        tokens: set[str] = set()
        for m in _re_module.finditer(r"[\u4e00-\u9fff]{2,}|[a-zA-Z]{3,}", user_query.lower()):
            token = m.group()
            if token not in stop_words:
                tokens.add(token)

        if not tokens:
            return result

        # 查找包含关键词的行号（排除已在 fragments 中的）
        extra_lines: list[str] = []
        for i, line in enumerate(all_lines):
            line_lower = line.lower()
            if any(t in line_lower or t.lower() in line_lower for t in tokens):
                extra_lines.append(f"[关键词命中 行{i+1}]: {line}")

        if extra_lines:
            result += "\n\n## 用户关键词相关行\n" + "\n".join(
                extra_lines[:10],
            )

        return result

    _VERSION_VALUE_RE = _re_module.compile(
        r"\b\d+\.\d+\.\d+(?:[._-][A-Za-z0-9]+)*\b"
    )
    _VERSION_QUERY_RE = _re_module.compile(
        r"版本|固件|软件版本|version|firmware", _re_module.IGNORECASE,
    )
    _VERSION_MARK_RE = _re_module.compile(
        r"MASTER_Start|MASTER_START|版本号|firmware|version\s*[:=]",
        _re_module.IGNORECASE,
    )

    def _append_version_lines(
        self, result: str, all_lines: list, user_query: str,
    ) -> str:
        """用户问版本时，补扫所有含版本串/版本标记的行。

        版本号所在日志行通常形如 `[MASTER_Start 0259] pri: 2.6.11.2_L3C_10`，
        行内不含「版本」二字，只靠关键词匹配会漏掉，导致 LLM 误判「日志里没有」。
        """
        if not user_query or not self._VERSION_QUERY_RE.search(user_query):
            return result

        hits: list[str] = []
        for i, line in enumerate(all_lines):
            stripped = line.strip()
            if not stripped:
                continue
            if self._VERSION_MARK_RE.search(stripped) or self._VERSION_VALUE_RE.search(stripped):
                hits.append(f"[版本相关 行{i + 1}]: {stripped[:300]}")
                if len(hits) >= 15:
                    break
        if not hits:
            return result
        return result + "\n\n## 版本相关日志行\n" + "\n".join(hits)

    # ==================================================================
    # Stage 4: 知识库检索
    # ==================================================================

    def _search_knowledge(
        self, query: str, rule_suggestions: list, events: list,
    ) -> list:
        """搜索知识库：用户问题 + 规则命中 + 错误分类的组合查询。"""
        queries = [q for q in [query] if q.strip()]
        # 追加规则名称
        for s in rule_suggestions[:3]:
            queries.append(s.get("rule", ""))
        combined = " ".join(queries)
        if not combined.strip():
            combined = " ".join(
                e.get("classification", "")
                for e in events if e.get("is_error")
            )[:200]
        if not combined.strip():
            return []
        try:
            result = self.knowledge.search(combined, page_size=5)
            return result.get("items", [])
        except Exception:
            return []

    # ==================================================================
    # Stage 4.5: 知识驱动日志定位
    # ==================================================================

    def _annotate_detection_sections(self, detections: list) -> None:
        """把命中行映射到所属章节标题（用于证据引用）。"""
        for detection in detections:
            if not detection.doc_id:
                continue
            try:
                rows = self.section_service.list(int(detection.doc_id))
            except Exception:
                rows = []
            for matched in detection.matched_lines:
                matched.section = self._section_for_line(rows, matched.line_no)

    @staticmethod
    def _section_for_line(rows, line_no: int) -> str:
        for row in rows:
            if (row.start_line or 0) <= line_no <= (row.end_line or 0):
                return row.title or ""
        return ""

    def _locate_by_knowledge(
        self, knowledge_results: list, file_path: str, user_query: str,
    ) -> list:
        """对每条 KB 命中，用其诊断剧本在日志中定位证据。"""
        if not knowledge_results:
            return []
        try:
            from app.core.config import settings
            from app.services.parser.log_reader import LogReader
            text, _truncated = LogReader().read_all_capped(
                file_path, max_lines=settings.MAX_PARSE_LINES,
            )
            lines = text.splitlines()
        except Exception as exc:
            logger.warning("[Pipeline] 读取日志失败，跳过知识定位: %s", exc)
            return []

        detections = []
        for item in knowledge_results[:5]:
            doc_id = item.get("id")
            title = item.get("title") or ""
            profile = None
            if doc_id:
                try:
                    profile = self.profile_service.get(int(doc_id))
                except Exception:
                    profile = None
            detections.append(
                self.locator.locate(profile, title, lines, user_query=user_query or "")
            )
        return detections

    # ==================================================================
    # Stage 5: Prompt 构建
    # ==================================================================

    def _build_prompt(
        self,
        events: list,
        error_events: list,
        rule_summary: str,
        knowledge_summary: str,
        trimmed_log: str,
        user_query: str,
        detections: Optional[list] = None,
    ) -> str:
        """构建 LLM prompt — 使用裁剪后的关键日志，而非完整原始日志。"""
        parts = [self.DIAGNOSIS_PROMPT]

        # 用户问题（最高优先级）
        if user_query:
            parts.append(f"## 用户问题\n{user_query}\n")

        # 统计摘要
        parts.append(
            f"## 日志统计\n"
            f"解析事件总数: {len(events)}，"
            f"错误事件: {len(error_events)}，"
            f"正常事件: {len(events) - len(error_events)}"
        )

        # 规则引擎结果
        parts.append(f"## 规则引擎匹配结果\n{rule_summary}")

        # 知识库检索结果
        parts.append(f"## 知识库相关案例\n{knowledge_summary}")

        # 知识库证据（唯一结论来源）
        parts.append(
            f"## 知识库证据（唯一结论来源）\n{self._format_detections(detections or [])}"
        )

        # 关键错误日志片段（已裁剪）
        parts.append(f"## 关键错误日志片段\n```\n{trimmed_log}\n```")

        # 严重错误列表
        if error_events:
            critical_errors = [
                e for e in error_events
                if e.get("severity") in ("critical", "high")
                or e.get("level") in ("CRITICAL", "ERROR", "FATAL")
            ]
            if critical_errors:
                error_summary = "\n".join(
                    f"- [{e.get('module', '?')}] {e.get('message', '')[:100]}"
                    for e in critical_errors[:10]
                )
                parts.append(f"## 严重错误摘要\n{error_summary}")

        # 输出字段要求（Provider 层不再二次包装 Prompt，这里必须自带 schema）
        from app.services.prompts.diagnostic_prompt import DiagnosticPrompt
        parts.append(
            "\n请输出 JSON 格式的完整诊断结果（不要用 markdown 代码块包裹），"
            "必须包含以下字段：\n"
            + json.dumps(DiagnosticPrompt.OUTPUT_SCHEMA, indent=2, ensure_ascii=False)
        )

        prompt = "\n\n".join(parts)
        logger.debug("[Pipeline] Prompt 长度: %d 字符", len(prompt))
        return prompt

    # ==================================================================
    # Helpers
    # ==================================================================

    @staticmethod
    def _format_rule_results(suggestions: list) -> str:
        if not suggestions:
            return "未匹配到已知规则。"
        return "\n".join(
            f"- [{s.get('rule', '')}] ({s.get('module', '')}): {s.get('message', '')}"
            for s in suggestions
        )

    @staticmethod
    def _format_knowledge_results(items: list) -> str:
        if not items:
            return "未找到相关知识库案例。"
        return "\n".join(
            f"{i + 1}. {item.get('title', '未知')} "
            f"(相关度: {item.get('relevance_score', 0):.0%}) — "
            f"{item.get('snippet', '')[:200]}"
            for i, item in enumerate(items[:3])
        )

    @staticmethod
    def _format_detections(detections: list) -> str:
        """把定位结果格式化为 Prompt 中的「知识库证据」段。"""
        if not detections:
            return "未命中任何知识库剧本证据。"
        verdict_cn = {"hit": "命中", "partial": "部分命中", "miss": "未命中"}
        lines: list[str] = []
        for d in detections:
            lines.append(f"- 《{d.title}》判定：{verdict_cn.get(d.verdict, '未命中')}")
            for m in d.matched_lines[:8]:
                location = f"L{m.line_no}" + (f"（{m.section}）" if m.section else "")
                lines.append(f"  - {location}: {m.text[:200]}")
            if d.expected:
                lines.append(f"  - 期望判定：{d.expected}")
            if d.root_cause:
                lines.append(f"  - 知识库根因：{d.root_cause}")
            if d.solution:
                lines.append(f"  - 知识库方案：{d.solution}")
        return "\n".join(lines)

    def _no_support_result(
        self,
        events: list,
        error_events: list,
        detections: list,
        knowledge_results: list,
        rule_suggestions: list,
        user_query: str = "",
    ) -> Dict[str, Any]:
        """强约束：无知识库证据时返回无结论结果（禁止推测）。"""
        error_count = len(error_events)
        if knowledge_results:
            reason = (
                "知识库命中了相关文档，但其中没有可执行的诊断剧本，"
                "或剧本未在日志中命中证据，无法给出诊断结论。"
            )
        else:
            reason = "知识库中暂无与该问题相关的可验证支撑，无法给出诊断结论。"

        query_prefix = f"针对您的问题「{user_query.strip()[:80]}」：" if user_query and user_query.strip() else ""

        log_facts = []
        for e in error_events[:8]:
            msg = str(e.get("message", "")).strip()
            if msg:
                log_facts.append(f"- [{e.get('module', '?')}] {msg[:100]}")

        return {
            "summary": (
                f"{query_prefix}{reason} 已解析 {len(events)} 条日志事件（其中 {error_count} 条错误）。"
            ),
            "root_cause": "知识库中暂无支撑，按平台约束不输出推测性结论。",
            "confidence": 0.0,
            "next_steps": [
                "请确认知识库中已为该问题配置『诊断配置』（日志关键词/正则/判定条件）",
                "补充设备型号、固件版本等上下文后重试",
                "确认问题后，可将本次处理经验沉淀为知识条目供后续复用",
            ],
            "rule_hits": len(rule_suggestions),
            "knowledge_hits": len(knowledge_results),
            "event_count": len(events),
            "error_count": error_count,
            "log_facts": log_facts,
            "detections": [d.to_dict() for d in detections],
            "evidence": [],
            "support_missing": True,
            "pipeline_stages": {
                "parsed_events": len(events),
                "error_events": len(error_events),
                "rule_hits": len(rule_suggestions),
                "knowledge_hits": len(knowledge_results),
                "detections": len(detections),
                "evidence": 0,
            },
        }

    def _llm_failure_result(
        self,
        events: list,
        error_events: list,
        detections: list,
        knowledge_results: list,
        user_query: str = "",
    ) -> Dict[str, Any]:
        """LLM 不可用时的安全降级：只回事实，不下结论。"""
        error_count = len(error_events)
        query_prefix = f"针对您的问题「{user_query.strip()[:80]}」：" if user_query and user_query.strip() else ""
        log_facts = []
        for e in error_events[:8]:
            msg = str(e.get("message", "")).strip()
            if msg:
                log_facts.append(f"- [{e.get('module', '?')}] {msg[:100]}")

        return {
            "summary": (
                f"{query_prefix}AI 分析服务暂时不可用，无法给出诊断结论。"
                f"已解析 {len(events)} 条日志事件（其中 {error_count} 条错误）。"
            ),
            "root_cause": "AI 分析服务不可用，按平台约束不输出推测性结论。",
            "confidence": 0.0,
            "next_steps": [
                "请检查 LLM 配置（API Key / Base URL）后重试",
                "可先查看下方日志事实进行人工排查",
            ],
            "rule_hits": 0,
            "knowledge_hits": len(knowledge_results),
            "event_count": len(events),
            "error_count": error_count,
            "log_facts": log_facts,
            "detections": [d.to_dict() for d in detections],
            "evidence": [],
            "support_missing": True,
            "pipeline_stages": {
                "parsed_events": len(events),
                "error_events": len(error_events),
                "rule_hits": 0,
                "knowledge_hits": len(knowledge_results),
                "detections": len(detections),
                "evidence": 0,
            },
        }

    @staticmethod
    def _normalize(payload: Any) -> Dict[str, Any]:
        if isinstance(payload, dict):
            return payload
        if isinstance(payload, str):
            try:
                return json.loads(payload.strip())
            except json.JSONDecodeError:
                m = _re_module.search(
                    r"```(?:json)?\s*(\{.*?\})\s*```", payload, _re_module.DOTALL,
                )
                if m:
                    try:
                        return json.loads(m.group(1))
                    except json.JSONDecodeError:
                        pass
                return {"summary": payload}
        return {"summary": str(payload)}

    @staticmethod
    def _normalize_list(value: Any) -> List[str]:
        if isinstance(value, list):
            return [str(v) for v in value]
        if isinstance(value, str):
            return [value]
        return []
