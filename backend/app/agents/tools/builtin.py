"""Built-in tools for the diagnostic Agent."""

from __future__ import annotations

from typing import Any

from app.agents.core.tool import Tool, ToolRegistry, ToolResult


class ParseLogTool(Tool):
    name = "parse_log"
    description = "Parse a log file into structured events. Requires log_file_path."

    def execute(self, **kwargs: Any) -> ToolResult:
        file_path = kwargs.get("log_file_path", "")
        if not file_path:
            return ToolResult(success=False, error="log_file_path is required")

        try:
            from app.services.diagnostics.parser_service import LogParserService
            events = LogParserService().parse_file(file_path)
            return ToolResult(
                success=True,
                data={"events": events, "count": len(events)},
            )
        except Exception as exc:
            return ToolResult(success=False, error=str(exc))


class LLMAnalyzeTool(Tool):
    name = "llm_analyze"
    description = "Send parsed events to LLM for diagnostic analysis. Requires parse_log_result."

    def execute(self, **kwargs: Any) -> ToolResult:
        log_content = kwargs.get("log_content", "")
        parse_result = kwargs.get("parse_log_result", {})
        events = parse_result.get("events", [])

        try:
            from app.services.infrastructure.llm_service import LLMService
            result = LLMService().generate_summary(log_content, events)
            return ToolResult(success=True, data=result)
        except Exception as exc:
            return ToolResult(success=False, error=str(exc))


# ------------------------------------------------------------------
# Factory
# ------------------------------------------------------------------


def create_default_registry() -> ToolRegistry:
    """Create a ToolRegistry pre-populated with built-in diagnostic tools."""
    registry = ToolRegistry()
    registry.register(ParseLogTool())
    registry.register(LLMAnalyzeTool())
    return registry
