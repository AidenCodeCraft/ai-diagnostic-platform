"""上传限额公开配置（单一来源：系统参数 max_upload_mb）。"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter

from app.services.system.system_config import get_upload_policy

router = APIRouter(prefix="/config", tags=["config"])


@router.get("/upload-policy")
def read_upload_policy() -> Dict[str, Any]:
    """返回当前生效的上传限额（无需鉴权，前端上传前读取）。"""
    return get_upload_policy()
