from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String

from app.database.base import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(50), unique=True, nullable=False)
    email = Column(String(100), unique=True, nullable=True)
    password_hash = Column(String(255), nullable=True)
    role = Column(String(20), default="engineer")  # admin / engineer / user / developer
    is_active = Column(Boolean, default=True)
    organization = Column(String(100), nullable=True)  # 企业/单位（自由文本，不关联组织表）
    theme = Column(String(20), nullable=True)  # 用户主题偏好：light / dark / system（空=未设置）
    # 角色默认之外的额外权限，形如 {"runtime": {"read": true, "delete": false}}。
    # 只记录与角色默认不同的格子；空表示完全跟随角色默认（见 permission_service）。
    permissions = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
