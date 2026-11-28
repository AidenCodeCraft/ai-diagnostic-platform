"""按知识库关键字流式定位日志上下文。

设计目标（对应 100MB 级日志）：
  - 不把全文读入内存，按块读取、逐行匹配，内存只保留上下文环形缓冲；
  - 只输出「关键字命中行 + 前后 N 行」的片段，而不是整份日志；
  - 命中数量与字符总量都有硬上限，避免超长日志拖垮分析。

与 ``KnowledgeLogLocator`` 的区别：后者针对单个诊断剧本、对已在内存中的
行列表做判定；本模块面向「先用知识库拿到一组关键字，再在文件里找上下文」。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Sequence

from app.core.logging_config import get_logger

logger = get_logger(__name__)

DEFAULT_CONTEXT_LINES = 2
DEFAULT_MAX_HITS = 60
DEFAULT_MAX_CHARS = 20_000
DEFAULT_CHUNK_SIZE = 1024 * 1024
MAX_LINE_CHARS = 320
# 单次扫描的硬上限，防止异常大文件把一次请求拖成分钟级
MAX_SCAN_BYTES = 256 * 1024 * 1024


@dataclass
class KeywordContext:
    """一次关键字定位的结果。"""

    snippets: List[str] = field(default_factory=list)
    hit_lines: List[int] = field(default_factory=list)
    matched_keywords: List[str] = field(default_factory=list)
    scanned_lines: int = 0
    scanned_bytes: int = 0
    truncated: bool = False
    before: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.snippets)

    @property
    def hit_count(self) -> int:
        return len(self.hit_lines)


class KeywordContextLocator:
    """流式扫描日志文件，返回关键字命中处的上下文片段。"""

    def __init__(
        self,
        context_lines: int = DEFAULT_CONTEXT_LINES,
        max_hits: int = DEFAULT_MAX_HITS,
        max_chars: int = DEFAULT_MAX_CHARS,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> None:
        self.context_lines = max(0, int(context_lines))
        self.max_hits = max(1, int(max_hits))
        self.max_chars = max(200, int(max_chars))
        self.chunk_size = max(4096, int(chunk_size))

    def locate(
        self,
        file_path: str | Path,
        keywords: Iterable[str],
        *,
        before: bool = False,
        limit_bytes: int | None = None,
    ) -> KeywordContext:
        """在日志中定位关键字上下文。

        ``before=True`` 表示只关心文件开头（例如上传响应、版本号、启动状态），
        此时可用 ``limit_bytes`` 把扫描范围限制在前若干字节，避免整文件扫描。
        ``limit_bytes=None`` 时最多扫描 ``MAX_SCAN_BYTES``。
        """
        keys = self._normalize_keywords(keywords)
        result = KeywordContext()
        if not keys:
            return result

        path = Path(file_path)
        if not path.exists():
            logger.warning("[KeywordLocator] file not found: %s", path)
            return result

        scan_limit = MAX_SCAN_BYTES if limit_bytes is None else max(0, int(limit_bytes))
        if before and limit_bytes is None:
            scan_limit = MAX_SCAN_BYTES
        result.before = bool(before)

        previous: deque[tuple[int, str]] = deque(maxlen=self.context_lines)
        emitted_until = 0
        last_emitted = 0
        total_chars = 0
        line_no = 0
        carry = b""

        def emit(number: int, text: str) -> bool:
            """写入一行；返回 False 表示达到字符上限。"""
            nonlocal last_emitted, total_chars
            stripped = text.strip()
            if not stripped:
                return True
            if number <= last_emitted:
                return True
            if number - last_emitted > 1 and last_emitted > 0:
                result.snippets.append(f"... (跳过 {number - last_emitted - 1} 行) ...")
            snippet = f"[行{number}] {stripped[:MAX_LINE_CHARS]}"
            result.snippets.append(snippet)
            last_emitted = number
            total_chars += len(snippet)
            return total_chars < self.max_chars

        try:
            with path.open("rb") as handle:
                while result.scanned_bytes < scan_limit:
                    remaining = scan_limit - result.scanned_bytes
                    chunk = handle.read(min(self.chunk_size, remaining))
                    if not chunk:
                        break
                    result.scanned_bytes += len(chunk)
                    data = carry + chunk
                    parts = data.split(b"\n")
                    carry = parts.pop()
                    for raw in parts:
                        line_no += 1
                        line = raw.decode("utf-8", errors="replace")
                        matched = self._match(line, keys)
                        if matched:
                            result.hit_lines.append(line_no)
                            result.matched_keywords.append(matched)
                            emitted_until = max(emitted_until, line_no + self.context_lines)
                            for prev_no, prev_text in previous:
                                if not emit(prev_no, prev_text):
                                    result.truncated = True
                                    break
                            previous.clear()
                            if not emit(line_no, line):
                                result.truncated = True
                                break
                        elif line_no <= emitted_until:
                            if not emit(line_no, line):
                                result.truncated = True
                                break
                        else:
                            previous.append((line_no, line))
                        if result.truncated or result.hit_count >= self.max_hits:
                            break
                    if result.truncated or result.hit_count >= self.max_hits:
                        break
                else:
                    if carry and carry.strip():
                        line_no += 1
                        line = carry.decode("utf-8", errors="replace")
                        if self._match(line, keys):
                            result.hit_lines.append(line_no)
                            for prev_no, prev_text in previous:
                                emit(prev_no, prev_text)
                            emit(line_no, line)
        except OSError as exc:  # pragma: no cover - 文件系统异常
            logger.warning("[KeywordLocator] read failed: %s", exc)
            return result

        result.scanned_lines = line_no
        if result.hit_count >= self.max_hits:
            result.truncated = True
        logger.info(
            "[KeywordLocator] hits=%d scanned_lines=%d bytes=%d chars=%d truncated=%s",
            result.hit_count, result.scanned_lines, result.scanned_bytes,
            total_chars, result.truncated,
        )
        return result

    @staticmethod
    def _normalize_keywords(keywords: Iterable[str]) -> List[str]:
        normalized: List[str] = []
        seen: set[str] = set()
        for keyword in keywords:
            text = str(keyword or "").strip()
            if len(text) < 2:
                continue
            lowered = text.lower()
            if lowered in seen:
                continue
            seen.add(lowered)
            normalized.append(lowered)
        return normalized

    @staticmethod
    def _match(line: str, keys: Sequence[str]) -> str:
        lowered = line.lower()
        for key in keys:
            if key in lowered:
                return key
        return ""
