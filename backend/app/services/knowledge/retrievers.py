"""检索层 — BM25 稀疏检索器。

实现 IRetriever 接口，供 knowledge_service.search() 的关键词回退与
section_search 的章节级打分使用（Dense+BM25 的 RRF 融合由
section_search.rank_sections 完成，本模块只负责关键词侧）。
"""

from __future__ import annotations
import logging
import re
from typing import Any, List, Tuple

from app.services.core.interfaces import IRetriever, SearchResult, Chunk

logger = logging.getLogger(__name__)


# =========================================================================
# BM25 稀疏检索器
# =========================================================================


class BM25Retriever(IRetriever):
    """BM25 关键词检索器 — Okapi BM25 算法。

    使用 rank-bm25 库（纯 Python）实现。
    安装: pip install rank-bm25
    """

    name = "bm25"

    def __init__(self):
        self._corpus: List[str] = []
        self._doc_ids: List[int] = []
        self._bm25: Any = None
        self._tokenized: List[List[str]] = []

    def index(self, docs: List[Tuple[int, str]]) -> None:
        """索引文档列表。docs: [(doc_id, text), ...]"""
        if not docs:
            return
        self._doc_ids = [d[0] for d in docs]
        self._corpus = [d[1] for d in docs]
        self._tokenized = [self._tokenize(t) for t in self._corpus]
        try:
            # BM25Plus：IDF 恒为正，避免小语料下 Okapi 把所有分数算成 0
            from rank_bm25 import BM25Plus
            self._bm25 = BM25Plus(self._tokenized)
            logger.info("[BM25] Indexed %d documents", len(docs))
        except ImportError:
            logger.warning("[BM25] rank-bm25 not installed. Install: pip install rank-bm25")

    def retrieve(self, query: str, top_k: int = 20, **kwargs) -> List[SearchResult]:
        if self._bm25 is None:
            return []
        tokenized = self._tokenize(query)
        scores = self._bm25.get_scores(tokenized)
        ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)[:top_k]
        return [
            SearchResult(
                chunk=Chunk(
                    id=f"bm25_{self._doc_ids[idx]}_{idx}",
                    # 保留完整 chunk 文本：调用方据此提取命中章节作为 snippet
                    text=self._corpus[idx],
                    doc_id=self._doc_ids[idx],
                    granularity="section",
                ),
                score=float(score),
                sparse_score=float(score),
            )
            for idx, score in ranked if score > 0
        ]

    def health_check(self) -> bool:
        return self._bm25 is not None

    @staticmethod
    def _tokenize(text: str) -> List[str]:
        tokens: List[str] = []
        en = re.findall(r'[A-Za-z0-9_]{2,}', text)
        tokens.extend(en)
        cn = re.sub(r'[a-zA-Z0-9\s]+', ' ', text)
        for part in re.findall(r'[\u4e00-\u9fff]{2,}', cn):
            tokens.append(part)
            for w in [2, 3, 4]:
                for i in range(len(part) - w + 1):
                    tokens.append(part[i:i + w])
        stop = {'的', '了', '在', '是', '和', '就', '不', '也', '都',
                '我', '你', '他', '有', '这', '那', '吗', '呢', '吧'}
        return [t.lower() for t in tokens if t.lower() not in stop]
