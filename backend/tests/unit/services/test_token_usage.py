"""Token 记账与统计（运行监控 Token 模块的后端契约）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models import ChatSession, TokenUsage, User
from app.services.system.token_usage_service import TokenUsageService, record_usage


def _make_user(db, username: str = "token-user") -> User:
    user = User(username=username, password_hash="x", role="user", is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _add_usage(db, *, user_id, scene="chat", total=100, estimated=False, created_at=None):
    row = TokenUsage(
        user_id=user_id,
        scene=scene,
        provider="deepseek",
        model="deepseek-chat",
        prompt_tokens=total // 2,
        completion_tokens=total - total // 2,
        total_tokens=total,
        cached_tokens=0,
        estimated=estimated,
    )
    if created_at is not None:
        row.created_at = created_at
    db.add(row)
    db.commit()
    return row


def test_record_usage_prefers_provider_usage(db_session):
    user = _make_user(db_session)
    record_usage(
        db_session,
        user_id=user.id,
        session_id=None,
        provider="deepseek",
        model="deepseek-chat",
        scene="chat",
        usage={"prompt_tokens": 30, "completion_tokens": 70},
        messages=[{"role": "user", "content": "x" * 400}],
        reply="y" * 400,
    )

    row = db_session.query(TokenUsage).one()
    assert row.total_tokens == 100
    assert row.prompt_tokens == 30
    assert row.completion_tokens == 70
    assert row.estimated is False


def test_record_usage_estimates_when_provider_returns_nothing(db_session):
    record_usage(
        db_session,
        user_id=None,
        session_id=None,
        provider="mock",
        model="mock",
        scene="chat",
        usage=None,
        messages=[{"role": "user", "content": "a" * 200}],
        reply="b" * 100,
    )

    row = db_session.query(TokenUsage).one()
    assert row.estimated is True
    assert row.prompt_tokens > 0
    assert row.completion_tokens > 0
    assert row.total_tokens == row.prompt_tokens + row.completion_tokens


def test_record_usage_is_silent_when_nothing_to_record(db_session):
    record_usage(
        db_session,
        user_id=None,
        session_id=None,
        provider="mock",
        model="mock",
        scene="chat",
        usage=None,
        messages=None,
        reply=None,
    )
    assert db_session.query(TokenUsage).count() == 0


def test_summary_groups_by_account_and_scene(db_session):
    alice = _make_user(db_session, "alice")
    bob = _make_user(db_session, "bob")

    _add_usage(db_session, user_id=alice.id, scene="chat", total=300)
    _add_usage(db_session, user_id=alice.id, scene="title", total=100)
    _add_usage(db_session, user_id=bob.id, scene="chat", total=50)
    _add_usage(db_session, user_id=None, scene="analysis", total=20, estimated=True)

    summary = TokenUsageService(db_session).summary(window_hours=24)

    assert summary["total_tokens"] == 470
    assert summary["calls"] == 4
    assert summary["estimated_calls"] == 1

    # 账号按消耗倒序，未归属账号显示为系统任务
    assert [a["username"] for a in summary["accounts"]] == ["alice", "bob", "系统任务"]
    alice_row = summary["accounts"][0]
    assert alice_row["tokens"] == 400
    assert alice_row["calls"] == 2
    assert [(s["scene"], s["tokens"]) for s in alice_row["scenes"]] == [("chat", 300), ("title", 100)]
    assert alice_row["scenes"][0]["label"] == "对话问答（流式）"

    # 全局 scene 分布也按消耗倒序（额外带输入/输出拆分、费用与占比）
    top_scene = summary["scenes"][0]
    assert top_scene["scene"] == "chat"
    assert top_scene["label"] == "对话问答（流式）"
    assert top_scene["tokens"] == 350
    assert top_scene["calls"] == 2
    assert top_scene["prompt_tokens"] == 175
    assert top_scene["completion_tokens"] == 175
    assert top_scene["cost_yuan"] > 0
    assert top_scene["share"] == pytest.approx(350 / 470, abs=1e-4)

    # 费用/缓存/截断相关的汇总字段必须齐全（前端「运行监控」直接消费）
    assert summary["cached_tokens"] == 0
    assert summary["estimated_cost_yuan"] > 0
    assert summary["account_total"] == 3
    assert summary["account_truncated"] is False
    assert summary["scene_truncated"] is False
    assert summary["providers"][0]["provider"] == "deepseek-chat"
    assert summary["providers"][0]["provider_label"] == "DeepSeek"
    assert summary["trend"], "趋势序列不能为空（前端折线依赖它）"
    assert summary["trend_granularity"] == "hour"


def test_summary_window_zero_means_all_time(db_session):
    user = _make_user(db_session)
    old = datetime.now(timezone.utc) - timedelta(days=400)
    _add_usage(db_session, user_id=user.id, total=500, created_at=old)
    _add_usage(db_session, user_id=user.id, total=100)

    service = TokenUsageService(db_session)
    assert service.summary(window_hours=24)["total_tokens"] == 100
    assert service.summary(window_hours=0)["total_tokens"] == 600


def test_token_usage_endpoint_requires_admin(engineer_headers, client):
    resp = client.get("/api/v1/admin/token-usage/summary", headers=engineer_headers)
    assert resp.status_code == 403


def test_token_usage_endpoint_returns_summary(client, admin_headers):
    resp = client.get(
        "/api/v1/admin/token-usage/summary",
        params={"window_hours": 0},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["window_hours"] == 0
    assert body["total_tokens"] == 0
    assert body["accounts"] == []
    assert body["cached_tokens"] == 0
    assert body["account_truncated"] is False
    assert isinstance(body["trend"], list)
    assert "generated_at" in body


def test_pipeline_health_embeds_token_usage(client):
    resp = client.get("/api/v1/logs/pipeline/health", params={"window_hours": 0})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "token_usage" in body
    assert body["token_usage"]["window_hours"] == 0
    assert body["token_usage"]["total_tokens"] == 0


def test_pipeline_health_accepts_all_time_window(client):
    resp = client.get("/api/v1/logs/pipeline/health", params={"window_hours": 0})
    assert resp.status_code == 200, resp.text
    # 全部时间窗下 ingest / retrieval / image_cost 也必须返回
    body = resp.json()
    for key in ("ingest", "retrieval", "image_cost"):
        assert key in body


@pytest.mark.parametrize("window", [24, 168, 720])
def test_pipeline_health_window_options(client, window):
    resp = client.get("/api/v1/logs/pipeline/health", params={"window_hours": window})
    assert resp.status_code == 200, resp.text
    assert resp.json()["retrieval"]["window_hours"] == window


def test_chat_session_stream_records_usage(db_session, monkeypatch):
    """流式对话结束后应落一条 token 记账（mock provider 无 usage，走估算）。"""
    from app.services.chat import diagnostic_chat_agent
    from app.services.chat.chat_service import ChatService

    # 绕过检索增强：走真正的 provider.chat_stream 分支才谈得上记账
    monkeypatch.setattr(
        diagnostic_chat_agent.DiagnosticChatAgent,
        "enrich_messages",
        lambda self, session_id, content, messages, analysis=None: (messages, None),
    )

    user = _make_user(db_session, "streamer")
    session = ChatSession(user_id=user.id, title="新对话", model="mock")
    db_session.add(session)
    db_session.commit()
    db_session.refresh(session)

    service = ChatService(db_session)
    list(service.send_message_stream(session.id, "设备启动时 USB 超时怎么排查", user_id=user.id))

    rows = db_session.query(TokenUsage).filter(TokenUsage.scene == "chat").all()
    assert len(rows) == 1
    assert rows[0].user_id == user.id
    assert rows[0].session_id == session.id
    assert rows[0].total_tokens > 0
    assert rows[0].estimated is True


def test_chat_session_sync_records_usage(db_session, monkeypatch):
    """非流式对话应落一条 chat_sync 记账。"""
    from app.services.chat import diagnostic_chat_agent
    from app.services.chat.chat_service import ChatService

    monkeypatch.setattr(
        diagnostic_chat_agent.DiagnosticChatAgent,
        "enrich_messages",
        lambda self, session_id, content, messages, analysis=None: (messages, None),
    )

    user = _make_user(db_session, "syncer")
    session = ChatSession(user_id=user.id, title="新对话", model="mock")
    db_session.add(session)
    db_session.commit()
    db_session.refresh(session)

    service = ChatService(db_session)
    service.send_message(session.id, "串口一直不通", user_id=user.id)

    rows = db_session.query(TokenUsage).filter(TokenUsage.scene == "chat_sync").all()
    assert len(rows) == 1
    assert rows[0].user_id == user.id
    assert rows[0].total_tokens > 0


# ---------------------------------------------------------------------------
# 「全部时间」按月聚合、会话时间、自动单价
# ---------------------------------------------------------------------------


def test_all_time_window_aggregates_by_month(db_session):
    """window_hours=0 时按「月」聚合，横轴固定最近 12 个月。"""
    user = _make_user(db_session)
    # 两个不同月份的用量，两者都要出现在结果里
    two_months_ago = datetime.now(timezone.utc) - timedelta(days=62)
    _add_usage(db_session, user_id=user.id, total=100, created_at=two_months_ago)
    _add_usage(db_session, user_id=user.id, total=200)

    summary = TokenUsageService(db_session).summary(window_hours=0)

    assert summary["trend_granularity"] == "month"
    assert len(summary["trend"]) == 12
    # 桶标签形如 2026-11
    for point in summary["trend"]:
        assert len(point["bucket"]) == 7
        assert point["bucket"][4] == "-"
    # 12 个月合计等于总消耗
    assert sum(p["tokens"] for p in summary["trend"]) == 300


def test_day_window_aggregates_by_day(db_session):
    """3 天以上、48 小时以内按小时，超过 48 小时按天。"""
    user = _make_user(db_session)
    _add_usage(db_session, user_id=user.id, total=100)

    service = TokenUsageService(db_session)
    assert service.summary(window_hours=720)["trend_granularity"] == "day"
    assert service.summary(window_hours=24)["trend_granularity"] == "hour"


def test_sessions_carry_account_and_last_used_at(db_session):
    """会话 Top N 需要账号与「消耗时间」两列。"""
    user = _make_user(db_session, "sessioner")
    session = ChatSession(user_id=user.id, title="会话", model="mock")
    db_session.add(session)
    db_session.commit()
    db_session.refresh(session)

    earlier = datetime.now(timezone.utc) - timedelta(hours=5)
    later = datetime.now(timezone.utc) - timedelta(hours=1)
    for moment, tokens in ((earlier, 100), (later, 200)):
        row = TokenUsage(
            user_id=user.id,
            session_id=session.id,
            scene="chat",
            provider="deepseek",
            model="deepseek-chat",
            prompt_tokens=tokens // 2,
            completion_tokens=tokens - tokens // 2,
            total_tokens=tokens,
            cached_tokens=0,
            estimated=False,
        )
        row.created_at = moment
        db_session.add(row)
    db_session.commit()

    summary = TokenUsageService(db_session).summary(window_hours=24)
    top = summary["sessions"][0]
    assert top["session_id"] == session.id
    assert top["username"] == "sessioner"
    assert top["user_id"] == user.id
    assert top["tokens"] == 300
    # last_used_at 取该会话最近一次消耗的时间
    assert top["last_used_at"] is not None
    assert top["last_used_at"].startswith(later.strftime("%Y-%m-%dT%H"))


def test_summary_exposes_auto_pricing(db_session):
    """费用页要能展示「单价自动获取」的来源与目录。"""
    user = _make_user(db_session)
    _add_usage(db_session, user_id=user.id, total=100)

    summary = TokenUsageService(db_session).summary(window_hours=24)

    assert "price_mode" not in summary
    assert "unit_prices" not in summary
    assert isinstance(summary["price_catalog"], list)
    keys = {item["model_key"] for item in summary["price_catalog"]}
    assert "deepseek-v4-flash" in keys
    assert "deepseek-v4-pro" in keys

    provider_row = summary["providers"][0]
    assert "pricing" in provider_row
    assert provider_row["pricing"]["source"] in ("catalog", "provider", "default")
    assert provider_row["cost_yuan"] >= 0
    # 记账里 model=deepseek-chat，是 deepseek-v4-flash 的别名 → 命中目录
    assert provider_row["pricing"]["model_key"] == "deepseek-v4-flash"
    assert provider_row["pricing"]["source"] == "catalog"


def test_token_pricing_endpoint(client, admin_headers):
    """单价目录接口：来源、更新频率、降级说明齐全。"""
    resp = client.get("/api/v1/admin/config/token-pricing", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "mode" not in body
    assert body["peak_windows"] == ["09:00-12:00", "14:00-18:00"]
    assert "周一至周五" in body["peak_rule"]
    assert any(item["model_key"] == "deepseek-v4-flash" for item in body["catalog"])
    assert "provider" in body["sources"]
    for key in ("source", "update_frequency", "fallback"):
        assert body["notes"][key], f"缺少单价说明：{key}"


def test_token_pricing_endpoint_requires_admin(engineer_headers, client):
    resp = client.get("/api/v1/admin/config/token-pricing", headers=engineer_headers)
    assert resp.status_code == 403

