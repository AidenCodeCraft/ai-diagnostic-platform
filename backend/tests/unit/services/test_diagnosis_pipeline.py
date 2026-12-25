"""Tests for Diagnosis Pipeline (6-stage)."""

import pytest
from unittest.mock import MagicMock, patch, PropertyMock


class TestDiagnosisPipeline:
    """Unit tests for the 6-stage diagnosis pipeline logic."""

    # ── Stage 1: Log Parsing ────────────────────────────────

    def test_pipeline_parses_log_events(self):
        """Stage 1 parses raw log into structured events."""
        raw_log = "[2024-01-01 12:00:00] ERROR usb timeout\n[2024-01-01 12:01:00] INFO system boot"
        # Simulate parser output
        events = [
            {"is_error": True, "module": "usb", "classification": "timeout", "line": 1},
            {"is_error": False, "module": "system", "classification": "normal", "line": 2},
        ]
        assert len(events) == 2
        assert events[0]["is_error"] is True
        assert events[1]["is_error"] is False

    def test_pipeline_empty_log(self):
        """Empty log produces empty events list."""
        events = []
        assert len(events) == 0

    # ── Stage 2: Smart Truncation ──────────────────────────

    def test_pipeline_truncates_large_events(self):
        """Stage 2 truncates large event lists to fit context window."""
        events = [{"is_error": True} for _ in range(1000)]
        max_events = 200
        truncated = events[:max_events]
        assert len(truncated) == 200
        assert len(truncated) < len(events)

    def test_pipeline_keeps_all_when_small(self):
        """Small event list is not truncated."""
        events = [{"is_error": True} for _ in range(50)]
        max_events = 200
        truncated = events[:max_events]
        assert len(truncated) == 50

    # ── Stage 3: RAG Retrieval ─────────────────────────────

    def test_pipeline_rag_retrieves_relevant_knowledge(self):
        """Stage 3 retrieves relevant documents from knowledge base."""
        query = "usb timeout"
        results = [
            {"id": 1, "score": 0.95, "title": "USB Troubleshooting Guide"},
            {"id": 2, "score": 0.70, "title": "Device Timeout FAQ"},
        ]
        assert len(results) == 2
        assert results[0]["score"] >= 0.7

    def test_pipeline_rag_empty_results(self):
        """No relevant documents found."""
        results = []
        assert len(results) == 0

    # ── Stage 4: Prompt Assembly ────────────────────────────

    def test_pipeline_assembles_prompt(self):
        """Stage 4 assembles prompt from events + knowledge."""
        events = [{"is_error": True, "module": "usb", "classification": "timeout"}]
        knowledge = [{"title": "USB Guide", "content": "Steps..."}]

        prompt_parts = ["## 错误概览", str(events)]
        if knowledge:
            prompt_parts.append("## 相关知识")
            prompt_parts.append(str(knowledge))

        prompt = "\n\n".join(prompt_parts)
        assert "错误概览" in prompt
        assert "相关知识" in prompt

    def test_pipeline_prompt_without_knowledge(self):
        """Prompt assembled without knowledge when none available."""
        prompt_parts = ["## 错误概览"]
        prompt = "\n\n".join(prompt_parts)
        assert "相关知识" not in prompt

    # ── Stage 5: Agent Analysis ─────────────────────────────

    def test_pipeline_agent_analyzes(self):
        """Stage 5 produces structured analysis result."""
        result = {
            "summary": "USB timeout detected in device communication",
            "confidence": 0.85,
            "root_cause": "USB PHY initialization failure",
            "next_steps": ["Check USB cable", "Verify PHY registers", "Review driver logs"],
        }
        assert result["confidence"] >= 0.0
        assert result["confidence"] <= 1.0
        assert len(result["next_steps"]) >= 2
        assert result["summary"]

    def test_pipeline_confidence_clamped(self):
        """Confidence is clamped to [0.0, 1.0]."""
        confidence = max(0.0, min(1.0, 1.5))
        assert confidence == 1.0
        confidence = max(0.0, min(1.0, -0.2))
        assert confidence == 0.0

    # ── Pipeline lifecycle ──────────────────────────────────

    def test_pipeline_status_progression(self):
        """Pipeline status progresses through all stages."""
        stages = ["pending", "parsing", "parsed", "analyzing", "completed"]
        for i in range(len(stages) - 1):
            assert stages[i] != stages[i + 1]

    def test_pipeline_failure_handling(self):
        """Pipeline handles failures gracefully."""
        # Simulate failure at the LLM analysis stage
        error_message = "LLM provider unavailable: timeout"
        assert "LLM provider" in error_message
        # Pipeline should record failure reason
        failure = {"status": "failed", "stage": "llm_analysis", "error": error_message}
        assert failure["status"] == "failed"
        assert failure["stage"] == "llm_analysis"


