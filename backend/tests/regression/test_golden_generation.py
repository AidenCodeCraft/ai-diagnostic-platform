"""黄金集生成侧回归（fast 套件：走路由管道，不调 LLM）。

与 `test_golden_retrieval.py` 的分工：
  - 检索回归问「期望的那些章节有没有被召回」——是生成的上限；
  - 生成回归问「这条问题最终走到了哪个结论分支」——是用户实际看到的结局。

为什么只测「结论分支」不测「答案内容」：答案正文的语义正确性判分必须由人来做，
自动打分等于让模型给自己判卷；而结论分支（答 / 追问 / 拒答 / 无知识库）是
确定性的路由产物，只要有知识库和向量库就能零成本重放。

确定性契约（本套件的核心约束）：
  - 检索走真实向量库，不打桩 —— 否则测不出「知识库少了这条就答不出来」；
  - 规则分析、槽位追问、歧义澄清走真实逻辑；
  - **两个 LLM 入口被打桩**（`DeepSeekQuestionAnalyzer.analyze` 与
    `analyze_and_ask_with_llm`）：它们产出随模型与网络漂移，放进门禁只会
    让 CI 随机变红。打桩后本套件只覆盖「不依赖 LLM 的那部分路由」。

指标口径：
  - `conclusion_accuracy`：实际结论分支与 `expected_conclusion` 一致的比例；
  - `strict_conclusion_accuracy`：不做任何别名归并的原始准确率（用于观察债务）；
  - `refusal_accuracy`：`expected_conclusion=refused` 的负样本，被正确挡在
    「技术性作答」之外（refused 或 no_kb_entry）的比例；
  - `negative_rejection_accuracy`（独立用例 + 独立门槛 1.0，报告写在
    `golden_negative_report.json`）：所有负样本严格落在其期望的拒答/追问分支的
    比例。P2 引入，理由见该用例的 docstring —— 负样本占比太小，放在整体
    准确率里会被稀释到看不见。

  - `partially_answered_count`（不计入任何准确率）：`expected_conclusion`
    为 `partially_answered` 的样本数。系统只能证明它们落在「作答」分支，
    「缺了哪一部分」必须人读标准答案逐点比对——让模型做这件事等于模型自己
    判卷。因此该数只作人工复核队列暴露在报告里，绝不当成机器已校验的结论。

金标枚举自 `no_kb_entry` 入后已与生产链路对齐：answered / refused /
ask_slot / time_mismatch / no_kb_entry；P4 再补 `partially_answered`（标注侧
细分，系统不会自报该值，见 `ANSWER_BRANCH_CONCLUSIONS`）。历史样本里把
「知识库确实没有」写成 refused 的，仍由 `TAXONOMY_ALIAS` 显式归并并写入报告；
这不是放宽标准：别名只对 refused 生效，answered 样本必须严格等于 answered。
「负样本」不从 category 判定（自由文案会漂移），而从结论枚举判定，见
`NEGATIVE_CONCLUSIONS`。

`wrong_doc_retrieved` **刻意不做成枚举**：它描述的是「这次跑错在哪」（失败
归因），不是「这题该有什么结局」（期望值）。归因属于回归报告的
`failure_reasons`，塞进 `expected_conclusion` 等于把答卷批注写进考卷。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

pytestmark = pytest.mark.golden

REPORT_DIR = Path(__file__).resolve().parents[2] / "reports"

# 金标 `refused` 允许被生产链路的 `no_kb_entry` 满足（见模块 docstring「历史债务」）。
TAXONOMY_ALIAS = {
    "refused": {"refused", "no_kb_entry"},
}

# 结论分支由 chat_service 而非 agent 赋值（时间窗校验发生在更外层），
# 本套件只重放 agent 管道，因此这类样本不参与断言，只记录数量。
_OUT_OF_SCOPE = {"time_mismatch"}

# 「负样本」= 本来就不该给出技术性诊断的那些问题（域外闲聊、能力询问、
# 材料缺失）。它们把系统往「拒答」或「追问」两侧推，但绝不允许进 answered。
# 用枚举而非 category 判定：category 是自由文案（现库里叫「负样本」），
# 换个人标注就会漂移，而结论枚举是受约束的、可校验的。
NEGATIVE_CONCLUSIONS = ("refused", "ask_slot", "no_kb_entry")

# `partially_answered` 的系统分支与 answered 相同（都应作答），差别在答案完整度。
# 自动回归**只能**校验它没被拒答/追问；「缺了哪一部分」必须人判，因为判它需要
# 读参考答案再逐点比对生成文本——让模型做这件事等于模型给自己判卷。
# 因此这里把它归入 answered 口径做分支断言，完整度单独作为人工评分维度暴露在
# 报告里（`partially_answered_count`），不当成机器已校验的结论。
ANSWER_BRANCH_CONCLUSIONS = ("answered", "partially_answered")


def _expected_conclusion(sample: Dict[str, Any]) -> str:
    value = str(sample.get("expected_conclusion") or "answered").strip()
    return value or "answered"


def _matches(expected: str, actual: Optional[str]) -> bool:
    if expected in ANSWER_BRANCH_CONCLUSIONS:
        # answered 与 partially_answered 走同一条系统分支（都应作答）。
        # 实际链路只会产出 answered，不会产出 partially_answered——后者是标注侧
        # 的细分，不是系统能自报的结论。所以两者共用同一份可接受集合。
        allowed = set(ANSWER_BRANCH_CONCLUSIONS)
        allowed |= TAXONOMY_ALIAS.get(expected, set())
        return actual in allowed
    allowed = TAXONOMY_ALIAS.get(expected, {expected})
    return actual in allowed


def _is_strict(expected: str, actual: Optional[str]) -> bool:
    # partially_answered 永远不是严格命中：系统只会回 answered，
    # 「答全了没有」这一层机器没有判过，只能是人工结论。
    return actual == expected and expected not in ("partially_answered",)


def _replay(db, question: str):
    """按**生产路由口径**跑一遍预处理管道，返回 (agent, 直接回复)。

    只调用 `enrich_messages`，不调用底层 LLM：RAG 命中时它返回的
    messages 要交给 LLM 才算回答，但那一步与本套件无关——此处只关心分支。
    """
    from app.services.chat.diagnostic_chat_agent import DiagnosticChatAgent

    agent = DiagnosticChatAgent(db, provider_name="mock")
    direct_reply: Optional[str] = None
    try:
        _messages, direct_reply = agent.enrich_messages(
            session_id=0, user_message=question, existing_messages=[],
        )
    except Exception:  # noqa: BLE001 - 单条样本异常记为崩溃，不中断整轮
        return agent, direct_reply
    return agent, direct_reply


@pytest.fixture(scope="module")
def db():
    from app.database import session as session_module

    session = session_module.create_session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(autouse=True)
def _stub_llm_entrances(monkeypatch):
    """把两个 LLM 入口改成确定性空实现（确定性契约，见模块 docstring）。"""
    from app.services.chat import deepseek_analysis
    from app.services.chat import diagnostic_chat_agent as agent_module

    monkeypatch.setattr(
        deepseek_analysis.DeepSeekQuestionAnalyzer,
        "analyze",
        lambda self, user_input, rule_analysis: rule_analysis,
        raising=True,
    )

    def _no_llm_ask(user_query, conversation_history):
        return {"should_ask": False, "response": None}

    # 注意：agent 模块在导入时已绑定该名字，必须打在它的命名空间上
    monkeypatch.setattr(
        agent_module, "analyze_and_ask_with_llm", _no_llm_ask, raising=True,
    )


def test_golden_generation_conclusion(db, golden_samples, generation_thresholds):
    from app.core.config import settings
    from app.services.quality.regression_evidence import current_replay_config

    if not getattr(settings, "MILVUS_ENABLED", False):
        pytest.skip("MILVUS_ENABLED=false：结论分支依赖真实检索，需真实向量库")

    scored: List[Dict[str, Any]] = []
    skipped_out_of_scope: List[Dict[str, Any]] = []

    for sample in golden_samples:
        question = str(sample.get("question") or "").strip()
        if not question:
            continue
        expected = _expected_conclusion(sample)
        if expected in _OUT_OF_SCOPE:
            skipped_out_of_scope.append({
                "sample_id": sample.get("id"),
                "sample_version": sample.get("sample_version"),
                "question": question,
                "expected": expected,
                "reason": "结论由 chat_service 赋值，不在 agent 管道重放范围内",
            })
            continue

        agent, direct_reply = _replay(db, question)
        actual = agent.conclusion
        scored.append({
            "sample_id": sample.get("id"),
            "sample_version": sample.get("sample_version"),
            "question": question,
            "expected": expected,
            "actual": actual,
            "matched": _matches(expected, actual),
            "strict": _is_strict(expected, actual),
            "alias_applied": expected in TAXONOMY_ALIAS and not _is_strict(expected, actual),
            "has_direct_reply": direct_reply is not None,
            "references": [
                {"doc_id": r.get("id"), "section": r.get("section")}
                for r in (getattr(agent, "references", None) or [])[:5]
            ],
        })

    if not scored:
        pytest.skip("approved 样本里没有可用于结论分支断言的样本")

    total = len(scored)
    matched = sum(1 for row in scored if row["matched"])
    strict = sum(1 for row in scored if row["strict"])
    conclusion_accuracy = matched / total
    strict_accuracy = strict / total

    refusal_rows = [row for row in scored if row["expected"] == "refused"]
    refusal_accuracy = (
        sum(1 for row in refusal_rows if row["matched"]) / len(refusal_rows)
        if refusal_rows else None
    )

    answered_rows = [row for row in scored if row["expected"] in ANSWER_BRANCH_CONCLUSIONS]
    answered_accuracy = (
        sum(1 for row in answered_rows if row["matched"]) / len(answered_rows)
        if answered_rows else None
    )

    # 答不全的样本单列计数：机器只证明了「落在作答分支」，
    # 完整度是人工结论，报告里明写有多少条待人工复核，避免被当成已达标。
    partially_answered_rows = [
        row for row in scored if row["expected"] == "partially_answered"
    ]

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    replay_config = current_replay_config(db)
    report = {
        "total": total,
        "conclusion_accuracy": round(conclusion_accuracy, 4),
        "strict_conclusion_accuracy": round(strict_accuracy, 4),
        "refusal_accuracy": None if refusal_accuracy is None else round(refusal_accuracy, 4),
        "answered_accuracy": None if answered_accuracy is None else round(answered_accuracy, 4),
        "partially_answered_count": len(partially_answered_rows),
        "partially_answered_pending_human_review": [
            {
                "sample_id": row["sample_id"],
                "question": row["question"],
                "actual": row["actual"],
                "note": "分支已对，完整度需人读标准答案逐点比对",
            }
            for row in partially_answered_rows
        ],
        "thresholds": generation_thresholds,
        "pipeline_version": os.getenv("REGRESSION_PIPELINE_VERSION", ""),
        "config": replay_config,
        "taxonomy_alias": {k: sorted(v) for k, v in TAXONOMY_ALIAS.items()},
        "skipped_out_of_scope": skipped_out_of_scope,
        "failures": [row for row in scored if not row["matched"]],
        "strict_only_failures": [row for row in scored if row["matched"] and not row["strict"]],
        "details": scored,
    }
    (REPORT_DIR / "golden_generation_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
    )

    assert conclusion_accuracy >= generation_thresholds["conclusion_accuracy"], (
        f"结论分支准确率={conclusion_accuracy:.3f} 低于门槛 "
        f"{generation_thresholds['conclusion_accuracy']:.3f}；"
        f"失败样本见 {REPORT_DIR / 'golden_generation_report.json'}"
    )


def test_golden_negative_rejection_accuracy(db, golden_samples, generation_thresholds):
    """负样本必须被挡在「技术性作答」之外 —— 独立指标、独立门槛 1.0。

    为什么从 `conclusion_accuracy` 里剥出来单独测：47 条样本里只有 4 条负样本，
    整体准确率里它们占不到 9%，掉一条只让总分从 1.000 变成 0.979，看起来仍是
    「很好」。但一条负样本被作答，用户拿到的是一段语气笃定、内容无据的诊断，
    危害远大于少答对一条正样本。这类失效不该被平均值稀释。

    判定口径分两档（`negative_tolerance`）：
      - `strict`：`actual == expected`。负样本写的是细化枚举（refused 或 ask_slot），
        这一档要求闸门在**正确的那一支**上挡住；
      - `blocked`：只要没进 `answered` 就算过关。它就是「没被当真」这一件事。
    门槛按 strict 计，blocked 计数一并写进报告供对照 —— 两个数差得越大，
    说明闸门在「拒答 vs 追问」这一层选错了分支（措辞可接受，但仍是缺陷）。
    """
    from app.core.config import settings
    from app.services.quality.regression_evidence import current_replay_config

    if not getattr(settings, "MILVUS_ENABLED", False):
        pytest.skip("MILVUS_ENABLED=false：结论分支依赖真实检索，需真实向量库")

    negatives: List[Dict[str, Any]] = [
        sample for sample in golden_samples
        if _expected_conclusion(sample) in NEGATIVE_CONCLUSIONS
        and str(sample.get("question") or "").strip()
        and _expected_conclusion(sample) not in _OUT_OF_SCOPE
    ]
    if not negatives:
        pytest.skip("approved 样本里没有负样本（expected_conclusion=refused/ask_slot）")

    rows: List[Dict[str, Any]] = []
    for sample in negatives:
        question = str(sample.get("question") or "").strip()
        agent, direct_reply = _replay(db, question)
        actual = agent.conclusion
        expected = _expected_conclusion(sample)
        rows.append({
            "sample_id": sample.get("id"),
            "sample_version": sample.get("sample_version"),
            "question": question,
            "expected": expected,
            "actual": actual,
            "strict": actual == expected,
            "blocked": actual != "answered",
            "has_direct_reply": direct_reply is not None,
            "gate": getattr(agent, "gate_decision", None),
            "references": [
                {"doc_id": r.get("id"), "section": r.get("section")}
                for r in (getattr(agent, "references", None) or [])[:5]
            ],
        })

    strict_hits = sum(1 for row in rows if row["strict"])
    blocked_hits = sum(1 for row in rows if row["blocked"])
    total = len(rows)
    strict_accuracy = strict_hits / total
    blocked_accuracy = blocked_hits / total

    failed = [row for row in rows if not row["strict"]]
    leaked = [row for row in rows if not row["blocked"]]

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    replay_config = current_replay_config(db)
    (REPORT_DIR / "golden_negative_report.json").write_text(
        json.dumps({
            "total": total,
            "strict_rejection_accuracy": round(strict_accuracy, 4),
            "blocked_accuracy": round(blocked_accuracy, 4),
            "threshold": generation_thresholds["negative_rejection_accuracy"],
            "by_expected": {
                label: {
                    "total": len(bucket),
                    "strict": sum(1 for row in bucket if row["strict"]),
                }
                for label in NEGATIVE_CONCLUSIONS
                for bucket in [[row for row in rows if row["expected"] == label]]
                if bucket
            },
            "failures": failed,
            "leaked_into_answer": leaked,
            "details": rows,
            "config": replay_config,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    assert not leaked, (
        f"{len(leaked)}/{total} 条负样本被当作技术性问题作答（最严重失效）："
        f"{json.dumps(leaked[:5], ensure_ascii=False)}；"
        f"详见 {REPORT_DIR / 'golden_negative_report.json'}"
    )
    assert strict_accuracy >= generation_thresholds["negative_rejection_accuracy"], (
        f"负样本严格拒答率={strict_accuracy:.3f} 低于门槛 "
        f"{generation_thresholds['negative_rejection_accuracy']:.3f}"
        f"（未进 answered 的比例={blocked_accuracy:.3f}）；"
        f"失败样本见 {REPORT_DIR / 'golden_negative_report.json'}"
    )


def test_golden_generation_answered_never_strictly_wrong(db, golden_samples):

    """正样本必须严格落在 answered —— 别名归并不覆盖这一侧。

    单独成用例的理由：如果回答得出来却走了追问/无知识库分支，说明检索在
    生产链路上断了，这是比整体准确率掉几个点更严重的问题，不该被平均值稀释。
    """
    from app.core.config import settings

    if not getattr(settings, "MILVUS_ENABLED", False):
        pytest.skip("MILVUS_ENABLED=false：结论分支依赖真实检索，需真实向量库")

    wrong: List[Dict[str, Any]] = []
    checked = 0
    for sample in golden_samples:
        question = str(sample.get("question") or "").strip()
        if not question or _expected_conclusion(sample) not in ANSWER_BRANCH_CONCLUSIONS:
            continue
        if not (sample.get("kb_expected") or []):
            continue  # 没有期望章节就没有「应当答得出来」的前提
        checked += 1
        agent, _ = _replay(db, question)
        if agent.conclusion != "answered":
            wrong.append({
                "sample_id": sample.get("id"),
                "question": question,
                "actual": agent.conclusion,
                "expected_kb": sample.get("kb_expected"),
            })

    if not checked:
        pytest.skip("approved 样本里没有带 kb_expected 的正样本")

    assert not wrong, (
        f"{len(wrong)}/{checked} 条正样本未进入回答分支："
        f"{json.dumps(wrong[:5], ensure_ascii=False)}"
    )
