"""手机现场采集 → 电脑继续：一次性交接 API。

所有端点都要求登录（JWT Bearer）；owner 只取当前登录用户，请求体不能指定归属。
业务错误统一为 ``{"detail": {"code": "<机器可读码>", "message": "<中文提示>", ...}}``。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_auth
from app.services.chat.mobile_handoff_service import (
    HandoffError,
    MobileHandoffService,
)

router = APIRouter(prefix="/mobile-handoffs", tags=["mobile-handoff"])


class HandoffCreateRequest(BaseModel):
    """在手机端创建一张待电脑端领取的现场采集草稿。"""

    model_config = ConfigDict(extra="ignore")

    title: str = Field(..., min_length=1, max_length=200)
    # 自由文本：例如 chat / diagnose / field；服务端不强制枚举，以便后续扩展。
    input_type: str = Field(default="chat", min_length=1, max_length=32)
    # IT 设备型号 / 现场场景（都可选）。
    device_model: Optional[str] = Field(default=None, max_length=100)
    scene: Optional[str] = Field(default=None, max_length=200)
    summary: Optional[str] = Field(default=None, max_length=20_000)
    ocr_text: Optional[str] = Field(default=None, max_length=100_000)
    # 只引用当前用户已有材料，不复制原始文件。
    image_ids: List[int] = Field(default_factory=list, max_length=50)
    log_ids: List[int] = Field(default_factory=list, max_length=20)
    analysis_ids: List[int] = Field(default_factory=list, max_length=20)
    # 任意 JSON 对象（序列化后上限 16 KB），随领取快照原样返回。
    metadata: Optional[Dict[str, Any]] = None

    @field_validator("title", "input_type")
    @classmethod
    def _required_trim(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value

    @field_validator("device_model", "scene", "summary", "ocr_text")
    @classmethod
    def _optional_trim(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        return value or None


class HandoffClaimRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str = Field(..., min_length=1, max_length=32)

    @field_validator("code")
    @classmethod
    def _trim_code(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("领取码不能为空")
        return value


def _http(exc: HandoffError, db: Session) -> HTTPException:
    # 业务错误可能伴随未提交事务；回滚不影响已经提交的失败次数等数据。
    try:
        db.rollback()
    except Exception:  # noqa: BLE001 - 清理失败不覆盖业务错误
        pass
    detail: Dict[str, Any] = {"code": exc.code, "message": exc.message}
    detail.update(exc.extra)
    return HTTPException(status_code=exc.status_code, detail=detail)


@router.post("", status_code=201)
def create_handoff(
    body: HandoffCreateRequest,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """创建交接草稿：响应里的 ``code`` 只在这里返回一次。"""
    try:
        return MobileHandoffService(db).create_handoff(
            user_id,
            title=body.title,
            input_type=body.input_type,
            device_model=body.device_model,
            scene=body.scene,
            summary=body.summary,
            ocr_text=body.ocr_text,
            image_ids=body.image_ids,
            log_ids=body.log_ids,
            analysis_ids=body.analysis_ids,
            metadata=body.metadata,
        )
    except HandoffError as exc:
        raise _http(exc, db) from exc


@router.get("")
def list_pending_handoffs(
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """当前用户未领取、未撤销、未过期的待接收列表；不含 payload/码/哈希。"""
    try:
        return MobileHandoffService(db).list_pending(user_id, limit=limit)
    except HandoffError as exc:
        raise _http(exc, db) from exc


@router.post("/{handoff_id}/claim")
def claim_handoff(
    handoff_id: str = Path(..., min_length=1, max_length=64),
    body: HandoffClaimRequest = ...,
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """凭一次性码领取；只成功一次，返回可新建草稿/会话的完整快照。"""
    try:
        return MobileHandoffService(db).claim(handoff_id, user_id, body.code)
    except HandoffError as exc:
        raise _http(exc, db) from exc


@router.post("/{handoff_id}/revoke")
def revoke_handoff(
    handoff_id: str = Path(..., min_length=1, max_length=64),
    db: Session = Depends(get_db_session),
    user_id: int = Depends(require_auth),
) -> Dict[str, Any]:
    """撤销本人尚未领取的交接；重复撤销幂等返回首次撤销时间。"""
    try:
        return MobileHandoffService(db).revoke(handoff_id, user_id)
    except HandoffError as exc:
        raise _http(exc, db) from exc
