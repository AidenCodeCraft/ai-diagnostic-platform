"""Shared FastAPI dependencies — database session, auth, pagination.

Import this module instead of defining `get_db_session()` in every API file.
"""

from __future__ import annotations

from typing import Generator, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import session as session_module
from app.models import User
from app.services import AuthService


def get_db_session() -> Generator[Session, None, None]:
    """FastAPI dependency — yield a database session with automatic cleanup."""
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


def get_current_user_id(
    request: Request,
    db: Session = Depends(get_db_session),
) -> Optional[int]:
    """Extract user ID from JWT Bearer token (best-effort).

    Returns None if no valid token present — endpoints should handle this.
    """
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return AuthService(db).verify_token(auth[7:])
    return None


def require_auth(
    request: Request,
    db: Session = Depends(get_db_session),
) -> int:
    """FastAPI dependency — require valid JWT, raise 401 if missing/invalid."""
    user_id = get_current_user_id(request, db)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user_id


def require_role(*roles: str):
    """FastAPI dependency factory — require the current user to have one of `roles`.

    权限判定必须在后端完成：前端路由守卫（requiresAdmin）只是体验层，
    直接调用 API 时不可依赖。
    """

    def dependency(
        user_id: int = Depends(require_auth),
        db: Session = Depends(get_db_session),
    ) -> int:
        user = db.query(User).filter(User.id == user_id).first()
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="Authentication required")
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="需要管理员权限")
        return user_id

    return dependency


# 后台管理：admin / developer 均可
require_admin = require_role("admin", "developer")
# 高危操作：仅 developer（如删除用户）
require_developer = require_role("developer")


def get_current_user(
    user_id: int = Depends(require_auth),
    db: Session = Depends(get_db_session),
) -> User:
    """FastAPI dependency — 返回当前登录用户对象（用于审计记录操作人）。"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def _require_role_user(*roles: str):
    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="需要管理员权限")
        return user

    return dependency


require_admin_user = _require_role_user("admin", "developer")
require_developer_user = _require_role_user("developer")


def require_permission(module: str, action: str):
    """FastAPI dependency factory — 按「模块 × 动作」判定细粒度权限。

    权限来源是「角色默认档位 + 用户额外配置」的合并结果（见
    ``app.services.auth.permission_service``），不是只看角色名。
    ``admin``/``developer`` 默认即在各模块有权限，普通账号需由管理员在
    「用户管理 → 权限」里逐项加授。

    用法：``@router.get("", dependencies=[Depends(require_permission("runtime", "read"))])``
    """

    def dependency(
        user_id: int = Depends(require_auth),
        db: Session = Depends(get_db_session),
    ) -> int:
        from app.services.auth.permission_service import has_permission

        user = db.query(User).filter(User.id == user_id).first()
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="Authentication required")
        if not has_permission(user.role, user.permissions, module, action):
            raise HTTPException(status_code=403, detail="没有该模块的操作权限")
        return user_id

    return dependency


def require_permission_user(module: str, action: str):
    """同 ``require_permission``，但返回 User 对象（供审计记录操作人使用）。"""

    def dependency(
        user_id: int = Depends(require_auth),
        db: Session = Depends(get_db_session),
    ) -> User:
        from app.services.auth.permission_service import has_permission

        user = db.query(User).filter(User.id == user_id).first()
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="Authentication required")
        if not has_permission(user.role, user.permissions, module, action):
            raise HTTPException(status_code=403, detail="没有该模块的操作权限")
        return user

    return dependency


# HTTP 方法 → 权限动作的默认映射。用于在路由组级别一次性挂上细粒度权限，
# 而不必逐个端点写 ``require_permission(...)``。
_METHOD_ACTIONS = {
    "GET": "read",
    "HEAD": "read",
    "OPTIONS": "read",
    "POST": "create",
    "PUT": "update",
    "PATCH": "update",
    "DELETE": "delete",
}


def require_module_access(module: str, post_action: str = "create"):
    """按 HTTP 方法自动推断「模块 × 动作」并校验的依赖。

    替代 ``require_admin`` 挂在后台各路由组上：角色默认权限（admin/developer）
    照旧全通，而 ``engineer``/``user`` 只有在「用户管理 → 权限」里被单独加授
    对应格子后才能进入 —— 这就是权限配置的「保存生效」落点。

    ``post_action``：POST 默认视为「新增」，但「通过/驳回」这类动作本质是修改，
    可在挂载时传 ``post_action="update"``（例如用户反馈的审核端点）。
    """

    def dependency(
        request: Request,
        user_id: int = Depends(require_auth),
        db: Session = Depends(get_db_session),
    ) -> int:
        from app.services.auth.permission_service import has_permission

        action = _METHOD_ACTIONS.get(request.method.upper(), "read")
        if action == "create" and post_action != "create":
            action = post_action

        user = db.query(User).filter(User.id == user_id).first()
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="Authentication required")
        if not has_permission(user.role, user.permissions, module, action):
            raise HTTPException(status_code=403, detail="没有该模块的操作权限")
        return user_id

    return dependency
