"""手机交接终态记录保留期清理与配置边界单测（内存 SQLite，不触碰真实数据库）。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytest

from app.core.config import MOBILE_HANDOFF_LIMITS, Settings, settings
from app.models.auth.user import User
from app.models.mobile_handoff import MobileHandoff, utcnow_naive
from app.services.chat.mobile_handoff_service import (
    DEFAULT_CODE_LENGTH,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_RETAIN_SECONDS,
    DEFAULT_TTL_SECONDS,
    ENV_CODE_LENGTH,
    ENV_MAX_ATTEMPTS,
    ENV_RETAIN_SECONDS,
    ENV_TTL_SECONDS,
    MAX_RETAIN_SECONDS,
    MIN_RETAIN_SECONDS,
    cleanup_terminal_handoffs,
    code_length,
    max_attempts,
    retain_seconds,
    ttl_seconds,
)
from app.worker.celery_app import (
    MOBILE_HANDOFF_CLEANUP_TASK,
    celery_app,
)
from app.worker.mobile_handoff_tasks import mobile_handoff_cleanup

NOW = datetime(2026, 12, 25, 12, 0, 0)
SUMMARY_SENTINEL = "FIELD_SUMMARY_SENTINEL_8F2A"
OCR_SENTINEL = "OCR_SENTINEL_91BC\nPON 红灯闪烁，光功率 -32.5 dBm"
META_SENTINEL = "META_SENTINEL_77"
CODE_SENTINEL = "482913"
HASH_SENTINEL = "pbkdf2_sha256$100000$c2VudGluZWxzYWx0$aGFzaHNlbnRpbmVs"
TITLE_SENTINEL = "TITLE_SENTINEL_ABC"
SCENE_SENTINEL = "SCENE_SENTINEL_FIELD"
DEVICE_SENTINEL = "DEVICE_SENTINEL_MODEL"


def _owner_id(db) -> int:
    user = User(username="handoff-retention-owner", email="owner@example.com", role="engineer")
    db.add(user)
    db.commit()
    return user.id


def _seed(
    db,
    owner_id: int,
    handoff_id: str,
    *,
    expires_delta: timedelta,
    claimed_delta: timedelta | None = None,
    revoked_delta: timedelta | None = None,
    failed_attempts: int = 0,
    now: datetime = NOW,
) -> None:
    """直接落一条含敏感哨兵的交接草稿；终态时间用相对 now 的偏移表达。"""
    created = now - timedelta(hours=6)
    db.add(
        MobileHandoff(
            id=handoff_id,
            user_id=owner_id,
            title=f"{TITLE_SENTINEL}-{handoff_id}",
            input_type="chat",
            device_model=DEVICE_SENTINEL,
            scene=SCENE_SENTINEL,
            summary=SUMMARY_SENTINEL,
            ocr_text=OCR_SENTINEL,
            image_ids=[101, 102],
            log_ids=[201],
            analysis_ids=[301],
            metadata_json={"note": META_SENTINEL, "raw_code": CODE_SENTINEL},
            code_hash=HASH_SENTINEL,
            failed_attempts=failed_attempts,
            created_at=created,
            updated_at=created,
            expires_at=now + expires_delta,
            claimed_at=now + claimed_delta if claimed_delta is not None else None,
            revoked_at=now + revoked_delta if revoked_delta is not None else None,
        )
    )
    db.commit()


def _remaining_ids(db) -> set[str]:
    return {row[0] for row in db.query(MobileHandoff.id).all()}


def test_cleanup_only_deletes_terminal_rows_past_retention(db_session):
    owner_id = _owner_id(db_session)
    # 必须在删除后保留的记录（pending / locked / 未超过保留期 / 恰好等于边界）。
    kept = {
        "pending-valid": dict(expires_delta=timedelta(minutes=30)),
        "pending-long": dict(expires_delta=timedelta(hours=8)),
        "locked-unexpired": dict(expires_delta=timedelta(minutes=30), failed_attempts=5),
        "expired-recent": dict(expires_delta=timedelta(minutes=-30)),
        "expired-exact-boundary": dict(expires_delta=timedelta(hours=-1)),
        "claimed-recent-old-expiry": dict(
            expires_delta=timedelta(hours=-10), claimed_delta=timedelta(minutes=-30)
        ),
        "revoked-recent-old-expiry": dict(
            expires_delta=timedelta(hours=-10), revoked_delta=timedelta(minutes=-30)
        ),
        # 非 API 路径可产生的历史脏数据：领取状态优先于撤销，终态时间取 claimed_at。
        "claimed-recent-with-older-revoke": dict(
            expires_delta=timedelta(hours=-10),
            claimed_delta=timedelta(minutes=-30),
            revoked_delta=timedelta(hours=-5),
        ),
    }
    # 超过保留期（retention=3600，严格早于 now-1h）的终态记录，应物理删除。
    removed = {
        "expired-old-a": dict(expires_delta=timedelta(hours=-2)),
        "expired-old-b": dict(expires_delta=timedelta(minutes=-90)),
        "expired-old-one-second": dict(expires_delta=timedelta(hours=-1, seconds=-1)),
        "locked-expired-old": dict(expires_delta=timedelta(hours=-3), failed_attempts=5),
        "claimed-old": dict(
            expires_delta=timedelta(hours=-2), claimed_delta=timedelta(hours=-2)
        ),
        "claimed-old-expiry-future": dict(
            expires_delta=timedelta(hours=1), claimed_delta=timedelta(hours=-2)
        ),
        "revoked-old-valid-expiry": dict(
            expires_delta=timedelta(hours=1), revoked_delta=timedelta(hours=-2)
        ),
        "revoked-old-expired": dict(
            expires_delta=timedelta(hours=-2), revoked_delta=timedelta(hours=-2)
        ),
    }
    for handoff_id, kwargs in {**kept, **removed}.items():
        _seed(db_session, owner_id, handoff_id, **kwargs)

    # batch_size=2 迫使分多批 SELECT + DELETE + commit，验证批间不重复、不遗漏。
    result = cleanup_terminal_handoffs(
        db_session, now=NOW, retention_seconds=3600, batch_size=2
    )
    assert result["deleted"] == len(removed)
    assert set(result["deleted_ids"]) == set(removed)
    assert len(result["deleted_ids"]) == len(set(result["deleted_ids"]))
    assert result["retention_seconds"] == 3600
    assert result["cutoff"] == "2026-12-25T11:00:00+00:00"
    assert _remaining_ids(db_session) == set(kept)
    for handoff_id in removed:
        assert db_session.get(MobileHandoff, handoff_id) is None
    # 关联用户（以及其它业务数据）不受清理影响。
    assert db_session.get(User, owner_id) is not None


def test_cleanup_is_idempotent_and_handles_empty_database(db_session):
    owner_id = _owner_id(db_session)
    _seed(db_session, owner_id, "old-expired", expires_delta=timedelta(hours=-2))
    _seed(db_session, owner_id, "still-valid", expires_delta=timedelta(hours=1))

    first = cleanup_terminal_handoffs(db_session, now=NOW, retention_seconds=3600)
    assert first["deleted"] == 1 and first["deleted_ids"] == ["old-expired"]
    assert _remaining_ids(db_session) == {"still-valid"}

    # 重复执行：0 删除、无异常、有效记录仍在。
    second = cleanup_terminal_handoffs(db_session, now=NOW, retention_seconds=3600)
    assert second["deleted"] == 0 and second["deleted_ids"] == []
    assert _remaining_ids(db_session) == {"still-valid"}

    third = cleanup_terminal_handoffs(db_session, now=NOW, retention_seconds=3600)
    assert third["deleted"] == 0

    # 空库同样幂等（不会因 SELECT 不到行而异常或循环）。
    db_session.query(MobileHandoff).delete()
    db_session.commit()
    empty = cleanup_terminal_handoffs(db_session, now=NOW, retention_seconds=3600)
    assert empty["deleted"] == 0 and empty["deleted_ids"] == []


def test_cleanup_uses_injected_now_for_expiry_boundary(db_session):
    """now 参数可注入：同一批记录在不同时间点的保留/删除结果符合语义。"""
    owner_id = _owner_id(db_session)
    _seed(db_session, owner_id, "aging-expired", expires_delta=timedelta(minutes=-30))

    within = cleanup_terminal_handoffs(db_session, now=NOW, retention_seconds=3600)
    assert within["deleted"] == 0
    assert _remaining_ids(db_session) == {"aging-expired"}

    later = NOW + timedelta(minutes=31)  # 已过期 61 分钟 > 保留期 60 分钟
    expired = cleanup_terminal_handoffs(db_session, now=later, retention_seconds=3600)
    assert expired["deleted"] == 1 and expired["deleted_ids"] == ["aging-expired"]
    assert _remaining_ids(db_session) == set()


def test_zero_retention_is_explicit_opt_in_and_keeps_boundary(db_session):
    owner_id = _owner_id(db_session)
    _seed(db_session, owner_id, "expired-one-second", expires_delta=timedelta(seconds=-1))
    _seed(db_session, owner_id, "expires-exactly-now", expires_delta=timedelta(0))
    _seed(db_session, owner_id, "pending-one-second", expires_delta=timedelta(seconds=1))
    _seed(
        db_session,
        owner_id,
        "claimed-one-second",
        expires_delta=timedelta(hours=-2),
        claimed_delta=timedelta(seconds=-1),
    )
    _seed(
        db_session,
        owner_id,
        "revoked-one-second",
        expires_delta=timedelta(hours=-2),
        revoked_delta=timedelta(seconds=-1),
    )

    result = cleanup_terminal_handoffs(db_session, now=NOW, retention_seconds=0)
    assert result["deleted"] == 3
    assert set(result["deleted_ids"]) == {
        "expired-one-second",
        "claimed-one-second",
        "revoked-one-second",
    }
    # 保留期 0 也要求终态时间严格早于 now：恰好到期/恰好在 now 领取的记录留到下一次。
    assert _remaining_ids(db_session) == {"expires-exactly-now", "pending-one-second"}


def test_default_retention_reads_env_at_call_time(db_session, monkeypatch):
    owner_id = _owner_id(db_session)
    _seed(
        db_session,
        owner_id,
        "claimed-two-days-ago",
        expires_delta=timedelta(days=-2),
        claimed_delta=timedelta(days=-2),
    )
    _seed(
        db_session,
        owner_id,
        "claimed-half-day-ago",
        expires_delta=timedelta(days=-5),
        claimed_delta=timedelta(hours=-12),
    )

    monkeypatch.delenv(ENV_RETAIN_SECONDS, raising=False)
    assert DEFAULT_RETAIN_SECONDS == 604800 == 7 * 24 * 3600
    assert retain_seconds() == DEFAULT_RETAIN_SECONDS
    # 默认 7 天：两条都不删（12 小时 / 2 天均未超过 7 天，即使 expires_at 已过期）。
    default_run = cleanup_terminal_handoffs(db_session, now=NOW)
    assert default_run["deleted"] == 0
    assert default_run["retention_seconds"] == 604800

    # 每次调用动态读取环境变量：改为 1 天后，2 天前领取的记录被删，12 小时前领取的保留。
    monkeypatch.setenv(ENV_RETAIN_SECONDS, "86400")
    shorter_run = cleanup_terminal_handoffs(db_session, now=NOW)
    assert shorter_run["deleted"] == 1
    assert shorter_run["deleted_ids"] == ["claimed-two-days-ago"]
    assert _remaining_ids(db_session) == {"claimed-half-day-ago"}

    # 非法/越界环境值不会关闭清理或放宽到无限期，而是回落安全默认值（7 天）。
    for bad in ("abc", "-1", str(MAX_RETAIN_SECONDS + 1), "1.5"):
        monkeypatch.setenv(ENV_RETAIN_SECONDS, bad)
        assert retain_seconds() == DEFAULT_RETAIN_SECONDS


def test_explicit_retention_out_of_bounds_is_rejected(db_session):
    owner_id = _owner_id(db_session)
    _seed(db_session, owner_id, "old-expired", expires_delta=timedelta(days=-30))

    for bad in (-1, MAX_RETAIN_SECONDS + 1, True):
        with pytest.raises(ValueError):
            cleanup_terminal_handoffs(
                db_session, now=NOW, retention_seconds=bad  # type: ignore[arg-type]
            )
    # 被拒绝的调用不得删除任何记录。
    assert _remaining_ids(db_session) == {"old-expired"}


def test_cleanup_logs_only_counts_ids_and_cutoff(db_session, caplog):
    owner_id = _owner_id(db_session)
    _seed(
        db_session,
        owner_id,
        "log-id-old-claimed",
        expires_delta=timedelta(hours=-2),
        claimed_delta=timedelta(hours=-2),
    )
    _seed(
        db_session,
        owner_id,
        "log-id-old-expired",
        expires_delta=timedelta(hours=-2),
    )
    _seed(db_session, owner_id, "log-id-still-valid", expires_delta=timedelta(hours=1))

    with caplog.at_level(
        logging.INFO, logger="app.services.chat.mobile_handoff_service"
    ):
        result = cleanup_terminal_handoffs(
            db_session, now=NOW, retention_seconds=3600, batch_size=10
        )

    assert result["deleted"] == 2
    assert set(result["deleted_ids"]) == {"log-id-old-claimed", "log-id-old-expired"}
    assert set(result.keys()) == {"deleted", "deleted_ids", "retention_seconds", "cutoff"}
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert "deleted=2" in log_text
    assert "retention_seconds=3600" in log_text
    assert "log-id-old-claimed" in log_text and "log-id-old-expired" in log_text
    assert "log-id-still-valid" not in log_text
    # 草稿内容、标题/设备等元数据、领取码明文与哈希均不得进入日志或结果。
    combined = log_text + repr(result)
    for secret in (
        SUMMARY_SENTINEL,
        OCR_SENTINEL,
        META_SENTINEL,
        CODE_SENTINEL,
        HASH_SENTINEL,
        TITLE_SENTINEL,
        SCENE_SENTINEL,
        DEVICE_SENTINEL,
        "FIELD_SUMMARY_SENTINEL",
        "PON 红灯闪烁",
    ):
        assert secret not in combined


def test_settings_defaults_are_conservative():
    assert settings.MOBILE_HANDOFF_TTL_SECONDS == 900 == DEFAULT_TTL_SECONDS
    assert settings.MOBILE_HANDOFF_CODE_LENGTH == 6 == DEFAULT_CODE_LENGTH
    assert settings.MOBILE_HANDOFF_MAX_ATTEMPTS == 5 == DEFAULT_MAX_ATTEMPTS
    assert settings.MOBILE_HANDOFF_RETAIN_SECONDS == 604800 == DEFAULT_RETAIN_SECONDS
    assert MOBILE_HANDOFF_LIMITS == {
        "MOBILE_HANDOFF_TTL_SECONDS": (1, 86400),
        "MOBILE_HANDOFF_CODE_LENGTH": (6, 12),
        "MOBILE_HANDOFF_MAX_ATTEMPTS": (1, 20),
        "MOBILE_HANDOFF_RETAIN_SECONDS": (0, 31536000),
    }
    assert MIN_RETAIN_SECONDS == 0 and MAX_RETAIN_SECONDS == 31536000


def test_mobile_handoff_config_accepts_valid_env_and_rejects_bad_values(
    monkeypatch, caplog
):
    for name in (ENV_TTL_SECONDS, ENV_CODE_LENGTH, ENV_MAX_ATTEMPTS, ENV_RETAIN_SECONDS):
        monkeypatch.delenv(name, raising=False)
    # 空环境 + 不读 .env：使用保守默认值。
    defaults = Settings(_env_file=None)
    assert (
        defaults.MOBILE_HANDOFF_TTL_SECONDS,
        defaults.MOBILE_HANDOFF_CODE_LENGTH,
        defaults.MOBILE_HANDOFF_MAX_ATTEMPTS,
        defaults.MOBILE_HANDOFF_RETAIN_SECONDS,
    ) == (900, 6, 5, 604800)

    # 边界内的合法值生效（含上下界与 0 天保留期）。
    monkeypatch.setenv(ENV_TTL_SECONDS, "1")
    monkeypatch.setenv(ENV_CODE_LENGTH, "12")
    monkeypatch.setenv(ENV_MAX_ATTEMPTS, "20")
    monkeypatch.setenv(ENV_RETAIN_SECONDS, "0")
    valid = Settings(_env_file=None)
    assert (
        valid.MOBILE_HANDOFF_TTL_SECONDS,
        valid.MOBILE_HANDOFF_CODE_LENGTH,
        valid.MOBILE_HANDOFF_MAX_ATTEMPTS,
        valid.MOBILE_HANDOFF_RETAIN_SECONDS,
    ) == (1, 12, 20, 0)
    assert (ttl_seconds(), code_length(), max_attempts(), retain_seconds()) == (
        1,
        12,
        20,
        0,
    )

    monkeypatch.setenv(ENV_TTL_SECONDS, "86400")
    monkeypatch.setenv(ENV_CODE_LENGTH, "6")
    monkeypatch.setenv(ENV_MAX_ATTEMPTS, "1")
    monkeypatch.setenv(ENV_RETAIN_SECONDS, str(MAX_RETAIN_SECONDS))
    upper = Settings(_env_file=None)
    assert (
        upper.MOBILE_HANDOFF_TTL_SECONDS,
        upper.MOBILE_HANDOFF_CODE_LENGTH,
        upper.MOBILE_HANDOFF_MAX_ATTEMPTS,
        upper.MOBILE_HANDOFF_RETAIN_SECONDS,
    ) == (86400, 6, 1, 31536000)

    # 非法/越界值：Settings 不抛异常，warning 后回落安全默认值；服务层每次读取亦同。
    monkeypatch.setenv(ENV_TTL_SECONDS, "0")
    monkeypatch.setenv(ENV_CODE_LENGTH, "5")
    monkeypatch.setenv(ENV_MAX_ATTEMPTS, "21")
    monkeypatch.setenv(ENV_RETAIN_SECONDS, "-1")
    with caplog.at_level(logging.WARNING, logger="app.core.config"):
        invalid = Settings(_env_file=None)
    assert (
        invalid.MOBILE_HANDOFF_TTL_SECONDS,
        invalid.MOBILE_HANDOFF_CODE_LENGTH,
        invalid.MOBILE_HANDOFF_MAX_ATTEMPTS,
        invalid.MOBILE_HANDOFF_RETAIN_SECONDS,
    ) == (900, 6, 5, 604800)
    assert (ttl_seconds(), code_length(), max_attempts(), retain_seconds()) == (
        900,
        6,
        5,
        604800,
    )
    warnings = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name == "app.core.config"
    )
    assert "MOBILE_HANDOFF_TTL_SECONDS" in warnings
    assert "MOBILE_HANDOFF_RETAIN_SECONDS" in warnings
    assert "[mobile-handoff]" in warnings

    # 非数字（含小数）同样回落默认值，不会产生 500。
    monkeypatch.setenv(ENV_TTL_SECONDS, "not-a-number")
    monkeypatch.setenv(ENV_CODE_LENGTH, "6.5")
    monkeypatch.setenv(ENV_MAX_ATTEMPTS, "")
    monkeypatch.setenv(ENV_RETAIN_SECONDS, "   ")
    non_numeric = Settings(_env_file=None)
    assert (
        non_numeric.MOBILE_HANDOFF_TTL_SECONDS,
        non_numeric.MOBILE_HANDOFF_CODE_LENGTH,
        non_numeric.MOBILE_HANDOFF_MAX_ATTEMPTS,
        non_numeric.MOBILE_HANDOFF_RETAIN_SECONDS,
    ) == (900, 6, 5, 604800)


def test_legacy_defaults_still_apply_when_env_unset(monkeypatch):
    for name in (ENV_TTL_SECONDS, ENV_CODE_LENGTH, ENV_MAX_ATTEMPTS, ENV_RETAIN_SECONDS):
        monkeypatch.delenv(name, raising=False)
    assert ttl_seconds() == 900
    assert code_length() == 6
    assert max_attempts() == 5
    assert retain_seconds() == 604800


def test_cleanup_maintenance_task_is_registered_routed_and_scheduled():
    assert MOBILE_HANDOFF_CLEANUP_TASK == "maintenance.mobile_handoff_cleanup"
    assert MOBILE_HANDOFF_CLEANUP_TASK in celery_app.tasks
    assert celery_app.conf.task_routes[MOBILE_HANDOFF_CLEANUP_TASK] == {"queue": "ingest"}
    entry = celery_app.conf.beat_schedule["mobile-handoff-terminal-cleanup"]
    assert entry["task"] == MOBILE_HANDOFF_CLEANUP_TASK
    assert entry["schedule"] == timedelta(hours=1)
    assert entry["options"] == {"expires": 1800}
    registered = celery_app.tasks[MOBILE_HANDOFF_CLEANUP_TASK]
    assert registered.max_retries == 3
    assert registered.default_retry_delay == 60


def test_cleanup_maintenance_task_deletes_via_session_module(db_session, caplog):
    """通过 worker 入口（session_module.create_session）实际运行一次清理任务。"""
    owner_id = _owner_id(db_session)
    _seed(
        db_session,
        owner_id,
        "task-old-claimed",
        expires_delta=timedelta(days=-3),
        claimed_delta=timedelta(days=-3),
        now=utcnow_naive(),
    )
    _seed(
        db_session,
        owner_id,
        "task-old-expired",
        expires_delta=timedelta(days=-2),
        now=utcnow_naive(),
    )
    _seed(
        db_session,
        owner_id,
        "task-valid",
        expires_delta=timedelta(hours=1),
        now=utcnow_naive(),
    )

    with caplog.at_level(
        logging.INFO, logger="app.services.chat.mobile_handoff_service"
    ):
        eager = mobile_handoff_cleanup.apply(
            kwargs={"retention_seconds": 86400, "batch_size": 10}
        )
        result = eager.get()

    assert eager.successful()
    assert result["deleted"] == 2
    assert set(result["deleted_ids"]) == {"task-old-claimed", "task-old-expired"}
    assert _remaining_ids(db_session) == {"task-valid"}
    # 定时任务日志（服务层 + worker 层）同样不得包含草稿内容。
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert "deleted=2" in log_text
    for secret in (
        SUMMARY_SENTINEL,
        OCR_SENTINEL,
        META_SENTINEL,
        CODE_SENTINEL,
        HASH_SENTINEL,
        TITLE_SENTINEL,
    ):
        assert secret not in log_text + repr(result)
