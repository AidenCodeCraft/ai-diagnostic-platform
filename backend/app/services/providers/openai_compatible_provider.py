"""Generic OpenAI-compatible provider — supports any OpenAI API-compatible endpoint.

Works with: Qwen, Llama, GPT, local vLLM/Ollama, and any other API
that exposes a /v1/chat/completions endpoint.
"""

from __future__ import annotations

import json
import logging
import os
import re
import traceback
from typing import Any, Dict, Generator, List, Optional

import httpx

from app.services.prompts.diagnostic_prompt import DiagnosticPrompt
from app.services.providers.base import BaseProvider
from app.services.providers.usage import report_usage

logger = logging.getLogger(__name__)


class OpenAICompatibleProvider(BaseProvider):
    """Generic provider for any OpenAI-compatible chat API.

    Config via environment variables or constructor arguments:
        PROVIDER_NAME_API_KEY — API key
        PROVIDER_NAME_BASE_URL — API endpoint
        PROVIDER_NAME_MODEL — model name

    Example for Qwen:
        QWEN_API_KEY=sk-xxx
        QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions
        QWEN_MODEL=qwen-plus
    """

    name = "openai-compatible"
    default_model = "default"

    def __init__(
        self,
        name: str = "openai",
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        self._provider_name = name
        self.name = name
        self.default_model = model or "default"
        self.api_key = api_key or os.getenv(f"{name.upper()}_API_KEY", "")
        self.base_url = base_url or os.getenv(f"{name.upper()}_BASE_URL", "https://api.openai.com/v1/chat/completions")
        self.model = model or os.getenv(f"{name.upper()}_MODEL", "default")
        self.timeout = timeout
        self.max_retries = max_retries

    def generate_summary(
        self, log_content: str, events: List[Dict[str, Any]],
        *, prompt_built: bool = False,
    ) -> Dict[str, Any]:
        error_count = len([e for e in events if e.get("is_error")])
        if not self.api_key:
            return self._fallback(events, error_count, f"{self._provider_name} API key not configured.", 0.4)

        # prompt_built=True：log_content 已是完整诊断 Prompt，禁止二次包装/截断
        prompt = log_content if prompt_built else DiagnosticPrompt.build(log_content, events)
        for attempt in range(1, self.max_retries + 1):
            try:
                raw = self._call_api(prompt)
                parsed = self._parse_json(raw)
                if parsed:
                    return self._build_response(parsed, events, error_count)
            except httpx.TimeoutException:
                if attempt == self.max_retries:
                    return self._fallback(events, error_count, f"{self._provider_name} timeout", 0.35)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code >= 500 and attempt < self.max_retries:
                    continue
                return self._fallback(events, error_count, f"HTTP {exc.response.status_code}", 0.3)
            except Exception:
                if attempt == self.max_retries:
                    return self._fallback(events, error_count, f"{self._provider_name} unreachable", 0.35)
        return self._fallback(events, error_count, "Unexpected", 0.3)

    def chat(self, messages: List[Dict[str, str]]) -> str:
        """Multi-turn chat via OpenAI-compatible API."""
        if not self.api_key:
            return f"[{self._provider_name} API key not configured]"
        try:
            return self._call_api_messages(messages)
        except Exception as e:
            logger.error("[%s] chat failed: %s\n%s", self._provider_name, e, traceback.format_exc())
            return f"[{self._provider_name} API unavailable]"

    def chat_stream(self, messages: List[Dict[str, str]]) -> Generator[Any, None, None]:
        """Stream chat via OpenAI-compatible API."""
        if not self.api_key:
            yield f"[{self._provider_name} API key not configured]"
            return
        try:
            yield from self._call_api_stream(messages)
        except GeneratorExit:
            return
        except Exception as e:
            logger.error("[%s] chat_stream failed: %s\n%s", self._provider_name, e, traceback.format_exc())
            yield f"[{self._provider_name} API unavailable]"

    def health_check(self) -> bool:
        return bool(self.api_key)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _call_api_messages(self, messages: List[Dict[str, str]]) -> str:
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                self.base_url,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json={"model": self.model, "messages": messages, "temperature": 0.7, "max_tokens": 8192},
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("usage"):
                report_usage(payload["usage"])
            return payload.get("choices", [{}])[0].get("message", {}).get("content", "").strip()

    def _call_api_stream(self, messages: List[Dict[str, str]]) -> Generator[Any, None, None]:
        with httpx.Client(timeout=60.0) as client:
            with client.stream(
                "POST", self.base_url,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json={
                    "model": self.model, "messages": messages, "temperature": 0.7,
                    "max_tokens": 8192, "stream": True,
                    # 不显式开启时多数 OpenAI 兼容服务不在流里返回 usage
                    "stream_options": {"include_usage": True},
                },
            ) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if line.startswith("data: "):
                        data = line[6:]
                        if data == "[DONE]":
                            return
                        try:
                            chunk = json.loads(data)
                            if chunk.get("usage"):
                                report_usage(chunk["usage"])
                            choice = (chunk.get("choices") or [{}])[0]
                            delta = choice.get("delta", {})
                            reasoning = delta.get("reasoning_content", "")
                            if reasoning:
                                yield {"reasoning": reasoning}
                            content = delta.get("content", "")
                            if content:
                                yield content
                            if choice.get("finish_reason") == "length":
                                yield {"truncated": True}
                        except (json.JSONDecodeError, KeyError):
                            pass

    def _call_api(self, prompt: str) -> str:
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                self.base_url,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json={"model": self.model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2, "max_tokens": 8192},
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("usage"):
                report_usage(payload["usage"])
            return payload.get("choices", [{}])[0].get("message", {}).get("content", "").strip()

    @staticmethod
    def _parse_json(raw: str) -> Optional[Dict[str, Any]]:
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
        for pattern in [r"```(?:json)?\s*(\{.*?\})\s*```", r"\{.*\}"]:
            m = re.search(pattern, raw, re.DOTALL)
            if m:
                try:
                    return json.loads(m.group(1) if "```" in pattern else m.group(0))
                except json.JSONDecodeError:
                    pass
        return None

    def _build_response(self, parsed: Dict, events: List, error_count: int) -> Dict[str, Any]:
        confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.7) or 0.7)))
        next_steps = parsed.get("next_steps", [])
        if isinstance(next_steps, str):
            next_steps = [next_steps]
        return {
            "model": self._provider_name,
            "summary": str(parsed.get("summary", f"Analysis of {error_count} errors.")),
            "confidence": confidence,
            "root_cause": str(parsed.get("root_cause", "Unknown.")),
            "next_steps": [str(s) for s in next_steps],
            "event_count": len(events),
            "error_count": error_count,
        }

    @staticmethod
    def _fallback(events: List, error_count: int, msg: str, confidence: float) -> Dict[str, Any]:
        return {
            "model": "fallback",
            "summary": msg,
            "confidence": confidence,
            "root_cause": "远程分析服务不可用，无法完成自动诊断。",
            "next_steps": [
                "手动检查日志中的错误事件规律",
                "检查设备硬件状态和驱动日志",
                f"当前日志共检测到 {error_count} 个错误事件",
            ],
            "event_count": len(events),
            "error_count": error_count,
        }
