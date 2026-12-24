"""上传限额单一来源与公开 upload-policy 路由。"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.system.upload_policy import router
from app.services.system.system_config import get_upload_policy


def test_public_router_exposes_policy_without_auth(tmp_path, monkeypatch):
    import app.services.system.system_config as system_config

    cfg_file = tmp_path / "system_config.json"
    cfg_file.write_text('{"system": {"max_upload_mb": 7}}', encoding="utf-8")
    monkeypatch.setattr(system_config, "CONFIG_FILE", str(cfg_file))

    assert router.prefix == "/config"
    app = FastAPI()
    app.include_router(router)
    resp = TestClient(app).get("/config/upload-policy")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload == get_upload_policy()
    assert payload["max_upload_mb"] == 7
    assert payload["max_upload_bytes"] == 7 * 1024 * 1024
    assert payload["max_image_size_mb"] == 7
    assert payload["max_image_bytes"] == 7 * 1024 * 1024
    assert payload["max_chunk_size_mb"] == 8
    assert payload["max_chunk_size_bytes"] == 8 * 1024 * 1024
    assert payload["max_chat_images"] == 5
    assert payload["accepted_chat_extensions"] == [".log", ".txt", ".zip", ".md"]
    assert payload["accepted_screenshot_types"] == ["image/png", "image/jpeg", "image/webp"]
