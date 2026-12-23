"""Safe staging helpers for multipart uploads.

上传接口不得把客户端文件名拼入服务端路径。这里只从文件名提取白名单后缀，
实际文件始终写入新建的隔离临时目录，并使用随机名称；读取时按块累计大小。
"""

from __future__ import annotations

import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, Tuple
from uuid import uuid4

from fastapi import HTTPException, UploadFile

_COPY_CHUNK_BYTES = 1024 * 1024
_SAFE_SUFFIX_RE = re.compile(r"^\.[a-z0-9]{1,16}$")


def safe_original_filename(filename: Optional[str]) -> str:
    """Return a display-only basename without path components or control chars."""
    raw = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    raw = "".join(ch for ch in raw if ord(ch) >= 32 and ord(ch) != 127).strip()
    return raw[:180] or "upload"


def safe_original_stem(filename: Optional[str]) -> str:
    """Return a display title candidate derived from the client filename."""
    name = safe_original_filename(filename)
    stem = Path(name).stem.strip(" .")
    return stem[:120] or "upload"


def _safe_suffix(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return suffix if _SAFE_SUFFIX_RE.fullmatch(suffix) else ""


def read_upload_bytes(
    file: UploadFile,
    *,
    max_bytes: int,
    too_large_detail: str,
) -> bytes:
    """Read an upload in bounded chunks, failing before memory exceeds the cap."""
    limit = max(0, int(max_bytes))
    chunks = []
    total = 0
    while True:
        # Read one extra byte at the boundary so oversized input is detected
        # without buffering the remainder of the upload.
        chunk = file.file.read(min(_COPY_CHUNK_BYTES, limit - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=too_large_detail)
        chunks.append(chunk)
    return b"".join(chunks)


@contextmanager
def staged_upload(
    file: UploadFile,
    *,
    allowed_suffixes: Optional[Tuple[str, ...]],
    max_bytes: int,
    too_large_detail: str,
) -> Iterator[Tuple[Path, Path]]:
    """Stage an upload as ``<random>.<suffix>`` in a fresh private temp dir.

    Yields ``(directory, file_path)``. The entire directory is removed when
    the context exits, including when parsing or persistence raises.
    """
    name = safe_original_filename(file.filename)
    suffix = _safe_suffix(name)
    if allowed_suffixes is not None:
        allowed = tuple(s.lower() for s in allowed_suffixes)
        if suffix not in allowed:
            supported = ", ".join(allowed)
            raise HTTPException(
                status_code=400,
                detail=f"不支持的文件格式，仅支持：{supported}",
            )

    directory = Path(tempfile.mkdtemp(prefix="dsh-upload-"))
    try:
        staged_path = directory / f"{uuid4().hex}{suffix}"
        root = directory.resolve()
        if staged_path.resolve().parent != root:
            raise RuntimeError("staged upload escaped its temporary directory")
        limit = max(0, int(max_bytes))
        total = 0
        with staged_path.open("xb") as output:
            while True:
                chunk = file.file.read(
                    min(_COPY_CHUNK_BYTES, limit - total + 1)
                )
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise HTTPException(status_code=413, detail=too_large_detail)
                output.write(chunk)
        yield directory, staged_path
    finally:
        shutil.rmtree(directory, ignore_errors=True)