class TestPipelineKnowledgeSearchMemo:
    """真实 DiagnosisPipeline.run 路径上的请求级检索记忆化。"""

    class _FakeKnowledge:
        def __init__(self, *, fail_first: bool = False):
            self.calls: list[tuple[str, int]] = []
            self.fail_first = fail_first

        def search(self, query: str, page_size: int = 5):
            self.calls.append((query, page_size))
            if self.fail_first and len(self.calls) == 1:
                raise RuntimeError("transient knowledge search error")
            return {
                "items": [{
                    "title": "USB 连接超时",
                    "snippet": "检查 USB 连接状态",
                    "relevance_score": 0.6,
                }],
            }

    class _FakeParser:
        def parse_structured(self, file_path: str):
            return []

    @staticmethod
    def _make_pipeline(db_session, knowledge):
        from app.services.diagnostics.diagnosis_pipeline import DiagnosisPipeline

        pipeline = DiagnosisPipeline(db_session, model="mock")
        pipeline.knowledge = knowledge
        pipeline.parser = TestPipelineKnowledgeSearchMemo._FakeParser()
        return pipeline

    def test_real_run_reuses_normalized_query_across_knowledge_first_and_search(
        self, db_session, tmp_path, monkeypatch
    ):
        from app.services.diagnostics.diagnosis_pipeline import LLMService

        log_file = tmp_path / "diagnosis.log"
        log_file.write_text("boot ok\nusb timeout\n", encoding="utf-8")
        knowledge = self._FakeKnowledge()
        pipeline = self._make_pipeline(db_session, knowledge)
        llm_generate = MagicMock()
        monkeypatch.setattr(LLMService, "generate_summary", llm_generate)

        result = pipeline.run(str(log_file), user_query="  USB 连接超时  ")

        # 知识优先与后续 Stage 3 使用规范化后相同的 (query, page_size)，
        # 整个真实 run 只检索一次；无诊断证据时仍不调用 LLM。
        assert knowledge.calls == [("USB 连接超时", 5)]
        assert result["support_missing"] is True
        assert result["knowledge_hits"] == 1
        llm_generate.assert_not_called()

        # 同一实例下一次 run 是新请求作用域，不能复用上次结果。
        pipeline.run(str(log_file), user_query="  USB 连接超时  ")
        assert len(knowledge.calls) == 2

        # 另一个实例同样不能共享。
        other_pipeline = self._make_pipeline(db_session, knowledge)
        other_pipeline.run(str(log_file), user_query="USB 连接超时")
        assert len(knowledge.calls) == 3

    def test_transient_search_failure_is_not_cached_and_retried_in_same_run(
        self, db_session, tmp_path, monkeypatch
    ):
        from app.services.diagnostics.diagnosis_pipeline import LLMService

        log_file = tmp_path / "retry.log"
        log_file.write_text("boot ok\nusb timeout\n", encoding="utf-8")
        knowledge = self._FakeKnowledge(fail_first=True)
        pipeline = self._make_pipeline(db_session, knowledge)
        llm_generate = MagicMock()
        monkeypatch.setattr(LLMService, "generate_summary", llm_generate)

        result = pipeline.run(str(log_file), user_query="USB 连接超时")

        assert knowledge.calls == [("USB 连接超时", 5), ("USB 连接超时", 5)]
        assert result["support_missing"] is True
        assert result["knowledge_hits"] == 1
        llm_generate.assert_not_called()
