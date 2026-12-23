"""User management API — CRUD with search and pagination (admin only)."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import (
    require_admin_user, require_developer, require_developer_user, require_module_access,
)
from app.database import session as session_module
from app.models import (
    AgentTask, Analysis, ApiKey, ChatImageUpload, ChatSession, ClientLogEntry,
    GoldenSample, Log, SampleReview, User,
)
from app.schemas import (
    UserCreate, UserResponse, UserListResponse,
    UserPermissionsUpdate, UserPermissionsResponse,
)
from app.services import AuthService
from app.services.auth.permission_service import (
    diff_from_role,
    matrix_payload,
    normalize_extra,
    role_defaults,
    summarize,
)
from app.services.system.audit_log import record_operation

logger = logging.getLogger(__name__)


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


router = APIRouter(
    prefix="/users",
    tags=["users"],
    dependencies=[Depends(require_module_access("ops"))],
)


def _serialize_user(user: User) -> Dict[str, Any]:
    """ORM → 响应字典，附带「权限」列所需的摘要。

    额外权限只存与角色默认不同的格子；摘要（``permission_summary``）给出
    已授权格数、加授/收回格数与一句可读文案，前端「权限」列直接渲染即可。
    """
    extra = normalize_extra(getattr(user, "permissions", None))
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
        "organization": user.organization,
        "created_at": user.created_at,
        "permissions": extra or None,
        "permission_summary": summarize(user.role, extra),
    }


WEAK_PASSWORDS = {
    "password", "123456", "12345678", "qwerty", "abc123",
    "password123", "admin123", "letmein", "welcome", "monkey",
    "dragon", "master", "123456789", "football", "iloveyou",
    "trustno1", "sunshine", "princess", "123123", "admin",
}

VALID_ROLES = {"user", "engineer", "admin", "developer"}


def _is_developer(user: User) -> bool:
    return (user.role or "").strip().lower() == "developer"


def _assert_role_management_allowed(operator: User, target: Optional[User] = None, new_role: Optional[str] = None) -> None:
    """超级角色只能由超级角色授予或修改，防止管理员自我提权/接管。"""
    if new_role is not None and new_role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail="无效的用户角色")
    if not _is_developer(operator):
        if new_role == "developer":
            raise HTTPException(status_code=403, detail="只有开发角色可以授予开发者角色")
        if target is not None and _is_developer(target):
            raise HTTPException(status_code=403, detail="只有开发角色可以修改开发者账号")


@router.post("", response_model=UserResponse, status_code=201)
def create_user(
    body: UserCreate,
    request: Request,
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_admin_user),
) -> Any:
    """Create a new user (admin only)."""
    _assert_role_management_allowed(operator, new_role=body.role)
    # Check weak password
    pw_lower = body.password.lower()
    if pw_lower in WEAK_PASSWORDS:
        raise HTTPException(status_code=400, detail="密码过于简单，请使用更复杂的密码")
    if body.username.lower() in pw_lower or pw_lower in body.username.lower():
        raise HTTPException(status_code=400, detail="密码不能与用户名相同")

    # Check duplicate username
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(status_code=400, detail="用户名已存在")

    # Hash password and create user
    user = User(
        username=body.username,
        password_hash=AuthService._hash_password(body.password),
        role=body.role,
        organization=body.organization,
        is_active=body.is_active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    record_operation(
        db, operator, "user.create", target_type="user", target_id=user.id,
        detail={"username": user.username, "role": user.role}, request=request,
    )
    return _serialize_user(user)


@router.get("", response_model=UserListResponse)
def list_users(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    search: Optional[str] = Query(default=None),
    role: Optional[str] = Query(default=None),
    is_active: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """List users with search and filters."""
    query = db.query(User)

    if search:
        pattern = f"%{search}%"
        query = query.filter(User.username.ilike(pattern))
    if role:
        query = query.filter(User.role == role)
    if is_active is not None:
        query = query.filter(User.is_active == is_active)

    total = query.count()
    items = (
        query.order_by(User.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    return {
        "items": [_serialize_user(u) for u in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.put("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    body: Dict[str, Any],
    request: Request,
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_admin_user),
) -> Any:
    """Update user fields."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    _assert_role_management_allowed(operator, target=user, new_role=body.get("role"))
    if user.id == operator.id:
        if "role" in body and body["role"] != operator.role:
            raise HTTPException(status_code=400, detail="不能修改当前登录账号的角色")
        if "is_active" in body and body["is_active"] is False:
            raise HTTPException(status_code=400, detail="不能停用当前登录账号")
    if "is_active" in body and not isinstance(body["is_active"], bool):
        raise HTTPException(status_code=400, detail="is_active 必须是布尔值")

    updatable_fields = ("role", "is_active", "organization")
    for field in updatable_fields:
        if field in body:
            setattr(user, field, body[field])

    # 支持密码修改：编辑模式下若传入新密码，则更新密码哈希
    if "password" in body and body["password"]:
        pw = str(body["password"])
        pw_lower = pw.lower()
        if pw_lower in WEAK_PASSWORDS:
            raise HTTPException(status_code=400, detail="密码过于简单，请使用更复杂的密码")
        if user.username.lower() in pw_lower or pw_lower in user.username.lower():
            raise HTTPException(status_code=400, detail="密码不能与用户名相同")
        if len(pw) < 12:
            raise HTTPException(status_code=400, detail="密码至少12位")
        user.password_hash = AuthService._hash_password(pw)  # type: ignore[assignment]

    db.commit()
    db.refresh(user)
    record_operation(
        db, operator, "user.update", target_type="user", target_id=user.id,
        detail={
            "username": user.username,
            "fields": sorted(body.keys()),
            "role": user.role,
            "is_active": user.is_active,
            "password_changed": bool(body.get("password")),
        },
        request=request,
    )
    return _serialize_user(user)


