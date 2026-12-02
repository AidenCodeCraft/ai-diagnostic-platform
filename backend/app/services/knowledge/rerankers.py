"""排序层 — Cross-Encoder Reranker。

硬依赖: sentence-transformers (BGE-Reranker 模型)

精排策略：
  粗排: section_search.rank_sections（BM25 + 向量 RRF 融合）→ Top-20
  精排: Cross-Encoder (BGE-Reranker) → Top-5
"""

from __future__ import annotations
import logging
from typing import List, Optional, Tuple

from app.services.core.interfaces import IReranker
from app.services.core.config import RerankerConfig

logger = logging.getLogger(__name__)

# 启动依赖检查
_reranker_available = False
try:
    from sentence_transformers import CrossEncoder  # noqa: F401
    _reranker_available = True
except ImportError:
    pass


class CrossEncoderReranker(IReranker):
    """Cross-Encoder 精排器 — BGE-Reranker 模型。

    模型: BAAI/bge-reranker-base (278M, CPU ~200ms)
    """

    name = "cross_encoder"

    def __init__(self, config: Optional[RerankerConfig] = None):
        if not _reranker_available:
            raise RuntimeError(
                "Reranker 需要 sentence-transformers，请执行: pip install sentence-transformers"
            )
        self.config = config or RerankerConfig()
        self._model = None
        self._init_model()

    def rerank(
        self, query: str, documents: List[str], top_k: int = 5,
    ) -> List[Tuple[int, float]]:
        if not documents:
            return []
        pairs = [(query, doc) for doc in documents]
        try:
            scores = self._model.predict(pairs)
            ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)
            return [(idx, float(score)) for idx, score in ranked[:top_k]]
        except Exception as e:
            logger.warning("[Reranker] Prediction failed: %s", e)
            return [(i, 0.0) for i in range(min(top_k, len(documents)))]

    def health_check(self) -> bool:
        return self._model is not None

    def _init_model(self) -> None:
        from sentence_transformers import CrossEncoder
        logger.info("[Reranker] Loading model: %s", self.config.model_name)
        self._model = CrossEncoder(self.config.model_name, device=self.config.device)
        logger.info("[Reranker] Model loaded")
