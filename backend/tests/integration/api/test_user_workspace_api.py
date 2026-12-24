"""用户工作区后端能力：收藏、任务中心、结论卡、快捷动作、证据抽屉与会话模型更新。"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

CHAT = "/api/v1/chat-sessions"
WS = "/api/v1/workspace"

HIGH_ANSWER = """设备无法启动，电源指示灯不亮。

可能原因：电源模块老化或供电线路接触不良。

下一步：
1. 检查电源适配器与设备供电接口是否接触良好。
2. 更换同规格电源模块并重启设备。
3. 若仍无法启动，请提供故障前后的日志与设备型号。
"""

SENSITIVE_ANSWER = """设备无法启动，电源指示灯不亮。

可能原因：电源模块老化。内部推理显示 TokenUsage 与 traceback 异常。

下一步：
- 检查 /app/backend/app/services/chat/workspace_service.py 的配置并更换电源模块。
- 查看 [工具日志](/app/logs/device.log) 后重启设备。
- 清理 backend/tmp/cache 并提交 Traceback 工具日志后确认接线是否松动。
"""


def _db():
    from app.database import session as sm

    return sm.SessionLocal()


def _new_session(client, headers, title="测试会话", **extra):
    body = {"title": title}
    body.update(extra)
    resp = client.post(CHAT, json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _new_message(client, headers, session_id, content, role="assistant", **extra):
    body = {"role": role, "content": content}
    body.update(extra)
    resp = client.post(f"{CHAT}/{session_id}/messages", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_workspace_endpoints_require_authentication(anon_client):
    cases = [
        ("GET", f"{WS}/favorites", None),
        ("POST", f"{WS}/favorites", {"content": "收藏"}),
        ("GET", f"{WS}/favorites/1", None),
        ("GET", f"{WS}/favorites/1/citation", None),
        ("GET", f"{WS}/favorites/1/citation?version=latest", None),
        ("PATCH", f"{WS}/favorites/1", {"title": "x"}),
        ("DELETE", f"{WS}/favorites/1", None),
        ("GET", f"{WS}/tasks", None),
        ("POST", f"{WS}/tasks", {"title": "任务"}),
        ("GET", f"{WS}/tasks/1", None),
        ("PATCH", f"{WS}/tasks/1", {"is_read": True}),
        ("POST", f"{WS}/tasks/1/retry", None),
        ("POST", f"{WS}/tasks/1/cancel", None),
        ("DELETE", f"{WS}/tasks/1", None),
        ("GET", f"{WS}/sessions/1/messages/1/conclusion", None),
        ("POST", f"{WS}/sessions/1/messages/1/conclusion", None),
        ("POST", f"{WS}/sessions/1/messages/1/actions", {"action": "checklist"}),
        ("GET", f"{WS}/sessions/1/messages/1/evidence", None),
    ]
    for method, path, payload in cases:
        resp = anon_client.request(method, path, json=payload)
        assert resp.status_code == 401, (method, path, resp.text)


def test_workspace_models_export_and_independent_references():
    from app.models import DiagnosticTask, MessageInsight, UserFavorite
    from app.models.chat import (
        DiagnosticTask as ChatDiagnosticTask,
        MessageInsight as ChatMessageInsight,
        UserFavorite as ChatUserFavorite,
    )

    assert DiagnosticTask is ChatDiagnosticTask
    assert MessageInsight is ChatMessageInsight
    assert UserFavorite is ChatUserFavorite
    assert UserFavorite.__tablename__ == "user_favorites"
    assert DiagnosticTask.__tablename__ == "diagnostic_tasks"
    assert MessageInsight.__tablename__ == "message_insights"
    for model in (UserFavorite, DiagnosticTask):
        assert len(model.__table__.c.session_id.foreign_keys) == 0
        assert len(model.__table__.c.message_id.foreign_keys) == 0
    assert MessageInsight.__table__.c.message_id.unique is True


def test_favorites_crud_search_persistence_and_isolation(
    client, admin_headers, engineer_headers
):
    admin_session = _new_session(client, admin_headers, "收藏来源会话")
    sid = admin_session["id"]
    mid = _new_message(client, admin_headers, sid, "刹车异响排查回答")["id"]

    content1 = "检查刹车片磨损情况，必要时更换。"
    r = client.post(
        f"{WS}/favorites",
        json={
            "session_id": sid,
            "message_id": mid,
            "title": "",
            "question": "刹车异响怎么办",
            "content": content1,
            "excerpt": "刹车片检查摘要",
            "tags": ["制动", "紧急"],
            "device_model": "X100",
            "fault_code": "E-102",
            "note": "Night Check",
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    fav1 = r.json()
    fav1_id = fav1["id"]
    assert fav1["title"] == content1[:30]
    assert fav1["question"] == "刹车异响怎么办"
    assert fav1["content"] == content1
    assert fav1["tags"] == ["制动", "紧急"]
    assert fav1["session_id"] == sid and fav1["message_id"] == mid
    assert fav1["created_at"] and fav1["updated_at"]
    for field in (
        "id",
        "session_id",
        "message_id",
        "title",
        "question",
        "content",
        "excerpt",
        "tags",
        "device_model",
        "fault_code",
        "note",
        "created_at",
        "updated_at",
    ):
        assert field in fav1

    r = client.post(
        f"{WS}/favorites",
        json={
            "content": "电源模块过热保护导致停机",
            "excerpt": "电源检修记录",
            "tags": ["Power"],
            "device_model": "Y200",
            "fault_code": "PWR-9",
            "note": "Urgent",
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    fav2_id = r.json()["id"]

    # 删除来源会话后，快照收藏仍然保留（无外键依赖）。
    assert client.delete(f"{CHAT}/{sid}", headers=admin_headers).status_code == 204
    assert client.get(f"{WS}/favorites/{fav1_id}", headers=admin_headers).status_code == 200

    # 大小写不敏感搜索 tags/title/content/excerpt/device_model/fault_code/note。
    for q, expected_id in [
        ("power", fav2_id),
        ("紧急", fav1_id),
        ("NIGHT", fav1_id),
        ("检修记录", fav2_id),
        ("x100", fav1_id),
        ("e-102", fav1_id),
    ]:
        r = client.get(f"{WS}/favorites", params={"q": q}, headers=admin_headers)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["total"] == 1, (q, data)
        assert data["items"][0]["id"] == expected_id, (q, data)

    for params, expected_id in [
        ({"device_model": "X100"}, fav1_id),
        ({"fault_code": "PWR-9"}, fav2_id),
    ]:
        data = client.get(f"{WS}/favorites", params=params, headers=admin_headers).json()
        assert data["total"] == 1
        assert data["items"][0]["id"] == expected_id

    # PATCH 任意可编辑字段；更新 updated_at，并让刚更新的收藏排在前面。
    patch = client.patch(
        f"{WS}/favorites/{fav1_id}",
        json={
            "title": "刹车检查指南",
            "content": "更换刹车片后路试确认制动力。",
            "excerpt": "更新摘要",
            "tags": ["Brake", "安全"],
            "device_model": "X101",
            "fault_code": "BRK-1",
            "note": "复检",
            "question": "制动问题",
        },
        headers=admin_headers,
    )
    assert patch.status_code == 200, patch.text
    updated = patch.json()
    assert updated["title"] == "刹车检查指南"
    assert updated["content"] == "更换刹车片后路试确认制动力。"
    assert updated["tags"] == ["Brake", "安全"]
    assert updated["question"] == "制动问题"
    assert updated["updated_at"] >= fav1["updated_at"]

    data = client.get(f"{WS}/favorites", headers=admin_headers).json()
    assert data["total"] == 2
    assert [item["id"] for item in data["items"]] == [fav1_id, fav2_id]
    paged = client.get(
        f"{WS}/favorites", params={"limit": 1, "offset": 1}, headers=admin_headers
    ).json()
    assert paged["total"] == 2 and len(paged["items"]) == 1
    assert paged["items"][0]["id"] == fav2_id

    # 校验错误信息明确，且无需事务残留。
    assert (
        client.post(
            f"{WS}/favorites", json={"content": "  ", "excerpt": " "}, headers=admin_headers
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{WS}/favorites", json={"content": "有效", "tags": "bad"}, headers=admin_headers
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"{WS}/favorites/{fav1_id}",
            json={"content": "", "excerpt": ""},
            headers=admin_headers,
        ).status_code
        == 422
    )

    # 资源按用户隔离：列表互不可见，详情/修改/删除他人资源一律 404。
    eng_list = client.get(f"{WS}/favorites", headers=engineer_headers)
    assert eng_list.status_code == 200
    assert eng_list.json()["items"] == [] and eng_list.json()["total"] == 0
    cross_link = client.post(
        f"{WS}/favorites",
        json={"session_id": sid, "message_id": mid, "content": "越权收藏"},
        headers=engineer_headers,
    )
    assert cross_link.status_code == 404
    for method, payload in [
        ("GET", None),
        ("PATCH", {"title": "篡改"}),
        ("DELETE", None),
    ]:
        resp = client.request(
            method,
            f"{WS}/favorites/{fav1_id}",
            json=payload,
            headers=engineer_headers,
        )
        assert resp.status_code == 404, (method, resp.text)
    assert (
        client.get(f"{WS}/favorites/{fav1_id}", headers=admin_headers).json()["title"]
        == "刹车检查指南"
    )

    eng_fav = client.post(
        f"{WS}/favorites", json={"content": "工程师自己的收藏"}, headers=engineer_headers
    )
    assert eng_fav.status_code == 201
    eng_data = client.get(f"{WS}/favorites", headers=engineer_headers).json()
    assert eng_data["total"] == 1
    assert eng_data["items"][0]["id"] == eng_fav.json()["id"]
    admin_ids = [
        item["id"]
        for item in client.get(f"{WS}/favorites", headers=admin_headers).json()["items"]
    ]
    assert eng_fav.json()["id"] not in admin_ids

    assert client.delete(f"{WS}/favorites/{fav1_id}", headers=admin_headers).status_code == 204
    assert client.get(f"{WS}/favorites/{fav1_id}", headers=admin_headers).status_code == 404
    assert client.get(f"{WS}/favorites/{fav1_id}", headers=engineer_headers).status_code == 404
    assert client.get(f"{WS}/favorites", headers=admin_headers).json()["total"] == 1


def _same_instant(a, b):
    left = datetime.fromisoformat(a.replace("Z", "+00:00"))
    right = datetime.fromisoformat(b.replace("Z", "+00:00"))
    if (left.tzinfo is None) != (right.tzinfo is None):
        left, right = left.replace(tzinfo=None), right.replace(tzinfo=None)
    return left == right


def test_favorite_source_version_and_citation_snapshot_or_latest(
    client, admin_headers
):
    """收藏响应暴露来源快照；引用默认取收藏快照，显式 latest 才回读最新版本。"""

    sess = _new_session(client, admin_headers, "收藏版本来源会话")
    sid = sess["id"]
    msg = _new_message(client, admin_headers, sid, "当前展示版本：先检查电源接线。")
    mid = msg["id"]
    versions = [
        {"content": "初版回答：可能是电源接线松动。", "model": "old-model"},
        {"content": "当前展示版本：先检查电源接线。", "model": "deepseek-chat"},
        {"content": "最新回答：电源模块老化，请更换电源模块。", "model": "deepseek-reasoner"},
    ]

    r = client.put(
        f"{CHAT}/{sid}/messages/{mid}",
        json={"versions": versions, "active_version": 1, "model": "deepseek-chat"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text

    created = client.post(
        f"{WS}/favorites",
        json={
            "session_id": sid,
            "message_id": mid,
            "title": "电源接线排查",
            "question": "电源灯不亮",
            "content": versions[1]["content"],
            "excerpt": "电源接线排查摘要",
            "tags": ["电源"],
            "source_model": "forged-by-client",
            "source_version": 0,
            "source_created_at": "2000-01-01T00:00:00Z",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    fav = created.json()
    fav_id = fav["id"]
    # 来源只从原消息当前展示版本派生，客户端传入的来源字段被忽略。
    assert fav["source_model"] == "deepseek-chat"
    assert fav["source_version"] == 1
    assert fav["source_created_at"] and _same_instant(fav["source_created_at"], msg["created_at"])
    assert fav["latest_version"] == 2
    assert fav["latest_model"] == "deepseek-reasoner"
    assert fav["has_newer_version"] is True
    assert fav["original_available"] is True
    assert fav["content"] == versions[1]["content"]

    # 详情与列表返回同一组来源/版本派生字段。
    detail = client.get(f"{WS}/favorites/{fav_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    for key in ("source_model", "source_version", "source_created_at", "latest_version", "has_newer_version", "latest_model", "original_available"):
        assert detail.json()[key] == fav[key], key
    listed = client.get(
        f"{WS}/favorites", params={"q": "电源接线排查"}, headers=admin_headers
    ).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == fav_id
    for key in ("source_model", "source_version", "source_created_at", "latest_version", "has_newer_version"):
        assert listed["items"][0][key] == fav[key], key

    # 默认（及显式 snapshot）引用收藏时的快照内容与来源模型。
    for params in ({}, {"version": "snapshot"}, {"version": ""}):
        cit = client.get(f"{WS}/favorites/{fav_id}/citation", params=params, headers=admin_headers)
        assert cit.status_code == 200, cit.text
        data = cit.json()
        assert data["favorite_id"] == fav_id
        assert data["version"] == "snapshot"
        assert data["version_index"] == 1 == data["source_version"]
        assert data["content"] == versions[1]["content"]
        assert "最新回答" not in data["content"]
        assert data["model"] == "deepseek-chat" == data["source_model"]
        assert data["source_version"] == 1
        assert data["source_created_at"] and _same_instant(data["source_created_at"], msg["created_at"])
        assert data["latest_version"] == 2 and data["latest_model"] == "deepseek-reasoner"
        assert data["has_newer_version"] is True and data["original_available"] is True
        assert data["title"] == "电源接线排查" and data["question"] == "电源灯不亮"
        assert data["tags"] == ["电源"]

    # 显式 latest 才返回原消息当前最新版本（第 3 版）的正文与模型。
    latest = client.get(
        f"{WS}/favorites/{fav_id}/citation", params={"version": "latest"}, headers=admin_headers
    )
    assert latest.status_code == 200, latest.text
    data = latest.json()
    assert data["version"] == "latest"
    assert data["version_index"] == 2
    assert data["content"] == versions[2]["content"]
    assert data["model"] == "deepseek-reasoner"
    # 来源快照元信息保持不变，不被 latest 覆盖。
    assert data["source_version"] == 1 and data["source_model"] == "deepseek-chat"
    assert data["favorite_id"] == fav_id and data["has_newer_version"] is True
    assert "置信度" not in json.dumps(data, ensure_ascii=False)

    # 非法版本选择显式报错，不会静默回退到任一版本。
    for bad in ("newest", "2", "summary"):
        resp = client.get(
            f"{WS}/favorites/{fav_id}/citation", params={"version": bad}, headers=admin_headers
        )
        assert resp.status_code == 422, (bad, resp.text)

    # 编辑收藏正文只改收藏快照，不改来源模型/版本；默认引用随之返回编辑后的快照。
    patched = client.patch(
        f"{WS}/favorites/{fav_id}",
        json={
            "title": "电源接线排查（修订）",
            "content": "编辑后的收藏快照内容。",
            "source_model": "forged-by-client",
            "source_version": 0,
            "source_created_at": "2000-01-01T00:00:00Z",
        },
        headers=admin_headers,
    )
    assert patched.status_code == 200, patched.text
    pj = patched.json()
    assert pj["content"] == "编辑后的收藏快照内容。"
    assert pj["title"] == "电源接线排查（修订）"
    assert pj["source_model"] == "deepseek-chat" and pj["source_version"] == 1
    assert pj["source_created_at"] and _same_instant(pj["source_created_at"], msg["created_at"])
    assert pj["latest_version"] == 2 and pj["has_newer_version"] is True
    snap_after = client.get(
        f"{WS}/favorites/{fav_id}/citation", headers=admin_headers
    ).json()
    assert snap_after["content"] == "编辑后的收藏快照内容。"
    latest_after = client.get(
        f"{WS}/favorites/{fav_id}/citation", params={"version": "latest"}, headers=admin_headers
    ).json()
    assert latest_after["content"] == versions[2]["content"]


def test_favorite_citation_without_newer_version_and_unlinked(client, admin_headers):
    """没有 versions 的普通消息即第 0 版且没有新版；无关联消息的收藏只有快照。"""

    sess = _new_session(client, admin_headers, "无新版收藏会话")
    sid = sess["id"]
    msg = _new_message(client, admin_headers, sid, "普通回答：检查接线端子是否松动。")
    mid = msg["id"]
    r = client.put(
        f"{CHAT}/{sid}/messages/{mid}",
        json={"model": "qwen-max"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text

    created = client.post(
        f"{WS}/favorites",
        json={
            "session_id": sid,
            "message_id": mid,
            "title": "普通回答收藏",
            "content": "收藏时的精简要点：先检查接线端子。",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    fav = created.json()
    fav_id = fav["id"]
    assert fav["source_model"] == "qwen-max"
    assert fav["source_version"] == 0
    assert fav["source_created_at"] and _same_instant(fav["source_created_at"], msg["created_at"])
    assert fav["latest_version"] == 0
    assert fav["latest_model"] == "qwen-max"
    assert fav["has_newer_version"] is False
    assert fav["original_available"] is True

    snap = client.get(f"{WS}/favorites/{fav_id}/citation", headers=admin_headers)
    assert snap.status_code == 200, snap.text
    assert snap.json()["version"] == "snapshot"
    assert snap.json()["content"] == "收藏时的精简要点：先检查接线端子。"
    assert snap.json()["version_index"] == 0 and snap.json()["has_newer_version"] is False
    latest = client.get(
        f"{WS}/favorites/{fav_id}/citation", params={"version": "latest"}, headers=admin_headers
    )
    assert latest.status_code == 200, latest.text
    data = latest.json()
    assert data["version"] == "latest" and data["version_index"] == 0
    assert data["content"] == "普通回答：检查接线端子是否松动。"
    assert data["model"] == "qwen-max"
    assert data["has_newer_version"] is False and data["latest_version"] == 0

    # 版本条目没有单独 model 时回退到消息级 model；若 active_version 缺失则当前展示第 0 版。
    versions = [
        {"content": "第一版：检查电源适配器。"},
        {"content": "第二版：检查电源适配器，并更换电源模块。"},
    ]
    upd = client.put(
        f"{CHAT}/{sid}/messages/{mid}",
        json={"versions": versions, "model": "glm-4"},
        headers=admin_headers,
    )
    assert upd.status_code == 200, upd.text
    fallback = client.post(
        f"{WS}/favorites",
        json={"session_id": sid, "message_id": mid, "content": "第一版：检查电源适配器。"},
        headers=admin_headers,
    )
    assert fallback.status_code == 201, fallback.text
    fj = fallback.json()
    assert fj["source_version"] == 0 and fj["source_model"] == "glm-4"  # type: ignore[comparison-overlap]
    assert fj["latest_version"] == 1 and fj["latest_model"] == "glm-4"
    assert fj["has_newer_version"] is True
    fj_latest = client.get(
        f"{WS}/favorites/{fj['id']}/citation", params={"version": "latest"}, headers=admin_headers
    )
    assert fj_latest.status_code == 200, fj_latest.text
    assert fj_latest.json()["content"] == versions[1]["content"]
    assert fj_latest.json()["model"] == "glm-4"

    # 不关联任何消息的收藏：来源/版本字段为空，没有“最新版本”可引用。
    plain = client.post(
        f"{WS}/favorites",
        json={"content": "手动收藏的笔记，没有来源消息。", "title": "手动笔记"},
        headers=admin_headers,
    )
    assert plain.status_code == 201, plain.text
    pj = plain.json()
    assert pj["source_model"] is None and pj["source_version"] is None
    assert pj["source_created_at"] is None
    assert pj["latest_version"] is None and pj["latest_model"] is None
    assert pj["has_newer_version"] is False and pj["original_available"] is False
    p_snap = client.get(f"{WS}/favorites/{pj['id']}/citation", headers=admin_headers)
    assert p_snap.status_code == 200, p_snap.text
    assert p_snap.json()["content"] == "手动收藏的笔记，没有来源消息。"
    assert p_snap.json()["model"] is None and p_snap.json()["version_index"] is None
    p_latest = client.get(
        f"{WS}/favorites/{pj['id']}/citation", params={"version": "latest"}, headers=admin_headers
    )
    assert p_latest.status_code == 404, p_latest.text
    assert "最新版本" in p_latest.json()["detail"]


def test_favorite_source_versions_survive_deleted_original(client, admin_headers):
    """原会话/消息删除或软删除后：来源快照仍可读、默认引用仍可用、latest 明确不可用。"""

    from app.models.chat.chat_session import ChatMessage, ChatSession

    sess = _new_session(client, admin_headers, "来源将被删除的会话")
    sid = sess["id"]
    msg = _new_message(client, admin_headers, sid, "原始回答：检查保险丝。")
    mid = msg["id"]
    versions = [
        {"content": "原始回答：检查保险丝。", "model": "deepseek-chat"},
        {"content": "新版回答：保险丝熔断，请更换同规格保险丝。", "model": "deepseek-chat"},
    ]
    assert client.put(
        f"{CHAT}/{sid}/messages/{mid}",
        json={"versions": versions, "active_version": 1, "model": "deepseek-chat"},
        headers=admin_headers,
    ).status_code == 200
    created = client.post(
        f"{WS}/favorites",
        json={"session_id": sid, "message_id": mid, "title": "保险丝排查", "content": versions[1]["content"]},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    fav_id = created.json()["id"]
    assert created.json()["source_version"] == 1
    assert created.json()["has_newer_version"] is False

    # 软删除（is_deleted）原会话：即使消息行仍在也不得继续读取最新版本。
    db = _db()
    session_row = db.get(ChatSession, sid)
    assert session_row is not None
    session_row.is_deleted = True
    db.commit()
    db.close()

    detail = client.get(f"{WS}/favorites/{fav_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    dj = detail.json()
    assert dj["content"] == versions[1]["content"]
    assert dj["source_model"] == "deepseek-chat" and dj["source_version"] == 1
    assert dj["source_created_at"] and _same_instant(dj["source_created_at"], msg["created_at"])
    assert dj["latest_version"] is None and dj["latest_model"] is None
    assert dj["has_newer_version"] is False and dj["original_available"] is False

    snap = client.get(f"{WS}/favorites/{fav_id}/citation", headers=admin_headers)
    assert snap.status_code == 200, snap.text
    assert snap.json()["content"] == versions[1]["content"]
    assert snap.json()["version"] == "snapshot" and snap.json()["version_index"] == 1
    blocked = client.get(
        f"{WS}/favorites/{fav_id}/citation", params={"version": "latest"}, headers=admin_headers
    )
    assert blocked.status_code == 404, blocked.text
    assert "最新版本" in blocked.json()["detail"]

    # 消息行被物理删除：同样只保留快照引用。
    db = _db()
    session_row = db.get(ChatSession, sid)
    session_row.is_deleted = False
    db.commit()
    row = db.get(ChatMessage, mid)
    if row is not None:
        db.delete(row)
        db.commit()
    db.close()
    detail2 = client.get(f"{WS}/favorites/{fav_id}", headers=admin_headers)
    assert detail2.status_code == 200, detail2.text
    assert detail2.json()["latest_version"] is None and detail2.json()["original_available"] is False
    assert detail2.json()["has_newer_version"] is False
    assert detail2.json()["source_version"] == 1 and detail2.json()["source_model"] == "deepseek-chat"
    blocked2 = client.get(
        f"{WS}/favorites/{fav_id}/citation", params={"version": "latest"}, headers=admin_headers
    )
    assert blocked2.status_code == 404, blocked2.text
    snap2 = client.get(f"{WS}/favorites/{fav_id}/citation", headers=admin_headers)
    assert snap2.status_code == 200 and snap2.json()["content"] == versions[1]["content"]


def test_favorite_citation_cross_user_cannot_read_or_reference(
    client, admin_headers, engineer_headers
):
    """跨用户引用收藏或伪造指向他人消息的关联，均不得读取他人内容。"""

    from app.models.chat.chat_session import ChatSession
    from app.models.chat.user_workspace import UserFavorite

    admin_sess = _new_session(client, admin_headers, "管理员来源会话")
    admin_sid = admin_sess["id"]
    admin_mid = _new_message(client, admin_headers, admin_sid, "管理员私密回答：secret-answer-7。")["id"]
    versions = [
        {"content": "管理员私密回答：secret-answer-7。", "model": "deepseek-chat"},
        {"content": "管理员新版私密回答：secret-latest-9。", "model": "deepseek-reasoner"},
    ]
    assert client.put(
        f"{CHAT}/{admin_sid}/messages/{admin_mid}",
        json={"versions": versions, "active_version": 0, "model": "deepseek-chat"},
        headers=admin_headers,
    ).status_code == 200
    admin_fav = client.post(
        f"{WS}/favorites",
        json={"session_id": admin_sid, "message_id": admin_mid, "title": "管理员收藏", "content": versions[0]["content"]},
        headers=admin_headers,
    )
    assert admin_fav.status_code == 201, admin_fav.text
    admin_fav_id = admin_fav.json()["id"]

    # 工程师访问管理员的收藏引用：默认/最新/非法参数一律 404，不泄露存在性。
    for params in ({}, {"version": "latest"}, {"version": "snapshot"}, {"version": "bogus"}):
        resp = client.get(
            f"{WS}/favorites/{admin_fav_id}/citation", params=params, headers=engineer_headers
        )
        assert resp.status_code == 404, (params, resp.text)
        body_text = json.dumps(resp.json(), ensure_ascii=False)
        assert "secret-answer-7" not in body_text and "secret-latest-9" not in body_text

    # 工程师也不能把管理员的消息/会话作为收藏来源。
    cross = client.post(
        f"{WS}/favorites",
        json={"session_id": admin_sid, "message_id": admin_mid, "content": "越权收藏"},
        headers=engineer_headers,
    )
    assert cross.status_code == 404, cross.text

    # 即使存在一条“脏数据”收藏（工程师自己的收藏行指向了管理员的消息/会话），
    # 也绝不回读管理员的内容：引用派生字段为空，latest 按不存在处理，默认只能取自己的快照。
    eng_fav = client.post(
        f"{WS}/favorites",
        json={"content": "工程师自己的快照内容。"},
        headers=engineer_headers,
    )
    assert eng_fav.status_code == 201, eng_fav.text
    eng_fav_id = eng_fav.json()["id"]
    db = _db()
    row = db.get(UserFavorite, eng_fav_id)
    row.session_id = admin_sid
    row.message_id = admin_mid
    row.source_model = "deepseek-chat"
    row.source_version = 0
    db.commit()
    db.close()

    detail = client.get(f"{WS}/favorites/{eng_fav_id}", headers=engineer_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["content"] == "工程师自己的快照内容。"
    assert detail.json()["original_available"] is False
    assert detail.json()["latest_version"] is None and detail.json()["latest_model"] is None
    assert detail.json()["has_newer_version"] is False
    assert "secret" not in detail.text
    snap = client.get(f"{WS}/favorites/{eng_fav_id}/citation", headers=engineer_headers)
    assert snap.status_code == 200, snap.text
    assert snap.json()["content"] == "工程师自己的快照内容。"
    assert snap.json()["original_available"] is False and snap.json()["latest_version"] is None
    assert "secret" not in snap.text
    latest = client.get(
        f"{WS}/favorites/{eng_fav_id}/citation", params={"version": "latest"}, headers=engineer_headers
    )
    assert latest.status_code == 404, latest.text
    assert "secret" not in latest.text

    # 管理员自己的引用不受影响。
    own = client.get(
        f"{WS}/favorites/{admin_fav_id}/citation", params={"version": "latest"}, headers=admin_headers
    )
    assert own.status_code == 200, own.text
    assert own.json()["content"] == versions[1]["content"]
    # 管理员会话/消息行未被工程师请求修改。
    db = _db()
    admin_session_row = db.get(ChatSession, admin_sid)
    assert admin_session_row is not None and not admin_session_row.is_deleted
    db.close()


def test_tasks_lifecycle_unread_filters_retry_cancel_and_isolation(
    client, admin_headers, engineer_headers
):
    admin_session = _new_session(client, admin_headers, "任务来源会话")
    sid = admin_session["id"]
    mid = _new_message(client, admin_headers, sid, "诊断任务来源回答")["id"]

    r = client.post(
        f"{WS}/tasks",
        json={
            "title": "  诊断任务一  ",
            "kind": "log",
            "stage": "排队中",
            "session_id": sid,
            "message_id": mid,
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    task1 = r.json()
    t1_id = task1["id"]
    assert task1["title"] == "诊断任务一"
    assert task1["status"] == "queued" and task1["progress"] == 0
    assert task1["is_read"] is False and task1["completed_at"] is None
    assert task1["kind"] == "log" and task1["stage"] == "排队中"
    assert task1["session_id"] == sid and task1["message_id"] == mid

    r = client.post(
        f"{WS}/tasks",
        json={
            "title": "已完成任务",
            "status": "completed",
            "progress": 100,
            "stage": "完成",
            "result_summary": "诊断完成",
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    task2 = r.json()
    t2_id = task2["id"]
    assert task2["status"] == "completed" and task2["progress"] == 100
    assert task2["completed_at"] is not None

    read = client.patch(
        f"{WS}/tasks/{t2_id}", json={"is_read": True}, headers=admin_headers
    )
    assert read.status_code == 200, read.text
    assert read.json()["is_read"] is True
    assert read.json()["completed_at"] == task2["completed_at"]

    data = client.get(f"{WS}/tasks", headers=admin_headers).json()
    assert data["total"] == 2 and data["unread_count"] == 1
    assert [item["id"] for item in data["items"]] == [t2_id, t1_id]

    unread = client.get(
        f"{WS}/tasks", params={"unread": "true"}, headers=admin_headers
    ).json()
    assert unread["total"] == 1 and unread["unread_count"] == 1
    assert [item["id"] for item in unread["items"]] == [t1_id]
    read_only = client.get(
        f"{WS}/tasks", params={"unread": "false"}, headers=admin_headers
    ).json()
    assert read_only["total"] == 1
    # unread_count 是当前用户全部任务的未读角标，不随列表筛选被改写。
    assert read_only["unread_count"] == 1
    assert [item["id"] for item in read_only["items"]] == [t2_id]
    completed_filter = client.get(
        f"{WS}/tasks", params={"status": "completed"}, headers=admin_headers
    ).json()
    assert completed_filter["total"] == 1
    assert [item["id"] for item in completed_filter["items"]] == [t2_id]
    failed_filter = client.get(
        f"{WS}/tasks", params={"status": "failed"}, headers=admin_headers
    ).json()
    assert failed_filter["total"] == 0 and failed_filter["items"] == []
    for bad_params in (
        {"status": "unknown"},
        {"unread": "maybe"},
        {"limit": 0},
        {"offset": -1},
    ):
        assert (
            client.get(f"{WS}/tasks", params=bad_params, headers=admin_headers).status_code
            == 422
        ), bad_params

    running = client.patch(
        f"{WS}/tasks/{t1_id}",
        json={
            "status": "running",
            "progress": 40,
            "stage": "解析日志",
            "error_message": "暂时告警",
            "result_summary": "部分结果",
        },
        headers=admin_headers,
    )
    assert running.status_code == 200, running.text
    assert running.json()["status"] == "running"
    assert running.json()["progress"] == 40 and running.json()["stage"] == "解析日志"
    assert running.json()["completed_at"] is None

    # 参数边界与状态机非法值。
    for bad_body in (
        {"progress": 101},
        {"progress": -1},
        {"progress": "40"},
        {"status": "queued"},
        {"status": "bogus"},
        {"is_read": "yes"},
    ):
        resp = client.patch(f"{WS}/tasks/{t1_id}", json=bad_body, headers=admin_headers)
        assert resp.status_code == 422, (bad_body, resp.text)
    for bad_create in (
        {},
        {"title": "   "},
        {"title": "x", "status": "bogus"},
        {"title": "x", "progress": 101},
    ):
        resp = client.post(f"{WS}/tasks", json=bad_create, headers=admin_headers)
        assert resp.status_code == 422, (bad_create, resp.text)

    done = client.patch(
        f"{WS}/tasks/{t1_id}",
        json={
            "status": "completed",
            "progress": 100,
            "stage": "完成",
            "result_summary": "根因已定位",
        },
        headers=admin_headers,
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "completed"
    completed_at = done.json()["completed_at"]
    assert completed_at is not None
    marked = client.patch(
        f"{WS}/tasks/{t1_id}", json={"is_read": True}, headers=admin_headers
    )
    assert marked.status_code == 200
    assert marked.json()["completed_at"] == completed_at
    assert marked.json()["is_read"] is True
    assert (
        client.get(
            f"{WS}/tasks", params={"unread": "true"}, headers=admin_headers
        ).json()["total"]
        == 0
    )
    assert (
        client.post(f"{WS}/tasks/{t1_id}/retry", headers=admin_headers).status_code == 409
    )
    assert (
        client.post(f"{WS}/tasks/{t1_id}/cancel", headers=admin_headers).status_code == 409
    )

    # 取消/重试：queued -> cancelled -> queued；failed -> queued；running -> cancelled。
    r = client.post(f"{WS}/tasks", json={"title": "可重试任务"}, headers=admin_headers)
    t3_id = r.json()["id"]
    cancelled = client.post(f"{WS}/tasks/{t3_id}/cancel", headers=admin_headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["error_message"] is None
    assert (
        client.post(f"{WS}/tasks/{t3_id}/cancel", headers=admin_headers).status_code == 409
    )
    retried = client.post(f"{WS}/tasks/{t3_id}/retry", headers=admin_headers)
    assert retried.status_code == 200, retried.text
    reset = retried.json()
    assert reset["status"] == "queued" and reset["progress"] == 0
    assert reset["error_message"] is None and reset["result_summary"] is None
    assert reset["is_read"] is False and reset["completed_at"] is None

    failed = client.patch(
        f"{WS}/tasks/{t3_id}",
        json={
            "status": "failed",
            "progress": 70,
            "stage": "失败",
            "error_message": "诊断超时",
            "result_summary": "旧结果",
            "is_read": True,
        },
        headers=admin_headers,
    )
    assert failed.status_code == 200 and failed.json()["status"] == "failed"
    assert failed.json()["error_message"] == "诊断超时"
    retried = client.post(f"{WS}/tasks/{t3_id}/retry", headers=admin_headers)
    assert retried.status_code == 200, retried.text
    reset = retried.json()
    assert reset["status"] == "queued" and reset["progress"] == 0
    assert reset["error_message"] is None and reset["result_summary"] is None
    assert reset["is_read"] is False and reset["completed_at"] is None

    r = client.patch(
        f"{WS}/tasks/{t3_id}",
        json={"status": "running", "progress": 10},
        headers=admin_headers,
    )
    assert r.status_code == 200 and r.json()["status"] == "running"
    r = client.post(f"{WS}/tasks/{t3_id}/cancel", headers=admin_headers)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"

    # 隔离：列表互不可见，读/改/删/重试/取消他人任务均 404，不能绑定他人会话。
    eng_list = client.get(f"{WS}/tasks", headers=engineer_headers)
    assert eng_list.status_code == 200
    assert eng_list.json() == {"items": [], "total": 0, "unread_count": 0}
    for method, path_suffix, payload in [
        ("GET", "", None),
        ("PATCH", "", {"title": "篡改"}),
        ("POST", "/retry", None),
        ("POST", "/cancel", None),
        ("DELETE", "", None),
    ]:
        resp = client.request(
            method,
            f"{WS}/tasks/{t1_id}{path_suffix}",
            json=payload,
            headers=engineer_headers,
        )
        assert resp.status_code == 404, (method, path_suffix, resp.text)
    assert (
        client.get(f"{WS}/tasks/{t1_id}", headers=admin_headers).json()["title"]
        == "诊断任务一"
    )
    cross_task = client.post(
        f"{WS}/tasks",
        json={"title": "越权任务", "session_id": sid, "message_id": mid},
        headers=engineer_headers,
    )
    assert cross_task.status_code == 404

    own = client.post(
        f"{WS}/tasks", json={"title": "工程师任务"}, headers=engineer_headers
    )
    assert own.status_code == 201
    own_id = own.json()["id"]
    eng_data = client.get(f"{WS}/tasks", headers=engineer_headers).json()
    assert eng_data["total"] == 1 and eng_data["items"][0]["id"] == own_id
    admin_ids = [
        item["id"]
        for item in client.get(f"{WS}/tasks", headers=admin_headers).json()["items"]
    ]
    assert own_id not in admin_ids
    assert client.get(f"{WS}/tasks/{own_id}", headers=admin_headers).status_code == 404

    assert client.delete(f"{WS}/tasks/{t1_id}", headers=admin_headers).status_code == 204
    assert client.get(f"{WS}/tasks/{t1_id}", headers=admin_headers).status_code == 404
    assert client.delete(f"{WS}/tasks/{t1_id}", headers=admin_headers).status_code == 404


def test_conclusion_generation_strips_markdown_and_paths():
    from app.services.chat.workspace_service import generate_conclusion

    content = """## 设备无法启动