@router.get("/{user_id}/permissions", response_model=UserPermissionsResponse)
def get_user_permissions(
    user_id: int,
    db: Session = Depends(get_db_session),
) -> Any:
    """读取某用户的权限配置（角色默认 + 额外配置 + 最终生效矩阵）。"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    payload = matrix_payload(user.role, getattr(user, "permissions", None))
    payload["user_id"] = user.id
    payload["username"] = user.username
    return payload


@router.put("/{user_id}/permissions", response_model=UserPermissionsResponse)
def update_user_permissions(
    user_id: int,
    body: UserPermissionsUpdate,
    request: Request,
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_admin_user),
) -> Any:
    """保存某用户的额外权限。

    规则：
    * 提交的是**完整生效矩阵**；服务端与角色默认逐格比对，只把不同的格子写进
      ``users.permissions``，因此改角色后未被显式覆盖的格子会自动跟随新角色；
    * ``developer`` 是超级角色，始终全权，不接受额外配置（400）；
    * 只保留已知模块/动作，未提交的格子按「沿用角色默认」处理。
    """
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if not _is_developer(operator) and _is_developer(user):
        raise HTTPException(status_code=403, detail="只有开发角色可以修改开发者账号权限")
    if (user.role or "").strip().lower() == "developer":
        raise HTTPException(status_code=400, detail="开发角色默认拥有全部权限，无需单独配置")

    submitted = body.permissions or {}
    # 以角色默认为底，把提交值逐格覆盖上去 → 得到目标生效矩阵
    target = role_defaults(user.role)
    for module, actions in normalize_extra(submitted).items():
        target[module].update(actions)
    extra = diff_from_role(user.role, target)

    user.permissions = extra or None  # type: ignore[assignment]
    db.commit()
    db.refresh(user)
    record_operation(
        db, operator, "user.permissions", target_type="user", target_id=user.id,
        detail={
            "username": user.username,
            "role": user.role,
            "granted": summarize(user.role, extra)["granted"],
            "extra": extra,
        },
        request=request,
    )
    payload = matrix_payload(user.role, extra)
    payload["user_id"] = user.id
    payload["username"] = user.username
    return payload


@router.delete("/{user_id}", status_code=204, dependencies=[Depends(require_developer)])
def delete_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db_session),
    operator: User = Depends(require_developer_user),
):
    """Delete a user. Only developer role can perform this action."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.id == operator.id:
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")

    username = user.username
    try:
        # 先清理/解除引用再删用户。历史迁移里的外键没有 ON DELETE 规则，
        # 直接 delete 会触发 ForeignKeyViolation → 500（线上 client_log_entries
        # 是实际触发点）。这里显式处理，避免依赖各环境约束是否带级联。
        db.execute(delete(ApiKey).where(ApiKey.user_id == user_id))
        db.execute(update(ChatSession).where(ChatSession.user_id == user_id).values(user_id=None))
        db.execute(update(ChatImageUpload).where(ChatImageUpload.user_id == user_id).values(user_id=None))
        db.execute(update(Log).where(Log.upload_user_id == user_id).values(upload_user_id=None))
        db.execute(update(Analysis).where(Analysis.owner_id == user_id).values(owner_id=None))
        db.execute(update(AgentTask).where(AgentTask.owner_id == user_id).values(owner_id=None))
        db.execute(update(ClientLogEntry).where(ClientLogEntry.user_id == user_id).values(user_id=None))
        db.execute(update(GoldenSample).where(GoldenSample.submitted_by == user_id).values(submitted_by=None))
        db.execute(update(GoldenSample).where(GoldenSample.approved_by == user_id).values(approved_by=None))
        db.execute(update(SampleReview).where(SampleReview.actor_id == user_id).values(actor_id=None))
        db.delete(user)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logger.warning("[users] delete user %s blocked by FK: %s", user_id, exc)
        raise HTTPException(
            status_code=409, detail="该用户仍被其他数据引用，无法删除",
        ) from exc

    record_operation(
        db, operator, "user.delete", target_type="user", target_id=user_id,
        detail={"username": username}, request=request,
    )
    return None
