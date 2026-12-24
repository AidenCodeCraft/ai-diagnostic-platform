"""手机现场采集 → 电脑继续：一次性交接 API 集成测试（内存 SQLite）。

覆盖：认证边界、创建→列表→错误码→领取成功→二次领取失败、过期、撤销、
跨用户隔离（列表/领取/撤销且不泄漏存在性）、材料引用归属（图片/日志/分析）、
配置项（码长/TTL/错误次数上限）、非法输入与模型结构。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import inspect

from app.database import session as sm
from app.models.auth.user import User
from app.models.chat.chat_image import ChatImageUpload
from app.models.diagnostics.analysis import Analysis
from app.models.diagnostics.log import Log
from app.models.mobile_handoff import MobileHandoff

API = "/api/v1/mobile-handoffs"

LIGHT_HANDOFF_KEYS = {
    "id",
    "title",
    "input_type",
    "device_model",
    "scene",
    "status",
    "created_at",
    "expires_at",
    "expires_in_seconds",
    "claimed_at",
    "revoked_at",
}
LIST_ITEM_KEYS = {
    "id",
    "title",
    "input_type",
    "device_model",
    "scene",
    "status",
    "created_at",
    "expires_at",
    "expires_in_seconds",
}
SNAPSHOT_KEYS = {
    "id",
    "title",
    "input_type",
    "device_model",
    "scene",
    "summary",
    "ocr_text",
    "image_ids",
    "log_ids",
    "analysis_ids",
    "metadata",
    "status",
    "created_at",
    "expires_at",
    "claimed_at",
    "revoked_at",
}

SUMMARY_SENTINEL = "FIELD_SUMMARY_SENTINEL_8F2A"
OCR_SENTINEL = "OCR_SENTINEL_91BC\nPON 红灯闪烁，光功率 -32.5 dBm"
META_SENTINEL = "META_SENTINEL_77"


def _db():
    return sm.SessionLocal()


def _user_id(username: str) -> int:
    db = _db()
    try:
        user = db.query(User).filter(User.username == username).first()
        assert user is not None, f"seeded user {username!r} missing"
        return user.id
    finally:
        db.close()


def _seed_material(owner_id):
    """直接落库三类材料（不触发上传/识别/分析流水线）。owner_id=None 表示历史无主数据。"""
    db = _db()
    try:
        image = ChatImageUpload(
            user_id=owner_id,
            filename="field-shot.png",
            storage_ref="chat_images/field-shot.png",
            mime="image/png",
            size_bytes=123,
            status="succeeded",
            extracted_text="OCR: PON 红灯闪烁",
        )
        db.add(image)
        log = Log(
            filename="field-device.log",
            file_path="/tmp/field-device.log",
            status="uploaded",
            upload_user_id=owner_id,
        )
        db.add(log)
        db.flush()
        analysis = Analysis(log_id=log.id, status="completed", owner_id=owner_id)
        db.add(analysis)
        db.commit()
        return {
            "image_id": image.id,
            "log_id": log.id,
            "analysis_id": analysis.id,
        }
    finally:
        db.close()


def _load(handoff_id: str):
    """返回 MobileHandoff 行各列的普通 dict（脱离 session 的纯数据）。"""
    db = _db()
    try:
        record = (
            db.query(MobileHandoff).filter(MobileHandoff.id == handoff_id).first()
        )
        if record is None:
            return None
        return {
            column.name: getattr(record, column.name)
            for column in MobileHandoff.__table__.columns
        }
    finally:
        db.close()


def _handoff_count(user_id: int) -> int:
    db = _db()
    try:
        return (
            db.query(MobileHandoff)
            .filter(MobileHandoff.user_id == user_id)
            .count()
        )
    finally:
        db.close()


def _set_expired(handoff_id: str, seconds_ago: int = 1) -> None:
    db = _db()
    try:
        record = (
            db.query(MobileHandoff).filter(MobileHandoff.id == handoff_id).first()
        )
        assert record is not None
        record.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            seconds=seconds_ago
        )
        db.commit()
    finally:
        db.close()


def _create_body(**overrides):
    payload = {
        "title": "现场诊断：光猫离线",
        "input_type": "diagnose",
        "device_model": "HG8145X6",
        "scene": "客户现场 · 弱光告警",
        "summary": SUMMARY_SENTINEL,
        "ocr_text": OCR_SENTINEL,
        "image_ids": [],
        "log_ids": [],
        "analysis_ids": [],
        "metadata": {
            "source": "mobile",
            "token": META_SENTINEL,
            "client": {"app": "field-entry", "version": "1.0"},
            "ops_ocr": {"lang": "zh", "lines": 2},
        },
    }
    payload.update(overrides)
    return payload


def _create(client, headers, **overrides):
    response = client.post(API, json=_create_body(**overrides), headers=headers)
    assert response.status_code == 201, response.text
    return response


def _wrong_code(real: str) -> str:
    candidate = "0" * len(real)
    return candidate if candidate != real else ("0" * (len(real) - 1)) + "1"


def _assert_no_value_equals(obj, secret: str) -> None:
    """递归断言响应 JSON 中没有字符串值恰好等于明文码（不误伤时间戳微秒）。"""
    if isinstance(obj, dict):
        for value in obj.values():
            _assert_no_value_equals(value, secret)
    elif isinstance(obj, list):
        for value in obj:
            _assert_no_value_equals(value, secret)
    else:
        assert obj != secret, f"明文码泄漏：{secret}"


def _parse_dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None
    return parsed


# ── 1. 认证必需 ─────────────────────────────────────────────────────────────
def test_all_endpoints_require_authentication(anon_client):
    cases = [
        ("post", API, {"json": _create_body()}),
        ("get", API, {}),
        ("post", f"{API}/some-id/claim", {"json": {"code": "123456"}}),
        ("post", f"{API}/some-id/revoke", {}),
    ]
    for method, url, kwargs in cases:
        response = getattr(anon_client, method)(url, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json() == {"detail": "Authentication required"}


def test_invalid_bearer_token_is_rejected(client, admin_headers):
    created = _create(client, admin_headers)
    handoff_id = created.json()["handoff"]["id"]
    code = created.json()["code"]
    bad = {"Authorization": "Bearer not-a-real-token"}
    for method, url, kwargs in [
        ("post", API, {"json": _create_body()}),
        ("get", API, {}),
        ("post", f"{API}/{handoff_id}/claim", {"json": {"code": code}}),
        ("post", f"{API}/{handoff_id}/revoke", {}),
    ]:
        response = getattr(client, method)(url, headers=bad, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
    # 未登录/坏 token 的领取请求不应消耗次数或改变状态。
    record = _load(handoff_id)
    assert record["failed_attempts"] == 0
    assert record["claimed_at"] is None
    assert record["revoked_at"] is None


# ── 2. 主流程：创建 → 列表 → 错码 → 领取 → 二次领取、重复撤销失败 ──────────
def test_create_list_wrong_code_claim_once_then_second_claim_fails(
    client, admin_headers
):
    admin_id = _user_id("admin")
    material = _seed_material(admin_id)
    metadata = _create_body()["metadata"]

    response = _create(
        client,
        admin_headers,
        image_ids=[material["image_id"]],
        log_ids=[material["log_id"]],
        analysis_ids=[material["analysis_id"]],
        # 客户端伪造 owner / 未声明字段都不能生效
        user_id=999999,
        extra="ignored",
    )
    body = response.json()
    assert set(body.keys()) == {"handoff", "code"}
    handoff = body["handoff"]
    assert set(handoff.keys()) == LIGHT_HANDOFF_KEYS
    code = body["code"]
    assert isinstance(code, str) and re.fullmatch(r"\d{6}", code)
    handoff_id = handoff["id"]
    assert isinstance(handoff_id, str) and len(handoff_id) >= 22
    assert re.fullmatch(r"[A-Za-z0-9_-]+", handoff_id)
    assert handoff["title"] == "现场诊断：光猫离线"
    assert handoff["input_type"] == "diagnose"
    assert handoff["device_model"] == "HG8145X6"
    assert handoff["scene"] == "客户现场 · 弱光告警"
    assert handoff["status"] == "pending"
    assert handoff["claimed_at"] is None and handoff["revoked_at"] is None
    # 计算与序列化存在微秒级间隔，剩余秒数向下取整可能是 899；到期时间差仍是 900 秒。
    assert handoff["expires_in_seconds"] in (899, 900)
    delta = _parse_dt(handoff["expires_at"]) - _parse_dt(handoff["created_at"])
    assert 899 <= delta.total_seconds() <= 900
    # 创建响应只有浅层展示字段 + 一次性 code，没有摘要/OCR/材料引用/哈希。
    assert set(body["handoff"].keys()).isdisjoint(
        {"summary", "ocr_text", "image_ids", "log_ids", "analysis_ids", "metadata", "code_hash"}
    )
    assert SUMMARY_SENTINEL not in response.text
    assert "META_SENTINEL_77" not in response.text

    # 落库：owner 来自 JWT，code 只存加盐慢哈希，材料只存引用不复制原始文件。
    record = _load(handoff_id)
    assert record is not None
    assert record["user_id"] == admin_id
    assert record["claimed_at"] is None and record["revoked_at"] is None
    assert record["failed_attempts"] == 0
    assert record["code_hash"].startswith("pbkdf2_sha256$100000$")
    assert record["code_hash"] != code
    assert code not in record["code_hash"]
    assert "code" not in record and "plain_code" not in record
    assert record["summary"] == SUMMARY_SENTINEL
    assert record["ocr_text"] == OCR_SENTINEL
    assert record["image_ids"] == [material["image_id"]]
    assert record["log_ids"] == [material["log_id"]]
    assert record["analysis_ids"] == [material["analysis_id"]]
    assert record["metadata_json"] == metadata
    db = _db()
    try:
        assert db.query(ChatImageUpload).count() == 1
        assert db.query(Log).count() == 1
        assert db.query(Analysis).count() == 1
    finally:
        db.close()

    # 列表：仅本人未领取未过期条目，轻量字段。
    listed = client.get(API, headers=admin_headers)
    assert listed.status_code == 200, listed.text
    list_body = listed.json()
    assert set(list_body.keys()) == {"items", "total", "server_time"}
    assert list_body["total"] == 1 and len(list_body["items"]) == 1
    item = list_body["items"][0]
    assert set(item.keys()) == LIST_ITEM_KEYS
    assert item["id"] == handoff_id
    assert item["title"] == handoff["title"]
    assert item["status"] == "pending"
    assert SUMMARY_SENTINEL not in listed.text
    assert "OCR_SENTINEL_91BC" not in listed.text
    assert "META_SENTINEL_77" not in listed.text
    _assert_no_value_equals(list_body, code)

    # 错误码：400 + 剩余次数，不消耗领取机会，也不改领取状态。
    wrong = _wrong_code(code)
    bad_claim = client.post(
        f"{API}/{handoff_id}/claim", json={"code": wrong}, headers=admin_headers
    )
    assert bad_claim.status_code == 400, bad_claim.text
    detail = bad_claim.json()["detail"]
    assert detail["code"] == "HANDOFF_CODE_INVALID"
    assert detail["remaining_attempts"] == 4
    assert detail["message"]
    record = _load(handoff_id)
    assert record["failed_attempts"] == 1
    assert record["claimed_at"] is None

    # 正确码领取：返回完整快照，且仅返回一次。
    claimed = client.post(
        f"{API}/{handoff_id}/claim", json={"code": code}, headers=admin_headers
    )
    assert claimed.status_code == 200, claimed.text
    claimed_body = claimed.json()
    assert set(claimed_body.keys()) == {"handoff"}
    snapshot = claimed_body["handoff"]
    assert set(snapshot.keys()) == SNAPSHOT_KEYS
    assert snapshot["id"] == handoff_id
    assert snapshot["title"] == "现场诊断：光猫离线"
    assert snapshot["input_type"] == "diagnose"
    assert snapshot["device_model"] == "HG8145X6"
    assert snapshot["scene"] == "客户现场 · 弱光告警"
    assert snapshot["summary"] == SUMMARY_SENTINEL
    assert snapshot["ocr_text"] == OCR_SENTINEL
    assert snapshot["image_ids"] == [material["image_id"]]
    assert snapshot["log_ids"] == [material["log_id"]]
    assert snapshot["analysis_ids"] == [material["analysis_id"]]
    assert snapshot["metadata"] == metadata
    assert snapshot["status"] == "claimed"
    assert snapshot["claimed_at"] is not None
    assert snapshot["revoked_at"] is None
    assert "code" not in snapshot and "code_hash" not in snapshot
    _assert_no_value_equals(claimed_body, code)
    record = _load(handoff_id)
    assert record["claimed_at"] is not None
    assert record["failed_attempts"] == 0
    first_claimed_at = record["claimed_at"]

    # 二次领取（同码）失败：409，已领取状态不可回退。
    second = client.post(
        f"{API}/{handoff_id}/claim", json={"code": code}, headers=admin_headers
    )
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["code"] == "HANDOFF_ALREADY_CLAIMED"
    # 已领取后提交错码也是 409（先判状态，不消耗次数，不泄漏码对错）。
    second_bad = client.post(
        f"{API}/{handoff_id}/claim", json={"code": wrong}, headers=admin_headers
    )
    assert second_bad.status_code == 409
    assert second_bad.json()["detail"]["code"] == "HANDOFF_ALREADY_CLAIMED"
    record = _load(handoff_id)
    assert record["claimed_at"] == first_claimed_at
    assert record["revoked_at"] is None

    # 领取后再撤销失败：409，撤销时间不被写入。
    revoke_after_claim = client.post(
        f"{API}/{handoff_id}/revoke", headers=admin_headers
    )
    assert revoke_after_claim.status_code == 409, revoke_after_claim.text
    assert revoke_after_claim.json()["detail"]["code"] == "HANDOFF_ALREADY_CLAIMED"
    record = _load(handoff_id)
    assert record["revoked_at"] is None
    assert record["claimed_at"] == first_claimed_at

    # 领取后列表为空。
    listed_after = client.get(API, headers=admin_headers)
    assert listed_after.status_code == 200
    assert listed_after.json()["items"] == []
    assert listed_after.json()["total"] == 0


# ── 3. 过期：列表隐藏，领取失败 ─────────────────────────────────────────────
def test_expired_handoff_hidden_from_list_and_claim_fails(client, admin_headers):
    created = _create(client, admin_headers)
    handoff_id = created.json()["handoff"]["id"]
    code = created.json()["code"]
    _set_expired(handoff_id, seconds_ago=1)

    listed = client.get(API, headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()["items"] == []
    assert listed.json()["total"] == 0
    assert handoff_id not in listed.text
    assert SUMMARY_SENTINEL not in listed.text

    claim = client.post(
        f"{API}/{handoff_id}/claim", json={"code": code}, headers=admin_headers
    )
    assert claim.status_code == 410, claim.text
    assert claim.json()["detail"]["code"] == "HANDOFF_EXPIRED"
    # 过期后提交错码也是 410（状态检查先于码校验，不增加失败次数）。
    wrong_claim = client.post(
        f"{API}/{handoff_id}/claim",
        json={"code": _wrong_code(code)},
        headers=admin_headers,
    )
    assert wrong_claim.status_code == 410
    assert wrong_claim.json()["detail"]["code"] == "HANDOFF_EXPIRED"
    record = _load(handoff_id)
    assert record["claimed_at"] is None
    assert record["revoked_at"] is None
    assert record["failed_attempts"] == 0


# ── 4. 撤销：列表隐藏、领取失败、幂等 ───────────────────────────────────────
def test_revoked_handoff_cannot_be_claimed_and_revoke_is_idempotent(
    client, admin_headers
):
    created = _create(client, admin_headers)
    handoff_id = created.json()["handoff"]["id"]
    code = created.json()["code"]

    revoked = client.post(f"{API}/{handoff_id}/revoke", headers=admin_headers)
    assert revoked.status_code == 200, revoked.text
    revoked_body = revoked.json()
    assert set(revoked_body.keys()) == {"handoff"}
    revoked_handoff = revoked_body["handoff"]
    assert set(revoked_handoff.keys()) == LIGHT_HANDOFF_KEYS
    assert revoked_handoff["id"] == handoff_id
    assert revoked_handoff["status"] == "revoked"
    assert revoked_handoff["revoked_at"] is not None
    assert revoked_handoff["claimed_at"] is None
    _assert_no_value_equals(revoked_body, code)
    assert SUMMARY_SENTINEL not in revoked.text
    first_revoked_at = revoked_handoff["revoked_at"]
    record = _load(handoff_id)
    assert record["revoked_at"] is not None and record["claimed_at"] is None

    listed = client.get(API, headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()["items"] == []
    assert listed.json()["total"] == 0
    assert handoff_id not in listed.text

    claim = client.post(
        f"{API}/{handoff_id}/claim", json={"code": code}, headers=admin_headers
    )
    assert claim.status_code == 410, claim.text
    assert claim.json()["detail"]["code"] == "HANDOFF_REVOKED"
    record = _load(handoff_id)
    assert record["claimed_at"] is None
    assert record["failed_attempts"] == 0

    # 重复撤销幂等：200，返回首次撤销时间，不改 claimed_at。
    again = client.post(f"{API}/{handoff_id}/revoke", headers=admin_headers)
    assert again.status_code == 200, again.text
    assert again.json()["handoff"]["status"] == "revoked"
    assert again.json()["handoff"]["revoked_at"] == first_revoked_at
    record = _load(handoff_id)
    assert record["claimed_at"] is None


# ── 5. 跨用户：不能列 / 领 / 撤，且不泄漏存在性、不触碰状态与计数 ────────────
def test_cross_user_cannot_list_claim_or_revoke(client, admin_headers, engineer_headers):
    admin_id = _user_id("admin")
    created = _create(
        client,
        admin_headers,
        title="管理员私密交接 ADMIN_TITLE_4D1",
        summary="ADMIN_PRIVATE_SUMMARY_4D1",
        ocr_text="ADMIN_PRIVATE_OCR_4D1",
        metadata={"token": "ADMIN_META_4D1"},
    )
    handoff_id = created.json()["handoff"]["id"]
    code = created.json()["code"]

    # 他人列表看不到，也没有任何 payload 线索。
    foreign_list = client.get(API, headers=engineer_headers)
    assert foreign_list.status_code == 200, foreign_list.text
    assert foreign_list.json()["items"] == []
    assert foreign_list.json()["total"] == 0
    assert handoff_id not in foreign_list.text
    assert "ADMIN_TITLE_4D1" not in foreign_list.text
    assert "ADMIN_PRIVATE_SUMMARY_4D1" not in foreign_list.text
    assert "ADMIN_META_4D1" not in foreign_list.text

    # 他人用正确码领取 → 404，响应与对不存在 id 的请求完全相同。
    foreign_claim = client.post(
        f"{API}/{handoff_id}/claim", json={"code": code}, headers=engineer_headers
    )
    ghost_claim = client.post(
        f"{API}/non-existent-handoff-id/claim",
        json={"code": code},
        headers=engineer_headers,
    )
    assert foreign_claim.status_code == 404, foreign_claim.text
    assert ghost_claim.status_code == 404, ghost_claim.text
    not_found = {"detail": {"code": "HANDOFF_NOT_FOUND", "message": "交接不存在"}}
    assert foreign_claim.json() == not_found
    assert ghost_claim.json() == not_found

    # 他人撤销 → 与不存在 id 完全相同的 404。
    foreign_revoke = client.post(f"{API}/{handoff_id}/revoke", headers=engineer_headers)
    ghost_revoke = client.post(
        f"{API}/non-existent-handoff-id/revoke", headers=engineer_headers
    )
    assert foreign_revoke.status_code == 404, foreign_revoke.text
    assert ghost_revoke.status_code == 404, ghost_revoke.text
    assert foreign_revoke.json() == not_found
    assert ghost_revoke.json() == not_found

    # 管理员侧记录完全未被他人请求影响。
    record = _load(handoff_id)
    assert record["user_id"] == admin_id
    assert record["claimed_at"] is None
    assert record["revoked_at"] is None
    assert record["failed_attempts"] == 0

    # 管理员自己仍可列出并成功领取。
    admin_list = client.get(API, headers=admin_headers)
    assert admin_list.status_code == 200
    assert [item["id"] for item in admin_list.json()["items"]] == [handoff_id]
    claim = client.post(
        f"{API}/{handoff_id}/claim", json={"code": code}, headers=admin_headers
    )
    assert claim.status_code == 200, claim.text
    assert claim.json()["handoff"]["summary"] == "ADMIN_PRIVATE_SUMMARY_4D1"


# ── 6. 引用材料归属：他人/无主/不存在全部 403，且不落库 ─────────────────────
@pytest.mark.parametrize(
    ("field", "id_key"),
    [
        ("image_ids", "image_id"),
        ("log_ids", "log_id"),
        ("analysis_ids", "analysis_id"),
    ],
)
def test_create_rejects_foreign_unowned_or_missing_material_refs(
    client, admin_headers, engineer_headers, field, id_key
):
    admin_id = _user_id("admin")
    engineer_id = _user_id("engineer")
    foreign = _seed_material(engineer_id)
    own = _seed_material(admin_id)
    unowned = _seed_material(None)

    foreign_id = foreign[id_key]
    own_id = own[id_key]
    unowned_id = unowned[id_key]
    missing_id = 987654321

    # 1) 属于他人的材料；2) 不存在的材料；3) 无主的历史材料；4) 本人 + 他人混合。
    cases = [
        ([foreign_id], [foreign_id]),
        ([missing_id], [missing_id]),
        ([unowned_id], [unowned_id]),
        ([own_id, foreign_id], [foreign_id]),
    ]
    for requested_ids, invalid_ids in cases:
        response = client.post(
            API,
            json=_create_body(**{field: requested_ids}),
            headers=admin_headers,
        )
        assert response.status_code == 403, (requested_ids, response.text)
        detail = response.json()["detail"]
        assert detail["code"] == "HANDOFF_MATERIAL_NOT_OWNED"
        assert detail["message"] == "引用的材料不存在或不属于当前用户"
        assert detail["invalid"] == {field: invalid_ids}
        # 错误里不能回显 payload，也不能区分「他人所有」与「不存在」的消息。
        assert "ADMIN" not in response.text
        assert SUMMARY_SENTINEL not in response.text
        assert _handoff_count(admin_id) == 0

    # 反向确认：请求者拥有材料时可以创建（管理员不能引用工程师的，反之亦然）。
    response = client.post(
        API, json=_create_body(**{field: [own_id]}), headers=admin_headers
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["handoff"]["status"] == "pending"
    claim = client.post(
        f"{API}/{created['handoff']['id']}/claim",
        json={"code": created["code"]},
        headers=admin_headers,
    )
    assert claim.status_code == 200, claim.text
    assert claim.json()["handoff"][field] == [own_id]

    # 工程师引用管理员的材料同样被拒。
    reverse = client.post(
        API,
        json=_create_body(**{field: [own_id]}),
        headers=engineer_headers,
    )
    assert reverse.status_code == 403, reverse.text
    assert reverse.json()["detail"]["code"] == "HANDOFF_MATERIAL_NOT_OWNED"
    assert reverse.json()["detail"]["invalid"] == {field: [own_id]}


# ── 7. 配置：码长、TTL、错误次数上限与锁死 ──────────────────────────────────
def test_code_length_ttl_and_attempt_limit_are_configurable(
    client, admin_headers, monkeypatch
):
    monkeypatch.setenv("MOBILE_HANDOFF_CODE_LENGTH", "8")
    monkeypatch.setenv("MOBILE_HANDOFF_TTL_SECONDS", "120")
    monkeypatch.setenv("MOBILE_HANDOFF_MAX_ATTEMPTS", "3")
    engineer_id = _user_id("engineer")  # 与其它用例状态隔离（本用例只用 admin）

    created = _create(client, admin_headers)
    body = created.json()
    handoff_id = body["handoff"]["id"]
    code = body["code"]
    assert re.fullmatch(r"\d{8}", code)
    assert body["handoff"]["expires_in_seconds"] in (119, 120)
    delta = _parse_dt(body["handoff"]["expires_at"]) - _parse_dt(
        body["handoff"]["created_at"]
    )
    assert delta.total_seconds() == 120

    wrong = _wrong_code(code)
    for expected_remaining in (2, 1):
        response = client.post(
            f"{API}/{handoff_id}/claim", json={"code": wrong}, headers=admin_headers
        )
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "HANDOFF_CODE_INVALID"
        assert detail["remaining_attempts"] == expected_remaining

    # 第 3 次错码到达上限 → 429，并记录失败次数。
    locked = client.post(
        f"{API}/{handoff_id}/claim", json={"code": wrong}, headers=admin_headers
    )
    assert locked.status_code == 429, locked.text
    locked_detail = locked.json()["detail"]
    assert locked_detail["code"] == "HANDOFF_TOO_MANY_ATTEMPTS"
    assert locked_detail["max_attempts"] == 3
    record = _load(handoff_id)
    assert record["failed_attempts"] == 3
    assert record["claimed_at"] is None

    # 锁死后即使提交正确码也 429（不能靠继续试错绕过）；且不再增加计数。
    correct_after_lock = client.post(
        f"{API}/{handoff_id}/claim", json={"code": code}, headers=admin_headers
    )
    assert correct_after_lock.status_code == 429, correct_after_lock.text
    assert (
        correct_after_lock.json()["detail"]["code"]
        == "HANDOFF_TOO_MANY_ATTEMPTS"
    )
    record = _load(handoff_id)
    assert record["failed_attempts"] == 3
    assert record["claimed_at"] is None

    # 锁死的交接不出现在待接收列表里；撤销后可重新创建。
    listed = client.get(API, headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 0
    assert handoff_id not in listed.text

    revoked = client.post(f"{API}/{handoff_id}/revoke", headers=admin_headers)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["handoff"]["status"] == "revoked"
    # 撤销后的锁死记录也不能领取，即使码正确。
    after_revoke = client.post(
        f"{API}/{handoff_id}/claim", json={"code": code}, headers=admin_headers
    )
    assert after_revoke.status_code == 410
    assert after_revoke.json()["detail"]["code"] == "HANDOFF_REVOKED"


def test_invalid_env_values_fall_back_to_safe_defaults(monkeypatch):
    from app.services.chat.mobile_handoff_service import (
        code_length,
        max_attempts,
        ttl_seconds,
    )

    monkeypatch.setenv("MOBILE_HANDOFF_TTL_SECONDS", "not-a-number")
    monkeypatch.setenv("MOBILE_HANDOFF_CODE_LENGTH", "5")  # 低于最小 6 位
    monkeypatch.setenv("MOBILE_HANDOFF_MAX_ATTEMPTS", "999999")
    assert ttl_seconds() == 900
    assert code_length() == 6
    assert max_attempts() == 5


# ── 8. 非法请求：422/400 且不产生交接单 ────────────────────────────────────
def test_invalid_create_payloads_do_not_create_handoffs(client, admin_headers):
    admin_id = _user_id("admin")
    cases = [
        ({"title": "   "}, 422, None),
        ({"title": "x" * 201}, 422, None),
        ({"input_type": ""}, 422, None),
        ({"image_ids": [-1]}, 422, "HANDOFF_INVALID_MATERIAL_ID"),
        ({"image_ids": [0]}, 422, "HANDOFF_INVALID_MATERIAL_ID"),
        ({"log_ids": list(range(1, 21 + 1))}, 422, None),
        ({"image_ids": list(range(1, 50 + 2))}, 422, None),
        ({"metadata": ["not", "an", "object"]}, 422, None),
        ({"metadata": {"blob": "x" * (16 * 1024 + 1)}}, 400, "HANDOFF_INVALID_METADATA"),
    ]
    for overrides, expected_status, expected_code in cases:
        response = client.post(
            API, json=_create_body(**overrides), headers=admin_headers
        )
        assert response.status_code == expected_status, (overrides.keys(), response.text)
        if expected_code is not None:
            assert response.json()["detail"]["code"] == expected_code
    assert _handoff_count(admin_id) == 0

    # 领取请求本身缺码/空白码：422，不需要也不应进入码校验。
    for bad_body in ({}, {"code": ""}, {"code": "   "}):
        response = client.post(
            f"{API}/any-handoff/claim", json=bad_body, headers=admin_headers
        )
        assert response.status_code == 422, (bad_body, response.text)


# ── 9. 模型结构与导出 ───────────────────────────────────────────────────────
def test_mobile_handoff_model_export_and_sqlite_table(client):
    import app.models as models
    from app.database.base import Base

    assert models.MobileHandoff is MobileHandoff
    assert MobileHandoff.__tablename__ == "mobile_handoffs"
    columns = set(MobileHandoff.__table__.columns.keys())
    assert columns == {
        "id",
        "user_id",
        "title",
        "input_type",
        "device_model",
        "scene",
        "summary",
        "ocr_text",
        "image_ids",
        "log_ids",
        "analysis_ids",
        "metadata_json",
        "code_hash",
        "failed_attempts",
        "created_at",
        "updated_at",
        "expires_at",
        "claimed_at",
        "revoked_at",
    }
    # 不保存明文码；code_hash 非空；主键是字符串高熵 id。
    assert "code" not in columns and "plain_code" not in columns
    assert MobileHandoff.__table__.columns["code_hash"].nullable is False
    assert MobileHandoff.__table__.columns["id"].type.python_type is str
    assert MobileHandoff.__table__.columns["id"].primary_key is True
    foreign_keys = {
        fk.parent.name: fk.target_fullname for fk in MobileHandoff.__table__.foreign_keys
    }
    assert foreign_keys == {"user_id": "users.id"}
    assert "mobile_handoffs" in Base.metadata.tables
    db = _db()
    try:
        assert inspect(db.get_bind()).has_table("mobile_handoffs")
    finally:
        db.close()
