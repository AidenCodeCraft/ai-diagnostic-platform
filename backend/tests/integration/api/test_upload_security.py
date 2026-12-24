"""Regression tests for bounded, isolated multipart upload handling."""

from __future__ import annotations

import io
import json
import tempfile
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile

from app.core import upload_staging
from app.core.upload_staging import staged_upload


def _multipart(filename: str, content: bytes, content_type: str = "text/plain"):
    return {"file": (filename, content, content_type)}


def test_staged_upload_ignores_client_path_and_cleans_directory(tmp_path, monkeypatch):
    created = []
    real_mkdtemp = tempfile.mkdtemp

    def tracked_mkdtemp(*args, **kwargs):
        kwargs["dir"] = str(tmp_path)
        directory = Path(real_mkdtemp(*args, **kwargs))
        created.append(directory)
        return str(directory)

    monkeypatch.setattr(upload_staging.tempfile, "mkdtemp", tracked_mkdtemp)
    upload = UploadFile(
        filename="../../outside/evil.md",
        file=io.BytesIO(b"# Hello\nbody"),
    )
    with staged_upload(
        upload,
        allowed_suffixes=(".md",),
        max_bytes=1024,
        too_large_detail="too large",
    ) as (directory, staged_path):
        assert staged_path.parent == directory
        assert staged_path.parent.resolve() == directory.resolve()
        assert staged_path.suffix == ".md"
        assert staged_path.name != "evil.md"
        assert staged_path.read_bytes() == b"# Hello\nbody"
        assert not (tmp_path / "outside" / "evil.md").exists()
        assert len(created) == 1
    assert not created[0].exists()


def test_staged_upload_rejects_oversize_before_yield_and_cleans(tmp_path, monkeypatch):
    created = []
    real_mkdtemp = tempfile.mkdtemp

    def tracked_mkdtemp(*args, **kwargs):
        kwargs["dir"] = str(tmp_path)
        directory = Path(real_mkdtemp(*args, **kwargs))
        created.append(directory)
        return str(directory)

    monkeypatch.setattr(upload_staging.tempfile, "mkdtemp", tracked_mkdtemp)
    upload = UploadFile(filename="small.txt", file=io.BytesIO(b"123456"))
    with pytest.raises(HTTPException) as exc_info:
        with staged_upload(
            upload,
            allowed_suffixes=(".txt",),
            max_bytes=5,
            too_large_detail="too large",
        ):
            raise AssertionError("oversized upload must not be yielded")
    assert exc_info.value.status_code == 413
    assert created and not created[0].exists()


def test_staged_upload_rejects_unsupported_suffix_without_creating_files(tmp_path):
    upload = UploadFile(filename="payload.exe", file=io.BytesIO(b"MZ"))
    with pytest.raises(HTTPException) as exc_info:
        with staged_upload(
            upload,
            allowed_suffixes=(".md", ".txt"),
            max_bytes=1024,
            too_large_detail="too large",
        ):
            raise AssertionError("unsupported upload must not be yielded")
    assert exc_info.value.status_code == 400


def test_parser_upload_handles_valid_log_and_refuses_path_escape(client, tmp_path):
    escaped = (tmp_path / "escaped.log").as_posix()
    response = client.post(
        "/api/v1/parser/parse-file",
        files=_multipart(
            escaped,
            b"2024-10-01 10:20:30 ERROR usb: device timeout while reading descriptor\n",
        ),
    )
    assert response.status_code == 200, response.text
    assert not Path(escaped).exists()

    rejected = client.post(
        "/api/v1/parser/parse-file",
        files=_multipart("payload.exe", b"MZ"),
    )
    assert rejected.status_code == 400


def test_knowledge_upload_is_randomized_and_bounded(client, tmp_path, monkeypatch):
    escaped = (tmp_path / "escaped.md").as_posix()
    response = client.post(
        "/api/v1/knowledge/upload",
        files=_multipart(escaped, b"# Imported title\nbody text", "text/markdown"),
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["title"] == "Imported title"
    assert "body text" in payload["content"]
    assert not Path(escaped).exists()

    import app.services.system.system_config as system_config

    cfg_file = tmp_path / "system_config.json"
    cfg_file.write_text(
        json.dumps({"system": {"max_upload_mb": 1}}), encoding="utf-8",
    )
    monkeypatch.setattr(system_config, "CONFIG_FILE", str(cfg_file))
    rejected = client.post(
        "/api/v1/knowledge/upload",
        files=_multipart("oversize.md", b"x" * (1024 * 1024 + 1)),
    )
    assert rejected.status_code == 413
    assert "1MB" in rejected.text and str(1024 * 1024) in rejected.text


def test_knowledge_image_upload_enforces_limit_without_loading_whole_body(
    client, tmp_path, monkeypatch,
):
    import app.services.system.system_config as system_config

    cfg_file = tmp_path / "system_config.json"
    cfg_file.write_text(
        json.dumps({"system": {"max_upload_mb": 1}}), encoding="utf-8",
    )
    monkeypatch.setattr(system_config, "CONFIG_FILE", str(cfg_file))
    response = client.post(
        "/api/v1/knowledge/images",
        files=_multipart(
            "pixel.png", b"\x89PNG\r\n\x1a\n" + b"0" * (1024 * 1024), "image/png",
        ),
    )
    assert response.status_code == 413
    assert "1MB" in response.text and str(1024 * 1024) in response.text


def test_document_image_ingest_cannot_read_outside_upload_dir(
    client, tmp_path, monkeypatch,
):
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"\x89PNG\r\n\x1a\nsecret")
    absolute = secret.as_posix()
    content = f"# Heading\n![leak]({absolute})"
    response = client.post(
        "/api/v1/knowledge/upload",
        files=_multipart("notes.md", content.encode(), "text/markdown"),
    )
    assert response.status_code == 201, response.text
    returned = response.json()["content"]
    assert absolute in returned
    assert "/api/v1/knowledge/images/" not in returned
