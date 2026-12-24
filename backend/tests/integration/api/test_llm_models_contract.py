"""LLM 模型选择接口契约：唯一默认、能力字段、mock 运行时真实回退。"""

import json

import app.api.admin as admin_module
from app.core.config import settings


def _isolate(monkeypatch, tmp_path):
    cfg_file = tmp_path / "system_config.json"
    monkeypatch.setattr(admin_module, "CONFIG_FILE", str(cfg_file))
    return cfg_file


def test_empty_config_with_mock_runtime_returns_mock_demo(
    client, engineer_headers, tmp_path, monkeypatch,
):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")

    resp = client.get("/api/v1/admin/config/llm/models", headers=engineer_headers)

    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "models": [{
            "label": "Mock 演示模型（非真实诊断）",
            "value": "mock",
            "isDefault": True,
            "is_mock": True,
            "supports_vision": False,
            "production_ready": False,
            "context_window": None,
        }],
    }


def test_empty_config_with_deepseek_runtime_returns_capability_fields(
    client, engineer_headers, tmp_path, monkeypatch,
):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "deepseek")

    resp = client.get("/api/v1/admin/config/llm/models", headers=engineer_headers)

    assert resp.status_code == 200, resp.text
    models = resp.json()["models"]
    assert [m["value"] for m in models] == ["deepseek-v4-flash", "deepseek-v4-pro"]
    assert [m["isDefault"] for m in models] == [True, False]
    for model in models:
        assert set(model) == {
            "label", "value", "isDefault", "is_mock",
            "supports_vision", "production_ready", "context_window",
        }
        assert model["is_mock"] is False
        assert model["production_ready"] is True
        assert model["supports_vision"] is False
        assert model["context_window"] is None


def test_configured_capabilities_passthrough_and_defaults_unique(
    client, admin_headers, tmp_path, monkeypatch,
):
    cfg_file = _isolate(monkeypatch, tmp_path)
    resp = client.put(
        "/api/v1/admin/config/llm",
        json={"models": [
            {"name": "DeepSeek Flash", "provider": "deepseek", "model": "deepseek-v4-flash"},
            {
                "name": "Vision One", "provider": "deepseek", "model": "deepseek-vl2",
                "isDefault": True, "supports_vision": True, "production_ready": False,
                "context_window": "64000",
            },
            {
                "name": "GPT 4o", "provider": "openai_compatible", "model": "gpt-4o",
                "isDefault": True, "context_window": 128000,
            },
            {
                "name": "Custom Mock", "provider": "mock", "model": "custom-mock",
                "is_mock": True, "production_ready": False,
            },
        ]},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text

    got = client.get("/api/v1/admin/config/llm/models", headers=admin_headers)
    assert got.status_code == 200, got.text
    models = got.json()["models"]
    assert [m["value"] for m in models] == [
        "deepseek-v4-flash", "deepseek-vl2", "gpt-4o", "custom-mock",
    ]
    # 多个 true 保留第一个（索引 1），其余降为 false
    assert [m["isDefault"] for m in models] == [False, True, False, False]

    flash, vision, gpt, custom = models
    assert flash["is_mock"] is False
    assert flash["production_ready"] is True
    assert flash["supports_vision"] is False
    assert flash["context_window"] is None

    assert vision["supports_vision"] is True
    assert vision["production_ready"] is False
    assert vision["context_window"] == 64000

    assert gpt["supports_vision"] is True
    assert gpt["production_ready"] is True
    assert gpt["context_window"] == 128000

    assert custom["is_mock"] is True
    assert custom["production_ready"] is False
    assert custom["supports_vision"] is False
    assert custom["context_window"] is None

    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert [m["isDefault"] for m in raw["llm"]["models"]] == [False, True, False, False]


def test_no_true_default_falls_back_to_first(
    client, admin_headers, tmp_path, monkeypatch,
):
    cfg_file = _isolate(monkeypatch, tmp_path)
    resp = client.put(
        "/api/v1/admin/config/llm",
        json={"models": [
            {"name": "A", "provider": "mock", "model": "model-a", "isDefault": False},
            {"name": "B", "provider": "deepseek", "model": "model-b", "isDefault": False},
        ]},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    models = client.get(
        "/api/v1/admin/config/llm/models", headers=admin_headers,
    ).json()["models"]
    assert [m["isDefault"] for m in models] == [True, False]
    assert models[0]["is_mock"] is True
    assert models[1]["is_mock"] is False
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert [m["isDefault"] for m in raw["llm"]["models"]] == [True, False]


def test_blank_model_value_rejected_and_values_trimmed(
    client, admin_headers, tmp_path, monkeypatch,
):
    cfg_file = _isolate(monkeypatch, tmp_path)
    rejected = client.put(
        "/api/v1/admin/config/llm",
        json={"models": [{"name": "Bad", "provider": "deepseek", "model": "   "}]},
        headers=admin_headers,
    )
    assert rejected.status_code == 400
    assert "model" in rejected.json()["detail"]
    assert not cfg_file.exists(), "校验失败不得写入配置"

    saved = client.put(
        "/api/v1/admin/config/llm",
        json={"models": [
            {"name": "Flash", "provider": "deepseek", "model": " deepseek-v4-flash "},
        ]},
        headers=admin_headers,
    )
    assert saved.status_code == 200, saved.text
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert raw["llm"]["models"][0]["model"] == "deepseek-v4-flash"
    assert raw["llm"]["models"][0]["isDefault"] is True
    models = client.get(
        "/api/v1/admin/config/llm/models", headers=admin_headers,
    ).json()["models"]
    assert models[0]["value"] == "deepseek-v4-flash"


def test_config_read_skips_blank_model_and_masks_key(
    client, admin_headers, tmp_path, monkeypatch,
):
    cfg_file = _isolate(monkeypatch, tmp_path)
    cfg_file.write_text(json.dumps({"llm": {"models": [
        {"name": "Bad", "provider": "deepseek", "model": "  "},
        {"name": "Good", "provider": "deepseek", "model": "deepseek-v4-flash",
         "api_key": "sk-secret-12345678", "isDefault": False},
    ]}}), encoding="utf-8")

    admin_view = client.get("/api/v1/admin/config/llm", headers=admin_headers)
    assert admin_view.status_code == 200, admin_view.text
    models = admin_view.json()["models"]
    assert [m["model"] for m in models] == ["deepseek-v4-flash"]
    assert models[0]["isDefault"] is True
    assert "****" in models[0]["api_key"]

    public_view = client.get("/api/v1/admin/config/llm/models", headers=admin_headers)
    assert public_view.status_code == 200, public_view.text
    assert [m["value"] for m in public_view.json()["models"]] == ["deepseek-v4-flash"]


def test_legacy_blank_model_falls_back_to_default(
    client, admin_headers, tmp_path, monkeypatch,
):
    cfg_file = _isolate(monkeypatch, tmp_path)
    resp = client.put(
        "/api/v1/admin/config/llm",
        json={"provider": "deepseek", "model": "   "},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert raw["llm"]["model"] == "deepseek-v4-flash"
