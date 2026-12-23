"""用户额外权限：角色默认 + 单用户覆盖的合并语义与接口行为。"""

from __future__ import annotations

import pytest

from app.database import session as session_module
from app.models import User
from app.services.auth import AuthService
from app.services.auth.permission_service import (
    ACTION_KEYS,
    MODULE_KEYS,
    diff_from_role,
    effective_permissions,
    has_permission,
    role_defaults,
    summarize,
)


# ── 纯服务层：合并 / 覆盖语义 ─────────────────────────────


def test_admin_role_defaults_deny_ops_delete():
    """管理员默认不含「平台运维 → 删除」（删除账号只有开发者可用）。"""
    assert has_permission("admin", None, "runtime", "read") is True
    assert has_permission("admin", None, "quality", "delete") is True
    assert has_permission("admin", None, "ops", "update") is True
    assert has_permission("admin", None, "ops", "delete") is False


def test_developer_is_super_role_and_ignores_extra():
    defaults = role_defaults("developer")
    for module in MODULE_KEYS:
        for action in ACTION_KEYS:
            assert defaults[module][action] is True

    # 即使存了「收回」配置，开发者仍然全权（extra 不生效）
    extra = {"runtime": {"read": False}, "ops": {"delete": False}}
    assert has_permission("developer", extra, "runtime", "read") is True
    assert has_permission("developer", extra, "ops", "delete") is True


def test_user_role_has_no_backend_permission_by_default():
    for module in MODULE_KEYS:
        for action in ACTION_KEYS:
            assert has_permission("user", None, module, action) is False


def test_extra_can_grant_and_revoke_on_top_of_role_default():
    # 给「用户」角色加授「诊断运行 → 查看」
    assert has_permission("user", {"runtime": {"read": True}}, "runtime", "read") is True
    # 收回管理员的「内容与质量 → 删除」，其它格子不受影响
    extra = {"quality": {"delete": False}}
    assert has_permission("admin", extra, "quality", "delete") is False
    assert has_permission("admin", extra, "quality", "read") is True
    assert has_permission("admin", extra, "runtime", "delete") is True


def test_effective_permissions_matches_has_permission():
    extra = {"runtime": {"read": False}, "ops": {"delete": True}}
    matrix = effective_permissions("admin", extra)
    for module in MODULE_KEYS:
        for action in ACTION_KEYS:
            assert matrix[module][action] is has_permission("admin", extra, module, action)


def test_diff_from_role_keeps_only_overrides():
    target = role_defaults("user")
    target["runtime"]["read"] = True
    extra = diff_from_role("user", target)
    assert extra == {"runtime": {"read": True}}

    # 与角色默认完全相同 → 没有需要单独保存的格子
    assert diff_from_role("admin", role_defaults("admin")) == {}


def test_summarize_reports_grant_and_revoke_counts():
    plain = summarize("admin", None)
    assert plain["customized"] is False
    assert plain["added"] == 0 and plain["removed"] == 0
    assert plain["label"] == "角色默认"

    summary = summarize("admin", {"runtime": {"read": True}, "quality": {"delete": False}})
    assert summary["customized"] is True
    assert summary["added"] == 0  # runtime.read 本来就是 True，不算加授
    assert summary["removed"] == 1
    assert "-1" in summary["label"]

    dev = summarize("developer", None)
    assert dev["label"] == "全部权限"


# ── 接口层 ─────────────────────────────────────────────


