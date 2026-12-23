from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator
import re


class UserRegister(BaseModel):
    """Public self-registration payload.

    Only the three account fields are accepted. In particular there is no
    ``role`` field: unknown fields are ignored by Pydantic and the API always
    creates a regular ``user`` account.
    """

    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=12, max_length=128)
    email: Optional[str] = Field(default=None, max_length=100)

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        return _validate_password(v)


def _validate_password(v: str) -> str:
    if not re.search(r"[A-Z]", v):
        raise ValueError("密码必须包含大写字母")
    if not re.search(r"[a-z]", v):
        raise ValueError("密码必须包含小写字母")
    if not re.search(r"\d", v):
        raise ValueError("密码必须包含数字")
    if not re.search(r"[!@#$%^&*()_+\-=\[\]{};':\"\\|,.<>/?`~]", v):
        raise ValueError("密码必须包含特殊字符")
    return v


class UserCreate(BaseModel):
    """Admin creates a new user."""
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=12, max_length=128)
    role: str = Field(default="user")
    organization: Optional[str] = Field(default=None, max_length=100)
    is_active: bool = True

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        return _validate_password(v)

    @field_validator("role")
    @classmethod
    def validate_role(cls, v: str) -> str:
        allowed = {"user", "engineer", "admin", "developer"}
        if v not in allowed:
            raise ValueError(f"role 必须是 {sorted(allowed)} 之一")
        return v


class UserLogin(BaseModel):
    username: str
    password: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: Optional[str] = None
    role: str
    is_active: bool
    organization: Optional[str] = None
    created_at: Optional[datetime] = None
    # 角色默认之外的额外权限（只含与角色默认不同的格子，空 = 完全跟随角色默认）
    permissions: Optional[Dict[str, Dict[str, bool]]] = None
    # 「权限」列的摘要（角色默认 + 额外配置合并后的可读描述），由接口层计算填充
    permission_summary: Optional[Dict[str, Any]] = None


class UserListResponse(BaseModel):
    items: List[UserResponse]
    total: int
    page: int = 1
    page_size: int = 20


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class UserPermissionsUpdate(BaseModel):
    """更新单用户的额外权限矩阵。

    传入的是**完整生效矩阵**（``模块 → 动作 → bool``）；服务端与角色默认比对后，
    只把不同的格子落进 ``users.permissions``，其余沿用角色默认。缺省的格子按
    「沿用角色默认」处理，因此前端可以只提交有改动的部分。
    """

    permissions: Dict[str, Dict[str, bool]] = Field(default_factory=dict)

    @field_validator("permissions")
    @classmethod
    def validate_shape(cls, v: Dict[str, Dict[str, bool]]) -> Dict[str, Dict[str, bool]]:
        from app.services.auth.permission_service import ACTION_KEYS, MODULE_KEYS

        if not isinstance(v, dict):
            raise ValueError("permissions 必须是对象")
        for module, cell in v.items():
            if module not in MODULE_KEYS:
                raise ValueError(f"未知模块：{module}")
            if not isinstance(cell, dict):
                raise ValueError(f"模块 {module} 必须是对象")
            for action in cell:
                if action not in ACTION_KEYS:
                    raise ValueError(f"未知动作：{module}.{action}")
        return v


class UserPermissionsResponse(BaseModel):
    """权限配置界面所需的完整载荷（角色默认 + 额外配置 + 最终生效）。"""

    model_config = ConfigDict(from_attributes=True)

    user_id: Optional[int] = None
    username: Optional[str] = None
    role: str = ""
    modules: List[Dict[str, str]] = Field(default_factory=list)
    actions: List[Dict[str, str]] = Field(default_factory=list)
    role_defaults: Dict[str, Dict[str, bool]] = Field(default_factory=dict)
    extra: Dict[str, Dict[str, bool]] = Field(default_factory=dict)
    effective: Dict[str, Dict[str, bool]] = Field(default_factory=dict)
    summary: Dict[str, Any] = Field(default_factory=dict)
    editable: bool = True
