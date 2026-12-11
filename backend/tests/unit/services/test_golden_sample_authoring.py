"""黄金集录入辅助测试 —— 槽位归一化 / 校验 / 预填 / 批量导入。

这一层是「出题人只做最少操作」的支撑：预填负责把一句自然语言变成草稿，
校验负责在落库前挡住会毁掉标尺的样本，导入负责把散落的表格并进黄金集。
三者共用一个规则源（golden_sample_authoring），所以测试也放在一起。
"""

import json

import pytest

from app.models import GoldenSample, KnowledgeDocument, KnowledgeSection, User
from app.services.quality.golden_sample_authoring import (
    import_file,
    import_template,
    normalize_slots,
    slot_vocabulary,
    validate_payload,
)

BASE = "/api/v1/quality/golden-samples"


# ---------------------------------------------------------------------------
# 槽位口径
# ---------------------------------------------------------------------------


def test_normalize_slots_maps_legacy_keys():
    """旧键 time_beijing / has_attachment 自动归一化，且给出提示。"""
    slots, warnings = normalize_slots(
        {"city": "深圳", "time_beijing": "2026-08-02 14:22", "has_attachment": 1}
    )
    assert slots == {"city": "深圳", "time": "2026-08-02 14:22", "attachment": True}
    assert len(warnings) == 2
    assert any("time_beijing" in w for w in warnings)


def test_normalize_slots_drops_deprecated_and_unknown():
    """log_id 属轨迹内部字段、foo 属未知键，都不该进样本。"""
    slots, warnings = normalize_slots({"city": "北京", "log_id": 7, "foo": "bar"})
    assert slots == {"city": "北京"}
    assert any("log_id" in w for w in warnings)
    assert any("foo" in w for w in warnings)


def test_normalize_slots_ignores_blank_values():
    slots, _ = normalize_slots({"city": "  ", "device": "L10", "phenomenon": None})
    assert slots == {"device": "L10"}


def test_slot_vocabulary_matches_runtime_keys():
    """词表必须与 slot_gate 的五键一致，否则前端填了也不生效。"""
    vocab = slot_vocabulary()
    assert vocab["keys"] == ["city", "device", "phenomenon", "time", "attachment"]
    assert vocab["labels"]["city"] == "城市"
    assert "深圳" in vocab["cities"]
    assert "黑屏" in vocab["phenomenons"]


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def _doc_with_section(db_session, title="显示异常", section="显示异常排查"):
    doc = KnowledgeDocument(title=title, content="正文", category="黑屏")
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    db_session.add(
        KnowledgeSection(
            doc_id=doc.id, section_key="display", title=section,
            position=1, start_line=1, end_line=10,
        )
    )
    db_session.commit()
    return doc


def test_validate_blocks_answered_without_answer(db_session):
    """answered 却没有标准答案 —— 这是最关键的一条，必须阻断。"""
    report = validate_payload(
        db_session,
        payload={"question": "L10 黑屏怎么办", "expected_conclusion": "answered"},
    )
    assert report["ok"] is False
    codes = {i["code"] for i in report["issues"] if i["level"] == "blocking"}
    assert "ANSWER_REQUIRED" in codes


def test_validate_blocks_partially_answered_without_answer(db_session):
    """答不全同样必须有标准答案 —— 没有参考答案就无从说「缺了哪一块」。

    这与 answered 共用一条规则（`ANSWER_REQUIRING_CONCLUSIONS`），因为判定
    完整度的唯一依据就是标准答案本身；允许它留空等于把「答不全」变成不可复核
    的主观标签。
    """
    report = validate_payload(
        db_session,
        payload={"question": "L10 黑屏怎么办", "expected_conclusion": "partially_answered"},
    )
    assert report["ok"] is False
    assert "ANSWER_REQUIRED" in {i["code"] for i in report["issues"] if i["level"] == "blocking"}


def test_validate_allows_refused_without_answer(db_session):
    """负样本（refused）本来就没有答案，不该被 ANSWER_REQUIRED 挡住。"""
    report = validate_payload(
        db_session,
        payload={"question": "L10 支持卫星通话吗", "expected_conclusion": "refused"},
    )
    assert "ANSWER_REQUIRED" not in {i["code"] for i in report["issues"]}
    assert report["ok"] is True


