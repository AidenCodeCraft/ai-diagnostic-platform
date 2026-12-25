"""Admin dashboard API — aggregated statistics and system config."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import (
    require_admin,
    require_admin_user,
    require_auth,
    require_module_access,
)
from app.core.config import settings
from app.database import session as session_module
from app.models import User, Log, Analysis, KnowledgeDocument
from app.services.knowledge.provider_registry import (
    configured_model_entries,
    is_mock_model_identifier,
)
from app.services.system.audit_log import record_operation


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(prefix="/admin", tags=["admin"])

CONFIG_FILE = os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "raw", "system_config.json")


def _load_config() -> Dict[str, Any]:
    try:
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_config(config: Dict[str, Any]):
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)


def _mask_api_key(key: str) -> str:
    """脱敏 API Key：仅保留前 3 位与后 4 位。"""
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:3]}****{key[-4:]}"


def _is_masked(key: str) -> bool:
    """判断传入值是否为脱敏占位（含 ****）。"""
    return "****" in (key or "")


def _find_existing_key(old_models: list, index: int, model_name: Any) -> str:
    """按索引优先、模型标识兜底，取回已保存的明文 key。"""
    if index < len(old_models):
        key = str(old_models[index].get("api_key") or "")
        if key:
            return key
    for old in old_models:
        if old.get("model") == model_name:
            key = str(old.get("api_key") or "")
            if key:
                return key
    return ""


_VISION_HINTS = (
    "vision", "-vl", "vl-", "gpt-4o", "gpt-4.1", "gpt-5", "gemini", "claude", "omni",
)


def _apply_unique_default(models: list) -> list:
    """至多一个 isDefault=true：多个 true 保留第一个 true；全 false 时默认第一个。"""
    if not models:
        return models
    first_true = next(
        (idx for idx, item in enumerate(models) if bool(item.get("isDefault"))), 0,
    )
    for idx, item in enumerate(models):
        item["isDefault"] = idx == first_true
    return models


def _readable_models(raw_models: Any) -> list:
    """读取侧净化：过滤空标识与历史 Mock 条目，返回副本并保证唯一默认。"""
    models: list = []
    for item in raw_models or []:
        if not isinstance(item, dict):
            continue
        model = dict(item)
        value = str(model.get("model") or "").strip()
        if not value:
            continue
        model["model"] = value
        if is_mock_model_identifier(value) or is_mock_model_identifier(model.get("provider")):
            continue
        models.append(model)
    return _apply_unique_default(models)


def _validated_models(body: Dict[str, Any]) -> list:
    """保存侧校验：模型标识(value)非空，且默认模型唯一。"""
    raw_models = body.get("models")
    if not isinstance(raw_models, list):
        raise HTTPException(status_code=400, detail="models 必须为列表")
    models: list = []
    for item in raw_models:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="模型配置格式不正确")
        model = dict(item)
        value = str(model.get("model") or "").strip()
        if not value:
            raise HTTPException(status_code=400, detail="模型标识（model）不能为空")
        provider = str(model.get("provider") or "").strip().lower()
        if is_mock_model_identifier(value) or is_mock_model_identifier(provider):
            raise HTTPException(status_code=400, detail="Mock 演示模型已下线，请配置真实可用的大模型")
        model["model"] = value
        models.append(model)
    return _apply_unique_default(models)


def _capabilities(model: Dict[str, Any]) -> Dict[str, Any]:
    """模型能力字段：配置显式提供则透传，否则按 provider/模型名合理推导。"""
    value = str(model.get("model") or "").strip()
    provider = str(model.get("provider") or "").strip().lower()
    low = value.lower()

    explicit_ready = model.get("production_ready")
    if isinstance(explicit_ready, bool):
        production_ready = explicit_ready
    elif provider in ("deepseek", "openai_compatible", "openai", "anthropic"):
        production_ready = True
    else:
        # 未知/空 provider：只有能按 deepseek 前缀路由的模型才是真实 provider
        production_ready = not provider and low.startswith("deepseek")

    explicit_vision = model.get("supports_vision")
    if isinstance(explicit_vision, bool):
        supports_vision = explicit_vision
    else:
        supports_vision = any(hint in low for hint in _VISION_HINTS)

    context_window: Optional[int] = None
    raw_window = model.get("context_window")
    if isinstance(raw_window, (int, float)) and not isinstance(raw_window, bool):
        if raw_window > 0:
            context_window = int(raw_window)
    elif isinstance(raw_window, str):
        try:
            parsed = int(raw_window.strip())
            if parsed > 0:
                context_window = parsed
        except ValueError:
            context_window = None

    return {
        "supports_vision": supports_vision,
        "production_ready": production_ready,
        "context_window": context_window,
    }


def _model_payload(model: Dict[str, Any]) -> Dict[str, Any]:
    value = str(model.get("model") or "").strip()
    return {
        "label": str(model.get("name") or model.get("label") or value or "Unknown"),
        "value": value,
        "isDefault": bool(model.get("isDefault", False)),
        **_capabilities(model),
    }


@router.get("/stats", dependencies=[Depends(require_module_access("ops"))])
def get_stats(
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """Get aggregated system statistics for the admin dashboard."""
    now = datetime.now(timezone.utc)

    total_users = db.query(func.count(User.id)).scalar() or 0
    total_logs = db.query(func.count(Log.id)).scalar() or 0
    total_analyses = db.query(func.count(Analysis.id)).scalar() or 0
    total_knowledge = db.query(func.count(KnowledgeDocument.id)).scalar() or 0

    completed = db.query(func.count(Analysis.id)).filter(Analysis.status == "completed").scalar() or 0
    failed = db.query(func.count(Analysis.id)).filter(Analysis.status == "failed").scalar() or 0

    seven_days_ago = now - timedelta(days=7)
    recent = (
        db.query(func.date(Analysis.created_at), func.count(Analysis.id))
        .filter(Analysis.created_at >= seven_days_ago)
        .group_by(func.date(Analysis.created_at))
        .order_by(func.date(Analysis.created_at))
        .all()
    )
    analysis_trend = [{"date": str(d), "count": c} for d, c in recent]

    total_log_size = db.query(func.sum(Log.size)).scalar() or 0

    from app.services.system.concurrency import chat_gate

    return {
        "active_chat_streams": chat_gate.inflight,
        "total_users": total_users,
        "total_logs": total_logs,
        "total_analyses": total_analyses,
        "total_knowledge": total_knowledge,
        "analysis_completed": completed,
        "analysis_failed": failed,
        "analysis_trend": analysis_trend,
        "total_log_size_bytes": total_log_size,
    }


@router.get("/audit-logs", dependencies=[Depends(require_module_access("ops"))])
def list_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    action: Optional[str] = Query(default=None),
    operator: Optional[str] = Query(default=None),
    result: Optional[str] = Query(default=None),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """后台管理操作审计记录（按时间倒序）。"""
    from app.services.system.audit_log import list_operations

    return list_operations(
        db, page=page, page_size=page_size,
        action=action, operator=operator, result=result,
    )


@router.get("/config/llm", dependencies=[Depends(require_module_access("ops"))])
def get_llm_config():
    """Get saved LLM configuration (supports multiple models).

    api_key 一律脱敏返回，避免通过接口泄露明文密钥。
    """
    config = _load_config()
    
    llm_cfg = config.get("llm")
    raw_models: Any = None
    if isinstance(llm_cfg, dict) and isinstance(llm_cfg.get("models"), list):
        raw_models = llm_cfg["models"]
    elif isinstance(llm_cfg, dict) and llm_cfg.get("model") and llm_cfg.get("provider"):
        raw_models = [{
            "name": llm_cfg.get("name") or llm_cfg.get("model"),
            "provider": llm_cfg.get("provider"),
            "model": llm_cfg.get("model"),
            "api_key": llm_cfg.get("api_key") or "",
            "base_url": llm_cfg.get("base_url") or "",
            "isDefault": True,
        }]
    models = _readable_models(raw_models)
    # 环境变量优先级高于文件配置
    env_key = os.getenv("DEEPSEEK_API_KEY", "")
    if env_key:
        for model in models:
            if model.get("provider") == "deepseek" and not model.get("api_key"):
                model["api_key"] = env_key
    for model in models:
        model["api_key"] = _mask_api_key(str(model.get("api_key") or ""))
    return {"models": models}


@router.put("/config/llm", dependencies=[Depends(require_module_access("ops"))])
def save_llm_config(
    body: Dict[str, Any],
    request: Request,
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_admin_user),
):
    """Save LLM configuration (supports multiple models).

    收到空值或脱敏占位（含 ****）时沿用已保存的 key，避免把掩码写回配置。
    """
    config = _load_config()
    old_llm = config.get("llm") or {}
    old_models = old_llm.get("models") or []

    # 新格式：保存多模型配置
    if "models" in body:
        models = _validated_models(body)
        for idx, model in enumerate(models):
            key = str(model.get("api_key") or "")
            if key and not _is_masked(key):
                continue
            model["api_key"] = _find_existing_key(old_models, idx, model.get("model"))
        config["llm"] = {"models": models}
    else:
        # 兼容旧格式（单模型）
        legacy_provider = str(body.get("provider") or "deepseek").strip()
        legacy_model = str(body.get("model") or "").strip() or "deepseek-v4-flash"
        if is_mock_model_identifier(legacy_provider) or is_mock_model_identifier(legacy_model):
            raise HTTPException(status_code=400, detail="Mock 演示模型已下线，请配置真实可用的大模型")
        key = str(body.get("api_key") or "")
        if not key or _is_masked(key):
            key = str(old_llm.get("api_key") or "")
        config["llm"] = {
            "provider": legacy_provider,
            "api_key": key,
            "base_url": body.get("base_url", "https://api.deepseek.com"),
            "model": legacy_model,
        }
    
    _save_config(config)
    record_operation(
        db, operator, "config.llm.save",
        target_type="llm_config",
        detail={"models": [str(m.get("model") or "") for m in (config["llm"].get("models") or [])]},
        request=request,
    )
    return {"ok": True, "message": "LLM 配置已保存"}


PROVIDER_MODEL_CATALOG: Dict[str, Dict[str, Any]] = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "models": [
            {"value": "deepseek-v4-flash", "label": "deepseek-v4-flash", "recommended": True},
            {"value": "deepseek-v4-pro", "label": "deepseek-v4-pro"},
            {"value": "deepseek-chat", "label": "deepseek-chat"},
            {"value": "deepseek-reasoner", "label": "deepseek-reasoner"},
        ],
    },
    "openai_compatible": {
        "label": "OpenAI 兼容",
        "base_url": "https://api.openai.com/v1",
        "models": [
            {"value": "gpt-4o", "label": "gpt-4o"},
            {"value": "gpt-4o-mini", "label": "gpt-4o-mini"},
            {"value": "qwen-max", "label": "qwen-max"},
            {"value": "qwen-plus", "label": "qwen-plus"},
            {"value": "glm-4-plus", "label": "glm-4-plus"},
        ],
    },
}


@router.get("/config/llm/providers", dependencies=[Depends(require_module_access("ops"))])
def get_llm_providers() -> Dict[str, Any]:
    """供应商及其可用模型清单（后台管理「LLM 配置」下拉的数据源）。

    只提供常见模型作为建议，前端下拉仍允许手动输入其他模型标识。
    """
    return {
        "providers": [
            {
                "value": key,
                "label": item["label"],
                "base_url": item["base_url"],
                "models": item["models"],
            }
            for key, item in PROVIDER_MODEL_CATALOG.items()
        ]
    }


@router.get("/config/llm/models", dependencies=[Depends(require_auth)])
def get_available_models():
    """Get list of configured models for selection in chat interface."""
    config = _load_config()
    llm = config.get("llm") if isinstance(config, dict) else None
    raw_models = llm.get("models") if isinstance(llm, dict) else None
    if isinstance(raw_models, list):
        models = _readable_models(raw_models)
    elif isinstance(llm, dict) and llm.get("model") and llm.get("provider"):
        models = _readable_models([{
            "name": llm.get("name") or llm.get("model"),
            "provider": llm.get("provider"),
            "model": llm.get("model"),
            "isDefault": True,
        }])
    else:
        models = []
    if models:
        return {"models": [_model_payload(m) for m in models]}

    # 空状态不注入 Mock 或假的 DeepSeek 条目，只展示真实部署环境显式指定的模型。
    runtime = str(getattr(settings, "LLM_PROVIDER", "") or "").strip()
    if runtime == "deepseek":
        runtime_model = str(settings.DEEPSEEK_MODEL or "deepseek-chat").strip()
        return {"models": [_model_payload({
            "name": runtime_model, "provider": "deepseek", "model": runtime_model, "isDefault": True,
        })]}
    if runtime and not is_mock_model_identifier(runtime):
        return {"models": [_model_payload({
            "name": runtime, "provider": runtime, "model": runtime, "isDefault": True,
        })]}
    return {"models": [], "message": "尚未配置真实可用的大模型"}


@router.get("/config/system", dependencies=[Depends(require_auth)])
def get_system_config():
    """Get system parameters (snake_case keys)."""
    from app.services.system.system_config import get_system_config as load_system_config
    return load_system_config()


@router.put("/config/system", dependencies=[Depends(require_module_access("ops"))])
def save_system_config(
    body: Dict[str, Any],
    request: Request,
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_admin_user),
):
    """Save system parameters. Accepts snake_case keys (camelCase tolerated)."""
    from app.services.system.system_config import KEY_ALIASES, normalize

    config = _load_config()
    raw = dict(config.get("system") or {})
    for key, value in body.items():
        canonical = KEY_ALIASES.get(key, key)
        if canonical == "max_upload_mb":
            invalid_detail = "max_upload_mb 必须为 1-1024 的整数"
            if isinstance(value, bool):
                raise HTTPException(status_code=400, detail=invalid_detail)
            try:
                numeric = int(value)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=invalid_detail)
            if isinstance(value, float) and not value.is_integer():
                raise HTTPException(status_code=400, detail=invalid_detail)
            if numeric < 1 or numeric > 1024:
                raise HTTPException(status_code=400, detail=invalid_detail)
            value = numeric
        raw[canonical] = value
    config["system"] = normalize(raw)
    _save_config(config)
    record_operation(
        db, operator, "config.system.save",
        target_type="system_config",
        detail={"keys": sorted(body.keys())},
        request=request,
    )
    return {"ok": True, "message": "系统参数已保存", "config": config["system"]}


@router.get("/config/token-pricing", dependencies=[Depends(require_module_access("ops"))])
def get_token_pricing() -> Dict[str, Any]:
    """token 单价目录与解析规则说明。

    后台管理「费用」页用它展示：
    - 自动获取到的各供应商/模型单价（元 / 百万 token）
    - 单价来源、更新频率、取不到价格时的降级方式

    单价统一来自内置价格目录，不再读取系统参数里的手工单价（该项已移除）。
    """
    from app.services.system import model_pricing

    catalog = model_pricing.catalog_snapshot()
    return {
        "peak_windows": model_pricing.peak_windows_text(),
        "peak_rule": (
            "北京时间周一至周五 09:00-12:00、14:00-18:00 为高峰时段；其余时段"
            "（工作日其余小时、周末及法定节假日全天）为空闲时段，空闲价为高峰价的一半。"
        ),
        "catalog": catalog,
        "sources": {
            "catalog": "内置价格目录（命中模型标识或别名时使用）",
            "provider": "该供应商的代表档位（模型标识未收录时使用）",
            "default": "内置默认单价（供应商也不在目录中时回退）",
        },
        "notes": {
            "source": "DeepSeek 官方定价页 https://api-docs.deepseek.com/zh-cn/quick_start/pricing",
            "update_frequency": "随镜像发布的静态目录，构建/升级后台服务时更新；运行期按 24 小时缓存解析结果",
            "fallback": "模型未收录 → 用该供应商代表档位；供应商也不认识 → 回退内置默认（输入 2 / 输出 8 元每百万 token）",
        },
    }
