"""检索歧义判定 — 多个章节得分接近时，先问用户指的是哪一个。

纯函数，便于单测；不依赖数据库/LLM。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Sequence

# 次优/最优得分比达到该值即视为「无法确定」
DEFAULT_RATIO = 0.85
# 低于该得分视为弱相关，不参与澄清
DEFAULT_MIN_SCORE = 0.15
# 候选标题的中文字被问题覆盖到该比例，视为用户已在问题里点名了该章节。
# 只做整串子串比对（旧逻辑）够不着日常提问：用户问「超速逻辑是怎么样子的」，
# 章节标题是「超速规则 · Mango 超速/限速逻辑说明 > 4. 备注」，整串都不在问题里，
# 但「超速」「限速逻辑」这些标题片段确实被问题命中——此时再反问就是多余的。
NAMED_COVERAGE = 0.35
# 标题片段（按 > / · 空白切开后的最小单元）与问题的中文重合阈值
NAMED_SEGMENT_MIN_CHARS = 4
NAMED_SEGMENT_COVERAGE = 0.6

_CN_ONLY = re.compile(r"[^\u4e00-\u9fff]")
_HEADING_SEPARATOR = re.compile(r"[>＞/／·・|｜—\-–\s]+")


@dataclass
class AmbiguousCandidate:
    doc_id: Any
    title: str
    section: str
    score: float
    status: str = "active"

    def option_label(self) -> str:
        label = f"{self.title} · {self.section}" if self.section else self.title
        return f"{label}（草稿）" if self.status == "draft" else label


def _heading_coverage(candidate: "AmbiguousCandidate", query_cn: str) -> float:
    """候选标题（文档标题 + 章节）的中文字被问题覆盖的比例。"""
    if not query_cn:
        return 0.0
    heading_cn = _CN_ONLY.sub("", f"{candidate.title}{candidate.section}")
    chars = set(heading_cn)
    if not chars:
        return 0.0
    return sum(1 for ch in chars if ch in query_cn) / len(chars)


def _heading_segments(candidate: "AmbiguousCandidate") -> List[str]:
    """把标题/章节按层级与分隔符切成纯中文片段。"""
    heading = f"{candidate.title} > {candidate.section}"
    segments: List[str] = []
    for part in _HEADING_SEPARATOR.split(heading):
        cn = _CN_ONLY.sub("", part)
        if len(cn) >= 2 and cn not in segments:
            segments.append(cn)
    return segments


def _is_named_by_query(candidate: "AmbiguousCandidate", query: str) -> bool:
    """用户问题里是否已经点名了这个候选。

    三级判据（任一成立即算点名）：
      1. 章节或标题整串出现在问题里（用户直接复述了标题）；
      2. 标题的某个片段整串出现在问题里（如问题含「超速」，标题含「超速」）；
      3. 标题某个足够长的片段被问题的中文字高比例覆盖（如「限速逻辑说明」）；
      4. 整个标题的中文字被问题覆盖到 NAMED_COVERAGE。
    """
    q = (query or "").strip().lower()
    if not q:
        return False
    if candidate.section and candidate.section.lower() in q:
        return True
    if candidate.title and candidate.title.lower() in q:
        return True

    query_cn = _CN_ONLY.sub("", q)
    if not query_cn:
        return False

    for segment in _heading_segments(candidate):
        if segment in query_cn:
            return True
        if len(segment) >= NAMED_SEGMENT_MIN_CHARS:
            covered = sum(1 for ch in set(segment) if ch in query_cn)
            if covered / len(set(segment)) >= NAMED_SEGMENT_COVERAGE:
                return True

    return _heading_coverage(candidate, query_cn) >= NAMED_COVERAGE


def find_ambiguous_candidates(
    candidates: Sequence[Dict[str, Any]],
    query: str,
    *,
    ratio: float = DEFAULT_RATIO,
    min_score: float = DEFAULT_MIN_SCORE,
    max_options: int = 4,
) -> List[AmbiguousCandidate]:
    """返回需要用户确认的候选；无需澄清时返回空列表。

    触发条件（同时满足）：
      1. 至少两个候选得分 >= min_score
      2. 前两名来自不同文档
      3. 次优/最优得分比 >= ratio（分数接近）
      4. 用户问题里尚未直接点名第一名（标题或章节）
    """
    normalized: List[AmbiguousCandidate] = []
    seen = set()
    for raw in candidates or []:
        try:
            score = float(raw.get("score", 0) or 0)
        except (TypeError, ValueError):
            continue
        if score < min_score:
            continue
        section = str(raw.get("section") or "").strip()
        title = str(raw.get("title") or "").strip() or "未命名文档"
        key = (raw.get("doc_id"), section)
        if key in seen:
            continue
        seen.add(key)
        normalized.append(AmbiguousCandidate(
            doc_id=raw.get("doc_id"),
            title=title,
            section=section,
            score=score,
            status=str(raw.get("status") or "active"),
        ))

    if len(normalized) < 2:
        return []

    normalized.sort(key=lambda c: c.score, reverse=True)

    # 同一文档只保留最佳章节：避免同一份 FAQ 的多个小节占满选项
    per_doc: List[AmbiguousCandidate] = []
    seen_docs = set()
    for candidate in normalized:
        if candidate.doc_id in seen_docs:
            continue
        seen_docs.add(candidate.doc_id)
        per_doc.append(candidate)

    if len(per_doc) < 2:
        return []

    top, second = per_doc[0], per_doc[1]

    if top.doc_id == second.doc_id:
        return []
    if top.score <= 0 or second.score / top.score < ratio:
        return []

    # 用户已在问题里点名了**任何一个**候选 → 直接按它回答，不要再问。
    # 只看 top 是不够的：检索分最高的那条可能是伪命中（章节标题与问句字面相近但
    # 内容无关），而用户真正点名的是次优那条。「TMP 收到 0x20003 修改车辆编号怎么办」
    # 里用户明明写了 TMP，top 却是另一篇的「关键字」章节——此时追问「你要问哪个」
    # 等于把用户已经给出的信息再要一遍。
    # 判定含「标题字面覆盖率」，因为用户不会照着章节标题逐字复述：
    # 「超速逻辑是怎么样子的」已经完整覆盖了「超速/限速逻辑」，
    # 只是凑不出「Mango 超速/限速逻辑说明 > 4. 备注」这一整串。
    options = per_doc[:max_options]
    if any(_is_named_by_query(candidate, query) for candidate in options):
        return []

    return options