@pytest.fixture()
def managed_user(client):
    """新建一个「用户」角色的被管理账号。

    注意：这里**不能**依赖 ``db_session`` —— 它会再跑一次
    ``_setup_in_memory_db``，把 ``client`` 已经认证好的内存库换掉，
    后续请求会因 token 对应的用户不存在而 401。
    """
    resp = client.post(
        "/api/v1/users",
        json={
            "username": "perm_target",
            "password": "Str0ng-Passw0rd!",
            "role": "user",
            "organization": "测试单位",
            "is_active": True,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_list_users_exposes_permission_summary(client, managed_user):
    resp = client.get("/api/v1/users", params={"search": "perm_target"})
    assert resp.status_code == 200, resp.text
    item = next(u for u in resp.json()["items"] if u["id"] == managed_user["id"])
    # 用户角色默认没有任何后台权限
    assert item["permission_summary"]["granted"] == 0
    assert item["permission_summary"]["label"] == "无后台权限"
    assert item["permissions"] is None


def test_get_permissions_returns_role_defaults_and_effective(client, managed_user):
    resp = client.get(f"/api/v1/users/{managed_user['id']}/permissions")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["user_id"] == managed_user["id"]
    assert data["username"] == "perm_target"
    assert data["role"] == "user"
    assert data["editable"] is True
    assert [m["key"] for m in data["modules"]] == list(MODULE_KEYS)
    assert [a["key"] for a in data["actions"]] == list(ACTION_KEYS)
    # 用户角色默认全无 → 生效矩阵也全无
    assert all(v is False for m in data["effective"].values() for v in m.values())


def test_save_permissions_roundtrip(client, managed_user):
    payload = {
        "runtime": {"read": True, "create": False, "update": False, "delete": False},
        "quality": {"read": True, "create": False, "update": False, "delete": False},
        "ops": {"read": False, "create": False, "update": False, "delete": False},
    }
    saved = client.put(
        f"/api/v1/users/{managed_user['id']}/permissions",
        json={"permissions": payload},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["effective"]["runtime"]["read"] is True
    assert body["effective"]["quality"]["read"] is True
    assert body["effective"]["ops"]["read"] is False
    # 只保存与角色默认不同的格子
    assert body["extra"] == {"runtime": {"read": True}, "quality": {"read": True}}
    assert body["summary"]["customized"] is True

    # 重新读取应与保存结果一致
    again = client.get(f"/api/v1/users/{managed_user['id']}/permissions").json()
    assert again["effective"] == body["effective"]
    assert again["extra"] == body["extra"]


def test_save_permissions_revoke_on_admin_default(client):
    """管理员可以收回角色默认（并加授默认不允许的格子）。"""
    listed = client.get("/api/v1/users", params={"search": "admin"}).json()["items"]
    admin = next(u for u in listed if u["username"] == "admin")
    payload = role_defaults(admin["role"])
    payload["ops"]["delete"] = True
    payload["quality"]["delete"] = False

    resp = client.put(
        f"/api/v1/users/{admin['id']}/permissions",
        json={"permissions": payload},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["effective"]["quality"]["delete"] is False
    assert body["effective"]["ops"]["delete"] is True
    assert body["extra"] == {
        "quality": {"delete": False},
        "ops": {"delete": True},
    }
    assert body["summary"]["added"] == 1
    assert body["summary"]["removed"] == 1


def test_developer_account_rejects_permission_edit(client):
    """开发者账号始终全权，接口拒绝为其单独配置。"""
    db = session_module.create_session()
    try:
        dev = User(
            username="dev_target",
            role="developer",
            organization="测试单位",
            is_active=True,
        )
        db.add(dev)
        db.commit()
        db.refresh(dev)
        dev_id = dev.id
        # admin 不能授予 developer；测试账号由受控测试代码直接落库。
        token = AuthService(db)._create_token(dev)
    finally:
        db.close()
    dev_headers = {"Authorization": f"Bearer {token}"}

    resp = client.put(
        f"/api/v1/users/{dev_id}/permissions",
        json={"permissions": role_defaults("developer")},
        headers=dev_headers,
    )
    assert resp.status_code == 400, resp.text
    assert "无需单独配置" in resp.json()["detail"]

    got = client.get(f"/api/v1/users/{dev_id}/permissions", headers=dev_headers)
    assert got.status_code == 200
    assert got.json()["editable"] is False


def test_unknown_module_or_action_is_rejected(client, managed_user):
    bad_module = client.put(
        f"/api/v1/users/{managed_user['id']}/permissions",
        json={"permissions": {"nope": {"read": True}}},
    )
    assert bad_module.status_code == 422, bad_module.text

    bad_action = client.put(
        f"/api/v1/users/{managed_user['id']}/permissions",
        json={"permissions": {"runtime": {"fly": True}}},
    )
    assert bad_action.status_code == 422, bad_action.text


def test_permissions_on_missing_user_is_404(client):
    assert client.get("/api/v1/users/999999/permissions").status_code == 404
    assert (
        client.put("/api/v1/users/999999/permissions", json={"permissions": {}}).status_code
        == 404
    )


# ── 权限的「保存生效」：配置直接决定接口能不能访问 ──────────


def _token_for(client, username: str, password: str) -> dict:
    """用指定账号登录，返回可直接用于请求的 headers。"""
    resp = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_saved_permissions_control_actual_access(client, managed_user):
    """核心闭环：加授后能进，收回后进不去 —— 权限配置不是只存不验。"""
    uid = managed_user["id"]
    headers = _token_for(client, "perm_target", "Str0ng-Passw0rd!")

    # 初始：用户角色默认没有任何后台权限
    assert client.get("/api/v1/admin/conversations", headers=headers).status_code == 403
    assert client.get("/api/v1/users", headers=headers).status_code == 403

    # 加授「诊断运行 → 查看」：对话内容可读，但仍进不了用户管理
    grant_runtime = {m: dict(role_defaults("user")[m]) for m in MODULE_KEYS}
    grant_runtime["runtime"]["read"] = True
    assert (
        client.put(
            f"/api/v1/users/{uid}/permissions", json={"permissions": grant_runtime}
        ).status_code
        == 200
    )
    assert client.get("/api/v1/admin/conversations", headers=headers).status_code == 200
    assert client.get("/api/v1/admin/conversations/failed-count", headers=headers).status_code == 200
    assert client.get("/api/v1/users", headers=headers).status_code == 403

    # 再加授「平台运维 → 查看」：用户管理列表可读，但删除（写）仍被拦住
    grant_ops = {m: dict(grant_runtime[m]) for m in MODULE_KEYS}
    grant_ops["ops"]["read"] = True
    assert (
        client.put(
            f"/api/v1/users/{uid}/permissions", json={"permissions": grant_ops}
        ).status_code
        == 200
    )
    assert client.get("/api/v1/users", headers=headers).status_code == 200
    assert client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "username": "should_fail",
            "password": "Str0ng-Passw0rd!",
            "role": "user",
        },
    ).status_code == 403

    # 全部收回：立刻失效
    assert (
        client.put(
            f"/api/v1/users/{uid}/permissions", json={"permissions": {}}
        ).status_code
        == 200
    )
    assert client.get("/api/v1/admin/conversations", headers=headers).status_code == 403
    assert client.get("/api/v1/users", headers=headers).status_code == 403


def test_developer_and_admin_still_pass_by_role_default(client, admin_headers, engineer_headers):
    """角色默认档位不受影响：管理员照旧全通，工程师照旧无后台权限。"""
    assert client.get("/api/v1/admin/conversations", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/users", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/admin/conversations", headers=engineer_headers).status_code == 403
    assert client.get("/api/v1/users", headers=engineer_headers).status_code == 403
