"""KnowledgeOpsService 引用/负反馈/健康度/零命中问题单测。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.models import (
    AnswerFeedback,
    ChatMessage,
    ChatSession,
    KnowledgeDocument,
    RetrievalTrace,
)
from app.services.knowledge.knowledge_ops_service import KnowledgeOpsService
from app.services.system.operations_service import utc_now


def _doc(
    db,
    *,
    title,
    category,
    updated_at,
    created_at,
    last_verified_at=None,
    doc_type="manual",
    status="active",
    parent_id=None,
    is_pinned=False,
    content="正文",
):
    row = KnowledgeDocument(
        title=title,
        content=content,
        category=category,
        doc_type=doc_type,
        status=status,
        is_pinned=is_pinned,
        parent_id=parent_id,
        created_at=created_at,
        updated_at=updated_at,
        last_verified_at=last_verified_at,
    )
    db.add(row)
    db.flush()
    return row


def _trace(db, session_id, message_id, *, question, candidates, created_at=None):
    row = RetrievalTrace(
        session_id=session_id,
        message_id=message_id,
        question=question,
        kb_candidates=candidates,
        created_at=created_at or utc_now(),
    )
    db.add(row)
    db.flush()
    return row


def _neg(db, session_id, message_id, doc_id, *, source="answer", is_active=True, kind="not_helpful"):
    row = AnswerFeedback(
        session_id=session_id,
        message_id=message_id,
        source=source,
        is_active=is_active,
        kind=kind,
        status="approved",
        knowledge_doc_id=doc_id,
        process_status="open",
        created_at=utc_now(),
    )
    db.add(row)
    db.flush()
    return row


@pytest.fixture
def ops_data(db_session):
    db = db_session
    now = utc_now()

    docs = {}
    docs["formal"] = _doc(
        db,
        title="DeepSeek 登录失败",
        category="故障",
        updated_at=now - timedelta(hours=1),
        created_at=now - timedelta(days=10),
        last_verified_at=now - timedelta(days=2),
        is_pinned=True,
    )
    docs["other"] = _doc(
        db,
        title="日志采集",
        category="使用",
        updated_at=now - timedelta(hours=2),
        created_at=now - timedelta(days=20),
        last_verified_at=None,
        doc_type="note",
    )
    docs["folder"] = _doc(
        db,
        title="故障手册",
        category="故障",
        updated_at=now - timedelta(hours=3),
        created_at=now - timedelta(days=5),
        doc_type="folder",
    )
    docs["child"] = _doc(
        db,
        title="子文档",
        category="故障",
        updated_at=now - timedelta(hours=4),
        created_at=now - timedelta(days=6),
        last_verified_at=now - timedelta(days=1),
        parent_id=docs["folder"].id,
    )
    docs["archived"] = _doc(
        db,
        title="归档文档",
        category="归档",
        updated_at=now - timedelta(days=45),
        created_at=now - timedelta(days=50),
        last_verified_at=None,
        status="archived",
    )
    docs["stale"] = _doc(
        db,
        title="长期未验证",
        category="故障",
        updated_at=now - timedelta(days=40),
        created_at=now - timedelta(days=60),
        last_verified_at=now - timedelta(days=40),
    )

    s1 = ChatSession(title="会话一", model="deepseek-chat", created_at=now)
    s2 = ChatSession(title="会话二", model="deepseek-chat", created_at=now)
    db.add_all([s1, s2])
    db.flush()

    m1 = ChatMessage(
        session_id=s1.id,
        role="assistant",
        content="回答一",
        model="deepseek-chat",
        created_at=now,
        sources=[{"id": docs["formal"].id}, {"doc_id": str(docs["formal"].id)}],
    )
    m2 = ChatMessage(session_id=s1.id, role="user", content="问题", created_at=now)
    # 会话二的消息再次引用 formal / child / stale，且 formal 同时来自 trace 与 message
    m3 = ChatMessage(
        session_id=s2.id,
        role="assistant",
        content="回答二",
        model="deepseek-chat",
        created_at=now,
        sources=[
            {"doc_id": docs["child"].id},
            {"id": docs["formal"].id},
            {"document_id": docs["stale"].id},
        ],
    )
    db.add_all([m1, m2, m3])
    db.flush()

    # 非空候选（来自 retrieval trace）
    _trace(
        db,
        s1.id,
        m1.id,
        question="如何登录",
        candidates={
            "candidates": [
                {"doc_id": docs["formal"].id},
                {"doc_id": str(docs["formal"].id)},
                {"doc_id": docs["child"].id},
                {"id": docs["other"].id},
                {"doc_id": 999999},
            ]
        },
        created_at=now,
    )
    _trace(
        db,
        s1.id,
        m2.id,
        question="再次登录",
        candidates={"candidates": [{"doc_id": docs["formal"].id}]},
        created_at=now,
    )
    # 零命中问题：z1/z2 仅空白不同 → 归一为同一问题，z2 id 更大且时间相同
    z1 = _trace(db, s1.id, m1.id, question="设备离线怎么办", candidates=None, created_at=now)
    z2 = _trace(
        db,
        s1.id,
        m1.id,
        question="  设备离线怎么办 ",
        candidates={"candidates": []},
        created_at=now,
    )
    _trace(db, s1.id, m1.id, question="日志太多", candidates={"candidates": []}, created_at=now - timedelta(hours=2))
    _trace(db, s1.id, m1.id, question="旧问题", candidates={"candidates": []}, created_at=now - timedelta(days=40))
    # 空白问题不进入零命中问题列表
    _trace(db, s1.id, m1.id, question="   ", candidates={"candidates": []}, created_at=now)

    # 负反馈：2 条有效 answer + not_helpful 指向 formal
    _neg(db, s1.id, m1.id, docs["formal"].id)
    _neg(db, s2.id, m3.id, docs["formal"].id)
    # 以下都不应计入 negative_count
    _neg(db, s1.id, m1.id, docs["formal"].id, source="platform")
    _neg(db, s1.id, m1.id, docs["formal"].id, is_active=False)
    _neg(db, s1.id, m1.id, docs["formal"].id, kind="helpful")
    db.commit()

    return {"docs": docs, "z1": z1, "z2": z2, "sessions": (s1, s2), "messages": (m1, m3), "now": now}


def test_ops_metrics_citations_health_and_summary(db_session, ops_data):
    docs = ops_data["docs"]
    service = KnowledgeOpsService(db_session)
    data = service.list_ops(page=1, page_size=50)

    assert data["page"] == 1
    assert data["page_size"] == 50
    assert data["days"] == 30
    assert data["total"] == 6
    assert [item["id"] for item in data["items"]][:1] == [docs["formal"].id]

    items = {item["id"]: item for item in data["items"]}
    # 文件夹也要出现在列表里，指标为 0
    folder = items[docs["folder"].id]
    assert folder["doc_type"] == "folder"
    assert folder["cited_count"] == 0
    assert folder["unique_session_count"] == 0
    assert folder["citations_7d"] == 0
    assert folder["negative_count"] == 0
    assert folder["last_cited_at"] is None
    assert folder["health_status"] == "unused"
    assert folder["health_label"] == "未命中"

    formal = items[docs["formal"].id]
    assert formal["title"] == "DeepSeek 登录失败"
    assert formal["category"] == "故障"
    assert formal["doc_type"] == "manual"
    assert formal["status"] == "active"
    assert formal["is_pinned"] is True
    assert formal["parent_id"] is None
    # trace t1(去重1) + trace t2 + m1(去重1) + m3 = 4；跨来源不去重
    assert formal["cited_count"] == 4
    assert formal["unique_session_count"] == 2
    assert formal["citations_7d"] == 4
    assert formal["negative_count"] == 2
    assert formal["last_cited_at"] is not None and formal["last_cited_at"].endswith("Z")
    assert formal["created_at"].endswith("Z")
    assert formal["updated_at"].endswith("Z")
    assert formal["last_verified_at"].endswith("Z")
    assert formal["age_days"] >= 10
    assert formal["health_status"] == "risk"
    assert formal["health_label"] == "有负反馈"
    # 内部排序辅助字段不外泄
    assert not any(key.startswith("_") for key in formal)

    child = items[docs["child"].id]
    assert child["parent_id"] == docs["folder"].id
    assert child["cited_count"] == 2
    assert child["unique_session_count"] == 2
    assert child["citations_7d"] == 2
    assert child["negative_count"] == 0
    assert child["health_status"] == "healthy"
    assert child["health_label"] == "正常"

    other = items[docs["other"].id]
    assert other["cited_count"] == 1
    assert other["unique_session_count"] == 1
    assert other["health_status"] == "stale"
    assert other["health_label"] == "待验证"

    stale = items[docs["stale"].id]
    assert stale["cited_count"] == 1
    assert stale["health_status"] == "stale"
    assert stale["health_label"] == "待复核"

    archived = items[docs["archived"].id]
    assert archived["status"] == "archived"
    assert archived["cited_count"] == 0
    assert archived["health_status"] == "unused"
    assert archived["health_label"] == "未命中"

    summary = data["summary"]
    assert summary["total"] == 6
    assert summary["active"] == 5
    assert summary["archived"] == 1
    assert summary["cited"] == 4
    assert summary["uncited"] == 2
    assert summary["with_negative"] == 1
    assert summary["stale_unused"] == 1
    assert summary["unverified"] == 3
    assert summary["verified"] == 2
    assert summary["stale_unverified"] == 1
    assert summary["cited_7d"] == 4


def test_ops_zero_hit_questions_window_and_top(db_session, ops_data):
    service = KnowledgeOpsService(db_session)
    data = service.list_ops(page=1, page_size=20)
    zero = data["zero_hit_questions"]
    assert len(zero) == 2
    first, second = zero[0], zero[1]
    assert first["question"] == "设备离线怎么办"
    assert first["frequency"] == 2
    assert first["recent_trace_id"] == ops_data["z2"].id
    assert first["last_asked_at"].endswith("Z")
    assert second["question"] == "日志太多"
    assert second["frequency"] == 1
    assert second["recent_trace_id"] != ops_data["z2"].id

    # days=60 包含 40 天前的旧问题
    wider = service.list_ops(days=60)["zero_hit_questions"]
    assert [item["question"] for item in wider] == ["设备离线怎么办", "日志太多", "旧问题"]
    assert wider[2]["frequency"] == 1

    # days=7 排除 40 天前；默认 30 天也排除
    assert len(service.list_ops(days=7)["zero_hit_questions"]) == 2
    assert service.list_ops(days=0)["zero_hit_questions"][-1]["question"] == "旧问题"
    with pytest.raises(ValueError):
        service.list_ops(days=366)


def test_ops_filters_and_sort(db_session, ops_data):
    docs = ops_data["docs"]
    service = KnowledgeOpsService(db_session)

    # q 命中标题 + 分类（大小写不敏感）
    q_cat = service.list_ops(q="故障")
    # formal / folder / child / stale 的标题或分类命中「故障」
    assert q_cat["total"] == 4
    assert {item["id"] for item in q_cat["items"]} == {
        docs["formal"].id,
        docs["folder"].id,
        docs["child"].id,
        docs["stale"].id,
    }
    # summary 是全量口径，不随筛选变化
    assert q_cat["summary"]["total"] == 6
    assert q_cat["summary"]["cited"] == 4

    q_title = service.list_ops(q="deepseek")
    assert q_title["total"] == 1
    assert q_title["items"][0]["id"] == docs["formal"].id

    # category 精确匹配
    cat = service.list_ops(category="故障")
    assert {item["id"] for item in cat["items"]} == {
        docs["formal"].id,
        docs["folder"].id,
        docs["child"].id,
        docs["stale"].id,
    }

    # status 过滤
    archived = service.list_ops(status="archived")
    assert [item["id"] for item in archived["items"]] == [docs["archived"].id]
    active = service.list_ops(status="active")
    assert active["total"] == 5
    # 默认列表包含 active + archived
    assert service.list_ops()["total"] == 6

    # parent_id：直接子文档 / 根文档
    children = service.list_ops(parent_id=docs["folder"].id)
    assert [item["id"] for item in children["items"]] == [docs["child"].id]
    roots = service.list_ops(parent_id=0)
    assert roots["total"] == 5
    assert docs["child"].id not in {item["id"] for item in roots["items"]}

    # 排序白名单
    updated_desc = [item["id"] for item in service.list_ops(sort="updated_desc")["items"]]
    assert updated_desc == [
        docs["formal"].id,
        docs["other"].id,
        docs["folder"].id,
        docs["child"].id,
        docs["stale"].id,
        docs["archived"].id,
    ]
    updated_asc = [item["id"] for item in service.list_ops(sort="updated_asc")["items"]]
    assert updated_asc == list(reversed(updated_desc))

    cited_desc = service.list_ops(sort="cited_desc")["items"]
    assert [item["id"] for item in cited_desc[:2]] == [docs["formal"].id, docs["child"].id]
    assert [item["cited_count"] for item in cited_desc] == [4, 2, 1, 1, 0, 0]
    cited_asc = service.list_ops(sort="cited_asc")["items"]
    assert cited_asc[-1]["id"] == docs["formal"].id
    assert cited_asc[0]["cited_count"] == 0

    negative_desc = service.list_ops(sort="negative_desc")["items"]
    assert negative_desc[0]["id"] == docs["formal"].id
    assert negative_desc[0]["negative_count"] == 2
    negative_asc = service.list_ops(sort="negative_asc")["items"]
    assert negative_asc[-1]["id"] == docs["formal"].id
    assert negative_asc[0]["negative_count"] == 0

    title_asc = service.list_ops(sort="title_asc")["items"]
    assert [item["title"] for item in title_asc] == sorted(
        [item["title"] for item in title_asc], key=lambda value: value.casefold()
    )

    # 分页
    page2 = service.list_ops(page=2, page_size=2, sort="updated_desc")
    assert page2["total"] == 6
    assert page2["page"] == 2
    assert page2["page_size"] == 2
    assert [item["id"] for item in page2["items"]] == [docs["folder"].id, docs["child"].id]


def test_ops_invalid_arguments(db_session):
    service = KnowledgeOpsService(db_session)
    with pytest.raises(ValueError):
        service.list_ops(page=0)
    with pytest.raises(ValueError):
        service.list_ops(page_size=0)
    with pytest.raises(ValueError):
        service.list_ops(page_size=101)
    with pytest.raises(ValueError):
        service.list_ops(sort="bogus")
    with pytest.raises(ValueError):
        service.list_ops(days=-1)
    with pytest.raises(ValueError):
        service.list_ops(parent_id=-1)
