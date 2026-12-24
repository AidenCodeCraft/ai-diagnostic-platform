"""回答反馈 —— 提交 / 类型枚举 / 质量统计（API 层）。

覆盖需求：
  1. 「有帮助」直接计入质量统计（不进入反馈列表）；
  2. 「无帮助」带类型（+ 可选文本）写入用户反馈列表；
  3. 反馈类型枚举可扩展，未知类型归「其他」；
  4. 质量统计能看出哪类提问最多、两类数据及趋势。
"""

from app.database import session as session_module
from app.models import ChatMessage, ChatSession

CHAT = "/api/v1/feedbacks"
ADMIN = "/api/v1/admin/feedbacks"
SESSIONS = "/api/v1/chat-sessions"


def _seed_session_with_messages(db_title="USB 不识别"):
    db = session_module.create_session()
    try:
        # 该 fixture 不是要测「演示模型排除」语义，用真实模型名保留旧统计断言原意；
        # mock 排除由 test_feedback_closure_api.py 专门覆盖。
        session = ChatSession(title=db_title, model="deepseek-chat", user_id=1)
        db.add(session)
        db.commit()
        db.refresh(session)
        question = ChatMessage(
            session_id=session.id, role="user", content="USB 插上没反应怎么办",
        )
        db.add(question)
        db.commit()
        db.refresh(question)
        answer = ChatMessage(
            session_id=session.id, role="assistant", content="先确认供电是否正常。",
        )
        db.add(answer)
        db.commit()
        db.refresh(answer)
        return session.id, question.id, answer.id
    finally:
        db.close()