def test_validate_blocks_unknown_doc(db_session):
    report = validate_payload(
        db_session,
        payload={
            "question": "Q", "expected_answer": "A",
            "kb_expected": [{"doc_id": 9999, "section": "任意"}],
        },
    )
    assert "DOC_NOT_FOUND" in {i["code"] for i in report["issues"]}


def test_validate_blocks_missing_section_and_offers_candidates(db_session):
    """章节写错要挡住，并回带该文档真实存在的章节，省得用户返回知识库翻。"""
    doc = _doc_with_section(db_session)
    report = validate_payload(
        db_session,
        payload={
            "question": "Q", "expected_answer": "A",
            "kb_expected": [{"doc_id": doc.id, "section": "不存在的章节"}],
        },
    )
    issue = next(i for i in report["issues"] if i["code"] == "SECTION_NOT_FOUND")
    assert issue["level"] == "blocking"
    assert any(c["title"] == "显示异常排查" for c in issue["available"])


def test_validate_accepts_matching_section(db_session):
    doc = _doc_with_section(db_session)
    report = validate_payload(
        db_session,
        payload={
            "question": "L10 黑屏怎么办", "expected_answer": "换排线",
            "slots": {"city": "深圳", "device": "L10", "phenomenon": "黑屏",
                      "time": "2026-08-02 14:22", "attachment": True},
            "kb_expected": [{"doc_id": doc.id, "section": "显示异常排查"}],
        },
    )
    assert report["ok"] is True, report["issues"]
    assert report["blocking_count"] == 0


def test_validate_warns_when_phenomenon_not_in_vocab(db_session):
    """词表外说法只提示、不阻断 —— 以前的 blocking 会挡住「E102 报错」这类真实说法。"""
    report = validate_payload(
        db_session,
        payload={
            "question": "Q", "expected_answer": "A",
            "slots": {"phenomenon": "机器性格暴躁"},
        },
    )
    issue = next(i for i in report["issues"] if i["code"] == "PHENOMENON_NOT_IN_VOCAB")
    assert issue["level"] == "warning"
    assert report["ok"] is True


def test_validate_phenomenon_warning_offers_alternatives(db_session):
    """词表外说法要给出可点的近似词，否则人只能自己猜该改成什么。"""
    report = validate_payload(
        db_session,
        payload={"question": "Q", "expected_answer": "A", "slots": {"phenomenon": "全黑无画面"}},
    )
    issue = next(i for i in report["issues"] if i["code"] == "PHENOMENON_NOT_IN_VOCAB")
    assert "黑屏" in issue["suggested"]


def test_validate_accepts_generic_failure_word(db_session):
    """「E102 报错」这类真实工单说法应算作合格的现象描述，不进警告。"""
    report = validate_payload(
        db_session,
        payload={"question": "Q", "expected_answer": "A", "slots": {"phenomenon": "E102 报错"}},
    )
    assert "PHENOMENON_NOT_IN_VOCAB" not in {i["code"] for i in report["issues"]}


def test_validate_missing_slots_is_warning(db_session):
    """缺槽位只是 warning —— 否则出题人会被自己的校验逼着绕道改库。"""
    report = validate_payload(
        db_session,
        payload={"question": "L10 黑屏", "expected_answer": "换排线"},
    )
    assert report["ok"] is True
    codes = {i["code"] for i in report["issues"] if i["level"] == "warning"}
    assert "SLOT_MISSING" in codes


def test_validate_ask_slot_missing_slots_is_expected(db_session):
    report = validate_payload(
        db_session,
        payload={"question": "L10 出问题了", "expected_conclusion": "ask_slot"},
    )
    codes = {i["code"] for i in report["issues"]}
    assert "SLOT_MISSING_EXPECTED" in codes
    assert "SLOT_MISSING" not in codes


def test_validate_blocks_duplicate_question(db_session):
    db_session.add(GoldenSample(question="重复的题", status="approved"))
    db_session.commit()
    report = validate_payload(
        db_session, payload={"question": "重复的题", "expected_answer": "A"},
    )
    assert "DUPLICATE_QUESTION" in {i["code"] for i in report["issues"]}


