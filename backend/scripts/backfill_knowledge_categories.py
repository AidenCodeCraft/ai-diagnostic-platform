"""回填 knowledge_documents.category（业务域）—— 幂等、可预演。

背景：知识文档的分类列在生产库全空，导致
  1) 知识库按类别筛选永远筛不出东西；
  2) 黄金集预填想沿用文档类别时取不到值。
本脚本用受控词表（`app.services.knowledge.business_domains`）为每个文档推断主域，
依据按可靠性排序：
  1. 文档标题（「线路」「TMP」「超速规则」这类叶子文档本身就按域命名）；
  2. 引用该文档的黄金集样本的多数票（「长沙」这种标题不含域名，但它的样本全是
     现场问题）；
  3. 都没有则留空 —— 不猜。

安全约束：
  - 默认只预演（--dry-run），打印「哪个文档将从 A 改成 B」，确认后再加 --apply；
  - 只填**空值**，绝不覆盖人工已填的类别；
  - folder 类文档不填：它们是目录（Mango / FAQ / 代码逻辑），不是业务域；
  - 一次执行一条 UPDATE 语句，失败不留半截数据。

用法（容器内）：
    docker exec -e PYTHONPATH=/app -w /app ai-diagnostic-backend \
        python scripts/backfill_knowledge_categories.py --dry-run
    docker exec -e PYTHONPATH=/app -w /app ai-diagnostic-backend \
        python scripts/backfill_knowledge_categories.py --apply
"""

from __future__ import annotations

import argparse
import io
import sys
from collections import defaultdict
from typing import Dict, List, Optional

from app.database import session as session_module
from app.models import GoldenSample, KnowledgeDocument
from app.services.knowledge.business_domains import (
    BUSINESS_DOMAINS,
    majority_domain,
    normalize_domain,
)

# 不参与回填的 doc_type：folder 是目录，case 是自进化候选（标题是整句问题）
EXCLUDED_DOC_TYPES = ("folder", "case")


def _sample_domains_by_doc(db) -> Dict[int, List[Optional[str]]]:
    """doc_id → 引用它的样本类别列表（供多数票）。"""
    buckets: Dict[int, List[Optional[str]]] = defaultdict(list)
    for category, kb_expected in db.query(
        GoldenSample.category, GoldenSample.kb_expected
    ):
        for ref in kb_expected or []:
            if isinstance(ref, dict) and ref.get("doc_id") is not None:
                buckets[int(ref["doc_id"])].append(category)
    return buckets


def decide_category(
    title: str, sample_categories: List[Optional[str]],
) -> tuple[Optional[str], str]:
    """推断单个文档的域，返回 (类别, 依据)。依据仅用于打印，不落库。"""
    normalized_title = normalize_domain(title)
    votes = majority_domain(sample_categories)

    # 标题与多数票都指向某个域时，标题优先：标题是文档作者写的，票是样本作者写的，
    # 两者冲突说明该文档横跨多域，此时按标题归主域更稳定（不会随样本增删而变）。
    if normalized_title and votes and normalized_title != votes:
        return normalized_title, f"title(标题={title}, 样本多数={votes})"
    if normalized_title:
        return normalized_title, f"title(标题={title})"
    if votes:
        return votes, "samples(样本多数票)"
    return None, ""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="回填知识文档业务域（幂等、可预演）")
    parser.add_argument("--apply", action="store_true", help="真正写库（默认只预演）")
    parser.add_argument("--dry-run", action="store_true", help="只预演（默认行为）")
    args = parser.parse_args(argv)
    apply_changes = args.apply and not args.dry_run

    db = session_module.create_session()
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True)
    try:
        sample_domains = _sample_domains_by_doc(db)
        docs = db.query(KnowledgeDocument).order_by(KnowledgeDocument.id.asc()).all()

        changes = []
        skipped = []
        for doc in docs:
            current = (doc.category or "").strip()
            if (doc.doc_type or "") in EXCLUDED_DOC_TYPES:
                skipped.append((doc, f"{doc.doc_type} 类文档不参与回填"))
                continue
            if current:
                skipped.append((doc, f"已有类别「{current}」，不覆盖"))
                continue
            category, reason = decide_category(doc.title, sample_domains.get(doc.id, []))
            if category is None:
                skipped.append((doc, "标题与样本都给不出域，留空"))
                continue
            if category not in BUSINESS_DOMAINS:  # pragma: no cover - 防御
                skipped.append((doc, f"推断出词表外的值「{category}」，跳过"))
                continue
            changes.append((doc, category, reason))

        out.write("=== 将回填 %d 个文档 ===\n" % len(changes))
        for doc, category, reason in changes:
            out.write(
                "  doc %-3s %-12s %s  ←  %s\n"
                % (doc.id, doc.title[:12], category, reason)
            )

        out.write("\n=== 跳过 %d 个文档 ===\n" % len(skipped))
        for doc, why in skipped:
            out.write("  doc %-3s %-12s %s\n" % (doc.id, doc.title[:12], why))

        if not apply_changes:
            out.write("\n[预演] 未写库。确认无误后加 --apply 执行。\n")
            return 0

        for doc, category, _ in changes:
            doc.category = category
        db.commit()
        out.write("\n[已写库] 更新 %d 个文档的 category。\n" % len(changes))
        return 0
    except Exception:  # noqa: BLE001
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