def test_feedback_types_are_extensible(client, admin_headers):
    resp = client.get(f"{CHAT}/types", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    labels = [item["label"] for item in items]
    assert labels[:1] == ["没有帮助"]
    for expected in ("设备类型错误", "关键字错误", "分析错误", "其他"):
        assert expected in labels
    # 顺序由 order 字段决定，便于后续插入新类型
    assert [item["order"] for item in items] == sorted(item["order"] for item in items)


def test_helpful_feedback_is_counted_directly(client, admin_headers):
    session_id, _, message_id = _seed_session_with_messages()

    resp = client.post(
        f"{CHAT}",
        json={"kind": "helpful", "session_id": session_id, "message_id": message_id},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["kind"] == "helpful"

    # 重复点击不重复计数
    client.post(
        f"{CHAT}",
        json={"kind": "helpful", "session_id": session_id, "message_id": message_id},
        headers=admin_headers,
    )

    stats = client.get(f"{ADMIN}/stats?days=7", headers=admin_headers).json()
    assert stats["summary"]["helpful"] == 1
    assert stats["summary"]["not_helpful"] == 0
    assert stats["summary"]["helpful_rate"] == 1.0
    # 有帮助不进审核队列
    queue = client.get(ADMIN, headers=admin_headers).json()
    assert queue["total"] == 0


def test_not_helpful_feedback_enters_review_queue(client, admin_headers):
    session_id, question_id, message_id = _seed_session_with_messages()

    resp = client.post(
        f"{CHAT}",
        json={
            "kind": "not_helpful",
            "session_id": session_id,
            "message_id": message_id,
            "type_code": "analysis_wrong",
            "content": "回答没有定位到供电不足",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["status"] == "pending"
    assert payload["type_label"] == "分析错误"

    queue = client.get(ADMIN, headers=admin_headers).json()
    assert queue["total"] == 1
    item = queue["items"][0]
    assert item["source"] == "feedback"
    assert item["type_label"] == "分析错误"
    assert item["content"] == "回答没有定位到供电不足"
    # 上下文快照带上了提问与回答，审核时无需回查会话
    assert item["question"] == "USB 插上没反应怎么办"
    assert item["answer_excerpt"].startswith("先确认供电")


def test_unknown_type_falls_back_to_other(client, admin_headers):
    session_id, _, message_id = _seed_session_with_messages()

    resp = client.post(
        f"{CHAT}",
        json={
            "kind": "not_helpful",
            "session_id": session_id,
            "message_id": message_id,
            "type_code": "not_registered_yet",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["type_code"] == "other"
    assert resp.json()["type_label"] == "其他"


def test_feedback_rejects_bad_kind(client, admin_headers):
    resp = client.post(f"{CHAT}", json={"kind": "meh"}, headers=admin_headers)
    assert resp.status_code == 400


def test_feedback_ignores_millisecond_timestamp_message_id(client, admin_headers):
    """前端曾把 `Date.now()` 的 13 位时间戳当消息 ID 传上来。

    `answer_feedbacks.message_id` 是 PostgreSQL INTEGER（上限 2147483647），
    直接落库会抛 NumericValueOutOfRange，接口变成 500、反馈丢失。
    修复后越界值按「未关联消息」处理，反馈照常写入并返回 2xx。
    """
    session_id, _, _ = _seed_session_with_messages()
    overflow = 1796265587323  # 13 位毫秒时间戳，必然超出 int32

    resp = client.post(
        f"{CHAT}",
        json={
            "kind": "not_helpful",
            "session_id": session_id,
            "message_id": overflow,
            "type_code": "analysis_wrong",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["kind"] == "not_helpful"

    # 反馈确实落库，且 message_id 被兜成 NULL 而不是溢出值
    db = session_module.create_session()
    try:
        from app.models.chat.feedback import AnswerFeedback

        record = db.query(AnswerFeedback).filter(AnswerFeedback.id == body["id"]).one()
        assert record.message_id is None
        assert record.session_id == session_id
    finally:
        db.close()


def test_feedback_rejects_non_integer_message_id(client, admin_headers):
    resp = client.post(
        f"{CHAT}",
        json={"kind": "helpful", "message_id": "abc"},
        headers=admin_headers,
    )
    assert resp.status_code == 400
    assert "整数" in resp.json()["detail"]


def test_stats_reports_top_type_and_trends(client, admin_headers):
    for index in range(3):
        session_id, _, message_id = _seed_session_with_messages(f"会话 {index}")
        client.post(
            f"{CHAT}",
            json={
                "kind": "not_helpful",
                "session_id": session_id,
                "message_id": message_id,
                "type_code": "device_type_wrong" if index < 2 else "keyword_wrong",
            },
            headers=admin_headers,
        )
    session_id, _, message_id = _seed_session_with_messages("有帮助会话")
    client.post(
        f"{CHAT}",
        json={"kind": "helpful", "session_id": session_id, "message_id": message_id},
        headers=admin_headers,
    )

    stats = client.get(f"{ADMIN}/stats?days=30", headers=admin_headers).json()
    assert stats["summary"]["not_helpful"] == 3
    assert stats["summary"]["helpful"] == 1
    # 哪类提问类型数量最多：设备类型错误（2 > 1）
    assert stats["top_type"]["code"] == "device_type_wrong"
    assert stats["top_type"]["count"] == 2
    counts = {item["code"]: item["count"] for item in stats["type_breakdown"]}
    assert counts["other"] == 0  # 没有数据的类型也列出，便于对比
    # 趋势覆盖整个时间范围，且两类数据都有独立曲线
    assert len(stats["trend"]) == 30
    assert sum(point["not_helpful"] for point in stats["trend"]) == 3
    assert sum(point["helpful"] for point in stats["trend"]) == 1


def test_stats_granularity_follows_range(client, admin_headers):
    """时间窗决定粒度：当天按小时 24 格、多天按天、全部按月 12 个月。"""
    session_id, _, message_id = _seed_session_with_messages("粒度会话")
    client.post(
        f"{CHAT}",
        json={"kind": "helpful", "session_id": session_id, "message_id": message_id},
        headers=admin_headers,
    )

    today = client.get(f"{ADMIN}/stats?days=1", headers=admin_headers).json()
    assert today["granularity"] == "hour"
    assert len(today["trend"]) == 24
    # 桶 key 是 `YYYY-MM-DD HH:00`，横轴标签是 `HH:00`
    assert len(today["trend"][0]["date"]) == 16
    assert today["trend"][0]["date"].endswith(" 00:00")
    assert today["trend"][0]["label"] == "00:00"
    assert today["trend"][-1]["label"] == "23:00"
    # 刚提交的反馈落在当天，必然被统计到
    assert sum(point["helpful"] for point in today["trend"]) == 1

    week = client.get(f"{ADMIN}/stats?days=7", headers=admin_headers).json()
    assert week["granularity"] == "day"
    assert len(week["trend"]) == 7

    all_time = client.get(f"{ADMIN}/stats?days=0", headers=admin_headers).json()
    assert all_time["granularity"] == "month"
    assert len(all_time["trend"]) == 12
    # 按月桶 key 是 `YYYY-MM`
    assert len(all_time["trend"][0]["date"]) == 7
    assert all_time["trend"][0]["date"][4] == "-"
    assert sum(point["helpful"] for point in all_time["trend"]) == 1


def test_stats_since_aligns_to_natural_day(client, admin_headers):
    """「当天」的统计区间从本地 00:00 起算，不是滚动 24 小时。"""
    payload = client.get(f"{ADMIN}/stats?days=1", headers=admin_headers).json()
    since = payload["since"]
    # 区间起点必须是零点（允许带时区偏移的 ISO 串）
    assert since[11:19] in ("00:00:00", "16:00:00"), since
    assert payload["range_days"] == 1


def test_stats_recent_feedback_is_paginated(client, admin_headers):
    """最近反馈列表独立分页：默认 10 条，可切 50/100，翻页保留 days 区间。"""
    for index in range(12):
        session_id, _, message_id = _seed_session_with_messages(f"分页会话 {index}")
        client.post(
            f"{CHAT}",
            json={
                "kind": "not_helpful",
                "session_id": session_id,
                "message_id": message_id,
                "type_code": "other",
                "content": f"反馈 {index}",
            },
            headers=admin_headers,
        )

    first = client.get(f"{ADMIN}/stats?days=30", headers=admin_headers).json()
    assert first["recent_total"] == 12
    assert first["recent_page"] == 1
    assert first["recent_page_size"] == 10
    assert len(first["recent"]) == 10

    second = client.get(
        f"{ADMIN}/stats?days=30&recent_page=2&recent_page_size=10",
        headers=admin_headers,
    ).json()
    assert len(second["recent"]) == 2
    # 时间是倒序，两页不应有重复记录
    ids_first = {item["id"] for item in first["recent"]}
    ids_second = {item["id"] for item in second["recent"]}
    assert ids_first.isdisjoint(ids_second)

    big = client.get(
        f"{ADMIN}/stats?days=30&recent_page=1&recent_page_size=50",
        headers=admin_headers,
    ).json()
    assert big["recent_page_size"] == 50
    assert len(big["recent"]) == 12
    # 汇总与趋势仍按 days 全量统计，不受 recent 分页影响
    assert big["summary"]["not_helpful"] == 12
    assert len(big["trend"]) == 30


def test_review_queue_requires_admin(client, engineer_headers):
    assert client.get(ADMIN, headers=engineer_headers).status_code == 403
    assert client.get(f"{ADMIN}/stats", headers=engineer_headers).status_code == 403