def test_validate_ignores_superseded_duplicate(db_session):
    """已失效的样本不算重复 —— 否则同一个问题永远无法重新出题。"""
    db_session.add(GoldenSample(question="旧题", status="superseded"))
    db_session.commit()
    report = validate_payload(
        db_session, payload={"question": "旧题", "expected_answer": "A"},
    )
    assert "DUPLICATE_QUESTION" not in {i["code"] for i in report["issues"]}


def test_validate_ignores_self_on_edit(db_session):
    sample = GoldenSample(question="自身题", status="approved")
    db_session.add(sample)
    db_session.commit()
    db_session.refresh(sample)
    report = validate_payload(
        db_session,
        payload={"question": "自身题", "expected_answer": "A"},
        sample_id=sample.id,
    )
    assert "DUPLICATE_QUESTION" not in {i["code"] for i in report["issues"]}


def test_validate_rejects_bad_conclusion(db_session):
    report = validate_payload(db_session, payload={"question": "Q", "expected_conclusion": "猜"})
    assert "CONCLUSION_INVALID" in {i["code"] for i in report["issues"]}


def test_validate_empty_question_blocks(db_session):
    report = validate_payload(db_session, payload={"question": "  "})
    assert "QUESTION_REQUIRED" in {i["code"] for i in report["issues"]}


# ---------------------------------------------------------------------------
# 类别推断（预填的一部分）
# ---------------------------------------------------------------------------


def test_suggest_category_no_candidates_is_negative_sample(db_session):
    """没有候选章节就是负样本 —— 库里 7 条负样本的 kb_expected 都是 []。"""
    from app.services.quality.golden_sample_authoring import _suggest_category

    category, source = _suggest_category(db_session, {})
    assert category == "负样本"
    assert source == "no_candidates"


def test_suggest_category_reuses_existing_sample_category(db_session):
    """同一份文档已被人工归过类，就沿用它 —— 不让一份文档出现两种类别。

    这条替代了原先「取知识文档 category」的做法：生产库 knowledge_documents.category
    全空，取它恒为 None，等于预填没生效。
    """
    from app.services.quality.golden_sample_authoring import _suggest_category

    doc = _doc_with_section(db_session, title="线路")
    db_session.add(GoldenSample(
        question="已有归类", status="approved", category="线路",
        kb_expected=[{"doc_id": doc.id, "section": "显示异常排查"}],
    ))
    db_session.commit()

    category, source = _suggest_category(
        db_session, {"doc_id": doc.id, "doc_type": "faq", "title": "线路"},
    )
    assert category == "线路"
    assert source == "sample_majority"


def test_suggest_category_prefers_doc_own_category(db_session):
    """文档自己的 category 最权威 —— 那是知识库维护者填的，不是样本作者猜的。"""
    from app.services.quality.golden_sample_authoring import _suggest_category

    doc = _doc_with_section(db_session, title="长沙")
    doc.category = "现场问题"
    db_session.commit()

    # 候选 dict 与 KnowledgeService.search 的返回结构一致（含 category）
    category, source = _suggest_category(
        db_session, {"doc_id": doc.id, "doc_type": "faq", "title": "长沙", "category": doc.category},
    )
    assert category == "现场问题"
    assert source == "doc_category"


def test_suggest_category_normalizes_alias_from_doc_category(db_session):
    """文档里写成「苏标协议」也要归一化成词表里的「苏标」。"""
    from app.services.quality.golden_sample_authoring import _suggest_category

    doc = _doc_with_section(db_session, title="某个文档")
    doc.category = "苏标协议"
    db_session.commit()

    category, _ = _suggest_category(
        db_session,
        {"doc_id": doc.id, "doc_type": "faq", "title": "某个文档", "category": doc.category},
    )
    assert category == "苏标"