**可能原因**：电源模块老化。

```bash
cat /app/config/power.yaml
```

### 下一步
1. 检查 /app/config/power.yaml 后更换电源模块。
2. 重启设备。
"""
    result = generate_conclusion(content, message_id=77)
    assert result["message_id"] == 77
    assert result["completeness_level"] == "high"
    assert result["completeness_label"] == "完整"
    assert result["completeness_basis"] == "已给出具体原因与可执行步骤"
    assert result["extraction_mode"] == "deterministic_rule"
    assert result["extraction_notice"] == "仅按本地规则重新提取要点，不调用模型"
    dumped = json.dumps(result, ensure_ascii=False)
    assert "置信度" not in dumped and "高可信" not in dumped and "confidence" not in dumped
    assert "电源模块老化" in result["likely_cause"]
    combined = "\n".join(
        [result["summary"], result["likely_cause"], *result["next_steps"]]
    )
    assert "```" not in combined
    assert "**" not in combined
    assert "/app/" not in combined and "power.yaml" not in combined
    assert "更换电源模块" in combined and "重启设备" in combined
    assert len(result["summary"]) <= 120
    assert len(result["likely_cause"]) <= 120
    assert all(len(step) <= 160 for step in result["next_steps"])


def test_conclusion_low_completeness_non_assistant_and_isolation(
    client, admin_headers, engineer_headers
):
    sess = _new_session(client, admin_headers, "回答完整度不足会话")
    sid = sess["id"]
    low = _new_message(client, admin_headers, sid, "你好！")
    url = f"{WS}/sessions/{sid}/messages/{low['id']}/conclusion"
    r = client.get(url, headers=admin_headers)
    assert r.status_code == 200, r.text
    payload = r.json()
    assert set(payload) == {
        "message_id",
        "summary",
        "likely_cause",
        "completeness_level",
        "completeness_label",
        "completeness_basis",
        "evidence_needed",
        "next_steps",
        "generated_at",
        "extraction_mode",
        "extraction_notice",
    }
    assert payload["message_id"] == low["id"]
    assert payload["completeness_level"] == "low" and payload["completeness_label"] == "不足"
    assert payload["completeness_basis"] == "回答仅为问候或泛化表述，没有可提取的诊断要点"
    assert payload["extraction_mode"] == "deterministic_rule"
    dumped = json.dumps(payload, ensure_ascii=False)
    assert "置信度" not in dumped and "高可信" not in dumped and "confidence" not in dumped
    assert payload["evidence_needed"] and all(
        isinstance(item, str) for item in payload["evidence_needed"]
    )
    assert 0 < len(payload["next_steps"]) <= 3
    assert len(payload["summary"]) <= 120 and len(payload["likely_cause"]) <= 120
    assert all(len(item) <= 160 for item in payload["next_steps"])
    datetime.fromisoformat(payload["generated_at"])

    insuff = _new_message(
        client,
        admin_headers,
        sid,
        "信息不足，暂时无法确定原因，请提供设备型号和故障日志。",
    )
    r = client.get(
        f"{WS}/sessions/{sid}/messages/{insuff['id']}/conclusion",
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["completeness_level"] == "low" and data["completeness_label"] == "不足"
    assert data["completeness_basis"] == "回答表示信息不足，未给出可确认的具体原因"
    assert "置信度" not in json.dumps(data, ensure_ascii=False)
    assert data["evidence_needed"]
    needed = " ".join(data["evidence_needed"])
    assert "设备型号" in needed or "日志" in needed

    user_msg = _new_message(client, admin_headers, sid, "这是一条用户消息", role="user")
    for method in ("get", "post"):
        resp = getattr(client, method)(
            f"{WS}/sessions/{sid}/messages/{user_msg['id']}/conclusion",
            headers=admin_headers,
        )
        assert resp.status_code == 400, resp.text
    resp = client.post(
        f"{WS}/sessions/{sid}/messages/{user_msg['id']}/actions",
        json={"action": "checklist"},
        headers=admin_headers,
    )
    assert resp.status_code == 400

    # 空内容的 assistant 消息同样不能生成结论（直接落库以绕过创建参数校验）。
    from app.models.chat.chat_session import ChatMessage

    db = _db()
    empty = ChatMessage(session_id=sid, role="assistant", content="")
    db.add(empty)
    db.commit()
    empty_id = empty.id
    db.close()
    assert (
        client.get(
            f"{WS}/sessions/{sid}/messages/{empty_id}/conclusion", headers=admin_headers
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"{WS}/sessions/{sid}/messages/{empty_id}/conclusion", headers=admin_headers
        ).status_code
        == 400
    )

    # 越权与他人的会话/消息组合统一 404。
    for method in ("get", "post"):
        resp = getattr(client, method)(
            f"{WS}/sessions/{sid}/messages/{low['id']}/conclusion",
            headers=engineer_headers,
        )
        assert resp.status_code == 404, resp.text
    assert (
        client.post(
            f"{WS}/sessions/{sid}/messages/{low['id']}/actions",
            json={"action": "checklist"},
            headers=engineer_headers,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"{WS}/sessions/{sid}/messages/{low['id']}/evidence",
            headers=engineer_headers,
        ).status_code
        == 404
    )
    eng_sess = _new_session(client, engineer_headers, "工程师会话")
    eng_mid = _new_message(
        client,
        engineer_headers,
        eng_sess["id"],
        "工程师诊断回答。\n\n可能原因：接线松动。\n\n下一步：\n- 检查接线。",
    )["id"]
    # 管理员用自己会话 + 工程师消息 id 组合也必须拒绝。
    assert (
        client.get(
            f"{WS}/sessions/{sid}/messages/{eng_mid}/conclusion", headers=admin_headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"{WS}/sessions/{sid}/messages/999999/conclusion", headers=admin_headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"{WS}/sessions/999999/messages/{low['id']}/conclusion", headers=admin_headers
        ).status_code
        == 404
    )


def test_conclusion_high_completeness_cache_and_regenerate(client, admin_headers):
    from app.models.chat.chat_session import ChatMessage, ChatSession
    from app.models.chat.user_workspace import MessageInsight

    sess = _new_session(client, admin_headers, "回答完整会话")
    sid = sess["id"]
    mid = _new_message(client, admin_headers, sid, HIGH_ANSWER)["id"]
    url = f"{WS}/sessions/{sid}/messages/{mid}/conclusion"
    first_resp = client.get(url, headers=admin_headers)
    assert first_resp.status_code == 200, first_resp.text
    first = first_resp.json()
    assert first["message_id"] == mid
    assert first["completeness_level"] == "high" and first["completeness_label"] == "完整"
    assert first["completeness_basis"] == "已给出具体原因与可执行步骤"
    assert first["extraction_mode"] == "deterministic_rule"
    assert first["extraction_notice"] == "仅按本地规则重新提取要点，不调用模型"
    dumped = json.dumps(first, ensure_ascii=False)
    assert "置信度" not in dumped and "高可信" not in dumped and "confidence" not in dumped
    assert "设备无法启动" in first["summary"]
    assert "电源模块老化" in first["likely_cause"]
    assert len(first["next_steps"]) == 3
    assert "检查电源适配器" in first["next_steps"][0]
    assert "更换同规格电源模块" in first["next_steps"][1]
    assert first["evidence_needed"] == []
    assert len(first["summary"]) <= 120 and len(first["likely_cause"]) <= 120
    assert all(len(step) <= 160 for step in first["next_steps"])
    generated = datetime.fromisoformat(first["generated_at"])
    assert generated.tzinfo is not None
    assert generated.utcoffset() == timedelta(0)

    db = _db()
    rows = db.query(MessageInsight).filter(MessageInsight.message_id == mid).all()
    assert len(rows) == 1
    insight = rows[0]
    session_row = db.get(ChatSession, sid)
    assert insight.session_id == sid and insight.user_id == session_row.user_id
    assert insight.conclusion["completeness_level"] == "high"
    assert insight.conclusion["completeness_basis"] == "已给出具体原因与可执行步骤"
    assert "confidence" not in insight.conclusion and "置信度" not in json.dumps(
        insight.conclusion, ensure_ascii=False
    )
    db.close()

    # 原回答内容被更新后（message id 不变），GET 仍命中缓存，POST 强制重新生成并覆盖。
    db = _db()
    msg_row = db.get(ChatMessage, mid)
    msg_row.content = (
        "设备无法启动。\n\n可能原因：存储芯片损坏。\n\n下一步：\n"
        "- 重新烧录固件。\n- 更换存储芯片后再次上电验证。\n"
    )
    db.commit()
    db.close()

    cached = client.get(url, headers=admin_headers)
    assert cached.status_code == 200
    assert cached.json() == first

    regen_resp = client.post(url, headers=admin_headers)
    assert regen_resp.status_code == 200, regen_resp.text
    regen = regen_resp.json()
    assert regen["message_id"] == mid
    assert "存储芯片损坏" in regen["likely_cause"]
    assert any("重新烧录固件" in step for step in regen["next_steps"])
    assert regen["extraction_mode"] == "deterministic_rule"
    assert regen["extraction_notice"] == "仅按本地规则重新提取要点，不调用模型"
    regen_dumped = json.dumps(regen, ensure_ascii=False)
    assert "置信度" not in regen_dumped and "高可信" not in regen_dumped and "confidence" not in regen_dumped
    assert regen["generated_at"] != first["generated_at"]
    assert datetime.fromisoformat(regen["generated_at"]).tzinfo is not None

    db = _db()
    rows = db.query(MessageInsight).filter(MessageInsight.message_id == mid).all()
    assert len(rows) == 1
    assert "存储芯片损坏" in rows[0].conclusion["likely_cause"]
    db.close()

    after = client.get(url, headers=admin_headers)
    assert after.status_code == 200
    assert after.json() == regen


def test_quick_actions_sanitized_flags_and_read_only(client, admin_headers, engineer_headers):
    from app.models.chat.chat_session import ChatMessage
    from app.models.chat.user_workspace import MessageInsight

    sess = _new_session(client, admin_headers, "快捷动作会话")
    sid = sess["id"]
    msg = _new_message(client, admin_headers, sid, SENSITIVE_ANSWER)
    mid = msg["id"]
    url = f"{WS}/sessions/{sid}/messages/{mid}/actions"

    db = _db()
    before_messages = db.query(ChatMessage).filter(ChatMessage.session_id == sid).count()
    before_insights = db.query(MessageInsight).filter(MessageInsight.message_id == mid).count()
    db.close()
    assert before_insights == 0

    forbidden = [
        r"/app/",
        r"/api/",
        r"backend/",
        r"\.py\b",
        r"\.log\b",
        r"traceback",
        r"内部推理",
        r"工具日志",
        r"TokenUsage",
        r"\]\(",
    ]
    results = {}
    for action in (
        "checklist",
        "followup",
        "customer_reply",
        "knowledge_draft",
        "ticket_draft",
    ):
        resp = client.post(
            url,
            json={"action": action, "question": "设备无法启动"},
            headers=admin_headers,
        )
        assert resp.status_code == 200, (action, resp.text)
        data = resp.json()
        assert set(data) == {
            "action",
            "title",
            "content",
            "requires_confirmation",
            "requires_admin",
        }
        assert data["action"] == action
        assert isinstance(data["title"], str) and data["title"]
        assert isinstance(data["content"], str) and data["content"]
        assert data["requires_confirmation"] is True
        assert data["requires_admin"] is (action == "knowledge_draft")
        for pattern in forbidden:
            assert not re.search(pattern, data["content"], re.I), (
                action,
                pattern,
                data["content"],
            )
        results[action] = data

    checklist = results["checklist"]["content"].splitlines()
    assert 1 <= len(checklist) <= 3
    assert all(line.startswith("- [ ] ") for line in checklist)
    assert any("更换电源模块" in line for line in checklist)
    assert any("电源模块老化" in line for line in checklist)

    followup = results["followup"]["content"]
    assert "设备无法启动" in followup and "？" in followup
    customer = results["customer_reply"]["content"]
    assert "电源模块老化" in customer and "更换电源模块" in customer
    assert "建议您按以下步骤处理" in customer
    knowledge = results["knowledge_draft"]["content"]
    assert knowledge.startswith("# 知识库草稿")
    for heading in ("## 问题现象", "## 可能原因", "## 处理步骤", "## 审核状态"):
        assert heading in knowledge
    assert "待管理员审核后入库" in knowledge
    ticket = results["ticket_draft"]["content"]
    assert results["ticket_draft"]["title"] == "复制诊断摘要"
    assert ticket.startswith("# 诊断摘要")
    for heading in ("**摘要标题**", "**可能原因**", "**建议处理步骤**", "**当前状态**"):
        assert heading in ticket
    assert "当前未接入工单系统，不会创建或提交工单" in ticket
    assert "工单草稿" not in ticket
    assert "生成工单" not in ticket
    assert "尚未提交工单系统" not in ticket
    assert "内部推理" not in ticket and "工具日志" not in ticket

    # 动作不落库（含不写 MessageInsight 缓存）、不改写/删除原消息。
    db = _db()
    assert (
        db.query(MessageInsight).filter(MessageInsight.message_id == mid).count() == 0
    )
    assert (
        db.query(ChatMessage).filter(ChatMessage.session_id == sid).count()
        == before_messages
    )
    original = db.get(ChatMessage, mid)
    assert original is not None and original.content == SENSITIVE_ANSWER
    db.close()

    assert (
        client.post(url, json={"action": "unknown"}, headers=admin_headers).status_code
        == 422
    )
    assert client.post(url, json={}, headers=admin_headers).status_code == 422
    assert (
        client.post(
            url, json={"action": "followup", "question": 123}, headers=admin_headers
        ).status_code
        == 422
    )
    assert (
        client.post(url, json={"action": "checklist"}, headers=engineer_headers).status_code
        == 404
    )
    # 参数校验失败不会产生持久化副作用。
    db = _db()
    assert (
        db.query(MessageInsight).filter(MessageInsight.message_id == mid).count() == 0
    )
    db.close()

    from app.services.chat.workspace_service import build_quick_action

    fallback = build_quick_action(
        "checklist",
        {
            "summary": "设备偶尔黑屏",
            "likely_cause": "信息不足，暂无法确定具体原因",
            "completeness_level": "low",
            "completeness_label": "不足",
            "completeness_basis": "缺少具体原因与可执行步骤",
            "evidence_needed": [],
            "next_steps": [],
        },
    )
    fallback_lines = fallback["content"].splitlines()
    assert len(fallback_lines) == 3
    assert all(line.startswith("- [ ] ") for line in fallback_lines)
    assert any("设备型号" in line for line in fallback_lines)


def test_evidence_knowledge_images_logs_and_isolation(
    client, admin_headers, engineer_headers
):
    from app.models.auth.user import User
    from app.models.chat.chat_image import ChatImageUpload
    from app.models.chat.chat_session import ChatSession
    from app.models.diagnostics.analysis import Analysis
    from app.models.diagnostics.log import Log
    from app.models.knowledge.knowledge import KnowledgeDocument, KnowledgeSection

    sess = _new_session(client, admin_headers, "证据会话")
    sid = sess["id"]
    other_sess = _new_session(client, admin_headers, "其他证据会话")
    other_sid = other_sess["id"]

    db = _db()
    admin_uid = db.get(ChatSession, sid).user_id
    engineer_uid = db.query(User).filter(User.username == "engineer").one().id
    doc1 = KnowledgeDocument(
        title="电源排查手册", content="文档总览：电源模块排查与更换。", status="active"
    )
    doc2 = KnowledgeDocument(
        title="接线手册", content="文档全文：" + "说明" * 350, status="active"
    )
    db.add_all([doc1, doc2])
    db.flush()
    section1 = KnowledgeSection(
        doc_id=doc1.id,
        section_key="sec-power",
        title="电源排查",
        content="章节正文：检查电源模块与供电线路。",
    )
    section2 = KnowledgeSection(
        doc_id=doc2.id,
        section_key="sec-other",
        title="其他标题",
        content="其他章节内容不应被选中。",
    )
    db.add_all([section1, section2])
    db.commit()
    doc1_id, doc2_id = doc1.id, doc2.id
    doc2_len = len(doc2.content)
    doc2_head = doc2.content[:600]
    assert doc2_len > 600

    image_text = "故障截图识别：" + "E102电源异常，" * 80
    img_ok = ChatImageUpload(
        session_id=sid,
        user_id=admin_uid,
        filename="现场故障.png",
        storage_ref="C:\\secret\\uploads\\shot.png",
        status="succeeded",
        extracted_text=image_text,
    )
    img_failed = ChatImageUpload(
        session_id=sid,
        user_id=admin_uid,
        filename=None,
        storage_ref="/secret/uploads/failed.png",
        status="failed",
        extracted_text="",
        error_message="识别失败",
    )
    img_other_session = ChatImageUpload(
        session_id=other_sid,
        user_id=admin_uid,
        filename="其他会话.png",
        status="succeeded",
        extracted_text="其他会话截图不应出现",
    )
    img_other_user = ChatImageUpload(
        session_id=sid,
        user_id=engineer_uid,
        filename="他人截图.png",
        status="succeeded",
        extracted_text="他人截图不应出现",
    )
    db.add_all([img_ok, img_failed, img_other_session, img_other_user])
    db.commit()
    img_ok_id, img_failed_id = img_ok.id, img_failed.id
    img_other_session_id, img_other_user_id = img_other_session.id, img_other_user.id
    assert len(image_text) > 600

    owned_log = Log(
        filename="device_crash.log",
        file_path="C:\\secret\\server\\device_crash.log",
        upload_user_id=admin_uid,
        status="parsed",
    )
    foreign_log = Log(
        filename="foreign_private.log",
        file_path="/secret/foreign_private.log",
        upload_user_id=engineer_uid,
        status="parsed",
    )
    db.add_all([owned_log, foreign_log])
    db.flush()
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            Analysis(
                log_id=owned_log.id,
                status="completed",
                root_cause="旧根因不应被选中",
                summary="旧摘要不应被选中",
                user_query="旧问题",
                created_at=now - timedelta(hours=1),
            ),
            Analysis(
                log_id=owned_log.id,
                status="completed",
                root_cause="电源模块过流保护触发",
                summary="摘要优先级低于 root_cause",
                user_query="设备为什么无法启动",
                created_at=now,
            ),
        ]
    )
    db.commit()
    owned_log_id, foreign_log_id = owned_log.id, foreign_log.id
    db.close()

    sources = [
        {
            "id": doc1_id,
            "num": 1,
            "title": "电源排查手册",
            "section": "电源排查",
            "section_key": "sec-power",
            "excerpt": "支持回答的摘录优先",
            "images": [{"id": 11}, 12],
        },
        {
            "id": doc2_id,
            "num": 2,
            "title": "接线手册",
            "section": "不存在的章节",
            "excerpt": "",
        },
        {
            "id": 987654,
            "num": 3,
            "title": "已删除的知识",
            "section": "旧章节",
            "excerpt": "失效文档仍保留原摘录",
            "images": [],
        },
    ]
    msg = _new_message(
        client,
        admin_headers,
        sid,
        "根据资料，故障可能与电源模块有关。",
        sources=sources,
        image_ids=[img_ok_id, img_failed_id, img_other_session_id, img_other_user_id, 999999],
        log_id=owned_log_id,
    )
    mid = msg["id"]
    r = client.get(f"{WS}/sessions/{sid}/messages/{mid}/evidence", headers=admin_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["message_id"] == mid
    items = data["items"]
    knowledge = [item for item in items if item["kind"] == "knowledge"]
    images = [item for item in items if item["kind"] == "image"]
    logs = [item for item in items if item["kind"] == "log"]
    assert len(knowledge) == 3 and len(images) == 2 and len(logs) == 1

    k1, k2, k3 = knowledge
    assert k1["doc_id"] == doc1_id and k1["num"] == 1
    assert k1["title"] == "电源排查手册" and k1["section"] == "电源排查"
    assert k1["excerpt"] == "支持回答的摘录优先"
    assert k1["section_content"] == "章节正文：检查电源模块与供电线路。"
    assert k1["available"] is True and k1["tips"] == ""
    assert k1["relation"] == "支持回答中的引用结论"
    assert k1["images"] == [
        {"id": 11, "url": "/api/v1/knowledge/images/11"},
        {"id": 12, "url": "/api/v1/knowledge/images/12"},
    ]
    assert k2["doc_id"] == doc2_id and k2["available"] is True
    assert k2["section_content"] == doc2_head and len(k2["section_content"]) == 600
    assert k2["excerpt"] == doc2_head and k2["tips"] == ""
    assert k3["doc_id"] == 987654 and k3["available"] is False
    assert k3["section_content"] == ""
    assert k3["excerpt"] == "失效文档仍保留原摘录"
    assert k3["tips"] == "引用已失效，请重新检索"
    assert k3["relation"] == "支持回答中的引用结论"

    img_a, img_b = images
    assert img_a["title"] == "现场故障.png" and img_a["filename"] == "现场故障.png"
    assert img_a["excerpt"] == image_text[:600] and len(img_a["excerpt"]) == 600
    assert img_a["available"] is True and img_a["tips"] == ""
    assert img_a["relation"] == "现场截图识别证据"
    assert img_b["title"] == "现场截图" and img_b["filename"] == "现场截图"
    assert img_b["excerpt"] == "" and img_b["available"] is False
    assert img_b["tips"] and img_b["relation"] == "现场截图识别证据"
    assert all("其他" not in item["excerpt"] and "他人" not in item["excerpt"] for item in images)

    log_item = logs[0]
    assert log_item["title"] == "上传日志：device_crash.log"
    assert log_item["excerpt"] == "电源模块过流保护触发"
    assert log_item["available"] is True
    assert log_item["relation"] == "上传日志诊断证据"
    assert "file_path" not in log_item and "file_path" not in log_item["title"]
    serialized = json.dumps(data, ensure_ascii=False)
    assert "C:\\secret" not in serialized
    assert "/secret/" not in serialized
    assert "file_path" not in serialized and "storage_ref" not in serialized

    # 无证据消息返回空 items；message 无 log_id 时回退 session.log_id。
    empty_msg = _new_message(client, admin_headers, sid, "没有附件证据的回答")
    empty_id = empty_msg["id"]
    empty_resp = client.get(
        f"{WS}/sessions/{sid}/messages/{empty_id}/evidence", headers=admin_headers
    )
    assert empty_resp.status_code == 200
    assert empty_resp.json() == {"message_id": empty_id, "items": []}
    db = _db()
    db.get(ChatSession, sid).log_id = owned_log_id
    db.commit()
    db.close()
    fallback_resp = client.get(
        f"{WS}/sessions/{sid}/messages/{empty_id}/evidence", headers=admin_headers
    )
    assert fallback_resp.status_code == 200, fallback_resp.text
    fallback_items = fallback_resp.json()["items"]
    assert [item["kind"] for item in fallback_items] == ["log"]
    assert fallback_items[0]["excerpt"] == "电源模块过流保护触发"

    # 未归属当前用户、且未绑定当前会话的日志不应出现在证据中。
    foreign_msg = _new_message(
        client,
        admin_headers,
        sid,
        "带有他人日志引用的回答",
        log_id=foreign_log_id,
    )
    foreign_resp = client.get(
        f"{WS}/sessions/{sid}/messages/{foreign_msg['id']}/evidence",
        headers=admin_headers,
    )
    assert foreign_resp.status_code == 200
    assert foreign_resp.json()["items"] == []

    # 隔离：他人消息、错误会话/消息组合均 404。
    assert (
        client.get(
            f"{WS}/sessions/{sid}/messages/{mid}/evidence", headers=engineer_headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"{WS}/sessions/{other_sid}/messages/{mid}/evidence", headers=admin_headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"{WS}/sessions/{sid}/messages/999999/evidence", headers=admin_headers
        ).status_code
        == 404
    )


def test_update_session_model_persistence_validation_and_permissions(
    client, admin_headers, engineer_headers
):
    sess = _new_session(client, admin_headers, "模型会话", model="mock")
    sid = sess["id"]
    # 先设置标题/置顶，确认后续只更新 model 不覆盖原字段。
    r = client.put(
        f"{CHAT}/{sid}",
        json={"title": "置顶后的标题", "is_pinned": True},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "mock"
    assert r.json()["title"] == "置顶后的标题" and r.json()["is_pinned"] is True

    r = client.put(
        f"{CHAT}/{sid}", json={"model": "deepseek-v4-flash"}, headers=admin_headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == "deepseek-v4-flash"
    assert body["title"] == "置顶后的标题" and body["is_pinned"] is True
    persisted = client.get(f"{CHAT}/{sid}", headers=admin_headers)
    assert persisted.status_code == 200
    assert persisted.json()["model"] == "deepseek-v4-flash"

    # 未提供 model /空字符串忽略，不覆盖已绑定模型。
    r = client.put(f"{CHAT}/{sid}", json={"title": "再次改名"}, headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["title"] == "再次改名"
    assert r.json()["model"] == "deepseek-v4-flash"
    for ignored in ("", "   "):
        r = client.put(f"{CHAT}/{sid}", json={"model": ignored}, headers=admin_headers)
        assert r.status_code == 200, (ignored, r.text)
        assert r.json()["model"] == "deepseek-v4-flash"
        assert r.json()["title"] == "再次改名" and r.json()["is_pinned"] is True

    # 非字符串或超过 String(50) 的模型标识返回 422，且不污染已有值。
    for invalid in ("m" * 51, 123):
        r = client.put(
            f"{CHAT}/{sid}", json={"model": invalid}, headers=admin_headers
        )
        assert r.status_code == 422, (invalid, r.text)
    assert (
        client.get(f"{CHAT}/{sid}", headers=admin_headers).json()["model"]
        == "deepseek-v4-flash"
    )

    # 权限：修改他人会话的模型/标题/置顶一律 404，不泄露校验信息，也不改数据。
    for payload in (
        {"model": "mock"},
        {"model": "m" * 51},
        {"title": "越权改名"},
        {"is_pinned": False},
    ):
        resp = client.put(f"{CHAT}/{sid}", json=payload, headers=engineer_headers)
        assert resp.status_code == 404, (payload, resp.text)
    after_attack = client.get(f"{CHAT}/{sid}", headers=admin_headers).json()
    assert after_attack["model"] == "deepseek-v4-flash"
    assert after_attack["title"] == "再次改名" and after_attack["is_pinned"] is True

    # 工程师可更新自己的会话模型，且持久化生效。
    eng_sess = _new_session(client, engineer_headers, "工程师模型会话", model="mock")
    eng_sid = eng_sess["id"]
    r = client.put(
        f"{CHAT}/{eng_sid}", json={"model": "deepseek-v4-flash"}, headers=engineer_headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "deepseek-v4-flash"
    assert (
        client.get(f"{CHAT}/{eng_sid}", headers=engineer_headers).json()["model"]
        == "deepseek-v4-flash"
    )


def test_conclusion_boundaries_and_all_actions_strip_sensitive_text():
    """纯函数边界：原因与步骤不混淆、无步骤不虚高、所有草稿动作不泄露内部实现。"""

    from app.services.chat.workspace_service import build_quick_action, generate_conclusion

    # 只有原因、没有任何可执行步骤：完整度“部分”（中），不能把“经排查”的结果句当步骤。
    cause_only = generate_conclusion("经排查，可能原因是电源模块老化。")
    assert cause_only["likely_cause"] == "电源模块老化"
    assert cause_only["completeness_level"] == "medium"
    assert cause_only["completeness_label"] == "部分"
    assert cause_only["completeness_basis"] == "已给出具体原因，但缺少可执行步骤"
    assert "置信度" not in json.dumps(cause_only, ensure_ascii=False)
    assert cause_only["next_steps"] == []

    # 原因与建议同行：原因只保留原因分句，建议单独进入步骤。
    inline = generate_conclusion("可能原因是电源模块老化，建议更换电源。")
    assert inline["likely_cause"] == "电源模块老化"
    assert inline["completeness_level"] == "high" and inline["completeness_label"] == "完整"
    assert inline["next_steps"] and "更换电源" in inline["next_steps"][0]
    assert "建议" not in inline["likely_cause"]

    # 常见“原因如下/包括/有”和“建议您先”“首先，”措辞也能稳定提取。
    for text in (
        "可能原因如下：电源模块老化。\n下一步：检查电源。",
        "可能原因包括：电源模块老化。\n建议您先检查电源连接，再观察设备。",
        "可能原因有：电源模块老化。\n首先，检查电源连接。",
    ):
        parsed = generate_conclusion(text)
        assert parsed["likely_cause"] == "电源模块老化", parsed
        assert parsed["completeness_level"] == "high" and parsed["next_steps"], parsed

    # 排查结果陈述不是行动项；纯结果/寒暄无依据时完整度保持“不足”并给出补证建议。
    narrative = generate_conclusion("经检查，设备供电正常。\n排查发现模块老化。")
    assert narrative["completeness_level"] == "low" and narrative["completeness_label"] == "不足"
    assert narrative["completeness_basis"] == "缺少具体原因与可执行步骤"
    assert all("排查发现" not in step for step in narrative["next_steps"])
    greeting = generate_conclusion("你好！")
    assert greeting["completeness_level"] == "low" and greeting["evidence_needed"]
    assert greeting["completeness_label"] == "不足"

    # 仅有步骤、缺少具体原因：完整度“部分”。
    steps_only = generate_conclusion("下一步：检查电源连接并重启设备。")
    assert steps_only["completeness_level"] == "medium"
    assert steps_only["completeness_label"] == "部分"
    assert steps_only["completeness_basis"] == "已给出可执行步骤，但缺少具体原因"

    base = generate_conclusion("可能原因是电源模块老化。\n下一步：检查电源连接。")
    dirty = dict(base)
    dirty.update(
        {
            "summary": "详见 [本地日志](/app/logs/a.log) 与工具日志。",
            "likely_cause": "config.py 中的阈值错误导致 /app/backend 异常。",
            "next_steps": [
                "查看 /app/backend/app/logs/run.log",
                "打开 backend/config.yaml 后重启",
                "参考 Traceback: backend/app/main.py，内部推理：检查 TokenUsage",
            ],
        }
    )
    banned = (
        "/app/",
        "backend/",
        "/api/",
        ".py",
        "config.yaml",
        "run.log",
        "Traceback",
        "内部推理",
        "工具日志",
        "TokenUsage",
        "[本地日志]",
    )
    for action in ("checklist", "followup", "customer_reply", "knowledge_draft", "ticket_draft"):
        result = build_quick_action(
            action,
            dirty,
            question="请检查 /app/backend/config.yaml 和工具日志 TokenUsage。",
        )
        assert result["action"] == action
        assert result["requires_confirmation"] is True
        assert result["requires_admin"] is (action == "knowledge_draft")
        assert result["content"].strip()
        for token in banned:
            assert token not in result["content"], (action, token, result["content"])
    checklist = build_quick_action("checklist", base)
    assert "- [ ] " in checklist["content"]
