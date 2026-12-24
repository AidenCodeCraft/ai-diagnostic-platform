"""Milvus Vector Service — 向量数据库全功能集成。

功能：
- Milvus 客户端连接管理（支持 gRPC）
- Collection 生命周期管理（创建、加载、释放、删除）
- 向量插入 / Upsert
- 向量相似度搜索（支持 Top-K、过滤条件）
- 文档删除
- 健康检查 + 自动回退

当 MILVUS_ENABLED=False 或连接失败时，自动回退到关键词搜索。
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.logging_config import get_logger
from app.services.knowledge.embedding import get_embedder

logger = get_logger(__name__)

# ── 章节级向量库 schema（v3）────────────────────────────────────────
# 一条记录 = 文档的一个章节 或 一条日志证据块（用 chunk_type 区分）
# 变更 schema 必须重建集合：_ensure_collection 检测到不匹配会明确报错，
# 不做静默兼容——维度或度量不一致时的相似度分数没有意义。
COLLECTION_SCHEMA_VERSION = "v3"
MAX_CHUNKS_PER_DOC = 100000   # 主键 = doc_id * 100000 + chunk_index
MAX_CONTENT_LENGTH = 8192

# chunk_type 取值：知识库章节 / 日志错误事件 / 日志模板摘要
CHUNK_TYPE_SECTION = "section"
CHUNK_TYPE_ERROR = "error"
CHUNK_TYPE_TEMPLATE = "template"
KNOWLEDGE_CHUNK_TYPES = (CHUNK_TYPE_SECTION,)


def build_collection_fields(dim: int):
    """章节级 collection 字段定义（导入 pymilvus 后才能调用）。"""
    from pymilvus import DataType, FieldSchema

    return [
        FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=False),
        FieldSchema(name="doc_id", dtype=DataType.INT64),
        FieldSchema(name="chunk_index", dtype=DataType.INT32),
        FieldSchema(name="content", dtype=DataType.VARCHAR, max_length=MAX_CONTENT_LENGTH),
        FieldSchema(name="title", dtype=DataType.VARCHAR, max_length=512),
        FieldSchema(name="section", dtype=DataType.VARCHAR, max_length=512),
        FieldSchema(name="content_hash", dtype=DataType.VARCHAR, max_length=64),
        # 知识章节与日志证据块同集合存放，检索必须按 chunk_type 过滤，
        # 否则日志里的报错文本会污染知识问答召回
        FieldSchema(name="chunk_type", dtype=DataType.VARCHAR, max_length=16),
        FieldSchema(name="source", dtype=DataType.VARCHAR, max_length=128),
        FieldSchema(name="ts", dtype=DataType.VARCHAR, max_length=32),
        FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=dim),
    ]


def build_index_params() -> Dict[str, Any]:
    """HNSW + COSINE：十万~百万级召回比 IVF_FLAT 稳，且度量语义明确。"""
    return {
        "metric_type": "COSINE",
        "index_type": "HNSW",
        "params": {"M": 32, "efConstruction": 256},
    }


def build_search_params() -> Dict[str, Any]:
    return {"metric_type": "COSINE", "params": {"ef": 64}}


REQUIRED_FIELDS = (
    "id", "doc_id", "chunk_index", "content", "title", "section",
    "content_hash", "chunk_type", "source", "ts", "embedding",
)

# Milvus 相关导入
_milvus_available = False
try:
    from pymilvus import (
        connections,
        Collection,
        CollectionSchema,
        FieldSchema,
        DataType,
        utility,
    )
    _milvus_available = True
except ImportError:
    logger.warning("[VectorService] pymilvus not installed. Falling back to keyword search.")


class VectorService:
    """Milvus 向量搜索服务 — 生产级实现。

    架构：
        User Query → Embedding → Milvus.search() → Top-K 结果

    Usage:
        svc = VectorService()
        results = svc.search("USB timeout", top_k=5)
        # results = [{"id": 1, "score": 0.92, "content": "..."}, ...]
    """

    _COLLECTION_NAME = settings.MILVUS_COLLECTION or "knowledge_docs"

    def __init__(self):
        self._connected = False
        self._collection: Optional[Any] = None  # pymilvus.Collection
        self._embedding = None
        # Embedding 加载状态（线程安全，详见 _ensure_embedding 注释）：
        # - _embedding_load_thread: 共享的后台加载线程（首次请求创建，后续请求复用）
        # - _embedding_load_attempts: 加载尝试次数（失败后可重试，用于观测/测试）
        # - _embedding_last_error: 最近一次加载失败原因
        self._embedding_lock = threading.Lock()
        self._embedding_load_thread: Optional[threading.Thread] = None
        self._embedding_load_attempts = 0
        self._embedding_last_error: Optional[BaseException] = None
        self._dim = int(getattr(settings, "MILVUS_DIM", 512) or 512)
        self._schema_error: Optional[str] = None
        self._connect()
        if self._connected:
            self._ensure_embedding()
            if self._embedding is not None:
                self._dim = int(self._embedding.dimension)
            self._ensure_collection()

    # ==================================================================
    # Connection Management
    # ==================================================================

    def _connect(self) -> bool:
        """连接到 Milvus 服务器。"""
        if not settings.MILVUS_ENABLED:
            logger.info("[VectorService] Milvus disabled by config, using keyword fallback")
            self._connected = False
            return False

        if not _milvus_available:
            logger.warning("[VectorService] pymilvus not installed")
            self._connected = False
            return False

        try:
            # 构建连接参数
            conn_params: Dict[str, Any] = {
                "alias": "default",
                "host": settings.MILVUS_HOST,
                "port": str(settings.MILVUS_PORT),
            }

            if settings.MILVUS_USER and settings.MILVUS_PASSWORD:
                conn_params["user"] = settings.MILVUS_USER
                conn_params["password"] = settings.MILVUS_PASSWORD

            connections.connect(**conn_params)
            self._connected = True
            logger.info(
                "[VectorService] Connected to Milvus at %s:%s",
                settings.MILVUS_HOST, settings.MILVUS_PORT,
            )
            return True

        except Exception as exc:
            logger.warning("[VectorService] Cannot connect to Milvus: %s. Falling back to keyword.", exc)
            self._connected = False
            return False

    @staticmethod
    def _embedding_load_timeout() -> float:
        """读取 embedding 模型加载超时（秒）。

        来自 ``settings.EMBEDDING_LOAD_TIMEOUT``（默认 30s；BGE 冷加载较慢时可通过
        ``EMBEDDING_LOAD_TIMEOUT=120`` 调大），不再使用硬编码常量。
        """
        try:
            timeout = float(getattr(settings, "EMBEDDING_LOAD_TIMEOUT", 30.0) or 30.0)
        except (TypeError, ValueError):  # pragma: no cover - 配置异常时保守回退
            timeout = 30.0
        return max(0.0, timeout)

    def _load_embedding_worker(self) -> None:
        """后台加载 embedder（daemon 线程入口），结果/异常写回实例状态。"""
        try:
            embedder = get_embedder()
        except BaseException as exc:  # noqa: BLE001 - 记录失败原因，允许后续重试
            with self._embedding_lock:
                self._embedding_last_error = exc
            logger.error("[VectorService] Embedding load failed: %s", exc)
            return

        with self._embedding_lock:
            self._embedding = embedder
        logger.info(
            "[VectorService] Embedding loaded: %s (dim=%s)",
            type(embedder).__name__, getattr(embedder, "dimension", "?"),
        )

    def _ensure_embedding(self) -> bool:
        """确保 embedding 服务可用 — 有界等待 + 共享后台加载，可复用/可重试。

        设计原因：
        - BGE/SentenceTransformer 首次加载可能远慢于请求超时（实测冷加载 ~15.35s），
          但不能让聊天/检索请求无限阻塞，因此每次调用最多等待
          ``settings.EMBEDDING_LOAD_TIMEOUT`` 秒（默认 30s）。
        - 旧实现用 ``_embedding_load_started`` 做「已启动」latch：首次等待超时后，
          该进程内**永久**直接回退关键词，即使后台线程随后加载成功也不会再被采用。
        - 新实现：后台加载线程只启动一次并保存在实例上，并发调用共享同一线程；
          单次调用超时返回 False，但**下一次调用会继续等待同一线程/读取已回填结果**；
          线程异常结束后允许下一次调用重新启动加载线程（``_embedding_load_attempts``
          递增），不会永久卡死。状态读写用实例锁保护，join 在锁外进行以避免
          并发调用互相阻塞。
        """
        if self._embedding is not None:
            return True

        timeout = self._embedding_load_timeout()

        with self._embedding_lock:
            thread = self._embedding_load_thread
            if thread is None or (not thread.is_alive() and self._embedding is None):
                # 首次加载，或上一次加载已失败结束 → 启动（新的）共享后台线程
                self._embedding_last_error = None
                self._embedding_load_attempts += 1
                thread = threading.Thread(
                    target=self._load_embedding_worker,
                    daemon=True,
                    name="vector-embedding-loader",
                )
                self._embedding_load_thread = thread
                thread.start()
                logger.info(
                    "[VectorService] Embedding load attempt #%d started in background "
                    "(wait up to %.1fs)",
                    self._embedding_load_attempts, timeout,
                )
            else:
                logger.debug(
                    "[VectorService] Reusing in-flight embedding load (attempt #%d)",
                    self._embedding_load_attempts,
                )

        # 在锁外等待，避免并发调用互相阻塞；对同一线程 join 是线程安全的
        thread.join(timeout)

        if self._embedding is not None:
            return True

        if thread.is_alive():
            logger.warning(
                "[VectorService] Embedding load still running after %.1fs; "
                "using keyword fallback for this request (result will be reused "
                "by later calls)",
                timeout,
            )
        else:
            logger.error(
                "[VectorService] Embedding load attempt #%d failed: %s",
                self._embedding_load_attempts,
                self._embedding_last_error,
            )
        return False

    def _ensure_collection(self) -> None:
        """确保 collection 存在、有向量索引且已加载。

        注意顺序：Milvus 2.4+ 禁止在 embedding 字段没有索引时 load collection
        （报 `code=700 index not found`），因此必须「建/取 collection →
        确保索引存在 → load」，旧实现先 load 再 create_index 会永久失败。
        对历史上「已创建但无索引」的 collection 会自动补建索引（自愈）。
        """
        if not self._connected:
            return

        try:
            if utility.has_collection(self._COLLECTION_NAME):
                self._collection = Collection(self._COLLECTION_NAME)
                existing_dim = self._read_collection_dim()
                if existing_dim:
                    self._dim = existing_dim
                problem = self._validate_schema()
                if problem:
                    # 维度/度量/字段不一致时不允许继续：分数没有意义，且旧集合里是旧模型的向量
                    self._schema_error = problem
                    logger.error("[VectorService] 集合 %s 与当前配置不兼容：%s", self._COLLECTION_NAME, problem)
                    self._connected = False
                    self._collection = None
                    return
                logger.info(
                    "[VectorService] Collection '%s' exists (dim=%d), ensuring index",
                    self._COLLECTION_NAME, self._dim,
                )
            else:
                schema = CollectionSchema(
                    build_collection_fields(self._dim),
                    description=f"Knowledge sections ({COLLECTION_SCHEMA_VERSION})",
                )
                self._collection = Collection(self._COLLECTION_NAME, schema)
                logger.info(
                    "[VectorService] Collection '%s' created (%s, dim=%d)",
                    self._COLLECTION_NAME, COLLECTION_SCHEMA_VERSION, self._dim,
                )

            # 必须先建索引，后 load（Milvus 2.4+ 不允许无索引 load）
            self._ensure_vector_index()
            self._collection.load()
            logger.info(
                "[VectorService] Collection '%s' loaded (dim=%d)",
                self._COLLECTION_NAME, self._dim,
            )

        except Exception as exc:
            logger.error("[VectorService] Failed to ensure collection: %s", exc)
            self._connected = False

    def _ensure_vector_index(self) -> bool:
        """确保 embedding 字段存在向量索引（幂等）。

        Returns:
            是否本次新建了索引。
        """
        if self._collection is None:
            return False

        # 索引已存在则直接返回
        try:
            for index in self._collection.indexes:
                field_name = getattr(index, "field_name", None)
                if field_name is None:
                    field_name = (getattr(index, "params", None) or {}).get("field_name")
                if field_name == "embedding":
                    return False
        except Exception as exc:  # noqa: BLE001 - 读不到索引列表时尝试补建
            logger.warning("[VectorService] Read collection indexes failed: %s", exc)

        index_params = build_index_params()
        self._collection.create_index("embedding", index_params)
        logger.info(
            "[VectorService] Created %s/%s index for collection '%s'",
            index_params["index_type"], index_params["metric_type"], self._COLLECTION_NAME,
        )
        return True

    def _validate_schema(self) -> Optional[str]:
        """校验已有集合与当前配置是否兼容；返回问题描述，None 表示一致。

        为什么不做兼容或自动迁移：旧集合里存的是旧模型（512 维哈希/BGE-small）的向量，
        与新维度混算出来的相似度没有意义；度量不一致（IP vs COSINE）同理。
        这种情况必须重建集合并回填，宁可明确报错也不要给出「看起来正常」的错误排名。
        """
        try:
            fields = {field.name for field in self._collection.schema.fields}
        except Exception as exc:  # noqa: BLE001
            return f"无法读取集合 schema：{exc}"

        missing = [name for name in REQUIRED_FIELDS if name not in fields]
        if missing:
            return (
                f"缺少字段 {missing}：该集合是「整篇文档」旧版结构（schema {COLLECTION_SCHEMA_VERSION} 要求章节级字段），"
                f"请重建集合 {self._COLLECTION_NAME} 并回填"
            )

        dim = self._read_collection_dim()
        if dim and int(dim) != int(self._dim):
            return (
                f"向量维度 {dim} 与配置 MILVUS_DIM={self._dim} 不一致（模型已更换），"
                f"请重建集合 {self._COLLECTION_NAME} 并回填"
            )

        expected_metric = str(build_index_params()["metric_type"])
        try:
            for index in self._collection.indexes:
                params = getattr(index, "params", None) or {}
                metric = params.get("metric_type")
                if metric and str(metric).upper() != expected_metric:
                    return (
                        f"索引度量 {metric} 与期望 {expected_metric} 不一致，"
                        f"请重建集合 {self._COLLECTION_NAME}"
                    )
        except Exception:  # noqa: BLE001 - 读不到索引信息时不阻断（后续 _ensure_vector_index 会补建）
            logger.debug("[VectorService] 读取索引度量失败", exc_info=True)
        return None

    def _read_collection_dim(self) -> Optional[int]:
        """读取已有 collection 的 embedding 维度。"""
        try:
            for field in self._collection.schema.fields:
                if field.name == "embedding":
                    return int(field.params.get("dim", 0)) or None
        except Exception:  # noqa: BLE001 - 读取失败时保留配置维度
            return None
        return None

    # ==================================================================
    # Public API
    # ==================================================================

    @staticmethod
    def _compose_filter(
        filter_expr: Optional[str], chunk_types: Optional[List[str]],
    ) -> Optional[str]:
        """把 chunk_type 白名单合并进标量过滤表达式。"""
        if not chunk_types:
            return filter_expr
        quoted = ", ".join(f'"{value}"' for value in chunk_types)
        clause = f"chunk_type in [{quoted}]"
        if not filter_expr:
            return clause
        return f"({filter_expr}) and ({clause})"

    def search(
        self,
        query: str,
        top_k: int = 5,
        _collection: Optional[str] = None,  # reserved for future multi-collection support
        filter_expr: Optional[str] = None,
        chunk_types: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """向量相似度搜索。

        Args:
            query: 搜索查询文本
            top_k: 返回的最相关结果数
            collection: Milvus collection 名称
            filter_expr: 标量过滤表达式（如 "doc_id > 100"）
            chunk_types: 只在这些 chunk_type 内检索；知识问答必须传 ("section",)，
                否则日志证据块（error/template）会被当成知识召回

        Returns:
            [{"id": doc_id, "score": similarity, "content": "...", "doc_id": int}, ...]
        """
        if not query or not query.strip():
            return []

        # 如果 Milvus 不可用，返回空列表（调用方会回退到关键词搜索）
        if not self.available:
            logger.debug("[VectorService] Milvus unavailable, returning empty (caller will fallback)")
            return []

        try:
            if self._collection is None:
                return []
            if self._embedding is None:
                logger.warning("[VectorService] Embedding service unavailable, returning empty")
                return []

            # 1. 生成查询嵌入向量
            start_time = time.time()
            query_embedding = self._embedding.embed(query)
            embed_time = time.time() - start_time
            if len(query_embedding) != self._dim:
                logger.error(
                    "[VectorService] Query embedding dim mismatch: got %d, expected %d; "
                    "please align EMBEDDING_DIM/MILVUS_DIM",
                    len(query_embedding), self._dim,
                )
                return []

            # 2. 执行向量搜索（COSINE + HNSW，与建索引时的度量保持一致）
            search_params = build_search_params()

            results = self._collection.search(
                data=[query_embedding],
                anns_field="embedding",
                param=search_params,
                limit=top_k,
                expr=self._compose_filter(filter_expr, chunk_types),
                output_fields=[
                    "doc_id", "content", "title", "section", "chunk_index",
                    "chunk_type", "source", "ts",
                ],
            )

            search_time = time.time() - start_time - embed_time
            logger.info(
                "[VectorService] Search completed: embed=%.2fs search=%.2fs hits=%d",
                embed_time, search_time, len(results[0]) if results else 0,
            )

            if not results or not results[0]:
                return []

            # 3. 格式化结果
            # 注意：pymilvus 2.5.x 的 Hit.get(field_name) 不接受 default 参数
            #（旧代码 hit.entity.get("doc_id", 0) 会抛 TypeError 导致 search 永远返回空）。
            return [
                {
                    "id": int(hit.entity.get("doc_id") or 0),
                    "score": float(hit.score),
                    "content": hit.entity.get("content") or "",
                    "title": hit.entity.get("title") or "",
                    "section": hit.entity.get("section") or "",
                    "chunk_index": int(hit.entity.get("chunk_index") or 0),
                    "chunk_type": hit.entity.get("chunk_type") or CHUNK_TYPE_SECTION,
                    "source": hit.entity.get("source") or "",
                    "ts": hit.entity.get("ts") or "",
                }
                for hit in results[0]
            ]

        except Exception as exc:
            logger.error("[VectorService] Search error: %s", exc)
            return []

    @staticmethod
    def _build_chunks(doc_id: int, content: str, doc_title: str = "") -> Tuple[str, List[Dict[str, Any]]]:
        """按 Markdown 章节切分，返回 (文档标题, chunks)。

        索引文本 = 标题 + 章节标题 + 正文：标题前缀对「问的是哪个知识点」贡献最大，
        也是此前 BM25 结构提权想做但做歪了的事。
        """
        from app.services.knowledge.sections import (
            MIN_SECTION_CHARS,
            content_hash as section_content_hash,
            is_placeholder_section,
            split_markdown_sections,
        )

        title = (doc_title or "").strip()
        if not title:
            for line in (content or "").splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                title = stripped.lstrip("#").strip()[:120] if stripped.startswith("#") else stripped[:120]
                break

        chunks: List[Dict[str, Any]] = []
        for heading, body in split_markdown_sections(content or ""):
            body = (body or "").strip()
            # 与检索侧同一口径：过短碎片 + 占位章节一律不成块。
            # 索引里若留着检索侧不认的块，dense top-k 会被它们占满后整段丢弃。
            if len(body) < MIN_SECTION_CHARS or is_placeholder_section(body):
                # 占位章节不进索引：写进去只会占满 dense top-k，
                # 取回来又因为映射不到章节而被丢掉，等于让检索变瞎
                continue
            chunks.append({
                "title": title,
                "section": (heading or "").strip(),
                "content": body,
                "index_text": f"{title}\n{heading}\n{body}".strip(),
                "content_hash": section_content_hash(title, heading or "", body),
            })
        return title, chunks

    def index_document(
        self,
        doc_id: int,
        content: str,
        chunk_size: int = 500,  # noqa: ARG002 - 章节切分取代固定窗口，保留参数兼容旧调用
        overlap: int = 50,      # noqa: ARG002
        title: str = "",
        raise_on_error: bool = False,
    ) -> int:
        """索引一个文档（分块嵌入后插入 Milvus）。

        Args:
            doc_id: 文档 ID
            content: 文档内容
            chunk_size: 分块大小
            overlap: 块间重叠

        Returns:
            索引的向量数量（chunk 数量）
        """
        if not self.available:
            if raise_on_error:
                detail = self._schema_error or "Milvus 不可用或 embedding 服务未就绪"
                raise RuntimeError(str(detail))
            logger.debug("[VectorService] Milvus unavailable, skip indexing doc %d", doc_id)
            return 0

        if not content or not content.strip():
            if raise_on_error:
                raise ValueError("文档内容为空，无法建立向量索引")
            return 0

        try:
            if self._collection is None:
                if raise_on_error:
                    raise RuntimeError("Milvus 集合不可用")
                return 0
            if self._embedding is None:
                logger.warning("[VectorService] Embedding service unavailable, skipping index")
                if raise_on_error:
                    raise RuntimeError("Embedding 服务不可用")
                return 0

            # 1. 删除旧向量（如果存在）
            self.delete_document(doc_id)

            # 2. 按章节切分（一条记录 = 一个章节，命中粒度=知识点）
            doc_title, chunks = self._build_chunks(doc_id, content, doc_title=title)
            if not chunks:
                if raise_on_error:
                    raise ValueError("文档未解析出可索引的章节分块")
                return 0

            embeddings = self._embedding.embed_batch([chunk["index_text"] for chunk in chunks])
            if embeddings and len(embeddings[0]) != self._dim:
                message = (
                    "Embedding dim mismatch: got %d, expected %d; "
                    "please align EMBEDDING_DIM/MILVUS_DIM or recreate the collection"
                ) % (len(embeddings[0]), self._dim)
                logger.error("[VectorService] %s", message)
                if raise_on_error:
                    raise ValueError(message)
                return 0

            # 3. 构建插入数据（主键 = doc_id * MAX_CHUNKS_PER_DOC + chunk_index）
            ids, doc_ids, indexes, contents, titles, sections, hashes = (
                [], [], [], [], [], [], [],
            )
            chunk_types = [CHUNK_TYPE_SECTION] * len(chunks)
            sources = ["knowledge"] * len(chunks)
            timestamps = [""] * len(chunks)
            vectors = []
            for i, (chunk, emb) in enumerate(zip(chunks, embeddings)):
                ids.append(doc_id * MAX_CHUNKS_PER_DOC + i)
                doc_ids.append(doc_id)
                indexes.append(i)
                contents.append(chunk["content"][:MAX_CONTENT_LENGTH])
                titles.append(chunk["title"][:512])
                sections.append(chunk["section"][:512])
                hashes.append(chunk["content_hash"])
                vectors.append(emb)

            # 4. 插入 Milvus（列顺序必须与 build_collection_fields 一致）
            self._collection.insert([
                ids, doc_ids, indexes, contents, titles, sections, hashes,
                chunk_types, sources, timestamps, vectors,
            ])
            self._collection.flush()

            logger.info(
                "[VectorService] Indexed doc %d: %d section chunks (title=%s)",
                doc_id, len(chunks), doc_title[:40],
            )
            return len(chunks)

        except Exception as exc:
            logger.error("[VectorService] Index document %d failed: %s", doc_id, exc)
            if raise_on_error:
                raise
            return 0

    def index_documents_batch(
        self,
        docs: List[Tuple[int, str]],
        chunk_size: int = 500,
        overlap: int = 50,
    ) -> int:
        """批量索引文档。

        Args:
            docs: [(doc_id, content), ...]
            chunk_size: 分块大小
            overlap: 块间重叠

        Returns:
            总索引向量数
        """
        total = 0
        for doc_id, content in docs:
            total += self.index_document(doc_id, content, chunk_size, overlap)
        return total

    def delete_by_expr(self, expr: str) -> bool:
        """按标量表达式删除（日志证据块重新索引时先清旧数据）。"""
        if not self.available or self._collection is None:
            return False
        try:
            self._collection.delete(expr=expr)
            self._collection.flush()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("[VectorService] delete_by_expr(%s) failed: %s", expr, exc)
            return False

    def index_log_chunks(self, log_id: int, chunks: List[Dict[str, Any]]) -> int:
        """写入日志证据块（chunk_type = error / template）。

        chunks: [{"chunk_type","ts","title","section","content","index_text","content_hash"}]

        主键取负数（-(log_id * MAX_CHUNKS_PER_DOC + i)）：知识文档用正数，
        日志块用负数，两边主键空间天然不重叠，也不会误删知识库向量。
        """
        if not chunks:
            return 0
        if not self.available or self._collection is None:
            logger.debug("[VectorService] Milvus unavailable, skip log chunks %d", log_id)
            return 0
        if self._embedding is None:
            logger.warning("[VectorService] Embedding unavailable, skip log chunks %d", log_id)
            return 0

        try:
            embeddings = self._embedding.embed_batch([chunk["index_text"] for chunk in chunks])
            if not embeddings or len(embeddings[0]) != self._dim:
                logger.error(
                    "[VectorService] Log chunk embedding dim mismatch (got %s, expected %d)",
                    len(embeddings[0]) if embeddings else 0, self._dim,
                )
                return 0

            source = f"log:{log_id}"
            ids, doc_ids, indexes, contents, titles, sections, hashes = (
                [], [], [], [], [], [], [],
            )
            chunk_types, sources, timestamps, vectors = [], [], [], []
            for i, (chunk, emb) in enumerate(zip(chunks, embeddings)):
                ids.append(-(log_id * MAX_CHUNKS_PER_DOC + i))
                doc_ids.append(0)                      # 0 = 不属于任何知识文档
                indexes.append(i)
                contents.append(chunk["content"][:MAX_CONTENT_LENGTH])
                titles.append(chunk.get("title", "")[:512])
                sections.append(chunk.get("section", "")[:512])
                hashes.append(chunk.get("content_hash", ""))
                chunk_types.append(chunk["chunk_type"])
                sources.append(source)
                timestamps.append(chunk.get("ts", "")[:32])
                vectors.append(emb)

            self._collection.insert([
                ids, doc_ids, indexes, contents, titles, sections, hashes,
                chunk_types, sources, timestamps, vectors,
            ])
            self._collection.flush()
            logger.info("[VectorService] Indexed %d log chunks for log %d", len(chunks), log_id)
            return len(chunks)
        except Exception as exc:  # noqa: BLE001
            logger.error("[VectorService] index_log_chunks(%d) failed: %s", log_id, exc)
            return 0

    def delete_document(self, doc_id: int) -> bool:
        """删除文档的所有向量。

        Args:
            doc_id: 文档 ID

        Returns:
            是否成功删除
        """
        if not self.available:
            return False

        if self._collection is None:
            return False

        try:
            expr = f"doc_id == {doc_id}"
            self._collection.delete(expr)
            self._collection.flush()
            logger.info("[VectorService] Deleted vectors for doc %d", doc_id)
            return True

        except Exception as exc:
            logger.error("[VectorService] Delete doc %d failed: %s", doc_id, exc)
            return False

    def health_check(self) -> bool:
        """健康检查 — Milvus 连接状态。"""
        if not self._connected:
            return False

        try:
            utility.list_collections()
            return True
        except Exception:
            self._connected = False
            return False

    def reconnect(self) -> bool:
        """尝试重新连接 Milvus。"""
        logger.info("[VectorService] Attempting reconnect...")
        return self._connect()

    # ==================================================================
    # Properties
    # ==================================================================

    @property
    def available(self) -> bool:
        """Milvus 是否可用。"""
        if not settings.MILVUS_ENABLED:
            return False
        if not self._connected:
            return False
        if self._collection is None or self._embedding is None:
            return False
        return self.health_check()

    @property
    def schema_error(self) -> Optional[str]:
        """集合与配置不兼容的原因（None 表示兼容）。"""
        return self._schema_error

    @property
    def collection_name(self) -> str:
        return self._COLLECTION_NAME

    @property
    def dimension(self) -> int:
        return self._dim

    @property
    def collection_info(self) -> Optional[Dict[str, Any]]:
        """获取 Collection 信息。"""
        if not self._collection:
            return None
        try:
            return {
                "name": self._collection.name,
                "num_entities": self._collection.num_entities,
                "schema": str(self._collection.schema),
            }
        except Exception:
            return None


# ==================================================================
# Singleton
# ==================================================================

_vector_service_instance: Optional[VectorService] = None


def get_vector_service() -> VectorService:
    """获取 VectorService 单例。"""
    global _vector_service_instance
    if _vector_service_instance is None:
        _vector_service_instance = VectorService()
    return _vector_service_instance
