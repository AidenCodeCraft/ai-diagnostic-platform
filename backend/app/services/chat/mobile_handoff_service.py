"""手机现场采集 → 电脑继续：一次性交接草稿服务。

安全约束：
- 所有读写都同时以「交接 id + 当前登录用户」为条件；跨用户一律按不存在处理（404），
  不泄漏其它用户的交接是否存在及其 payload。
- 领取码只在创建时生成并通过创建响应返回一次；数据库只保存带随机盐的
  PBKDF2-HMAC-SHA256 哈希。领取失败按交接单累计次数，达到上限后即使提交正确码也
  返回 429，需撤销后重新创建。
- 领取是带条件的单条 UPDATE（``claimed_at IS NULL`` 且未撤销、未过期、未锁死），
  由数据库保证同一交接只能成功领取一次，并发请求只有一个能拿到 rowcount=1。
- 创建时按各材料表真实的归属列校验引用：图片 ``ChatImageUpload.user_id``、
  日志 ``Log.upload_user_id``、分析 ``Analysis.owner_id``；不存在与属于他人都按
  同一种 403 处理（不泄漏存在性）。
- 过期不依赖后台任务：列表、领取时按当前 UTC 时间实时判断；终态记录仅在超过
  保留期后由清理任务物理删除（见 ``cleanup_terminal_handoffs``）。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, delete, or_, update
from sqlalchemy.orm import Session

from app.core.config import MOBILE_HANDOFF_LIMITS, Settings, mobile_handoff_env_int
from app.models.chat.chat_image import ChatImageUpload
from app.models.diagnostics.analysis import Analysis
from app.models.diagnostics.log import Log
from app.models.mobile_handoff import MobileHandoff, new_handoff_id, utcnow_naive

logger = logging.getLogger(__name__)

# ── 配置（环境变量，均带安全默认值）────────────────────────────────────────
# 过期时间：默认 15 分钟，允许 1 秒 ~ 24 小时（便于测试 / 部署按需调整）。
ENV_TTL_SECONDS = "MOBILE_HANDOFF_TTL_SECONDS"
DEFAULT_TTL_SECONDS = int(Settings.model_fields[ENV_TTL_SECONDS].default)
MIN_TTL_SECONDS, MAX_TTL_SECONDS = MOBILE_HANDOFF_LIMITS[ENV_TTL_SECONDS]

# 一次性数字码长度：至少 6 位，最多 12 位。
ENV_CODE_LENGTH = "MOBILE_HANDOFF_CODE_LENGTH"
DEFAULT_CODE_LENGTH = int(Settings.model_fields[ENV_CODE_LENGTH].default)
MIN_CODE_LENGTH, MAX_CODE_LENGTH = MOBILE_HANDOFF_LIMITS[ENV_CODE_LENGTH]

# 单张交接单允许的领取码错误次数（超过后锁死，需撤销重发）。
ENV_MAX_ATTEMPTS = "MOBILE_HANDOFF_MAX_ATTEMPTS"
DEFAULT_MAX_ATTEMPTS = int(Settings.model_fields[ENV_MAX_ATTEMPTS].default)
MIN_MAX_ATTEMPTS, MAX_MAX_ATTEMPTS = MOBILE_HANDOFF_LIMITS[ENV_MAX_ATTEMPTS]

# 终态记录保留期：默认 7 天；0 表示显式不保留（终态且满足删除条件即清理）。
ENV_RETAIN_SECONDS = "MOBILE_HANDOFF_RETAIN_SECONDS"
DEFAULT_RETAIN_SECONDS = int(Settings.model_fields[ENV_RETAIN_SECONDS].default)
MIN_RETAIN_SECONDS, MAX_RETAIN_SECONDS = MOBILE_HANDOFF_LIMITS[ENV_RETAIN_SECONDS]

DEFAULT_CLEANUP_BATCH_SIZE = 500
MAX_CLEANUP_BATCH_SIZE = 5000

METADATA_MAX_BYTES = 16 * 1024
MAX_IMAGE_IDS = 50
MAX_LOG_IDS = 20
MAX_ANALYSIS_IDS = 20

_PBKDF2_ALGORITHM = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 100_000
_PBKDF2_MIN_ITERATIONS = 1_000
_PBKDF2_MAX_ITERATIONS = 10_000_000
_SALT_BYTES = 16


class HandoffError(Exception):
    """带稳定机器可读 code 的业务错误，由 API 层转为统一错误响应。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        extra: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}


