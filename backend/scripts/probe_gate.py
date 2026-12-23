"""闸门探针 — 对黄金集逐条打印「闸门裁决 + 内容残留」，用于调规则前的取证。

为什么需要它：闸门是「多条件取交集」的保守规则，任何参数改动都要回答同一个问题
——「这条规则会不会误伤正样本」。在容器里临时敲 python -c 作答有两次失败教训：
  1. PowerShell 的引号会把内联的 Python 拆烂（中文引号、单双引号嵌套）；
  2. 每次都得重写一遍取数逻辑，前一次的结论没法复现。
所以固化成一个只读脚本：默认只打印，不改任何数据。

用法（容器内，需真实向量库）：

    docker cp backend/scripts/probe_gate.py ai-diagnostic-backend:/app/scripts/
    docker exec -w /app ai-diagnostic-backend python scripts/probe_gate.py
    docker exec -w /app ai-diagnostic-backend python scripts/probe_gate.py --only-negative
    docker exec -w /app ai-diagnostic-backend python scripts/probe_gate.py --question "帮我看看"

输出每行：样本号 / 期望结论 / 实际裁决 / 是否内容空洞 / 问句里的字母数字实体 / 问句。
"""

from __future__ import annotations

import argparse
import re
import sys
from typing import Any, Dict, List, Optional

# 与 domain_gate.ENTITY_RE 同口径（这里复制一份是有意的：探针要能在闸门改动前后
# 指向同一份旧口径做对比，直接 import 会随闸门一起变，失去对照意义）
ENTITY_RE = re.compile(
    r"[A-Za-z]{1,10}[0-9][A-Za-z0-9_\-]*|[0-9]+[A-Za-z]{1,10}|0x[0-9A-Fa-f]{4,}"
)

# 「有请求动作但没有请求对象」的判据：剥掉意图词与标点后还剩几个字
INTENT_WORDS = (
    "帮我看看", "帮我看一下", "帮忙看看", "帮我分析", "帮忙分析",
    "看一下", "看看", "检查一下", "诊断", "分析", "排查", "定位",
    "修复", "解决", "如何处理", "怎么办", "什么原因", "为什么",
    "怎么回事", "怎么样", "如何", "请问", "请你", "请", "帮忙",
    "帮我", "一下", "这个", "那个", "这段", "这份",
)
PUNCT_RE = re.compile(r"[\s,，。.;；:：!！?？~～…、\"'（）()\[\]【】《》\-—]+")


def content_residual(question: str) -> str:
    """剥掉意图词与标点后剩下的「实义内容」。为空说明这一问没有请求对象。"""
    text = question or ""
    for word in INTENT_WORDS:
        text = text.replace(word, "")
    return PUNCT_RE.sub("", text)


def _load_samples(db, only_negative: bool) -> List[Any]:
    from app.models.quality.golden_sample import GoldenSample

    query = db.query(GoldenSample).filter(GoldenSample.status == "approved")
    if only_negative:
        query = query.filter(GoldenSample.expected_conclusion != "answered")
    return list(query.order_by(GoldenSample.id).all())


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="黄金集闸门探针（只读）")
    parser.add_argument("--only-negative", action="store_true", help="只看非 answered 样本")
    parser.add_argument("--question", default="", help="只探这一个问句")
    args = parser.parse_args(argv)

    from app.database.session import SessionLocal
    from app.services.chat.diagnostic_chat_agent import DiagnosticChatAgent
    from app.services.chat.domain_gate import domain_terms_present, evaluate

    db = SessionLocal()
    try:
        if args.question:
            agent = DiagnosticChatAgent(db)
            analysis = agent._analyze_question(args.question)
            knowledge_context, references = agent._retrieve_knowledge(
                args.question, analysis,
            )
            decision = evaluate(args.question, analysis, references)
            print(f"question      : {args.question}")
            print(f"analysis      : score={analysis.get('score')} "
                  f"is_diagnostic={analysis.get('is_diagnostic')}")
            print(f"domain_terms  : {domain_terms_present(args.question)}")
            print(f"residual      : {content_residual(args.question)!r}")
            print(f"entities      : {ENTITY_RE.findall(args.question)}")
            print(f"has_context   : {bool(knowledge_context)}")
            print(f"refs          : {[(r.get('id'), r.get('section')) for r in references[:5]]}")
            print(f"gate          : {decision.kind if decision else '(pass)'}")
            return 0

        samples = _load_samples(db, args.only_negative)
        print(f"approved samples: {len(samples)}  (only_negative={args.only_negative})")
        print(f"{'id':>4}  {'expected':<12} {'gate':<18} {'residual':<10} entities")
        print("-" * 100)

        for sample in samples:
            question = str(sample.question or "").strip()
            agent = DiagnosticChatAgent(db)
            analysis = agent._analyze_question(question)
            _context, references = agent._retrieve_knowledge(question, analysis)
            decision = evaluate(question, analysis, references)
            gate = decision.kind if decision else "(pass)"
            residual = content_residual(question)
            empty_mark = "EMPTY" if not residual else residual[:10]
            entities = ",".join(ENTITY_RE.findall(question)) or "-"
            print(f"{sample.id:>4}  {sample.expected_conclusion or '':<12} {gate:<18} "
                  f"{empty_mark:<10} {entities}  | {question}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
