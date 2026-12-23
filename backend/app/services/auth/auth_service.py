"""Authentication service — login with brute-force protection, JWT management."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging_config import get_logger
from app.models import User, LoginAttempt

logger = get_logger(__name__)


class AuthService:
    """Handles login with MAC-based brute-force protection and JWT tokens."""

    # 生产默认值/占位符不能作为 JWT 签名密钥使用。
    _WEAK_SECRET_MARKERS = (
        "change_me",
        "change-me",
        "change in production",
        "secret-change",
        "not-for-production",
        "local-dev",
    )

    # Brute-force parameters
    INITIAL_MAX_ATTEMPTS = 5       # 前 5 次错误后锁定
    INITIAL_LOCK_MINUTES = 20      # 首次锁定 20 分钟
    CYCLE_LOCK_MINUTES = 60        # 循环锁定 1 小时
    CYCLE_ATTEMPTS = 1             # 循环阶段每次解锁仅 1 次尝试

    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------
    # Login (with brute-force protection)
    # ------------------------------------------------------------------

    def login(self, username: str, password: str, mac_address: str) -> Dict[str, Any]:
        """Login with MAC-based brute-force protection.

        Raises ValueError with specific messages for different failure modes.
        """
        now = datetime.now(timezone.utc)

        # 1. Check brute-force lock
        lock_error = self._check_lock(mac_address, now)
        if lock_error:
            raise ValueError(lock_error)

        # 2. Verify credentials
        user = self.db.query(User).filter(User.username == username).first()
        if not user or not self._verify_password(password, user.password_hash or ""):  # type: ignore[arg-type]
            self._record_failure(mac_address, username, now)
            logger.warning("Login failed: username=%s mac=%s", username, mac_address[:8])
            raise ValueError("用户名或密码错误")

        if not user.is_active:  # type: ignore[truthy-function]
            logger.warning("Login rejected: user=%s is inactive", username)
            raise ValueError("账户已禁用")

        # 3. Success — clear all attempt records for this MAC
        self._clear_attempts(mac_address)

        logger.info("Login successful: user=%s role=%s", user.username, user.role)

        return {
            "access_token": self._create_token(user),
            "token_type": "bearer",
            "user": user,
        }

    # ------------------------------------------------------------------
    # Register
    # ------------------------------------------------------------------

    def register(self, username: str, password: str, role: str = "user") -> Dict[str, Any]:
        """Register a new user and return a JWT token.

        Raises ValueError if username already exists.
        """
        # 公开注册只能创建普通用户；管理员建号走管理 API，不经过此入口。
        if role != "user":
            raise ValueError("公开注册只能创建普通用户")
        existing = self.db.query(User).filter(User.username == username).first()
        if existing:
            raise ValueError("用户名已存在")

        password_hash = self._hash_password(password)
        user = User(
            username=username,
            password_hash=password_hash,
            role=role,
            is_active=True,
        )
        self.db.add(user)
        self.db.commit()
        self.db.refresh(user)

        logger.info("User registered: username=%s role=%s", user.username, user.role)

        return {
            "access_token": self._create_token(user),
            "token_type": "bearer",
            "user": user,
        }

    # ------------------------------------------------------------------
    # Brute-force protection
    # ------------------------------------------------------------------

    def _check_lock(self, mac_address: str, now: datetime) -> Optional[str]:
        """Check if MAC is currently locked. Returns error message or None."""
        record = (
            self.db.query(LoginAttempt)
            .filter(LoginAttempt.mac_address == mac_address)
            .order_by(LoginAttempt.locked_until.desc())
            .first()
        )

        if not record or not record.locked_until:  # type: ignore[truthy-function]
            return None

        # Ensure locked_until is timezone-aware for comparison
        locked: datetime = record.locked_until  # type: ignore[assignment]
        if locked.tzinfo is None:
            locked = locked.replace(tzinfo=timezone.utc)

        if now < locked:  # type: ignore[operator]
            remaining = int((locked - now).total_seconds() / 60)
            return f"登录已被锁定，请在 {remaining} 分钟后重试"

        return None

    def _record_failure(self, mac_address: str, username: str, now: datetime):
        """Record a failed login attempt and apply lock if needed."""
        record = (
            self.db.query(LoginAttempt)
            .filter(LoginAttempt.mac_address == mac_address)
            .order_by(LoginAttempt.id.desc())
            .first()
        )

        if not record:
            # First failure for this MAC
            record = LoginAttempt(
                mac_address=mac_address,
                username=username,
                attempt_count=1,
                cycle_phase=0,
                last_attempt_at=now,
            )
            self.db.add(record)
        else:
            # If previously locked and now expired, this is the "1 attempt" in cycle phase
            locked: Optional[datetime] = record.locked_until  # type: ignore[assignment]
            if locked is not None and locked.tzinfo is None:
                locked = locked.replace(tzinfo=timezone.utc)
            was_locked = locked is not None and locked <= now

            if was_locked and record.cycle_phase > 0:  # type: ignore[operator]
                # Cycle phase: this was the 1 allowed attempt — failed → lock again
                setattr(record, 'attempt_count', 1)
                setattr(record, 'locked_until', now + timedelta(minutes=self.CYCLE_LOCK_MINUTES))
                setattr(record, 'last_attempt_at', now)
            else:
                record.attempt_count += 1  # type: ignore[assignment]
                record.last_attempt_at = now  # type: ignore[assignment]

                if record.cycle_phase == 0 and record.attempt_count >= self.INITIAL_MAX_ATTEMPTS:  # type: ignore[operator]
                    # Initial phase: 5th failure → lock 20 min, enter cycle phase
                    setattr(record, 'locked_until', now + timedelta(minutes=self.INITIAL_LOCK_MINUTES))
                    setattr(record, 'cycle_phase', 1)
                elif record.cycle_phase > 0 and record.attempt_count >= self.CYCLE_ATTEMPTS:  # type: ignore[operator]
                    # Already in cycle: re-lock for 1 hour
                    setattr(record, 'locked_until', now + timedelta(minutes=self.CYCLE_LOCK_MINUTES))

        self.db.commit()

    def _clear_attempts(self, mac_address: str):
        """Clear all attempt records after successful login."""
        self.db.query(LoginAttempt).filter(
            LoginAttempt.mac_address == mac_address
        ).delete()
        self.db.commit()

    # ------------------------------------------------------------------
    # Token
    # ------------------------------------------------------------------

    def verify_token(self, token: str) -> Optional[int]:
        try:
            payload = self._decode_token(token)
            exp = payload.get("exp", 0)
            if exp < time.time():
                return None
            return payload.get("user_id")
        except Exception:
            return None

    # ------------------------------------------------------------------
    # JWT (pure Python, no external deps)
    # ------------------------------------------------------------------

    def _create_token(self, user: User) -> str:
        header = {"alg": "HS256", "typ": "JWT"}
        payload = {
            "user_id": user.id,
            "username": user.username,
            "role": user.role,
            "exp": int(time.time()) + 86400,
            "iat": int(time.time()),
        }
        return self._encode(header, payload)

    def _decode_token(self, token: str) -> Dict[str, Any]:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("invalid token format")
        header_b64, payload_b64, sig_b64 = parts
        try:
            header = json.loads(self._b64url_decode(header_b64).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("invalid token header") from exc
        if not isinstance(header, dict) or header.get("alg") != "HS256" or header.get("typ") != "JWT":
            raise ValueError("unsupported token header")

        expected_sig = self._sign(header_b64 + "." + payload_b64)
        if not hmac.compare_digest(expected_sig, self._b64url_decode(sig_b64)):
            raise ValueError("invalid signature")

        payload_json = self._b64url_decode(payload_b64).decode("utf-8")
        payload = json.loads(payload_json)
        if not isinstance(payload, dict):
            raise ValueError("invalid token payload")
        user_id = payload.get("user_id")
        exp = payload.get("exp")
        if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
            raise ValueError("invalid user_id")
        if not isinstance(exp, (int, float)) or isinstance(exp, bool):
            raise ValueError("invalid exp")
        return payload

    def _encode(self, header: dict, payload: dict) -> str:
        header_b64 = self._b64url_encode(json.dumps(header).encode())
        payload_b64 = self._b64url_encode(json.dumps(payload).encode())
        sig = self._sign(header_b64 + "." + payload_b64)
        sig_b64 = self._b64url_encode(sig)
        return header_b64 + "." + payload_b64 + "." + sig_b64

    def _sign(self, data: str) -> bytes:
        return hmac.new(self._get_secret().encode(), data.encode(), hashlib.sha256).digest()

    def _get_secret(self) -> str:
        # config.Settings loads JWT_SECRET from the environment/.env; reading
        # os.environ as a fallback also supports tests and worker processes
        # that only set the environment variable.
        secret = (os.getenv("JWT_SECRET") or str(getattr(settings, "JWT_SECRET", "") or "")).strip()
        lowered = secret.lower()
        if (
            not secret
            or len(secret.encode("utf-8")) < 32
            or any(marker in lowered for marker in self._WEAK_SECRET_MARKERS)
        ):
            raise RuntimeError(
                "JWT_SECRET 未配置或强度不足：请在上线前配置至少 32 字节的随机密钥（不得使用占位符）"
            )
        return secret

    @classmethod
    def validate_configuration(cls) -> None:
        """Fail fast at service startup when JWT signing is not configured."""
        cls.__new__(cls)._get_secret()

    @staticmethod
    def _b64url_encode(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    @staticmethod
    def _b64url_decode(data: str) -> bytes:
        padding = 4 - len(data) % 4
        if padding != 4:
            data += "=" * padding
        return base64.urlsafe_b64decode(data)

    # ------------------------------------------------------------------
    # Password hashing (PBKDF2-SHA256)
    # ------------------------------------------------------------------

    @staticmethod
    def _hash_password(password: str) -> str:
        salt = os.urandom(16)
        hashed = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100000)
        return salt.hex() + ":" + hashed.hex()

    @staticmethod
    def _verify_password(password: str, stored: str) -> bool:
        try:
            salt_hex, hash_hex = stored.split(":")
            salt = bytes.fromhex(salt_hex)
            expected = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100000)
            return hmac.compare_digest(expected.hex(), hash_hex)
        except (ValueError, AttributeError):
            return False
