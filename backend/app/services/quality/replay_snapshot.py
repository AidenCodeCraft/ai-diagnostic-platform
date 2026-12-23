"""黄金集证据快照 — 让一条样本在日志被 ILM 清掉之后仍然可重放。

问题：回归样本的期望是「在这份日志的某个时段、这几行里看出了这个故障」。日志
走 30 天 ILM 清理，清掉之后样本就只剩一句问题和一个期望结论——既没法重放，
也没法解释当初为什么这么判。

做法：在样本定稿时，把「判定所依据的那点东西」抄一份到独立桶：
  - 期望章节的**正文原文**（知识库改版后原文会变，抄一份才对得上当时的判定）；
  - 日志证据**文本切片**（按行号范围截取，不是整份日志——整份日志几十 MB，
    而证据通常只有几十行）；
  - 检索轨迹的关键字段（候选、模式、耗时），用于复盘「当时检索到了什么」。

存储独立于日志桶（`MINIO_SNAPSHOT_BUCKET`），因此不受日志 ILM 影响；MinIO
不可用时回退本地 `SNAPSHOT_DIR`，单机开发无需对象存储也能跑通。

纪律：
  - 快照是**只写不覆盖**的：同一 key 重复写会拿到新 key（带内容哈希后缀），
    否则一份旧样本的快照会被后来的同名写入悄悄替换；
  - 任何失败都只记日志、返回 None，不阻断样本落库（证据是增强项，不是前置条件）。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging_config import get_logger

logger = get_logger(__name__)

# 单条快照里日志切片的总字符上限：证据只需要那几行，抄整份日志既慢又没必要
_MAX_LOG_SLICE_CHARS = 120_000
# 单个证据块最多向前后各扩多少行（给命中行留上下文）
_BLOCK_CONTEXT_LINES = 5
# 读取端只接受服务端签发的键格式；旧版裸绝对路径一律不作为读取入口。
_SNAPSHOT_KEY_RE = re.compile(r"^golden/(?:unbound|[0-9]+)/[0-9a-f]{12}\.json$")
_MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024


def _bucket() -> str:
    return str(getattr(settings, "MINIO_SNAPSHOT_BUCKET", "replay-snapshots") or "replay-snapshots")


def _local_root() -> Path:
    root = Path(str(getattr(settings, "SNAPSHOT_DIR", "data/replay_snapshots")))
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[3] / root
    return root


def _client():
    """MinIO 客户端；未启用或不可用时返回 None（由调用方回退本地）。"""
    if not bool(getattr(settings, "MINIO_ENABLED", False)):
        return None
    try:
        from minio import Minio

        client = Minio(
            str(settings.MINIO_ENDPOINT),
            access_key=str(settings.MINIO_ACCESS_KEY),
            secret_key=str(settings.MINIO_SECRET_KEY),
            secure=bool(settings.MINIO_SECURE),
        )
        bucket = _bucket()
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
        return client
    except Exception as exc:  # noqa: BLE001 - 回退本地
        logger.warning("[snapshot] MinIO 不可用，回退本地: %s", exc)
        return None


# ----------------------------------------------------------------------
# 组装快照内容
# ----------------------------------------------------------------------


def _expected_section_text(db: Session, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """抄下期望章节的正文原文（知识库改版后原文会变）。"""
    from app.models import KnowledgeDocument, KnowledgeSection

    frozen: List[Dict[str, Any]] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        doc_id = entry.get("doc_id")
        if doc_id is None:
            continue
        try:
            doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.id == int(doc_id)).first()
        except (TypeError, ValueError):
            continue
        if doc is None:
            continue

        wanted = str(entry.get("section") or "").strip()
        section = None
        if wanted:
            section = (
                db.query(KnowledgeSection)
                .filter(
                    KnowledgeSection.doc_id == doc.id,
                    KnowledgeSection.title == wanted,
                )
                .first()
            )
            if section is None:
                section = (
                    db.query(KnowledgeSection)
                    .filter(
                        KnowledgeSection.doc_id == doc.id,
                        KnowledgeSection.section_key == wanted,
                    )
                    .first()
                )

        frozen.append({
            "doc_id": doc.id,
            "doc_title": doc.title,
            "doc_category": doc.category,
            "doc_updated_at": doc.updated_at.isoformat() if doc.updated_at else None,
            "section": wanted or None,
            "section_key": getattr(section, "section_key", None),
            "section_title": getattr(section, "title", None),
            # 章节正文优先；章节没建索引时退回整篇正文的前 8000 字符
            "text": (getattr(section, "content", None) or str(doc.content or ""))[:8000],
        })
    return frozen


def _log_slice(db: Session, log_id: Optional[int], blocks: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """按行号范围从原日志截取证据片段。

    行号来自轨迹的 `log_blocks.blocks[].line_start/line_end`；日志已删除或读不到
    时返回状态说明而不是抛异常——「证据没了」本身也是需要记录下来的一条事实。
    """
    if not log_id:
        return None

    from app.models import Log
    from app.services.diagnostics.log_storage import LogStorage

    log = db.query(Log).filter(Log.id == int(log_id)).first()
    if log is None:
        return {"status": "log_row_missing", "log_id": log_id}

    storage = LogStorage()
    try:
        path = storage.materialize(str(log.file_path))
    except Exception as exc:  # noqa: BLE001 - 证据读不到不该阻断落库
        return {"status": "log_unreadable", "log_id": log_id, "error": str(exc)[:200]}

    if not Path(path).exists():
        return {"status": "log_file_missing", "log_id": log_id, "reference": str(log.file_path)}

    ranges = []
    for block in (blocks or {}).get("blocks") or []:
        if not isinstance(block, dict):
            continue
        start = block.get("line_start")
        end = block.get("line_end")
        if start is None or end is None:
            continue
        ranges.append((int(start), int(end)))

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError as exc:
        return {"status": "log_unreadable", "log_id": log_id, "error": str(exc)[:200]}

    total = len(lines)
    if not ranges:
        # 没有行号就抄头尾各一小段：至少能证明「这份日志长什么样」
        ranges = [(1, min(200, total))] if total else []

    slices: List[Dict[str, Any]] = []
    used = 0
    for start, end in ranges:
        low = max(1, start - _BLOCK_CONTEXT_LINES)
        high = min(total, end + _BLOCK_CONTEXT_LINES)
        if low > high:
            continue
        text = "".join(f"{n}: {lines[n - 1]}" for n in range(low, high + 1))
        if used + len(text) > _MAX_LOG_SLICE_CHARS:
            text = text[: max(0, _MAX_LOG_SLICE_CHARS - used)]
        if not text:
            break
        used += len(text)
        slices.append({"line_start": low, "line_end": high, "text": text})
        if used >= _MAX_LOG_SLICE_CHARS:
            break

    return {
        "status": "ok",
        "log_id": log.id,
        "filename": log.filename,
        "total_lines": total,
        "slices": slices,
    }


def build_snapshot(
    db: Session,
    *,
    sample_id: Optional[int] = None,
    question: Optional[str] = None,
    kb_expected: Optional[List[Dict[str, Any]]] = None,
    slots: Optional[Dict[str, Any]] = None,
    trace_id: Optional[int] = None,
) -> Dict[str, Any]:
    """组装一份证据快照（纯字典，不写存储）。"""
    from app.models import RetrievalTrace

    trace = None
    if trace_id is not None:
        trace = db.query(RetrievalTrace).filter(RetrievalTrace.id == int(trace_id)).first()
    if trace is not None:
        question = question or trace.question
        slots = slots or trace.slots

    payload: Dict[str, Any] = {
        "schema": "golden-replay-snapshot/1",
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "sample_id": sample_id,
        "trace_id": trace.id if trace is not None else trace_id,
        "question": question,
        "slots": slots,
        "kb_expected": kb_expected,
        "kb_evidence": _expected_section_text(db, kb_expected or []),
        "retrieval": None,
        "log_evidence": None,
    }

    if trace is not None:
        payload["retrieval"] = {
            "conclusion": trace.conclusion,
            "kb_candidates": trace.kb_candidates,
            "log_patterns": trace.log_patterns,
            "timings": trace.timings,
            "pipeline_version": trace.pipeline_version,
            "kb_version": trace.kb_version,
            "prompt_version": trace.prompt_version,
        }
        payload["log_evidence"] = _log_slice(db, trace.log_id, trace.log_blocks)

    return payload


# ----------------------------------------------------------------------
# 存取
# ----------------------------------------------------------------------


def _object_key(payload: Dict[str, Any], sample_id: Optional[int]) -> str:
    """对象键 = 样本 id + 内容哈希。

    带内容哈希是为了「不覆盖」：同一条样本重拍快照会得到新键，旧键保留，
    这样排障时还能看到当时被判定的那一版证据。
    """
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    digest = hashlib.sha256(body).hexdigest()[:12]
    prefix = f"golden/{sample_id if sample_id is not None else 'unbound'}"
    return f"{prefix}/{digest}.json"


def save_snapshot(payload: Dict[str, Any], *, sample_id: Optional[int] = None) -> Optional[str]:
    """写快照；返回引用（`minio://bucket/key` 或 `local://key`），失败返回 None。

    本地引用刻意用 `local://` 前缀 + 相对键，而不是绝对路径：绝对路径把「快照
    在哪台机器、哪个目录」写死进了样本，回填脚本在宿主机跑出来的 `G:\\...` 引用
    在容器里读不到（实测踩过），换个部署目录同样读不到。相对键由 `_local_root()`
    在读取时解析，引用本身与运行位置无关。
    """
    key = _object_key(payload, sample_id)
    body = json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    content_type = "application/json"

    client = _client()
    if client is not None:
        try:
            client.put_object(
                _bucket(), key, io.BytesIO(body), len(body), content_type=content_type,
            )
            return f"minio://{_bucket()}/{key}"
        except Exception as exc:  # noqa: BLE001 - 回退本地
            logger.warning("[snapshot] 写入 MinIO 失败，回退本地: %s", exc)

    try:
        path = _local_root() / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        return f"local://{key}"
    except OSError as exc:
        logger.warning("[snapshot] 写入本地失败: %s", exc)
        return None


def load_snapshot(reference: str) -> Optional[Dict[str, Any]]:
    """按服务端签发的引用读回快照；非法引用、越界、超限或损坏返回 None。"""
    reference = str(reference or "")
    if not reference:
        return None

    body: Optional[bytes] = None
    if reference.startswith("minio://"):
        rest = reference[len("minio://"):]
        bucket, _, key = rest.partition("/")
        if bucket != _bucket() or not _SNAPSHOT_KEY_RE.fullmatch(key):
            return None
        client = _client()
        if client is None:
            return None
        try:
            response = client.get_object(bucket, key)
            try:
                body = response.read(_MAX_SNAPSHOT_BYTES + 1)
            finally:
                response.close()
                response.release_conn()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[snapshot] 读取 MinIO 快照失败: %s", exc)
            return None
    else:
        if not reference.startswith("local://"):
            return None
        key = reference[len("local://"):]
        if not _SNAPSHOT_KEY_RE.fullmatch(key):
            return None
        try:
            root = _local_root().resolve()
            path = (root / key).resolve()
            # resolve 会解开符号链接；最终文件必须仍在快照根目录内且是普通文件。
            if not path.is_relative_to(root) or not path.is_file():
                return None
            if path.stat().st_size > _MAX_SNAPSHOT_BYTES:
                return None
            with path.open("rb") as handle:
                body = handle.read(_MAX_SNAPSHOT_BYTES + 1)
        except (OSError, RuntimeError, ValueError):
            return None

    if body is None or len(body) > _MAX_SNAPSHOT_BYTES:
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        logger.warning("[snapshot] 快照解析失败: %s", exc)
        return None
    return payload if isinstance(payload, dict) else None


def capture_for_sample(
    db: Session,
    *,
    sample_id: int,
    question: Optional[str],
    kb_expected: Optional[List[Dict[str, Any]]],
    slots: Optional[Dict[str, Any]],
    trace_id: Optional[int] = None,
) -> Optional[str]:
    """给一条样本拍快照并返回引用；任何失败只记日志、返回 None。"""
    try:
        payload = build_snapshot(
            db,
            sample_id=sample_id,
            question=question,
            kb_expected=kb_expected,
            slots=slots,
            trace_id=trace_id,
        )
        return save_snapshot(payload, sample_id=sample_id)
    except Exception:  # noqa: BLE001 - 证据是增强项，不允许阻断样本落库
        logger.warning("[snapshot] 拍快照失败 sample=%s", sample_id, exc_info=True)
        return None