def test_suggest_category_uses_majority_vote_not_first(db_session):
    """一个文档横跨多域时按多数票，而不是「取第一个」。

    doc 32 实测是 {协议: 3, 录像: 2}；取第一个等于按录入顺序随机决定，
    换个录入顺序预填结果就变。
    """
    from app.services.quality.golden_sample_authoring import _suggest_category

    doc = _doc_with_section(db_session, title="JT1078")
    for i, category in enumerate(["录像", "协议", "协议", "录像", "协议"]):
        db_session.add(GoldenSample(
            question=f"横跨多域 {i}", status="approved", category=category,
            kb_expected=[{"doc_id": doc.id, "section": "显示异常排查"}],
        ))
    db_session.commit()

    category, source = _suggest_category(
        db_session, {"doc_id": doc.id, "doc_type": "faq", "title": "JT1078"},
    )
    assert category == "协议"
    assert source == "sample_majority"


def test_suggest_category_skips_vote_on_tie(db_session):
    """平票不裁决：转由标题或人决定，避免二选一随机。"""
    from app.services.quality.golden_sample_authoring import _suggest_category

    doc = _doc_with_section(db_session, title="录像")  # 标题归一到「录像」
    for i, category in enumerate(["协议", "录像"]):
        db_session.add(GoldenSample(
            question=f"平票 {i}", status="approved", category=category,
            kb_expected=[{"doc_id": doc.id, "section": "显示异常排查"}],
        ))
    db_session.commit()

    category, source = _suggest_category(
        db_session, {"doc_id": doc.id, "doc_type": "faq", "title": "录像"},
    )
    assert category == "录像"
    assert source == "doc_title"  # 平票没给结论，靠标题


def test_suggest_category_falls_back_to_leaf_doc_title(db_session):
    """没人归过类时用叶子文档标题 —— 知识库叶子文档本身就是按业务域命名的。"""
    from app.services.quality.golden_sample_authoring import _suggest_category

    category, source = _suggest_category(
        db_session, {"doc_id": 999, "doc_type": "faq", "title": "TMP"},
    )
    assert category == "TMP"
    assert source == "doc_title"


def test_suggest_category_ignores_folder_title(db_session):
    """folder 是目录名（Mango / FAQ），不是业务域，不能拿来当类别。"""
    from app.services.quality.golden_sample_authoring import _suggest_category

    category, source = _suggest_category(
        db_session, {"doc_id": 1, "doc_type": "folder", "title": "Mango"},
    )
    assert category is None
    assert source == ""


# ---------------------------------------------------------------------------
# 批量导入
# ---------------------------------------------------------------------------

MARKDOWN = """
| question | expected_answer | city | device | phenomenon | expected_conclusion | kb_doc_id | kb_section |
| --- | --- | --- | --- | --- | --- | --- | --- |
| L10 黑屏怎么办 | 更换显示排线 | 深圳 | L10 | 黑屏 | answered | {doc_id} | 显示异常排查 |
| 没有答案的题 |  | 北京 | L10 | 死机 | answered |  |  |
"""


def _actor():
    return {"actor_id": 1, "actor_role": "admin", "actor_name": "tester"}


def test_import_dry_run_reports_per_row(db_session):
    doc = _doc_with_section(db_session)
    result = import_file(
        db_session, content=MARKDOWN.format(doc_id=doc.id).encode(),
        filename="samples.md", **_actor(),
    )
    assert result["format"] == "markdown"
    assert result["total"] == 2
    assert result["valid"] == 1
    assert result["invalid"] == 1
    assert result["committed"] is False
    assert result["created"] == 0
    # 预演不落库
    assert db_session.query(GoldenSample).count() == 0


def test_import_commit_creates_only_valid_rows(db_session):
    doc = _doc_with_section(db_session)
    result = import_file(
        db_session, content=MARKDOWN.format(doc_id=doc.id).encode(),
        filename="samples.md", commit=True, **_actor(),
    )
    assert result["created"] == 1
    assert len(result["sample_ids"]) == 1
    rows = db_session.query(GoldenSample).all()
    assert len(rows) == 1
    assert rows[0].expected_answer == "更换显示排线"
    assert rows[0].kb_expected[0]["section"] == "显示异常排查"


