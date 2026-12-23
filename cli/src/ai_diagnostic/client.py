"""Python SDK for the AI Diagnostic Platform HTTP API."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

import httpx


class AnalysisResult:
    """Analysis task returned by ``GET /analyses/{id}``."""

    def __init__(self, data: dict[str, Any]):
        self.id: int = int(data.get("id") or 0)
        self.log_id: int = int(data.get("log_id") or 0)
        self.status: str = str(data.get("status") or "")
        self.summary: str = str(data.get("summary") or "")
        self.root_cause: str = str(data.get("root_cause") or "")
        self.confidence: float = float(data.get("confidence") or 0.0)
        self.next_steps: list[str] = list(data.get("next_steps") or [])
        self.model: str = str(data.get("model") or "")
        self.error_message: str = str(data.get("error_message") or "")
        self.diagnosis_markdown: str = str(
            data.get("diagnosis_markdown") or self.summary or ""
        )
        self._raw: dict[str, Any] = data

    def __repr__(self) -> str:
        return f"<AnalysisResult id={self.id} status={self.status}>"


class ChatReply:
    """Non-streaming chat reply (backend field: ``reply``)."""

    def __init__(self, data: dict[str, Any]):
        self.role: str = "assistant"
        self.content: str = str(data.get("reply") or data.get("content") or "")
        self.model: str = str(data.get("model") or "")
        self._raw: dict[str, Any] = data

    def __repr__(self) -> str:
        preview = self.content[:60] + "..." if len(self.content) > 60 else self.content
        return f"<ChatReply {preview}>"


class Session:
    """Chat session."""

    def __init__(self, data: dict[str, Any]):
        self.id: int = int(data.get("id") or 0)
        self.title: str = str(data.get("title") or "")
        self.model: str = str(data.get("model") or "")
        self._raw: dict[str, Any] = data

    def __repr__(self) -> str:
        return f"<Session id={self.id} title={self.title!r}>"


class DiagnosticClient:
    """Synchronous client for the AI Diagnostic Platform API."""

    def __init__(
        self,
        base_url: str = "http://localhost:8000/api/v1",
        timeout: float = 60.0,
    ):
        if not base_url.strip():
            raise ValueError("base_url must not be empty")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = httpx.Client(timeout=timeout)
        self._token: Optional[str] = None

    # ── Auth ────────────────────────────────────────────────

    def login(self, username: str, password: str) -> str:
        """Log in and install the returned bearer token on this client."""
        resp = self._client.post(
            f"{self.base_url}/auth/login",
            json={"username": username, "password": password},
        )
        resp.raise_for_status()
        token = str(resp.json().get("access_token") or "")
        if not token:
            raise RuntimeError("登录响应缺少 access_token")
        self.set_token(token)
        return token

    def set_token(self, token: str) -> None:
        """Set a caller-provided bearer token."""
        self._token = token
        self._client.headers["Authorization"] = f"Bearer {token}"

    # ── Logs ────────────────────────────────────────────────

    def upload_log(self, file_path: str | Path, description: str = "") -> dict[str, Any]:
        """Upload a log file and return the created log record."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"日志文件不存在: {file_path}")
        with path.open("rb") as f:
            resp = self._client.post(
                f"{self.base_url}/logs/upload",
                files={"file": (path.name, f)},
                data={"description": description},
            )
        resp.raise_for_status()
        return resp.json()

    def get_log(self, log_id: int) -> dict[str, Any]:
        """Get one log record."""
        resp = self._client.get(f"{self.base_url}/logs/{log_id}")
        resp.raise_for_status()
        return resp.json()

    # ── Analysis ────────────────────────────────────────────

    @staticmethod
    def _analysis_params(
        log_id: int,
        model: Optional[str],
        query: str,
        **extra: Any,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"log_id": log_id}
        if model:
            params["model"] = model
        if query:
            params["user_query"] = query
        params.update({key: value for key, value in extra.items() if value is not None})
        return params

    def run_analysis(
        self,
        log_id: int,
        model: Optional[str] = None,
        query: str = "",
    ) -> dict[str, Any]:
        """Run analysis synchronously (``POST /analyses/run``)."""
        resp = self._client.post(
            f"{self.base_url}/analyses/run",
            params=self._analysis_params(log_id, model, query),
        )
        resp.raise_for_status()
        return resp.json()

    def run_analysis_async(
        self,
        log_id: int,
        model: Optional[str] = None,
        query: str = "",
        *,
        request_id: Optional[str] = None,
        session_id: Optional[int] = None,
    ) -> dict[str, Any]:
        """Submit an asynchronous analysis and return its pending task."""
        resp = self._client.post(
            f"{self.base_url}/analyses/async",
            params=self._analysis_params(
                log_id,
                model,
                query,
                request_id=request_id,
                session_id=session_id,
            ),
        )
        resp.raise_for_status()
        return resp.json()

    def get_analysis(self, analysis_id: int) -> AnalysisResult:
        """Get the current analysis task state."""
        resp = self._client.get(f"{self.base_url}/analyses/{analysis_id}")
        resp.raise_for_status()
        return AnalysisResult(resp.json())

    def analyze_log(
        self,
        file_path: str | Path,
        model: Optional[str] = None,
        query: str = "请分析此日志中的错误",
        poll_interval: float = 2.0,
        max_wait: float = 120.0,
    ) -> AnalysisResult:
        """Upload a log, submit asynchronous analysis, and poll until terminal."""
        if poll_interval < 0 or max_wait < 0:
            raise ValueError("poll_interval and max_wait must be non-negative")

        upload_result = self.upload_log(file_path)
        log_id = upload_result.get("id")
        if not log_id:
            raise RuntimeError("上传失败：未返回日志 ID")

        task = self.run_analysis_async(int(log_id), model=model, query=query)
        analysis_id = task.get("id")
        if not analysis_id:
            raise RuntimeError("分析任务创建失败：未返回分析 ID")

        deadline = time.monotonic() + max_wait
        while True:
            result = self.get_analysis(int(analysis_id))
            if result.status in ("completed", "failed", "cancelled"):
                return result
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"分析超时（已等待 {max_wait} 秒）")
            time.sleep(min(poll_interval, remaining))

    # ── Chat ────────────────────────────────────────────────

    def create_session(
        self,
        title: str = "新对话",
        model: str = "deepseek-v4-flash",
    ) -> Session:
        """Create a chat session."""
        resp = self._client.post(
            f"{self.base_url}/chat-sessions",
            json={"title": title, "model": model},
        )
        resp.raise_for_status()
        return Session(resp.json())

    def list_sessions(self, page: int = 1, page_size: int = 20) -> list[Session]:
        """List the current user's chat sessions."""
        resp = self._client.get(
            f"{self.base_url}/chat-sessions",
            params={"page": page, "page_size": page_size},
        )
        resp.raise_for_status()
        data = resp.json()
        return [Session(item) for item in data.get("items", [])]

    def chat(
        self,
        session_id: int,
        message: str,
        model: str = "deepseek-v4-flash",
    ) -> ChatReply:
        """Send a non-streaming chat message (backend expects ``content``)."""
        resp = self._client.post(
            f"{self.base_url}/chat-sessions/{session_id}/chat",
            json={"content": message, "model": model},
        )
        resp.raise_for_status()
        return ChatReply(resp.json())

    def get_messages(self, session_id: int) -> list[dict[str, Any]]:
        """Get messages of the current user's session."""
        resp = self._client.get(f"{self.base_url}/chat-sessions/{session_id}/messages")
        resp.raise_for_status()
        return resp.json()

    # ── Knowledge ───────────────────────────────────────────

    def search_knowledge(self, query: str, limit: int = 10) -> dict[str, Any]:
        """Search knowledge documents (paginated response with ``items``)."""
        resp = self._client.get(
            f"{self.base_url}/knowledge/search",
            params={"q": query, "page": 1, "page_size": limit},
        )
        resp.raise_for_status()
        return resp.json()

    def create_knowledge(
        self,
        title: str,
        content: str,
        category: str = "note",
    ) -> dict[str, Any]:
        """Create a knowledge document."""
        resp = self._client.post(
            f"{self.base_url}/knowledge",
            json={"title": title, "content": content, "category": category},
        )
        resp.raise_for_status()
        return resp.json()

    # ── Search ──────────────────────────────────────────────

    def search(
        self,
        query: str,
        type: str = "all",
        limit: int = 20,
    ) -> dict[str, Any]:
        """Unified search across logs, knowledge, analyses, and chats."""
        resp = self._client.get(
            f"{self.base_url}/search",
            params={"q": query, "type": type, "limit": limit},
        )
        resp.raise_for_status()
        return resp.json()

    # ── Admin ───────────────────────────────────────────────

    def get_stats(self) -> dict[str, Any]:
        """Get dashboard statistics (requires ops/admin access)."""
        resp = self._client.get(f"{self.base_url}/admin/stats")
        resp.raise_for_status()
        return resp.json()

    # ── Cleanup ─────────────────────────────────────────────

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
