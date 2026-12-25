"""P2 收藏/诊断任务列表分页兼容（page/page_size 可选，旧 offset/limit 保持旧响应形状）。"""

from datetime import datetime, timedelta, timezone

WS = "/api/v1/workspace"
STRONG_PW = "Str0ngPass!234"


def _register(client, username):
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": STRONG_PW},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return data["user"]["id"], {"Authorization": f"Bearer {data['access_token']}"}


def _create_favorite(client, headers, index):
    resp = client.post(
        f"{WS}/favorites",
        json={"title": f"收藏标题{index}", "content": f"收藏正文{index}"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _create_analysis(user_id, index, status="completed"):
    """直接落库真实 Analysis（任务中心唯一真值来源）。"""
    from app.database import session as sm
    from app.models.diagnostics.analysis import Analysis
    from app.models.diagnostics.log import Log

    db = sm.SessionLocal()
    try:
        log = Log(
            filename=f"分页日志{index}.log",
            file_path=f"logs/page-{index}.log",
            size=10,
            status="uploaded",
            upload_user_id=user_id,
        )
        db.add(log)
        db.flush()
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=index)
        analysis = Analysis(
            log_id=log.id,
            owner_id=user_id,
            status=status,
            model="mock",
            user_query=f"诊断任务{index}",
            summary="已完成摘要" if status == "completed" else None,
            created_at=stamp,
            updated_at=stamp,
        )
        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        return analysis.id
    finally:
        db.close()


def test_favorites_pagination_empty_and_validation(client, anon_client):
    _, headers = _register(client, "p2_page_fav_empty")
    # 空态：旧模式只有 items/total；页码模式附带分页元信息。
    legacy = client.get(f"{WS}/favorites", headers=headers)
    assert legacy.status_code == 200, legacy.text
    assert legacy.json() == {"items": [], "total": 0}
    page = client.get(f"{WS}/favorites?page=1&page_size=10", headers=headers)
    assert page.status_code == 200, page.text
    assert page.json() == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 10,
        "has_more": False,
    }
    for query in (
        "page=0",
        "page=abc",
        "page_size=0",
        "page_size=101",
        "limit=0",
        "offset=-1",
    ):
        resp = client.get(f"{WS}/favorites?{query}", headers=headers)
        assert resp.status_code == 422, (query, resp.status_code, resp.text)
    assert anon_client.get(f"{WS}/favorites?page=1&page_size=2").status_code == 401


def test_favorites_pagination_mode_precedence_and_legacy_shape(client):
    _, headers = _register(client, "p2_page_fav")
    ids = [_create_favorite(client, headers, i) for i in range(5)]
    expected = list(reversed(ids))  # updated_at desc, id desc

    # 旧 offset/limit 模式：响应形状不变（不追加 page/page_size/has_more）。
    default = client.get(f"{WS}/favorites", headers=headers)
    assert default.status_code == 200, default.text
    body = default.json()
    assert set(body.keys()) == {"items", "total"}
    assert body["total"] == 5
    assert [item["id"] for item in body["items"]] == expected

    legacy = client.get(f"{WS}/favorites?limit=2&offset=1", headers=headers)
    assert legacy.status_code == 200, legacy.text
    legacy_body = legacy.json()
    assert set(legacy_body.keys()) == {"items", "total"}
    assert [item["id"] for item in legacy_body["items"]] == expected[1:3]
    assert legacy_body["total"] == 5

    # 页码模式逐页遍历，total 始终为全量。
    for page_no, want, more in (
        (1, expected[0:2], True),
        (2, expected[2:4], True),
        (3, expected[4:5], False),
        (9, [], False),
    ):
        resp = client.get(
            f"{WS}/favorites?page={page_no}&page_size=2", headers=headers
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data.keys()) == {"items", "total", "page", "page_size", "has_more"}
        assert [item["id"] for item in data["items"]] == want
        assert data["total"] == 5
        assert data["page"] == page_no
        assert data["page_size"] == 2
        assert data["has_more"] is more

    # 只给 page：page_size 取旧默认 50；只给 page_size：page 默认 1。
    only_page = client.get(f"{WS}/favorites?page=2", headers=headers).json()
    assert only_page["items"] == []
    assert only_page["page"] == 2 and only_page["page_size"] == 50
    assert only_page["has_more"] is False and only_page["total"] == 5

    only_size = client.get(f"{WS}/favorites?page_size=2", headers=headers).json()
    assert [item["id"] for item in only_size["items"]] == expected[0:2]
    assert only_size["page"] == 1 and only_size["page_size"] == 2
    assert only_size["has_more"] is True

    # page/page_size 优先于同时传入的 offset/limit。
    mixed = client.get(
        f"{WS}/favorites?page=2&page_size=2&offset=0&limit=5", headers=headers
    ).json()
    assert [item["id"] for item in mixed["items"]] == expected[2:4]
    assert mixed["page"] == 2 and mixed["page_size"] == 2
    assert mixed["has_more"] is True and mixed["total"] == 5

    # 搜索过滤与分页叠加。
    filtered = client.get(
        f"{WS}/favorites?q=收藏标题3&page=1&page_size=2", headers=headers
    ).json()
    assert [item["id"] for item in filtered["items"]] == [ids[3]]
    assert filtered["total"] == 1 and filtered["has_more"] is False


