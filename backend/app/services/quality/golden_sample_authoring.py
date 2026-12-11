"""黄金集录入辅助 — 预填（prefill）与校验（validate）。

为什么单独一层：出题的目标是「人只做最少操作」，预填与校验都属于录入辅助，
不属于审核状态机；混进 golden_sample_service 会让那个文件既管流转又管词表。

槽位口径：一律以 slot_gate.extract_slots 的五键为准 —— city / device /
phenomenon / time / attachment。历史上 golden_samples.slots 里写过
time_beijing / has_attachment，但运行时（time_gate / log_context）读的是
time / attachment，两套并存会让「填了却不生效」。故本模块遇到旧键会归一化并提示。

两件事本模块**不做**，避免变成刷测试的规则堆：
  - 不猜期望章节：候选只按现有检索能力排序，最终选哪节由人勾；
  - 不替代人写答案：expected_answer 只能由出题人填，系统只校验「有没有填」。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models import (
    GoldenSample,
    KnowledgeDiagnosisProfile,
    KnowledgeDocument,
    KnowledgeSection,
)
from app.services.chat.slot_gate import (
    DEFAULT_CITIES,
    PHENOMENON_KEYWORDS,
    SLOT_LABELS,
    extract_slots,
)
from app.services.knowledge.business_domains import (
    BUSINESS_DOMAINS,
    DOMAIN_DESCRIPTIONS,
    domain_suggestions,
    majority_domain,
    normalize_domain,
)

logger = get_logger(__name__)

# 运行时真正消费的槽位键；顺序即前端展示顺序
SLOT_KEYS = ("city", "device", "phenomenon", "time", "attachment")
# 历史键名 → 现行键名（仅用于兼容旧数据与旧前端）
LEGACY_SLOT_KEYS = {"time_beijing": "time", "has_attachment": "attachment"}
# 不应出现在新样本里的键：log_expected 已废弃，log_id 属轨迹内部字段
DEPRECATED_SLOT_KEYS = ("log_id",)

VALID_CONCLUSIONS = (
    "answered", "refused", "ask_slot", "time_mismatch", "no_kb_entry",
    "partially_answered",
)

# 这几类都要求题面自带标准答案：判「对没对」与判「差了哪一块」都离不开它。
# partially_answered 尤其需要——没有参考答案就没法说「缺的是哪一部分」。
ANSWER_REQUIRING_CONCLUSIONS = ("answered", "partially_answered")


def normalize_slots(raw: Optional[Any]) -> Tuple[Dict[str, Any], List[str]]:
    """把任意来源的槽位归一化成五键口径。

    返回 (归一化后的槽位, 提示列表)。没有副作用的纯函数，便于单测。
    """
    warnings: List[str] = []
    if not isinstance(raw, dict):
        return {}, ([f"slots 不是对象（收到 {type(raw).__name__}），已忽略"] if raw else [])

    slots: Dict[str, Any] = {}
    for key, value in raw.items():
        name = str(key)
        if name in LEGACY_SLOT_KEYS:
            new_name = LEGACY_SLOT_KEYS[name]
            warnings.append(f"槽位键 `{name}` 已更名为 `{new_name}`，运行时只读新键，已自动归一化")
            name = new_name
        if name in DEPRECATED_SLOT_KEYS:
            warnings.append(f"槽位键 `{name}` 已废弃，不再写入样本")
            continue
        if name not in SLOT_KEYS:
            warnings.append(f"未知槽位键 `{name}`，不会被任何检索环节消费")
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        slots[name] = value.strip() if isinstance(value, str) else value

    if "attachment" in slots:
        slots["attachment"] = bool(slots["attachment"])
    return slots, warnings


def _doc_sections(db: Session, doc_id: int) -> List[KnowledgeSection]:
    return (
        db.query(KnowledgeSection)
        .filter(KnowledgeSection.doc_id == doc_id)
        .order_by(KnowledgeSection.position.asc())
        .all()
    )


def _match_section(sections: List[KnowledgeSection], wanted: str) -> Optional[KnowledgeSection]:
    """先按 section_key 精确匹配，再按 title 精确，最后按 title 包含。

    章节标题在知识库里是给人看的，section_key 才是稳定标识；但出题人手上
    往往只有标题，所以两条路都要能对上。
    """
    needle = (wanted or "").strip()
    if not needle:
        return None
    for sec in sections:
        if sec.section_key == needle:
            return sec
    for sec in sections:
        if (sec.title or "").strip() == needle:
            return sec
    for sec in sections:
        if needle and needle in (sec.title or ""):
            return sec
    return None


def _profile_hints(db: Session, doc_id: int) -> Dict[str, Any]:
    """该文档有没有诊断剧本 —— 决定「日志侧期望」能否自动带出。"""
    profile = (
        db.query(KnowledgeDiagnosisProfile)
        .filter(KnowledgeDiagnosisProfile.doc_id == doc_id)
        .first()
    )
    if profile is None:
        return {"has_profile": False, "log_keywords": [], "log_patterns": [], "negative_patterns": []}
    return {
        "has_profile": True,
        "status": profile.status,
        "log_keywords": list(profile.log_keywords or []),
        "log_patterns": list(profile.log_patterns or []),
        "negative_patterns": list(profile.negative_patterns or []),
    }


def prefill(
    db: Session,
    *,
    question: str,
    expected_answer: Optional[str] = None,
    has_attachment: bool = False,
    now: Optional[datetime] = None,
    limit: int = 5,
) -> Dict[str, Any]:
    """由一句自然语言问题预填出一条样本草稿。

    只做「能确定的事」：槽位靠规则抽取、候选章节靠现有检索、类别靠命中文档。
    任何一步失败都降级为提示，不抛异常 —— 出题页不该因为检索服务抖动而不可用。
    """
    question = (question or "").strip()
    warnings: List[str] = []

    extraction = extract_slots(question, has_attachment=has_attachment, now=now)
    slots = dict(extraction.slots)
    missing = list(extraction.missing)

    candidates: List[Dict[str, Any]] = []
    if question:
        try:
            from app.services.knowledge.knowledge_service import KnowledgeService

            result = KnowledgeService(db).search(
                question, page=1, page_size=max(limit, 1),
                sections=True, include_drafts=True,
            )
            for item in result.get("items") or []:
                doc_id = item.get("id")
                section_title = item.get("section") or ""
                hints = _profile_hints(db, int(doc_id)) if doc_id else {"has_profile": False}
                candidates.append({
                    "doc_id": doc_id,
                    "title": item.get("title"),
                    "section": section_title,
                    "category": item.get("category"),
                    "doc_type": item.get("doc_type"),
                    "score": item.get("relevance_score"),
                    "snippet": (item.get("snippet") or "")[:800],
                    **hints,
                })
        except Exception:  # noqa: BLE001 - 预填失败不能阻断出题
            logger.warning("[golden-prefill] 候选章节检索失败", exc_info=True)
            warnings.append("候选章节检索失败，请手动指定文档与章节")

    if not candidates:
        warnings.append("未检索到候选章节：可能是知识库暂无相关条目，或该题应作为负样本")

    top = candidates[0] if candidates else {}
    category, category_source = _suggest_category(db, top)
    derived: Dict[str, Any] = {
        "category": category,
        "category_source": category_source,
        "device_model": slots.get("device"),
        "expected_conclusion": _suggest_conclusion(
            slots=slots, expected_answer=expected_answer, has_candidates=bool(candidates),
        ),
    }

    if slots.get("phenomenon"):
        matched = [
            word for word in PHENOMENON_KEYWORDS
            if word and word in str(slots["phenomenon"])
        ]
        if not matched:
            warnings.append(
                "现象描述未命中现象词表，提交前请改用词表内的说法（否则该题无法按现象归组）"
            )

    return {
        "slots": slots,
        "missing": missing,
        "complete": not missing,
        "labels": {key: SLOT_LABELS.get(key, key) for key in SLOT_KEYS},
        "candidates": candidates,
        "derived": derived,
        "warnings": warnings,
    }


def _suggest_category(
    db: Session, top: Dict[str, Any],
) -> Tuple[Optional[str], str]:
    """推断样本类别（业务域），返回 (类别, 依据)。

    类别必须是受控词表（`app.services.knowledge.business_domains`）里的值 ——
    自由填字会让同一件事出现「苏标」「苏标协议」「JT1078」三种写法，既无法按域
    筛选，也无法据域统计覆盖率。

    依据按可靠性排序，取到即返回：
      1. 无候选章节 → 「负样本」：库里 7 条负样本的 kb_expected 都是 []，
         这是既有口径，可直接沿用；
      2. 该文档的 category（由回填脚本或人工维护）—— 优先用文档自己的归类；
      3. 引用该文档的样本多数票 —— 文档标题不含域名时（如「长沙」）靠这个；
      4. 命中文档标题归一化后的域（「线路」「超速规则」→ 线路 / 超速）；
         folder 不参与（Mango / FAQ 是目录名，不是业务域）；
      5. 都没有 → 留空，交给人填 —— 不猜。
    """
    if not top:
        return "负样本", "no_candidates"

    doc_id = top.get("doc_id")
    if not doc_id:
        return None, ""

    # 2) 文档自身的类别（知识库维护者填的，最权威）
    doc_domain = normalize_domain(top.get("category"))
    if doc_domain:
        return doc_domain, "doc_category"

    rows = (
        db.query(GoldenSample.category, GoldenSample.kb_expected)
        .filter(GoldenSample.category.isnot(None))
        .filter(GoldenSample.category != "")
        .all()
    )
    refs_of_doc = [
        category for category, refs in rows
        if any(isinstance(ref, dict) and ref.get("doc_id") == doc_id for ref in (refs or []))
    ]

    # 3) 同文档样本的多数票（平票/未过半不裁决，交给标题或人）
    voted = majority_domain(refs_of_doc)
    if voted:
        return voted, "sample_majority"

    # 4) 叶子文档标题归一化
    if top.get("doc_type") not in ("folder", "case"):
        title_domain = normalize_domain(top.get("title") or "")
        if title_domain:
            return title_domain, "doc_title"

    return None, ""


def _suggest_conclusion(
    *, slots: Dict[str, Any], expected_answer: Optional[str], has_candidates: bool,
) -> str:
    """给一个可被推翻的默认结论 —— 只是省一次点击，不是判定。"""
    if not has_candidates:
        return "refused"
    if any(not slots.get(key) for key in SLOT_KEYS):
        return "ask_slot"
    return "answered"


def _closest_phenomenons(text: str, limit: int = 3) -> List[str]:
    """给词表外说法推荐最接近的词表项，让人一键改成可归组的说法。

    只用字符重合度排序，不引第三方相似度库：目的是「给出可点的替代」而不是
    语义等价判断，重合度高到能被认出来就够。
    """
    needle = set(text or "")
    if not needle:
        return []
    scored = []
    for word in PHENOMENON_KEYWORDS:
        if not word:
            continue
        overlap = len(needle & set(word))
        if overlap:
            scored.append((overlap / max(len(word), 1), word))
    scored.sort(reverse=True)
    return [word for _, word in scored[:limit]]


def validate_payload(
    db: Session,
    *,
    payload: Dict[str, Any],
    sample_id: Optional[int] = None,
) -> Dict[str, Any]:
    """出题前的阻断式校验：返回 ok + 逐条问题（blocking / warning）。

    分两级的原因：真正会毁掉标尺的（没答案、章节不存在、重复题）必须拦住；
    只影响展示与统计的（现象词表、槽位缺项）只提示，否则出题人会被自己的
    校验挡住而绕过去手工改库。
    """
    issues: List[Dict[str, Any]] = []

    def add(level: str, field: str, code: str, message: str, **extra: Any) -> None:
        issues.append({"level": level, "field": field, "code": code, "message": message, **extra})

    question = (payload.get("question") or "").strip()
    if not question:
        add("blocking", "question", "QUESTION_REQUIRED", "问题不能为空")

    conclusion = payload.get("expected_conclusion") or "answered"
    if conclusion not in VALID_CONCLUSIONS:
        add("blocking", "expected_conclusion", "CONCLUSION_INVALID",
            f"期望结论必须是 {VALID_CONCLUSIONS} 之一")

    expected_answer = (payload.get("expected_answer") or "").strip()
    if conclusion in ANSWER_REQUIRING_CONCLUSIONS and not expected_answer:
        add("blocking", "expected_answer", "ANSWER_REQUIRED",
            "期望结论为 answered/partially_answered 时必须填写标准答案："
            "没有答案的题无法判定回答对错，也无法看出「差在哪一部分」")

    slots, slot_warnings = normalize_slots(payload.get("slots"))
    for message in slot_warnings:
        add("warning", "slots", "SLOT_KEY_LEGACY", message)

    phenomenon = str(slots.get("phenomenon") or "")
    if phenomenon and not any(word and word in phenomenon for word in PHENOMENON_KEYWORDS):
        add("warning", "slots.phenomenon", "PHENOMENON_NOT_IN_VOCAB",
            "现象描述未命中现象词表：仍可提交，但该题不会按现象归组，"
            "按现象筛选的回归集看不到它。词表外的真实说法（如「E102 报错」）"
            "建议先用 allow-create 直接写入，再考虑扩充词表",
            suggested=_closest_phenomenons(phenomenon))

    missing = [key for key in SLOT_KEYS if not slots.get(key)]
    if missing:
        missing_labels = "、".join(SLOT_LABELS.get(key, key) for key in missing)
        if conclusion == "ask_slot":
            add("warning", "slots", "SLOT_MISSING_EXPECTED",
                f"缺 {missing_labels}；期望结论为 ask_slot 时属正常设计")
        else:
            add("warning", "slots", "SLOT_MISSING",
                f"缺 {missing_labels}；结论不是 ask_slot，回归时该题可能因缺项被判成追问")

    category = (payload.get("category") or "").strip()
    if not category:
        add("warning", "category", "CATEGORY_EMPTY",
            "未填业务域：该题仍可提交，但按域筛选与按域统计覆盖率时看不到它。"
            f"可选值：{'、'.join(BUSINESS_DOMAINS)}")
    elif category not in BUSINESS_DOMAINS:
        # 认得出别名（「苏标协议」→ 苏标）就只建议改写法；认不出才是真·词表外。
        canonical = normalize_domain(category)
        if canonical:
            message = (
                f"业务域「{category}」不是词表里的规范写法，建议改成「{canonical}」——"
                "同一件事多种写法会让按域筛选漏题"
            )
        else:
            message = (
                f"业务域「{category}」不在受控词表内：同一件事容易被写成多种说法，"
                "导致按域筛选漏题。建议换成词表里的值"
            )
        add("warning", "category", "CATEGORY_OUT_OF_VOCAB", message,
            suggested=domain_suggestions(category))

    for index, ref in enumerate(payload.get("kb_expected") or []):
        if not isinstance(ref, dict):
            add("blocking", "kb_expected", "KB_EXPECTED_TYPE",
                f"第 {index + 1} 条期望章节不是对象")
            continue
        raw_doc_id = ref.get("doc_id")
        try:
            doc_id = int(raw_doc_id)
        except (TypeError, ValueError):
            add("blocking", "kb_expected", "DOC_ID_INVALID",
                f"第 {index + 1} 条期望章节的 doc_id 非法：{raw_doc_id!r}")
            continue
        doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.id == doc_id).first()
        if doc is None:
            add("blocking", "kb_expected", "DOC_NOT_FOUND",
                f"知识文档 {doc_id} 不存在", doc_id=doc_id)
            continue
        wanted = str(ref.get("section") or "").strip()
        if not wanted:
            add("warning", "kb_expected", "SECTION_EMPTY",
                f"文档 {doc_id}「{doc.title}」只指定了文档、未指定章节", doc_id=doc_id)
            continue
        sections = _doc_sections(db, doc_id)
        if not sections:
            add("warning", "kb_expected", "SECTION_NOT_INDEXED",
                f"文档 {doc_id}「{doc.title}」尚未分节，章节校验无法进行", doc_id=doc_id)
            continue
        if _match_section(sections, wanted) is None:
            add("blocking", "kb_expected", "SECTION_NOT_FOUND",
                f"文档 {doc_id}「{doc.title}」下没有章节「{wanted}」",
                doc_id=doc_id,
                available=[{"section_key": s.section_key, "title": s.title} for s in sections[:20]])

    if question:
        query = db.query(GoldenSample).filter(
            GoldenSample.question == question,
            GoldenSample.status != "superseded",
        )
        if sample_id is not None:
            query = query.filter(GoldenSample.id != sample_id)
        duplicate = query.first()
        if duplicate is not None:
            add("blocking", "question", "DUPLICATE_QUESTION",
                f"已存在同题样本 #{duplicate.id}（状态 {duplicate.status}）",
                duplicate_sample_id=duplicate.id)

    return {
        "ok": not any(issue["level"] == "blocking" for issue in issues),
        "issues": issues,
        "blocking_count": sum(1 for i in issues if i["level"] == "blocking"),
        "warning_count": sum(1 for i in issues if i["level"] == "warning"),
    }


def slot_vocabulary() -> Dict[str, Any]:
    """槽位与业务域口径字典 —— 前端下拉/提示与文档共用一份，避免三套定义。

    `categories` 是受控业务域词表（15 个域）；`category_descriptions` 说明每个域
    收什么题（只给词名出题人分不清「协议」和「苏标」）；两者都由
    `business_domains` 派生，前端不再写死。
    """
    return {
        "keys": list(SLOT_KEYS),
        "labels": {key: SLOT_LABELS.get(key, key) for key in SLOT_KEYS},
        "cities": list(DEFAULT_CITIES),
        "phenomenons": list(PHENOMENON_KEYWORDS),
        "legacy_keys": dict(LEGACY_SLOT_KEYS),
        "categories": list(BUSINESS_DOMAINS),
        "category_descriptions": dict(DOMAIN_DESCRIPTIONS),
    }


# ---------------------------------------------------------------------------
# 批量导入
# ---------------------------------------------------------------------------

# 导入文件的列名 → 样本字段。一张表就够（CSV / JSONL / Markdown 管道表共用）：
#   question, expected_answer 两列是正文；city/device/phenomenon/time/attachment
#   是五个槽位；kb_doc_id + kb_section 组成一条期望章节；其余为可选标注信息。
_COLUMN_ALIASES = {
    "问题": "question",
    "标准答案": "expected_answer",
    "答案": "expected_answer",
    "类别": "category",
    "设备型号": "device_model",
    "城市": "city",
    "设备": "device",
    "现象": "phenomenon",
    "时间": "time",
    "附件": "attachment",
    "期望结论": "expected_conclusion",
    "文档ID": "kb_doc_id",
    "章节": "kb_section",
    "备注": "note",
}
_TEXT_FIELDS = ("question", "expected_answer", "category", "device_model", "note")
_SLOT_FIELDS = ("city", "device", "phenomenon", "time")
_TEMPLATE_COLUMNS = (
    "question", "expected_answer", "city", "device", "phenomenon", "time",
    "attachment", "expected_conclusion", "category", "device_model",
    "kb_doc_id", "kb_section", "note",
)

_TRUE_WORDS = {"1", "true", "yes", "y", "是", "有", "✓"}
_FALSE_WORDS = {"0", "false", "no", "n", "否", "无", ""}


def _canon_column(name: str) -> str:
    key = (name or "").strip()
    return _COLUMN_ALIASES.get(key, key)


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in _TRUE_WORDS:
        return True
    if text in _FALSE_WORDS:
        return False
    return bool(text)


def _split_markdown_row(line: str) -> List[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    return [cell.strip() for cell in body.split("|")]


def _is_markdown_separator(cells: List[str]) -> bool:
    return bool(cells) and all(set(cell) <= set("-: ") and cell for cell in cells)


def _parse_table(text: str) -> List[Dict[str, Any]]:
    """Markdown 管道表 → 行字典。跳过分隔行（|---|---|）。"""
    rows: List[Dict[str, Any]] = []
    header: Optional[List[str]] = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or not line.startswith("|"):
            continue
        cells = _split_markdown_row(line)
        if _is_markdown_separator(cells):
            continue
        if header is None:
            header = [_canon_column(c) for c in cells]
            continue
        # 行尾被省略的空列补空串，避免 zip 截断
        padded = cells + [""] * max(0, len(header) - len(cells))
        rows.append({key: padded[i] for i, key in enumerate(header) if key})
    return rows


def _parse_csv(text: str) -> List[Dict[str, Any]]:
    import csv
    import io

    buffer = io.StringIO(text)
    reader = csv.DictReader(buffer)
    if reader.fieldnames is None:
        return []
    mapping = {name: _canon_column(name) for name in reader.fieldnames}
    rows: List[Dict[str, Any]] = []
    for raw in reader:
        rows.append({mapping.get(k, k): (v or "") for k, v in raw.items() if k})
    return rows


def _parse_jsonl(text: str) -> List[Dict[str, Any]]:
    import json

    rows: List[Dict[str, Any]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("//"):
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise ValueError("每一行必须是一个 JSON 对象")
        rows.append(item)
    return rows


def parse_import_file(content: bytes, filename: str) -> Tuple[List[Dict[str, Any]], str]:
    """识别并解析导入文件，返回 (行字典列表, 实际使用的格式名)。

    先按扩展名、再按内容嗅探 —— 用户把 .csv 存成 .txt 是常事，靠内容判定
    比靠文件名可靠（与图片格式判定同一条原则）。
    """
    text = content.decode("utf-8-sig", errors="replace")
    lowered = (filename or "").lower()

    if lowered.endswith(".jsonl") or lowered.endswith(".ndjson"):
        return _parse_jsonl(text), "jsonl"
    if lowered.endswith(".csv"):
        return _parse_csv(text), "csv"
    if lowered.endswith(".md") or lowered.endswith(".markdown"):
        return _parse_table(text), "markdown"

    stripped = text.lstrip()
    if stripped.startswith("{"):
        return _parse_jsonl(text), "jsonl"
    if stripped.startswith("|"):
        return _parse_table(text), "markdown"
    return _parse_csv(text), "csv"


def _row_to_payload(row: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """一行表格 → 一条样本 payload。列名先归一化，再拼槽位与期望章节。"""
    canon: Dict[str, Any] = {}
    for key, value in row.items():
        canon[_canon_column(str(key))] = value

    payload: Dict[str, Any] = {}
    for field in _TEXT_FIELDS:
        value = canon.get(field)
        text = str(value).strip() if value is not None else ""
        if text:
            payload[field] = text

    raw_slots = canon.get("slots")
    notes: List[str] = []
    if isinstance(raw_slots, dict):
        slots, slot_notes = normalize_slots(raw_slots)
        notes.extend(slot_notes)
    else:
        slots = {}
        for field in _SLOT_FIELDS:
            value = canon.get(field)
            text = str(value).strip() if value is not None else ""
            if text:
                slots[field] = text
        if "attachment" in canon:
            slots["attachment"] = _parse_bool(canon.get("attachment"))
    if slots:
        payload["slots"] = slots

    conclusion = str(canon.get("expected_conclusion") or "").strip()
    if conclusion:
        payload["expected_conclusion"] = conclusion

    doc_id = str(canon.get("kb_doc_id") or "").strip()
    section = str(canon.get("kb_section") or "").strip()
    if doc_id or section:
        try:
            doc_id_int = int(float(doc_id))
        except (TypeError, ValueError):
            notes.append(f"文档ID 非法：{doc_id!r}")
            doc_id_int = None
        if doc_id_int is not None:
            payload["kb_expected"] = [{"doc_id": doc_id_int, "section": section}]
    return payload, notes


def import_file(
    db: Session,
    *,
    content: bytes,
    filename: str,
    actor_id: Optional[int],
    actor_role: Optional[str],
    actor_name: Optional[str] = None,
    commit: bool = False,
    submit: bool = True,
) -> Dict[str, Any]:
    """批量导入黄金集样本。

    默认 `commit=False`，只返回「能导入哪些、哪些被挡住」的预演结果 —— 导入
    是不可逆的批量写入，先看清单再落库比事后清理便宜得多。

    逐行校验用的是与 `/validate` 完全相同的那一份规则，导入不会成为绕过校验
    的后门；另外额外挡掉同文件内重复的题。
    """
    from app.services.quality.golden_sample_service import GoldenSampleService

    rows, fmt = parse_import_file(content, filename)
    if not rows:
        return {
            "format": fmt, "total": 0, "valid": 0, "invalid": 0,
            "committed": False, "created": 0, "sample_ids": [],
            "rows": [], "errors": [{"row": 0, "message": "文件中没有可识别的数据行",
                                    "field": None, "code": "EMPTY_FILE"}],
        }

    preview: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    seen_questions: Dict[str, int] = {}
    ready: List[Dict[str, Any]] = []

    for index, row in enumerate(rows, start=1):
        payload, notes = _row_to_payload(row)
        question = (payload.get("question") or "").strip()
        row_errors = list(notes)

        duplicated = seen_questions.get(question) if question else None
        if duplicated is not None:
            row_errors.append(f"与第 {duplicated} 行问题重复")

        report = validate_payload(db, payload=payload)
        blocking = [i for i in report["issues"] if i["level"] == "blocking"]
        warnings = [i["message"] for i in report["issues"] if i["level"] == "warning"]

        messages = row_errors + [i["message"] for i in blocking]
        entry = {
            "row": index,
            "question": question,
            "ok": not messages,
            "errors": messages,
            "warnings": warnings,
        }
        preview.append(entry)
        if messages:
            errors.extend(
                {"row": index, "question": question, "message": msg, "field": None}
                for msg in messages
            )
            continue
        if question:
            seen_questions[question] = index
        ready.append(payload)

    created_ids: List[int] = []
    if commit and ready:
        service = GoldenSampleService(db)
        for payload in ready:
            sample = service.create(
                question=payload.get("question", ""),
                actor_id=actor_id,
                actor_role=actor_role,
                actor_name=actor_name,
                expected_answer=payload.get("expected_answer"),
                slots=payload.get("slots"),
                kb_expected=payload.get("kb_expected"),
                expected_conclusion=payload.get("expected_conclusion") or "answered",
                category=payload.get("category"),
                device_model=payload.get("device_model"),
                note=payload.get("note"),
                submit=submit,
            )
            created_ids.append(sample.id)

    return {
        "format": fmt,
        "total": len(rows),
        "valid": len(ready),
        "invalid": len(rows) - len(ready),
        "committed": bool(commit),
        "created": len(created_ids),
        "sample_ids": created_ids,
        "rows": preview,
        "errors": errors,
    }


def import_template() -> Dict[str, Any]:
    """导入模板：前端「下载模板」按钮与文档共用，避免手写列名对不上。"""
    header = "| " + " | ".join(_TEMPLATE_COLUMNS) + " |"
    divider = "| " + " | ".join("---" for _ in _TEMPLATE_COLUMNS) + " |"
    example = (
        "| L10 在 2026-08-02 14:22 黑屏，GPS 不上报 | 该时段主控复位导致显示中断，"
        "需更换显示排线 | 深圳 | L10 | 黑屏 | 2026-08-02 14:22 | 否 | answered | "
        "黑屏 | L10 | 12 | 显示异常排查 | 示例行，请按需替换 |"
    )
    return {
        "columns": list(_TEMPLATE_COLUMNS),
        "aliases": dict(_COLUMN_ALIASES),
        "markdown": "\n".join([header, divider, example]),
        "notes": [
            "支持 Markdown 管道表、CSV（首行表头）、JSONL（每行一个对象）三种格式",
            "question 与 expected_answer 是必填正文；期望结论为 answered 时必须有标准答案",
            "五个槽位可留空，但缺项会让该题在回归时被判成追问，除非期望结论就是 ask_slot",
            "现象建议使用现象词表内的说法，否则无法按现象归组",
            "kb_doc_id 与 kb_section 同时填写才构成一条「应命中章节」",
        ],
    }
