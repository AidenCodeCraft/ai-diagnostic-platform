"""统一知识收件箱聚合 API：只读视图、分页、索引状态与旧审核链路回归。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional

import pytest

from app.core.config import settings
from app.database import session as session_module
from app.models import (
    AnswerFeedback,
    KnowledgeCandidate,
    KnowledgeDocument,
    KnowledgeIndexState,
    User,
)
from app.services.knowledge import document_indexer as document_indexer_module

INBOX = "/api/v1/admin/knowledge-inbox"
CANDIDATES = "/api/v1/admin/knowledge-candidates"
FEEDBACKS = "/api/v1/admin/feedbacks"
KNOWLEDGE = "/api/v1/knowledge"

T0 = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)

INBOX_ITEM_KEYS = {
    "key",
    "item_type",
    "id",
    "source_type",
    "title",
    "content",
    "question",
    "submitter_name",
    "note",
    "status",
    "status_label",
    "knowledge_doc_id",
    "index_state",
    "index_error",
    "created_at",
    "reviewed_at",
    "review_note",
    "doc_type",
    "category",
}


@contextmanager
def _session() -> Iterator[Any]:
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


def _user_id(db: Any, username: str) -> int:
    user_id = (
        db.query(User.id).filter(User.username == username).scalar()
    )
    assert user_id is not None, f"seed user missing: {username}"
    return int(user_id)


def _seed_candidate(
    *,
    title: str = "候选标题",
    content: str = "候选正文",
    question: Optional[str] = "候选提问",
    note: Optional[str] = "候选备注",
    status: str = "pending",
    created_at: Optional[datetime] = T0,
    username: str = "admin",
    source_type: str = "favorite",
    source_id: int = 1,
    reviewed_at: Optional[datetime] = None,
    review_note: Optional[str] = None,
    knowledge_doc_id: Optional[int] = None,
) -> int:
    with _session() as db:
        record = KnowledgeCandidate(
            user_id=_user_id(db, username),
            source_type=source_type,
            source_id=source_id,
            title=title,
            content=content,
            question=question,
            note=note,
            status=status,
            created_at=created_at,
            reviewed_at=reviewed_at,
            review_note=review_note,
            knowledge_doc_id=knowledge_doc_id,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return int(record.id)


def _seed_feedback(
    *,
    kind: str = "not_helpful",
    is_active: bool = True,
    status: str = "pending",
    question: Optional[str] = "负向反馈提问",
    content: Optional[str] = "反馈正文",
    type_code: Optional[str] = "analysis_wrong",
    type_label: Optional[str] = "分析错误",
    source: str = "answer",
    created_at: Optional[datetime] = T0,
    username: Optional[str] = None,
    reviewed_at: Optional[datetime] = None,
    reject_reason: Optional[str] = None,
    knowledge_doc_id: Optional[int] = None,
) -> int:
    with _session() as db:
        record = AnswerFeedback(
            user_id=_user_id(db, username) if username is not None else None,
            source=source,
            is_active=is_active,
            kind=kind,
            type_code=type_code,
            type_label=type_label,
            content=content,
            question=question,
            answer_excerpt="原始回答快照",
            status=status,
            created_at=created_at,
            reviewed_at=reviewed_at,
            reject_reason=reject_reason,
            knowledge_doc_id=knowledge_doc_id,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return int(record.id)


def _seed_document(
    *,
    title: str,
    doc_type: str,
    category: str,
    content: str = "知识文档正文",
) -> int:
    with _session() as db:
        document = KnowledgeDocument(
            title=title,
            content=content,
            doc_type=doc_type,
            category=category,
            status="active",
        )
        db.add(document)
        db.commit()
        db.refresh(document)
        return int(document.id)


def _seed_state(
    doc_id: int,
    *,
    state: str,
    last_error: Optional[str] = None,
) -> None:
    with _session() as db:
        db.add(
            KnowledgeIndexState(
                doc_id=doc_id,
                state=state,
                last_error=last_error,
                attempts=1 if state == "failed" else 0,
            )
        )
        db.commit()


def _seed_mixed_inbox() -> Dict[str, Any]:
    """候选与反馈均可见；另埋入应被过滤的反馈、悬空/缺状态文档。"""
    candidate_manual_doc = _seed_document(
        title="候选生成的文档",
        doc_type="manual",
        category="knowledge_candidate",
    )
    _seed_state(candidate_manual_doc, state="indexed")
    feedback_failed_doc = _seed_document(
        title="反馈生成后索引失败的文档",
        doc_type="case",
        category="feedback",
    )
    _seed_state(
        feedback_failed_doc,
        state="failed",
        last_error="RuntimeError: Milvus insert failed",
    )
    feedback_no_state_doc = _seed_document(
        title="旧反馈文档（无索引状态记录）",
        doc_type="faq",
        category="feedback",
    )

    ids: Dict[str, int] = {}
    ids["c_pending"] = _seed_candidate(
        title="候选一：待审核",
        content="候选一正文",
        question="候选一问题",
        note="候选一备注",
        status="pending",
        created_at=T0 - timedelta(hours=3),
        username="admin",
        source_type="favorite",
        source_id=11,
    )
    ids["c_approved"] = _seed_candidate(
        title="候选二：已通过",
        content="候选二正文",
        question="候选二问题",
        note="候选二备注",
        status="approved",
        created_at=T0 - timedelta(hours=1),
        username="engineer",
        source_type="task",
        source_id=12,
        reviewed_at=T0 - timedelta(minutes=30),
        review_note="符合入库标准",
        knowledge_doc_id=candidate_manual_doc,
    )
    ids["c_rejected"] = _seed_candidate(
        title="候选三：已驳回",
        content="候选三正文",
        question="候选三问题",
        note="候选三备注",
        status="rejected",
        created_at=T0 - timedelta(hours=2),
        username="admin",
        source_type="answer",
        source_id=13,
        reviewed_at=T0 - timedelta(hours=1, minutes=45),
        review_note="已有相同知识",
        # 旧数据可能残留悬空引用：不应向界面暴露为真实文档。
        knowledge_doc_id=999999,
    )
    long_question = "负向反馈待审核：" + "问" * 140
    ids["f_pending"] = _seed_feedback(
        question=long_question,
        content="反馈待审核正文",
        type_code="analysis_wrong",
        type_label="分析错误",
        source="answer",
        status="pending",
        created_at=T0 - timedelta(minutes=90),
        username="engineer",
    )
    ids["f_approved"] = _seed_feedback(
        question="负向反馈已通过",
        content="反馈已通过正文",
        type_code="solution_ineffective",
        type_label="解决方式无效",
        source="platform",
        status="approved",
        created_at=T0 - timedelta(minutes=30),
        username="admin",
        reviewed_at=T0 - timedelta(minutes=20),
        knowledge_doc_id=feedback_failed_doc,
    )
    ids["f_rejected"] = _seed_feedback(
        question="负向反馈已驳回",
        content="反馈已驳回正文",
        type_code="other",
        type_label="其他",
        source="answer",
        status="rejected",
        created_at=T0 - timedelta(minutes=45),
        username=None,
        reviewed_at=T0 - timedelta(minutes=35),
        reject_reason="不具通用性",
        knowledge_doc_id=feedback_no_state_doc,
    )

    # 以下记录不得进入收件箱，也不计入 counts。
    ids["f_helpful"] = _seed_feedback(
        kind="helpful",
        type_code=None,
        type_label=None,
        status="approved",
        question="有帮助的正向反馈",
        created_at=T0 + timedelta(minutes=1),
    )
    ids["f_withdrawn"] = _seed_feedback(
        status="withdrawn",
        is_active=True,
        question="用户已撤回但 is_active 仍为真",
        created_at=T0 + timedelta(minutes=2),
    )
    ids["f_inactive"] = _seed_feedback(
        status="pending",
        is_active=False,
        question="逻辑删除的负向反馈",
        created_at=T0 + timedelta(minutes=3),
    )

    return {
        "ids": ids,
        "candidate_manual_doc": candidate_manual_doc,
        "feedback_failed_doc": feedback_failed_doc,
        "feedback_no_state_doc": feedback_no_state_doc,
        "long_question": long_question,
    }


def _assert_global_counts(counts: Dict[str, int], **expected: int) -> None:
    assert counts == {
        "pending": expected.get("pending", 0),
        "approved": expected.get("approved", 0),
        "rejected": expected.get("rejected", 0),
        "failed_index": expected.get("failed_index", 0),
    }


# ---------------------------------------------------------------------------
# 空库、参数校验、权限
# ---------------------------------------------------------------------------


def test_empty_inbox_returns_zero_counts(client, admin_headers):
    resp = client.get(INBOX, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 20,
        "has_more": False,
        "counts": {
            "pending": 0,
            "approved": 0,
            "rejected": 0,
            "failed_index": 0,
        },
    }


@pytest.mark.parametrize(
    "params",
    [
        {"status": "withdrawn"},
        {"status": "unknown"},
        {"item_type": "golden"},
        {"item_type": "document"},
        {"item_type": "feedback", "status": "withdrawn"},
    ],
)
def test_invalid_filter_values_return_400(client, admin_headers, params):
    resp = client.get(INBOX, params=params, headers=admin_headers)
    assert resp.status_code == 400, resp.text
    assert resp.json().get("detail")


@pytest.mark.parametrize(
    "params",
    [
        {"page": 0},
        {"page": -1},
        {"page": "abc"},
        {"page_size": 0},
        {"page_size": 101},
        {"page_size": "abc"},
    ],
)
def test_invalid_pagination_return_422(client, admin_headers, params):
    resp = client.get(INBOX, params=params, headers=admin_headers)
    assert resp.status_code == 422, resp.text


def test_blank_filters_are_ignored(client, admin_headers):
    _seed_candidate(title="空白筛选仍应可见")
    resp = client.get(
        INBOX,
        params={"status": "", "item_type": ""},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "空白筛选仍应可见"


def test_inbox_requires_quality_read_permission(
    client, engineer_headers, anon_client
):
    _seed_candidate()
    anonymous = anon_client.get(INBOX)
    assert anonymous.status_code == 401

    forbidden = client.get(INBOX, headers=engineer_headers)
    assert forbidden.status_code == 403


# ---------------------------------------------------------------------------
# 混合来源、可见性、DTO、计数、稳定排序
# ---------------------------------------------------------------------------


def test_mixed_inbox_hides_non_inbox_records_and_aggregates_counts(
    client, admin_headers
):
    seeded = _seed_mixed_inbox()
    resp = client.get(INBOX, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["total"] == 6
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert body["has_more"] is False
    _assert_global_counts(body["counts"], pending=2, approved=2, rejected=2, failed_index=1)

    expected_order = [
        f"feedback:{seeded['ids']['f_approved']}",
        f"feedback:{seeded['ids']['f_rejected']}",
        f"candidate:{seeded['ids']['c_approved']}",
        f"feedback:{seeded['ids']['f_pending']}",
        f"candidate:{seeded['ids']['c_rejected']}",
        f"candidate:{seeded['ids']['c_pending']}",
    ]
    assert [item["key"] for item in body["items"]] == expected_order
    assert all(set(item) == INBOX_ITEM_KEYS for item in body["items"])

    hidden_ids = {
        seeded["ids"]["f_helpful"],
        seeded["ids"]["f_withdrawn"],
        seeded["ids"]["f_inactive"],
    }
    visible_ids = {item["id"] for item in body["items"]}
    assert visible_ids.isdisjoint(hidden_ids)

    by_key = {item["key"]: item for item in body["items"]}
    approved = by_key[f"candidate:{seeded['ids']['c_approved']}"]
    assert approved["item_type"] == "candidate"
    assert approved["id"] == seeded["ids"]["c_approved"]
    assert approved["source_type"] == "task"
    assert approved["title"] == "候选二：已通过"
    assert approved["content"] == "候选二正文"
    assert approved["question"] == "候选二问题"
    assert approved["submitter_name"] == "engineer"
    assert approved["note"] == "候选二备注"
    assert approved["status"] == "approved"
    assert approved["status_label"] == "已通过"
    assert approved["knowledge_doc_id"] == seeded["candidate_manual_doc"]
    assert approved["index_state"] == "indexed"
    assert approved["index_error"] is None
    assert approved["doc_type"] == "manual"
    assert approved["category"] == "knowledge_candidate"
    assert approved["review_note"] == "符合入库标准"
    assert approved["created_at"].startswith("2026-01-10T11:00:00")
    assert approved["reviewed_at"].startswith("2026-01-10T11:30:00")

    failed = by_key[f"feedback:{seeded['ids']['f_approved']}"]
    assert failed["item_type"] == "feedback"
    assert failed["source_type"] == "platform"
    assert failed["title"] == "负向反馈已通过"
    assert failed["content"] == "反馈已通过正文"
    assert failed["question"] == "负向反馈已通过"
    assert failed["submitter_name"] == "admin"
    assert failed["note"] is None
    assert failed["status"] == "approved"
    assert failed["status_label"] == "已通过"
    assert failed["knowledge_doc_id"] == seeded["feedback_failed_doc"]
    assert failed["index_state"] == "failed"
    assert failed["index_error"] == "RuntimeError: Milvus insert failed"
    assert failed["doc_type"] == "case"
    assert failed["category"] == "feedback"
    assert failed["review_note"] is None
    assert failed["reviewed_at"].startswith("2026-01-10T11:40:00")

    rejected = by_key[f"feedback:{seeded['ids']['f_rejected']}"]
    assert rejected["submitter_name"] is None
    assert rejected["source_type"] == "answer"
    assert rejected["status_label"] == "已驳回"
    assert rejected["review_note"] == "不具通用性"
    assert rejected["knowledge_doc_id"] == seeded["feedback_no_state_doc"]
    assert rejected["index_state"] is None
    assert rejected["index_error"] is None
    assert rejected["doc_type"] == "faq"
    assert rejected["category"] == "feedback"

    pending_feedback = by_key[f"feedback:{seeded['ids']['f_pending']}"]
    assert pending_feedback["submitter_name"] == "engineer"
    assert pending_feedback["status_label"] == "待审核"
    assert pending_feedback["title"] == seeded["long_question"][:120]
    assert len(pending_feedback["title"]) == 120
    assert pending_feedback["note"] is None
    assert pending_feedback["index_state"] is None

    rejected_candidate = by_key[f"candidate:{seeded['ids']['c_rejected']}"]
    # 悬空 knowledge_doc_id 不应被前端口误认为可查看的文档。
    assert rejected_candidate["knowledge_doc_id"] is None
    assert rejected_candidate["index_state"] is None
    assert rejected_candidate["index_error"] is None
    assert rejected_candidate["doc_type"] is None
    assert rejected_candidate["category"] is None
    assert rejected_candidate["status_label"] == "已驳回"
    assert rejected_candidate["review_note"] == "已有相同知识"

    pending_candidate = by_key[f"candidate:{seeded['ids']['c_pending']}"]
    assert pending_candidate["submitter_name"] == "admin"
    assert pending_candidate["source_type"] == "favorite"
    assert pending_candidate["note"] == "候选一备注"
    assert pending_candidate["index_state"] is None
    assert pending_candidate["review_note"] is None


def test_feedback_title_falls_back_when_question_empty(client, admin_headers):
    pending_id = _seed_feedback(question="   ", status="pending")
    approved_id = _seed_feedback(question=None, status="approved")

    resp = client.get(INBOX, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    by_key = {item["key"]: item for item in resp.json()["items"]}
    assert by_key[f"feedback:{pending_id}"]["title"] == "（无提问内容）"
    assert by_key[f"feedback:{approved_id}"]["title"] == "（无提问内容）"


def test_equal_timestamps_use_item_type_then_id_tiebreakers(client, admin_headers):
    tied_at = T0 - timedelta(hours=5)
    older_candidate = _seed_candidate(title="同时间候选一", created_at=tied_at)
    newer_candidate = _seed_candidate(title="同时间候选二", created_at=tied_at)
    older_feedback = _seed_feedback(question="同时间反馈一", created_at=tied_at)
    newer_feedback = _seed_feedback(question="同时间反馈二", created_at=tied_at)

    expected = [
        f"feedback:{newer_feedback}",
        f"feedback:{older_feedback}",
        f"candidate:{newer_candidate}",
        f"candidate:{older_candidate}",
    ]
    resp = client.get(INBOX, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    assert [item["key"] for item in resp.json()["items"]] == expected
    assert newer_feedback > older_feedback
    assert newer_candidate > older_candidate

    # 分页不能打乱同一时间戳上的跨表稳定顺序。
    paged_keys: List[str] = []
    for page in (1, 2, 3, 4, 5):
        page_resp = client.get(
            INBOX,
            params={"page": page, "page_size": 1},
            headers=admin_headers,
        )
        assert page_resp.status_code == 200, page_resp.text
        page_body = page_resp.json()
        assert page_body["has_more"] is (page < 4)
        paged_keys.extend(item["key"] for item in page_body["items"])
    assert paged_keys == expected


# ---------------------------------------------------------------------------
# 筛选、分页、全局 counts
# ---------------------------------------------------------------------------


def test_status_filter_splits_both_tables_and_keeps_global_counts(client, admin_headers):
    seeded = _seed_mixed_inbox()

    resp = client.get(INBOX, params={"status": "pending"}, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    assert [item["key"] for item in body["items"]] == [
        f"feedback:{seeded['ids']['f_pending']}",
        f"candidate:{seeded['ids']['c_pending']}",
    ]
    assert all(item["status"] == "pending" for item in body["items"])
    _assert_global_counts(body["counts"], pending=2, approved=2, rejected=2, failed_index=1)

    approved = client.get(INBOX, params={"status": "approved"}, headers=admin_headers).json()
    assert {item["key"] for item in approved["items"]} == {
        f"candidate:{seeded['ids']['c_approved']}",
        f"feedback:{seeded['ids']['f_approved']}",
    }
    _assert_global_counts(approved["counts"], pending=2, approved=2, rejected=2, failed_index=1)

    rejected = client.get(INBOX, params={"status": "rejected"}, headers=admin_headers).json()
    assert {item["key"] for item in rejected["items"]} == {
        f"candidate:{seeded['ids']['c_rejected']}",
        f"feedback:{seeded['ids']['f_rejected']}",
    }
    _assert_global_counts(rejected["counts"], pending=2, approved=2, rejected=2, failed_index=1)

    # 没有 failed 审核态；failed_index 是独立索引维度，不应被 status 过滤成空结果。
    assert body["counts"]["failed_index"] == 1


def test_item_type_filter_and_combined_filter_preserve_global_counts(client, admin_headers):
    seeded = _seed_mixed_inbox()

    candidates = client.get(INBOX, params={"item_type": "candidate"}, headers=admin_headers).json()
    assert candidates["total"] == 3
    assert [item["key"] for item in candidates["items"]] == [
        f"candidate:{seeded['ids']['c_approved']}",
        f"candidate:{seeded['ids']['c_rejected']}",
        f"candidate:{seeded['ids']['c_pending']}",
    ]
    _assert_global_counts(candidates["counts"], pending=2, approved=2, rejected=2, failed_index=1)

    feedback = client.get(INBOX, params={"item_type": "feedback"}, headers=admin_headers).json()
    assert feedback["total"] == 3
    assert [item["key"] for item in feedback["items"]] == [
        f"feedback:{seeded['ids']['f_approved']}",
        f"feedback:{seeded['ids']['f_rejected']}",
        f"feedback:{seeded['ids']['f_pending']}",
    ]
    _assert_global_counts(feedback["counts"], pending=2, approved=2, rejected=2, failed_index=1)

    combined = client.get(
        INBOX,
        params={"item_type": "candidate", "status": "pending"},
        headers=admin_headers,
    ).json()
    assert combined["total"] == 1
    assert [item["key"] for item in combined["items"]] == [
        f"candidate:{seeded['ids']['c_pending']}"
    ]
    _assert_global_counts(combined["counts"], pending=2, approved=2, rejected=2, failed_index=1)


def test_pagination_is_stable_across_both_tables(client, admin_headers):
    seeded = _seed_mixed_inbox()
    expected = [
        f"feedback:{seeded['ids']['f_approved']}",
        f"feedback:{seeded['ids']['f_rejected']}",
        f"candidate:{seeded['ids']['c_approved']}",
        f"feedback:{seeded['ids']['f_pending']}",
        f"candidate:{seeded['ids']['c_rejected']}",
        f"candidate:{seeded['ids']['c_pending']}",
    ]

    first = client.get(
        INBOX, params={"page": 1, "page_size": 2}, headers=admin_headers
    ).json()
    assert first["total"] == 6
    assert first["page"] == 1
    assert first["page_size"] == 2
    assert first["has_more"] is True
    assert [item["key"] for item in first["items"]] == expected[0:2]

    second = client.get(
        INBOX, params={"page": 2, "page_size": 2}, headers=admin_headers
    ).json()
    assert second["total"] == 6
    assert second["has_more"] is True
    assert [item["key"] for item in second["items"]] == expected[2:4]

    last = client.get(
        INBOX, params={"page": 3, "page_size": 2}, headers=admin_headers
    ).json()
    assert last["total"] == 6
    assert last["has_more"] is False
    assert [item["key"] for item in last["items"]] == expected[4:6]

    beyond = client.get(
        INBOX, params={"page": 4, "page_size": 2}, headers=admin_headers
    ).json()
    assert beyond["items"] == []
    assert beyond["total"] == 6
    assert beyond["page"] == 4
    assert beyond["has_more"] is False
    _assert_global_counts(beyond["counts"], pending=2, approved=2, rejected=2, failed_index=1)

    # 带筛选时分页总数也应只统计可见项。
    filtered_second = client.get(
        INBOX,
        params={"item_type": "candidate", "page": 2, "page_size": 2},
        headers=admin_headers,
    ).json()
    assert filtered_second["total"] == 3
    assert filtered_second["has_more"] is False
    assert [item["key"] for item in filtered_second["items"]] == [
        f"candidate:{seeded['ids']['c_pending']}"
    ]
    _assert_global_counts(filtered_second["counts"], pending=2, approved=2, rejected=2, failed_index=1)


def test_failed_index_counts_only_visible_items_with_real_documents(client, admin_headers):
    visible_doc = _seed_document(title="可见失败文档", doc_type="faq", category="feedback")
    _seed_state(visible_doc, state="failed", last_error="embedding failed")
    hidden_doc = _seed_document(title="隐藏失败文档", doc_type="faq", category="feedback")
    _seed_state(hidden_doc, state="failed", last_error="hidden failure")
    pending_doc = _seed_document(title="候选失败文档", doc_type="manual", category="knowledge_candidate")
    _seed_state(pending_doc, state="failed", last_error="candidate failure")

    visible_feedback = _seed_feedback(
        status="approved",
        created_at=T0,
        knowledge_doc_id=visible_doc,
    )
    # 无 knowledge_doc_id 的纯负向反馈是合法 legacy 数据，不伪造索引失败计数。
    _seed_feedback(status="approved", created_at=T0 - timedelta(minutes=1), knowledge_doc_id=None)
    # 正向反馈/已撤回反馈即使意外残留 failed doc，也不属于收件箱可见项。
    hidden_helpful = _seed_feedback(
        kind="helpful",
        status="approved",
        created_at=T0 - timedelta(minutes=2),
        knowledge_doc_id=hidden_doc,
    )
    hidden_withdrawn = _seed_feedback(
        status="withdrawn",
        is_active=False,
        created_at=T0 - timedelta(minutes=3),
        knowledge_doc_id=hidden_doc,
    )
    hidden_inactive = _seed_feedback(
        status="pending",
        is_active=False,
        created_at=T0 - timedelta(minutes=4),
        knowledge_doc_id=hidden_doc,
    )
    _seed_candidate(
        status="approved",
        created_at=T0 - timedelta(minutes=5),
        knowledge_doc_id=pending_doc,
    )

    resp = client.get(INBOX, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3
    _assert_global_counts(body["counts"], pending=0, approved=3, rejected=0, failed_index=2)
    by_id = {
        item["key"]: item
        for item in body["items"]
    }
    assert by_id[f"feedback:{visible_feedback}"]["index_state"] == "failed"
    assert f"feedback:{hidden_helpful}" not in by_id
    assert f"feedback:{hidden_withdrawn}" not in by_id
    assert f"feedback:{hidden_inactive}" not in by_id

    # 只筛选反馈时，failed_index 仍是全局口径：包含候选与反馈两条可见失败。
    filtered = client.get(
        INBOX, params={"item_type": "feedback", "status": "pending"}, headers=admin_headers
    ).json()
    assert filtered["total"] == 0
    _assert_global_counts(filtered["counts"], pending=0, approved=3, rejected=0, failed_index=2)


# ---------------------------------------------------------------------------
# 旧写链路回归：审核/索引行为仍在原服务，统一收件箱只反映结果
# ---------------------------------------------------------------------------


class _FakeIndexer:
    calls: List[Dict[str, Any]] = []
    behavior: str = "ok"
    error_message: str = "Milvus insert failed"

    def __init__(self, db: Any, *args: Any, **kwargs: Any) -> None:
        self.db = db

    def index_document(
        self,
        doc_id: int,
        content: Optional[str] = None,
        force: bool = False,
        raise_on_error: bool = False,
    ) -> int:
        type(self).calls.append(
            {
                "doc_id": int(doc_id),
                "content": content,
                "force": bool(force),
                "raise_on_error": bool(raise_on_error),
            }
        )
        if type(self).behavior == "raise":
            raise RuntimeError(type(self).error_message)
        return 3


@pytest.fixture
def vector_index(monkeypatch):
    monkeypatch.setattr(settings, "MILVUS_ENABLED", True)
    monkeypatch.setattr(document_indexer_module, "DocumentIndexer", _FakeIndexer)
    _FakeIndexer.calls = []
    _FakeIndexer.behavior = "ok"
    _FakeIndexer.error_message = "Milvus insert failed"
    return _FakeIndexer


def _inbox_by_id(client, headers) -> Dict[str, Dict[str, Any]]:
    resp = client.get(INBOX, params={"page_size": 100}, headers=headers)
    assert resp.status_code == 200, resp.text
    return {item["key"]: item for item in resp.json()["items"]}


def test_existing_candidate_review_updates_inbox_and_index_failure_is_visible(
    client, admin_headers, vector_index
):
    candidate_id = _seed_candidate(
        title="待审核候选",
        content="候选原始内容",
        note="审核备注",
        created_at=T0,
    )

    before = _inbox_by_id(client, admin_headers)[f"candidate:{candidate_id}"]
    assert before["status"] == "pending"
    assert before["note"] == "审核备注"
    assert before["knowledge_doc_id"] is None
    assert before["index_state"] is None

    vector_index.behavior = "raise"
    vector_index.error_message = "Milvus insert failed: api_key=top-secret"
    approve = client.post(
        f"{CANDIDATES}/{candidate_id}/review",
        json={"decision": "approve", "note": "可以沉淀为知识"},
        headers=admin_headers,
    )
    assert approve.status_code == 200, approve.text
    approved_body = approve.json()
    assert approved_body["ok"] is True
    assert approved_body["item"]["status"] == "approved"
    doc_id = approved_body["item"]["knowledge_doc_id"]
    assert doc_id is not None
    assert len(vector_index.calls) == 1
    assert vector_index.calls[0]["doc_id"] == doc_id

    after_failure = _inbox_by_id(client, admin_headers)[f"candidate:{candidate_id}"]
    assert after_failure["status"] == "approved"
    assert after_failure["status_label"] == "已通过"
    assert after_failure["knowledge_doc_id"] == doc_id
    assert after_failure["index_state"] == "failed"
    assert after_failure["index_error"]
    assert "top-secret" not in after_failure["index_error"]
    assert after_failure["doc_type"] == "manual"
    assert after_failure["category"] == "knowledge_candidate"
    assert after_failure["review_note"] == "可以沉淀为知识"
    assert after_failure["reviewed_at"] is not None

    failed_list = client.get(INBOX, headers=admin_headers).json()
    assert failed_list["total"] == 1
    _assert_global_counts(failed_list["counts"], pending=0, approved=1, rejected=0, failed_index=1)

    # 通过既有统一重试路由恢复，收件箱应随之回到 indexed。
    vector_index.behavior = "ok"
    retry = client.post(f"{KNOWLEDGE}/{doc_id}/index/retry", headers=admin_headers)
    assert retry.status_code == 200, retry.text
    retry_body = retry.json()
    assert retry_body["ok"] is True
    assert retry_body["index_state"] == "indexed"
    assert len(vector_index.calls) == 2

    after_retry = client.get(INBOX, headers=admin_headers).json()
    assert after_retry["total"] == 1
    _assert_global_counts(after_retry["counts"], pending=0, approved=1, rejected=0, failed_index=0)
    item = after_retry["items"][0]
    assert item["key"] == f"candidate:{candidate_id}"
    assert item["status"] == "approved"
    assert item["knowledge_doc_id"] == doc_id
    assert item["index_state"] == "indexed"
    assert item["index_error"] is None
    # 重试只改索引，不重复创建文档或改动审核备注。
    assert item["review_note"] == "可以沉淀为知识"
    assert item["doc_type"] == "manual"
    assert item["category"] == "knowledge_candidate"
    assert len(vector_index.calls) == 2


def test_existing_feedback_approve_and_reject_update_inbox(
    client, admin_headers, vector_index
):
    parent = _seed_document(title="人工经验", doc_type="folder", category="manual")
    approve_id = _seed_feedback(
        question="模块温度过高时应如何排查？",
        content="先核对散热风道，再检查风扇转速。",
        status="pending",
        created_at=T0 - timedelta(minutes=2),
    )
    reject_id = _seed_feedback(
        question="个别设备固件版本较旧",
        content="仅一台设备出现，缺少通用性。",
        type_code="other",
        type_label="其他",
        status="pending",
        created_at=T0 - timedelta(minutes=1),
    )

    vector_index.behavior = "raise"
    vector_index.error_message = "vector store unavailable"
    approve = client.post(
        f"{FEEDBACKS}/fb-{approve_id}/approve",
        json={"parent_id": parent, "doc_type": "case", "path_label": "温度排查"},
        headers=admin_headers,
    )
    assert approve.status_code == 200, approve.text
    approve_body = approve.json()
    assert approve_body["ok"] is True
    assert approve_body["index_state"] == "failed"
    assert len(vector_index.calls) == 1
    doc_id = int(approve_body["doc_id"])

    reject = client.post(
        f"{FEEDBACKS}/fb-{reject_id}/reject",
        json={"reason": "个例，不进入知识库"},
        headers=admin_headers,
    )
    assert reject.status_code == 200, reject.text
    assert reject.json() == {"ok": True, "id": f"fb-{reject_id}"}

    inbox = client.get(INBOX, headers=admin_headers).json()
    assert inbox["total"] == 2
    assert len(vector_index.calls) == 1  # 驳回不能触发索引
    _assert_global_counts(inbox["counts"], pending=0, approved=1, rejected=1, failed_index=1)
    by_key = {item["key"]: item for item in inbox["items"]}

    approved = by_key[f"feedback:{approve_id}"]
    assert approved["status"] == "approved"
    assert approved["status_label"] == "已通过"
    assert approved["title"] == "模块温度过高时应如何排查？"
    assert approved["source_type"] == "answer"
    assert approved["content"] == "先核对散热风道，再检查风扇转速。"
    assert approved["knowledge_doc_id"] == doc_id
    assert approved["index_state"] == "failed"
    assert approved["index_error"] == "RuntimeError: vector store unavailable"
    assert approved["doc_type"] == "case"
    assert approved["category"] == "feedback"
    assert approved["note"] is None
    assert approved["review_note"] is None
    assert approved["reviewed_at"] is not None
    assert approved["created_at"].startswith("2026-01-10T11:58:00")

    rejected = by_key[f"feedback:{reject_id}"]
    assert rejected["status"] == "rejected"
    assert rejected["status_label"] == "已驳回"
    assert rejected["review_note"] == "个例，不进入知识库"
    assert rejected["knowledge_doc_id"] is None
    assert rejected["index_state"] is None
    assert rejected["doc_type"] is None
    assert rejected["category"] is None
    assert rejected["reviewed_at"] is not None


def test_legacy_feedback_without_type_label_and_null_created_at_stays_serializable(
    client, admin_headers
):
    feedback_id = _seed_feedback(
        question="旧数据缺少反馈分类标签",
        content="旧反馈正文",
        type_code="removed_type",
        type_label=None,
        status="pending",
        created_at=None,
        username=None,
    )
    candidate_id = _seed_candidate(
        title="旧候选缺少时间",
        content="旧候选正文",
        question=None,
        note=None,
        status="pending",
        created_at=T0,
        username="admin",
    )
    # 反馈 created_at 可空，但 ORM 插入会补默认值；直接 UPDATE 才能模拟历史 NULL。
    with _session() as db:
        db.query(AnswerFeedback).filter(AnswerFeedback.id == feedback_id).update(
            {AnswerFeedback.created_at: None}, synchronize_session=False
        )
        db.commit()
    resp = client.get(INBOX, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    # 反馈 created_at 为 NULL 应排在真实时间之后，不应导致排序/序列化异常。
    assert [item["key"] for item in body["items"]] == [
        f"candidate:{candidate_id}",
        f"feedback:{feedback_id}",
    ]
    by_key = {item["key"]: item for item in body["items"]}
    feedback = by_key[f"feedback:{feedback_id}"]
    assert feedback["title"] == "旧数据缺少反馈分类标签"
    assert feedback["status_label"] == "待审核"
    assert feedback["created_at"] is None
    assert feedback["reviewed_at"] is None
    assert feedback["submitter_name"] is None
    candidate = by_key[f"candidate:{candidate_id}"]
    assert candidate["created_at"].startswith("2026-01-10T12:00:00")
    assert candidate["reviewed_at"] is None
    assert candidate["submitter_name"] == "admin"
    assert candidate["question"] is None
    assert candidate["note"] is None