def test_import_csv_column_aliases(db_session):
    doc = _doc_with_section(db_session)
    csv_text = (
        "问题,标准答案,城市,现象,文档ID,章节\n"
        f"L10 黑屏怎么办,换排线,深圳,黑屏,{doc.id},显示异常排查\n"
    )
    result = import_file(
        db_session, content=csv_text.encode(), filename="samples.csv", **_actor(),
    )
    assert result["format"] == "csv"
    assert result["valid"] == 1, result["errors"]
    assert result["rows"][0]["question"] == "L10 黑屏怎么办"


def test_import_jsonl(db_session):
    doc = _doc_with_section(db_session)
    lines = [
        {"question": "L10 黑屏", "expected_answer": "换排线",
         "slots": {"city": "深圳", "phenomenon": "黑屏"},
         "kb_expected": [{"doc_id": doc.id, "section": "显示异常排查"}]},
    ]
    content = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines)
    result = import_file(
        db_session, content=content.encode(), filename="samples.jsonl", **_actor(),
    )
    assert result["format"] == "jsonl"
    assert result["valid"] == 1, result["errors"]


def test_import_detects_duplicates_inside_file(db_session):
    csv_text = (
        "question,expected_answer\n"
        "同一道题,答案A\n"
        "同一道题,答案B\n"
    )
    result = import_file(
        db_session, content=csv_text.encode(), filename="dup.csv", **_actor(),
    )
    assert result["valid"] == 1
    assert result["invalid"] == 1
    assert any("重复" in (e.get("message") or "") for e in result["errors"])


def test_import_rejects_duplicate_of_existing(db_session):
    db_session.add(GoldenSample(question="已存在的题", status="approved"))
    db_session.commit()
    csv_text = "question,expected_answer\n已存在的题,答案\n"
    result = import_file(
        db_session, content=csv_text.encode(), filename="dup.csv", **_actor(),
    )
    assert result["valid"] == 0
    assert any(e.get("code") == "DUPLICATE_QUESTION" or "已存在" in (e.get("message") or "")
               for e in result["errors"])


def test_import_empty_file_is_reported_not_crashed(db_session):
    result = import_file(
        db_session, content=b"", filename="empty.csv", **_actor(),
    )
    assert result["total"] == 0
    assert result["errors"][0]["code"] == "EMPTY_FILE"


def test_import_sniffs_format_by_content(db_session):
    """用户把 .csv 存成 .txt 是常事 —— 按内容判定，不靠文件名。"""
    content = "question,expected_answer\nL10 黑屏,换排线\n"
    result = import_file(
        db_session, content=content.encode(), filename="samples.txt", **_actor(),
    )
    assert result["format"] == "csv"
    assert result["valid"] == 1


def test_import_template_columns_line_up_with_parser():
    """模板列名必须都能被解析器认出来，否则「下载模板再上传」这条路会断。"""
    template = import_template()
    from app.services.quality.golden_sample_authoring import _canon_column

    assert all(_canon_column(col) == col for col in template["columns"])
    assert len(template["markdown"].splitlines()) == 3


# ---------------------------------------------------------------------------
# HTTP 端点
# ---------------------------------------------------------------------------


def _headers_for(username="admin", role="admin"):
    from app.database import session as session_module
    from app.services import AuthService

    db = session_module.create_session()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(username=username, role=role, is_active=True)
            db.add(user)
            db.commit()
            db.refresh(user)
        token = AuthService(db)._create_token(user)
        return {"Authorization": f"Bearer {token}"}
    finally:
        db.close()


def test_vocabulary_endpoint(client):
    resp = client.get(f"{BASE}/vocabulary", headers=_headers_for())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["keys"][0] == "city"
    # 业务域词表随词汇接口一起下发，前端不再写死一套
    assert "线路" in body["categories"]
    assert body["category_descriptions"]["线路"]


def test_vocabulary_categories_match_db_usage():
    """词表必须覆盖库里实际用过的业务域，否则按域筛选会漏掉既有样本。

    口径：词表只收录真实出现过的域，不预先发明没有数据的分类。
    """
    from app.services.knowledge.business_domains import BUSINESS_DOMAINS

    used = {
        "线路", "超速", "客流", "录像", "算法", "协议", "平台对接",
        "设备端", "日志搜索", "通讯", "苏标", "GB28787", "TMP",
        "现场问题", "负样本",
    }
    missing = used - set(BUSINESS_DOMAINS)
    assert not missing, f"词表缺了库里在用的域：{sorted(missing)}"