def _not_found() -> HandoffError:
    # 不存在、已被删除、属于他人：同一个错误，不泄漏存在性。
    return HandoffError(404, "HANDOFF_NOT_FOUND", "交接不存在")


def ttl_seconds() -> int:
    return mobile_handoff_env_int(ENV_TTL_SECONDS)


def code_length() -> int:
    return mobile_handoff_env_int(ENV_CODE_LENGTH)


def max_attempts() -> int:
    return mobile_handoff_env_int(ENV_MAX_ATTEMPTS)


def retain_seconds() -> int:
    return mobile_handoff_env_int(ENV_RETAIN_SECONDS)


# ── 时间工具：数据库存 naive UTC，对外序列化为带时区的 ISO 8601 ──────────────
def _as_utc_naive(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return _as_utc(value).isoformat()


# ── 保留期清理：只物理删除终态且自终态时间起已超过保留期的记录 ────────────────
def _terminal_cleanup_predicate(cutoff: datetime):
    """终态且终态时间严格早于 cutoff 的过滤条件。

    - 已领取：从 claimed_at 起算（领取后不可撤销，领取状态优先）；
    - 已撤销（未领取）：从 revoked_at 起算；
    - 已过期（未领取、未撤销）：从 expires_at 起算；
    - 锁定但尚未过期不属于终态；仍有效未领取 / 未过期记录永不匹配。
    """
    return or_(
        and_(
            MobileHandoff.claimed_at.isnot(None),
            MobileHandoff.claimed_at < cutoff,
        ),
        and_(
            MobileHandoff.claimed_at.is_(None),
            MobileHandoff.revoked_at.isnot(None),
            MobileHandoff.revoked_at < cutoff,
        ),
        and_(
            MobileHandoff.claimed_at.is_(None),
            MobileHandoff.revoked_at.is_(None),
            MobileHandoff.expires_at < cutoff,
        ),
    )


def cleanup_terminal_handoffs(
    db: Session,
    *,
    now: Optional[datetime] = None,
    retention_seconds: Optional[int] = None,
    batch_size: int = DEFAULT_CLEANUP_BATCH_SIZE,
) -> Dict[str, Any]:
    """物理删除已超过保留期的终态交接记录；重复执行幂等。

    过期判断仍由列表/领取实时完成，不依赖本函数。这里只做保留期清理：
    终态时间（claimed_at 优先，其次 revoked_at，再次 expires_at）严格早于
    ``now - retention`` 才删除；恰好等于边界的记录保留。显式传入的
    ``retention_seconds`` 越界会抛 ``ValueError``，不静默改变运维意图。
    日志只记录删除数量、保留期与交接 ID，不记录码、哈希、摘要或 OCR。
    """
    current = _as_utc_naive(now) if now is not None else utcnow_naive()
    if retention_seconds is None:
        retain = retain_seconds()
    else:
        if isinstance(retention_seconds, bool):
            raise ValueError("retention_seconds 必须是整数")
        retain = int(retention_seconds)
        if retain < MIN_RETAIN_SECONDS or retain > MAX_RETAIN_SECONDS:
            raise ValueError(
                f"retention_seconds 必须在 [{MIN_RETAIN_SECONDS}, {MAX_RETAIN_SECONDS}] 内"
            )
    size = max(1, min(int(batch_size), MAX_CLEANUP_BATCH_SIZE))
    cutoff = current - timedelta(seconds=retain)
    predicate = _terminal_cleanup_predicate(cutoff)

    deleted_ids: List[str] = []
    while True:
        batch_ids = [
            row[0]
            for row in db.query(MobileHandoff.id)
            .filter(predicate)
            .order_by(MobileHandoff.expires_at.asc(), MobileHandoff.id.asc())
            .limit(size)
            .all()
        ]
        if not batch_ids:
            break
        result = db.execute(
            delete(MobileHandoff)
            .where(MobileHandoff.id.in_(batch_ids), predicate)
            .execution_options(synchronize_session=False)
        )
        db.commit()
        # 条件删除：并发下若某行刚被领取/撤销且不再满足终态条件，保留它。
        if int(result.rowcount or 0) == len(batch_ids):
            removed = batch_ids
        else:
            still_present = {
                row[0]
                for row in db.query(MobileHandoff.id)
                .filter(MobileHandoff.id.in_(batch_ids))
                .all()
            }
            removed = [item for item in batch_ids if item not in still_present]
        deleted_ids.extend(removed)
        logger.info(
            "[mobile-handoff] 清理终态记录 deleted=%d ids=%s",
            len(removed),
            removed,
        )
        if not removed:
            break
    logger.info(
        "[mobile-handoff] 清理完成 deleted=%d retention_seconds=%d cutoff=%s",
        len(deleted_ids),
        retain,
        _iso(cutoff),
    )
    return {
        "deleted": len(deleted_ids),
        "deleted_ids": deleted_ids,
        "retention_seconds": retain,
        "cutoff": _iso(cutoff),
    }


# ── 一次性码：CSPRNG 生成 + 加盐慢哈希 ───────────────────────────────────────
def generate_code(length: int) -> str:
    """生成均匀分布的 ``length`` 位数字码（保留前导零）。"""
    return str(secrets.randbelow(10**length)).zfill(length)


def hash_code(code: str, *, iterations: int = _PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", code.encode("utf-8"), salt, iterations
    )
    return f"{_PBKDF2_ALGORITHM}${iterations}${salt.hex()}${digest.hex()}"


def verify_code(code: str, stored: str) -> bool:
    if not isinstance(stored, str) or not stored:
        return False
    try:
        algorithm, iterations_raw, salt_hex, digest_hex = stored.split("$")
        if algorithm != _PBKDF2_ALGORITHM:
            return False
        iterations = int(iterations_raw)
        if not (_PBKDF2_MIN_ITERATIONS <= iterations <= _PBKDF2_MAX_ITERATIONS):
            return False
        salt = bytes.fromhex(salt_hex)
        expected = hashlib.pbkdf2_hmac(
            "sha256", code.encode("utf-8"), salt, iterations
        )
        return hmac.compare_digest(expected.hex(), digest_hex)
    except (TypeError, ValueError):
        return False


# ── 状态与序列化 ────────────────────────────────────────────────────────────
def _derived_status(record: MobileHandoff, now: datetime) -> str:
    if record.claimed_at is not None:
        return "claimed"
    if record.revoked_at is not None:
        return "revoked"
    if _as_utc_naive(record.expires_at) <= now:
        return "expired"
    if int(record.failed_attempts or 0) >= max_attempts():
        return "locked"
    return "pending"


def _expires_in_seconds(record: MobileHandoff, now: datetime) -> int:
    remaining = (
        _as_utc_naive(record.expires_at) - _as_utc_naive(now)
    ).total_seconds()
    return max(0, int(remaining))


def _list_item(record: MobileHandoff, now: datetime) -> Dict[str, Any]:
    """待接收列表条目：只给 UI 展示所需的轻量元数据，不含 payload/码/哈希。"""
    return {
        "id": record.id,
        "title": record.title,
        "input_type": record.input_type,
        "device_model": record.device_model,
        "scene": record.scene,
        "status": _derived_status(record, now),
        "created_at": _iso(record.created_at),
        "expires_at": _iso(record.expires_at),
        "expires_in_seconds": _expires_in_seconds(record, now),
    }


def _handoff_view(record: MobileHandoff, now: datetime) -> Dict[str, Any]:
    """创建/撤销响应用的轻量交接对象（同样不含 payload）。"""
    item = _list_item(record, now)
    item.update(
        {
            "claimed_at": _iso(record.claimed_at),
            "revoked_at": _iso(record.revoked_at),
        }
    )
    return item


def _snapshot(record: MobileHandoff, now: datetime) -> Dict[str, Any]:
    """领取成功后返回给电脑端的完整快照，用于新建草稿/会话。"""
    return {
        "id": record.id,
        "title": record.title,
        "input_type": record.input_type,
        "device_model": record.device_model,
        "scene": record.scene,
        "summary": record.summary,
        "ocr_text": record.ocr_text,
        "image_ids": list(record.image_ids or []),
        "log_ids": list(record.log_ids or []),
        "analysis_ids": list(record.analysis_ids or []),
        "metadata": record.metadata_json,
        "status": _derived_status(record, now),
        "created_at": _iso(record.created_at),
        "expires_at": _iso(record.expires_at),
        "claimed_at": _iso(record.claimed_at),
        "revoked_at": _iso(record.revoked_at),
    }


class MobileHandoffService:
    def __init__(self, db: Session):
        self.db = db

    # ── 创建 ────────────────────────────────────────────────────────────
    def create_handoff(
        self,
        user_id: int,
        *,
        title: str,
        input_type: str = "chat",
        device_model: Optional[str] = None,
        scene: Optional[str] = None,
        summary: Optional[str] = None,
        ocr_text: Optional[str] = None,
        image_ids: Optional[List[int]] = None,
        log_ids: Optional[List[int]] = None,
        analysis_ids: Optional[List[int]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        image_ids = self._normalize_ids("image_ids", image_ids, MAX_IMAGE_IDS)
        log_ids = self._normalize_ids("log_ids", log_ids, MAX_LOG_IDS)
        analysis_ids = self._normalize_ids(
            "analysis_ids", analysis_ids, MAX_ANALYSIS_IDS
        )
        self._validate_metadata(metadata)
        self._validate_material_ownership(
            user_id, image_ids, log_ids, analysis_ids
        )

        now = utcnow_naive()
        length = code_length()
        code = generate_code(length)
        record = MobileHandoff(
            id=self._new_public_id(),
            user_id=user_id,
            title=title,
            input_type=input_type,
            device_model=device_model,
            scene=scene,
            summary=summary,
            ocr_text=ocr_text,
            image_ids=image_ids,
            log_ids=log_ids,
            analysis_ids=analysis_ids,
            metadata_json=metadata,
            code_hash=hash_code(code),
            failed_attempts=0,
            created_at=now,
            updated_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds()),
        )
        self.db.add(record)
        self.db.commit()
        self.db.refresh(record)

        # 明文码只出现在这一次响应里；之后任何接口都不再返回。
        return {
            "handoff": _handoff_view(record, utcnow_naive()),
            "code": code,
        }

    def _new_public_id(self) -> str:
        for _ in range(5):
            candidate = new_handoff_id()
            exists = (
                self.db.query(MobileHandoff.id)
                .filter(MobileHandoff.id == candidate)
                .first()
            )
            if exists is None:
                return candidate
        # 144 bit 随机数连续碰撞 5 次在现实中不可能；仍显式失败而不是复用 id。
        raise HandoffError(500, "HANDOFF_ID_GENERATION_FAILED", "交接创建失败，请重试")

    @staticmethod
    def _normalize_ids(
        field: str, values: Optional[List[int]], maximum: int
    ) -> List[int]:
        result: List[int] = []
        seen = set()
        for value in values or []:
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise HandoffError(
                    422,
                    "HANDOFF_INVALID_MATERIAL_ID",
                    f"{field} 必须是正整数 ID 列表",
                )
            if value not in seen:
                seen.add(value)
                result.append(value)
        if len(result) > maximum:
            raise HandoffError(
                422,
                "HANDOFF_INVALID_MATERIAL_ID",
                f"{field} 最多 {maximum} 项",
            )
        return result

    @staticmethod
    def _validate_metadata(metadata: Optional[Dict[str, Any]]) -> None:
        if metadata is None:
            return
        if not isinstance(metadata, dict):
            raise HandoffError(
                400, "HANDOFF_INVALID_METADATA", "metadata 必须是 JSON 对象"
            )
        try:
            raw = json.dumps(
                metadata, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        except (TypeError, ValueError):
            raise HandoffError(
                400, "HANDOFF_INVALID_METADATA", "metadata 必须是可序列化的 JSON 对象"
            ) from None
        if len(raw) > METADATA_MAX_BYTES:
            raise HandoffError(
                400,
                "HANDOFF_INVALID_METADATA",
                f"metadata 序列化后不能超过 {METADATA_MAX_BYTES} 字节",
                {"max_bytes": METADATA_MAX_BYTES},
            )

    def _validate_material_ownership(
        self,
        user_id: int,
        image_ids: List[int],
        log_ids: List[int],
        analysis_ids: List[int],
    ) -> None:
        invalid: Dict[str, List[int]] = {}

        if image_ids:
            owned = {
                row[0]
                for row in self.db.query(ChatImageUpload.id)
                .filter(
                    ChatImageUpload.id.in_(image_ids),
                    ChatImageUpload.user_id == user_id,
                )
                .all()
            }
            missing = [i for i in image_ids if i not in owned]
            if missing:
                invalid["image_ids"] = missing

        if log_ids:
            owned = {
                row[0]
                for row in self.db.query(Log.id)
                .filter(
                    Log.id.in_(log_ids),
                    Log.upload_user_id == user_id,
                )
                .all()
            }
            missing = [i for i in log_ids if i not in owned]
            if missing:
                invalid["log_ids"] = missing

        if analysis_ids:
            owned = {
                row[0]
                for row in self.db.query(Analysis.id)
                .filter(
                    Analysis.id.in_(analysis_ids),
                    Analysis.owner_id == user_id,
                )
                .all()
            }
            missing = [i for i in analysis_ids if i not in owned]
            if missing:
                invalid["analysis_ids"] = missing

        if invalid:
            # 不存在与他人所有使用同一个错误，避免通过错误差异探测材料 ID 是否存在。
            raise HandoffError(
                403,
                "HANDOFF_MATERIAL_NOT_OWNED",
                "引用的材料不存在或不属于当前用户",
                {"invalid": invalid},
            )

    # ── 待接收列表 ──────────────────────────────────────────────────────
    def list_pending(self, user_id: int, limit: int = 50) -> Dict[str, Any]:
        now = utcnow_naive()
        limit_n = max(1, min(int(limit), 100))
        query = self.db.query(MobileHandoff).filter(
            MobileHandoff.user_id == user_id,
            MobileHandoff.claimed_at.is_(None),
            MobileHandoff.revoked_at.is_(None),
            MobileHandoff.expires_at > now,
            MobileHandoff.failed_attempts < max_attempts(),
        )
        total = query.count()
        records = (
            query.order_by(MobileHandoff.created_at.desc(), MobileHandoff.id.desc())
            .limit(limit_n)
            .all()
        )
        return {
            "items": [_list_item(record, now) for record in records],
            "total": total,
            "server_time": _iso(now),
        }

    # ── 领取 ────────────────────────────────────────────────────────────
    def claim(
        self, handoff_id: str, user_id: int, code: str
    ) -> Dict[str, Any]:
        now = utcnow_naive()
        record = self._get_owned(handoff_id, user_id)
        if record is None:
            raise _not_found()
        self._raise_if_not_claimable(record, now)

        allowed_attempts = max_attempts()
        if not verify_code(code, record.code_hash):
            # 错误码：只在仍可领取时原子累加失败次数；跨用户请求在上面已按 404 返回，
            # 不会触碰他人的计数。
            result = self.db.execute(
                update(MobileHandoff)
                .where(
                    MobileHandoff.id == record.id,
                    MobileHandoff.user_id == user_id,
                    MobileHandoff.claimed_at.is_(None),
                    MobileHandoff.revoked_at.is_(None),
                    MobileHandoff.expires_at > now,
                    MobileHandoff.failed_attempts < allowed_attempts,
                )
                .values(
                    failed_attempts=MobileHandoff.failed_attempts + 1,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                self.db.rollback()
                fresh = self._get_owned(handoff_id, user_id)
                if fresh is None:
                    raise _not_found()
                self._raise_if_not_claimable(fresh, utcnow_naive())
                raise HandoffError(
                    409, "HANDOFF_CONFLICT", "交接状态已变化，请刷新后重试"
                )
            self.db.commit()
            self.db.refresh(record)
            remaining = max(
                0, allowed_attempts - int(record.failed_attempts or 0)
            )
            if remaining <= 0:
                raise HandoffError(
                    429,
                    "HANDOFF_TOO_MANY_ATTEMPTS",
                    "领取码错误次数过多，请撤销后重新创建交接",
                    {"max_attempts": allowed_attempts},
                )
            raise HandoffError(
                400,
                "HANDOFF_CODE_INVALID",
                "领取码不正确",
                {"remaining_attempts": remaining},
            )

        # 正确码：带条件的原子 UPDATE 才是真正的「一次性」判定点。
        result = self.db.execute(
            update(MobileHandoff)
            .where(
                MobileHandoff.id == record.id,
                MobileHandoff.user_id == user_id,
                MobileHandoff.claimed_at.is_(None),
                MobileHandoff.revoked_at.is_(None),
                MobileHandoff.expires_at > now,
                MobileHandoff.failed_attempts < allowed_attempts,
            )
            .values(claimed_at=now, failed_attempts=0, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            self.db.rollback()
            fresh = self._get_owned(handoff_id, user_id)
            if fresh is None:
                raise _not_found()
            self._raise_if_not_claimable(fresh, utcnow_naive())
            raise HandoffError(
                409, "HANDOFF_CONFLICT", "交接状态已变化，请刷新后重试"
            )
        self.db.commit()
        fresh = self._get_owned(handoff_id, user_id)
        if fresh is None:  # 理论不可达：领取刚提交成功
            raise _not_found()
        return {"handoff": _snapshot(fresh, utcnow_naive())}

    def _raise_if_not_claimable(
        self, record: MobileHandoff, now: datetime
    ) -> None:
        if record.claimed_at is not None:
            raise HandoffError(409, "HANDOFF_ALREADY_CLAIMED", "交接已被领取")
        if record.revoked_at is not None:
            raise HandoffError(410, "HANDOFF_REVOKED", "交接已撤销")
        if _as_utc_naive(record.expires_at) <= now:
            raise HandoffError(410, "HANDOFF_EXPIRED", "交接已过期")
        if int(record.failed_attempts or 0) >= max_attempts():
            raise HandoffError(
                429,
                "HANDOFF_TOO_MANY_ATTEMPTS",
                "领取码错误次数过多，请撤销后重新创建交接",
                {"max_attempts": max_attempts()},
            )

    # ── 撤销 ────────────────────────────────────────────────────────────
    def revoke(self, handoff_id: str, user_id: int) -> Dict[str, Any]:
        now = utcnow_naive()
        record = self._get_owned(handoff_id, user_id)
        if record is None:
            raise _not_found()
        if record.claimed_at is not None:
            raise HandoffError(409, "HANDOFF_ALREADY_CLAIMED", "交接已被领取")
        if record.revoked_at is not None:
            # 重复撤销幂等返回首次撤销时间。
            return {"handoff": _handoff_view(record, now)}

        result = self.db.execute(
            update(MobileHandoff)
            .where(
                MobileHandoff.id == record.id,
                MobileHandoff.user_id == user_id,
                MobileHandoff.claimed_at.is_(None),
                MobileHandoff.revoked_at.is_(None),
            )
            .values(revoked_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            self.db.rollback()
            fresh = self._get_owned(handoff_id, user_id)
            if fresh is None:
                raise _not_found()
            if fresh.claimed_at is not None:
                raise HandoffError(409, "HANDOFF_ALREADY_CLAIMED", "交接已被领取")
            if fresh.revoked_at is not None:
                return {"handoff": _handoff_view(fresh, utcnow_naive())}
            raise HandoffError(
                409, "HANDOFF_CONFLICT", "交接状态已变化，请刷新后重试"
            )
        self.db.commit()
        fresh = self._get_owned(handoff_id, user_id)
        if fresh is None:
            raise _not_found()
        return {"handoff": _handoff_view(fresh, utcnow_naive())}

    # ── 内部 ────────────────────────────────────────────────────────────
    def cleanup_terminal(
        self,
        *,
        now: Optional[datetime] = None,
        retention_seconds: Optional[int] = None,
        batch_size: int = DEFAULT_CLEANUP_BATCH_SIZE,
    ) -> Dict[str, Any]:
        """保留期清理入口，语义见 ``cleanup_terminal_handoffs``。"""
        return cleanup_terminal_handoffs(
            self.db,
            now=now,
            retention_seconds=retention_seconds,
            batch_size=batch_size,
        )

    def _get_owned(
        self, handoff_id: str, user_id: int
    ) -> Optional[MobileHandoff]:
        return (
            self.db.query(MobileHandoff)
            .filter(
                MobileHandoff.id == str(handoff_id),
                MobileHandoff.user_id == user_id,
            )
            .first()
        )


__all__ = [
    "HandoffError",
    "MobileHandoffService",
    "ENV_TTL_SECONDS",
    "ENV_CODE_LENGTH",
    "ENV_MAX_ATTEMPTS",
    "ENV_RETAIN_SECONDS",
    "DEFAULT_TTL_SECONDS",
    "DEFAULT_CODE_LENGTH",
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_RETAIN_SECONDS",
    "MIN_RETAIN_SECONDS",
    "MAX_RETAIN_SECONDS",
    "DEFAULT_CLEANUP_BATCH_SIZE",
    "METADATA_MAX_BYTES",
    "generate_code",
    "hash_code",
    "verify_code",
    "ttl_seconds",
    "code_length",
    "max_attempts",
    "retain_seconds",
    "cleanup_terminal_handoffs",
]