def test_tasks_pagination_unread_and_legacy_shape(client, anon_client):
    user_id, headers = _register(client, "p2_page_task")
    empty = client.get(f"{WS}/tasks", headers=headers)
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"items": [], "total": 0, "unread_count": 0, "active_count": 0}
    empty_page = client.get(f"{WS}/tasks?page=1&page_size=2", headers=headers)
    assert empty_page.status_code == 200, empty_page.text
    assert empty_page.json() == {
        "items": [],
        "total": 0,
        "unread_count": 0,
        "active_count": 0,
        "page": 1,
        "page_size": 2,
        "has_more": False,
    }

    # 两条真实活跃任务（running），active_count 应恒为 2 且不受筛选/分页影响。
    ids = [
        _create_analysis(user_id, i, status="running" if i in (1, 3) else "completed")
        for i in range(5)
    ]
    expected = list(reversed(ids))
    # 把中间最新的一条标为已读，验证 unread 过滤与全量 unread_count 不混淆。
    marked = client.patch(f"{WS}/tasks/{ids[4]}", json={"is_read": True}, headers=headers)
    assert marked.status_code == 200, marked.text

    default = client.get(f"{WS}/tasks", headers=headers)
    assert default.status_code == 200, default.text
    body = default.json()
    assert set(body.keys()) == {"items", "total", "unread_count", "active_count"}
    assert [item["id"] for item in body["items"]] == expected
    assert body["total"] == 5 and body["unread_count"] == 4
    assert body["active_count"] == 2
    assert all(item["kind"] == "analysis" for item in body["items"])
    assert all(item["analysis_id"] == item["id"] for item in body["items"])

    legacy = client.get(f"{WS}/tasks?limit=2&offset=1", headers=headers)
    assert legacy.status_code == 200, legacy.text
    legacy_body = legacy.json()
    assert set(legacy_body.keys()) == {"items", "total", "unread_count", "active_count"}
    assert [item["id"] for item in legacy_body["items"]] == expected[1:3]
    assert legacy_body["total"] == 5 and legacy_body["unread_count"] == 4
    assert legacy_body["active_count"] == 2

    page1 = client.get(f"{WS}/tasks?page=1&page_size=2", headers=headers).json()
    assert set(page1.keys()) == {
        "items",
        "total",
        "unread_count",
        "active_count",
        "page",
        "page_size",
        "has_more",
    }
    assert [item["id"] for item in page1["items"]] == expected[0:2]
    assert page1["total"] == 5 and page1["unread_count"] == 4 and page1["active_count"] == 2
    assert page1["has_more"] is True

    page3 = client.get(f"{WS}/tasks?page=3&page_size=2", headers=headers).json()
    assert [item["id"] for item in page3["items"]] == expected[4:5]
    assert page3["has_more"] is False and page3["unread_count"] == 4
    assert page3["active_count"] == 2

    # unread=true 过滤与分页叠加；unread_count 仍按用户全部未读任务统计。
    unread1 = client.get(
        f"{WS}/tasks?unread=true&page=1&page_size=2", headers=headers
    ).json()
    assert [item["id"] for item in unread1["items"]] == expected[1:3]
    assert unread1["total"] == 4 and unread1["unread_count"] == 4
    assert unread1["active_count"] == 2
    assert unread1["has_more"] is True
    unread2 = client.get(
        f"{WS}/tasks?unread=true&page=2&page_size=2", headers=headers
    ).json()
    assert [item["id"] for item in unread2["items"]] == expected[3:5]
    assert unread2["has_more"] is False and unread2["unread_count"] == 4
    assert unread2["active_count"] == 2

    # page/page_size 优先于 offset/limit。
    mixed = client.get(
        f"{WS}/tasks?page=2&page_size=2&offset=0&limit=5", headers=headers
    ).json()
    assert [item["id"] for item in mixed["items"]] == expected[2:4]
    assert mixed["page"] == 2 and mixed["page_size"] == 2
    assert mixed["has_more"] is True and mixed["total"] == 5
    assert mixed["active_count"] == 2

    # 状态筛选只改变列表 total/items；全量未读与活跃角标不变。
    running_only = client.get(f"{WS}/tasks?status=running&page=1&page_size=1", headers=headers).json()
    assert [item["id"] for item in running_only["items"]] == [ids[3]]
    assert running_only["total"] == 2
    assert running_only["unread_count"] == 4 and running_only["active_count"] == 2
    read_only = client.get(f"{WS}/tasks?unread=false", headers=headers).json()
    assert [item["id"] for item in read_only["items"]] == [ids[4]]
    assert read_only["total"] == 1
    assert read_only["unread_count"] == 4 and read_only["active_count"] == 2

    for query in (
        "page=0",
        "page=x",
        "page_size=0",
        "page_size=101",
        "limit=0",
        "offset=-1",
        "unread=maybe",
    ):
        resp = client.get(f"{WS}/tasks?{query}", headers=headers)
        assert resp.status_code == 422, (query, resp.status_code, resp.text)
    assert anon_client.get(f"{WS}/tasks?page=1&page_size=2").status_code == 401


def test_pagination_does_not_break_cross_user_isolation(client):
    alice_id, alice = _register(client, "p2_page_alice")
    _, bob = _register(client, "p2_page_bob")
    fav = _create_favorite(client, alice, 1)
    task = _create_analysis(alice_id, 1)
    for path in (f"{WS}/favorites?page=1&page_size=10", f"{WS}/tasks?page=1&page_size=10"):
        assert client.get(path, headers=bob).json()["total"] == 0
    assert client.get(f"{WS}/tasks?page=1&page_size=10", headers=bob).json()["active_count"] == 0
    assert client.get(f"{WS}/favorites/{fav}", headers=bob).status_code == 404
    assert client.get(f"{WS}/tasks/{task}", headers=bob).status_code == 404