def test_validate_warns_out_of_vocab_category(db_session):
    """词表外的类别只提示不拦截 —— 挡死会让人绕过界面直接改库。"""
    from app.services.quality.golden_sample_authoring import validate_payload

    result = validate_payload(db_session, payload={
        "question": "这个词表外的问题",
        "expected_answer": "随便答一句",
        "expected_conclusion": "answered",
        "category": "苏标协议",
    })
    codes = {i["code"] for i in result["issues"]}
    assert "CATEGORY_OUT_OF_VOCAB" in codes
    assert result["ok"] is True  # warning 不阻断

    issue = next(i for i in result["issues"] if i["code"] == "CATEGORY_OUT_OF_VOCAB")
    assert "苏标" in issue["suggested"]


def test_validate_accepts_vocab_category(db_session):
    from app.services.quality.golden_sample_authoring import validate_payload

    result = validate_payload(db_session, payload={
        "question": "词表内的问题",
        "expected_answer": "随便答一句",
        "expected_conclusion": "answered",
        "category": "线路",
    })
    assert "CATEGORY_OUT_OF_VOCAB" not in {i["code"] for i in result["issues"]}


def test_validate_warns_empty_category(db_session):
    from app.services.quality.golden_sample_authoring import validate_payload

    result = validate_payload(db_session, payload={
        "question": "没填类别的问题",
        "expected_answer": "随便答一句",
        "expected_conclusion": "answered",
    })
    assert "CATEGORY_EMPTY" in {i["code"] for i in result["issues"]}
    assert result["ok"] is True


def test_validate_endpoint(client):
    resp = client.post(
        f"{BASE}/validate",
        json={"question": "L10 黑屏", "expected_conclusion": "answered"},
        headers=_headers_for(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is False
    assert "ANSWER_REQUIRED" in {i["code"] for i in body["issues"]}


def test_validate_endpoint_rejects_bad_sample_id(client):
    resp = client.post(
        f"{BASE}/validate", json={"question": "Q", "sample_id": "abc"},
        headers=_headers_for(),
    )
    assert resp.status_code == 400


def test_prefill_endpoint_returns_slots(client):
    resp = client.post(
        f"{BASE}/prefill",
        json={"question": "L10 在 2026-08-02 14:22 深圳黑屏"},
        headers=_headers_for(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["slots"]["city"] == "深圳"
    assert body["slots"]["device"] == "L10"
    assert body["labels"]["city"] == "城市"


def test_prefill_endpoint_requires_question(client):
    resp = client.post(f"{BASE}/prefill", json={"question": "  "}, headers=_headers_for())
    assert resp.status_code == 400


def test_template_endpoint(client):
    resp = client.get(f"{BASE}/template", headers=_headers_for())
    assert resp.status_code == 200, resp.text
    assert "question" in resp.json()["columns"]


def test_import_endpoint_dry_run(client):
    headers = _headers_for()
    csv_text = "question,expected_answer\nL10 黑屏,换排线\n"
    resp = client.post(
        f"{BASE}/import",
        files={"file": ("samples.csv", csv_text.encode(), "text/csv")},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["committed"] is False
    assert body["valid"] >= 1


def test_import_endpoint_requires_file(client):
    resp = client.post(f"{BASE}/import", headers=_headers_for())
    assert resp.status_code == 422


def test_import_endpoint_rejects_empty_file(client):
    resp = client.post(
        f"{BASE}/import",
        files={"file": ("empty.csv", b"", "text/csv")},
        headers=_headers_for(),
    )
    assert resp.status_code == 400


def test_routes_before_sample_id_do_not_collide(client):
    """`/vocabulary` `/template` 若声明在 `/{sample_id}` 之后会被当成 id 解析。"""
    headers = _headers_for()
    for path in ("vocabulary", "template"):
        assert client.get(f"{BASE}/{path}", headers=headers).status_code == 200
