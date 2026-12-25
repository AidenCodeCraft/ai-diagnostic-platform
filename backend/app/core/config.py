import logging
import os

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    # Docker 部署时环境变量通过 docker-compose 注入；
    # 本地开发时从 .env 读取（如果存在）
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Application ──────────────────────────────────────────
    APP_NAME: str = "AI Diagnostic Platform"
    VERSION: str = "0.1.0"
    DEBUG: bool = True
    LOG_LEVEL: str = "INFO"

    # ── Database ─────────────────────────────────────────────
    DATABASE_URL: str = "postgresql://ai:ai@localhost:5432/diagnostic"
    # 连接池容量：高并发提问时每个请求占一个连接，容量需配合「最大同时在线人数」
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 60
    DB_POOL_RECYCLE: int = 1800
    REDIS_URL: str = "redis://localhost:6379/0"
    UPLOAD_DIR: str = "data/raw"
    MAX_UPLOAD_MB: int = 200          # 单文件上传大小上限（MB）
    MAX_DECOMPRESSED_MB: int = 500    # 压缩包解压后的总大小上限（防解压炸弹）
    MAX_DECOMPRESSION_RATIO: int = 100  # 解压后/压缩包大小上限
    MAX_ARCHIVE_ENTRIES: int = 100    # 压缩包内条目数量上限
    CLIENT_LOG_RATE_LIMIT_PER_MIN: int = 30  # 每个用户每分钟最多上报批次数
    LARGE_LOG_MB: int = 32            # 超过该大小的日志不做全量解析，只做关键字定位
    MAX_PARSE_LINES: int = 200_000    # 解析阶段最多读取行数（防大文件爆内存）
    MAX_ANALYSIS_CHARS: int = 400_000  # 送入分析流水线的最大字符数
    KNOWLEDGE_INDEX_ASYNC: bool = True  # 知识入库后异步同步向量索引（避免保存阻塞）
    # 格式说明自定义覆盖（放在 data/raw 下，Docker 部署时属于持久化卷）
    KNOWLEDGE_TEMPLATE_FILE: str = "data/raw/knowledge_template_overrides.json"

    # ── LLM ─────────────────────────────────────────────────
    # 不设演示默认值：真实模型由后台模型配置或显式部署环境提供
    LLM_PROVIDER: str = ""
    DEEPSEEK_API_KEY: str = ""
    DEEPSEEK_BASE_URL: str = "https://api.deepseek.com/v1/chat/completions"
    DEEPSEEK_MODEL: str = "deepseek-chat"
    DEEPSEEK_VISION_MODEL: str = "deepseek-flash"  # 截图识别（OCR + 图像理解）模型

    # ── Milvus (Vector Database) ────────────────────────────
    MILVUS_HOST: str = "localhost"
    MILVUS_PORT: int = 19530
    MILVUS_COLLECTION: str = "knowledge_chunks_v3"  # v3：章节 + chunk_type/source/ts；旧集合需重建后回填
    MILVUS_DIM: int = 1024  # embedding dimension（需与 EMBEDDING 模型维度一致）
    MILVUS_ENABLED: bool = False  # 启用 Milvus（未部署时自动回退到关键词搜索）
    MILVUS_USER: str = ""
    MILVUS_PASSWORD: str = ""

    # ── Embedding ────────────────────────────────────────────
    EMBEDDING_PROVIDER: str = "auto"      # auto | local(BGE) | api | hash
    EMBEDDING_MODEL: str = "BAAI/bge-large-zh-v1.5"  # 本地 BGE 模型（1024 维）
    EMBEDDING_BATCH_SIZE: int = 32        # 批量嵌入大小
    EMBEDDING_API_URL: str = ""           # OpenAI 兼容 /embeddings 端点
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_API_MODEL: str = "text-embedding-3-small"
    EMBEDDING_DIM: int = 1024             # 嵌入维度（必须与 MILVUS_DIM 一致）
    EMBEDDING_HASH_FALLBACK: bool = True  # 无 BGE/API 时使用确定性哈希嵌入兜底
    EMBEDDING_LOAD_TIMEOUT: float = 30.0  # BGE 模型加载超时（秒），超时回退
    EMBEDDING_PREWARM: bool = True       # 启动后后台加载本地 BGE 并预热一次推理，避免首个向量请求冷启动

    # ── Reranker（Cross-Encoder 精排）──────────────────────────
    # 章节级 RRF 融合参数（调优入口；改动需跑黄金集回归对照）
    RRF_K: int = 60
    RRF_WEIGHT_SPARSE: float = 1.0   # BM25 一路权重
    RRF_WEIGHT_DENSE: float = 1.5    # 向量一路权重（黄金集扫描：1.5 时 MRR 0.897→0.921）

    # V6 黄金集实测（45 条正样本）：开启后 recall@5 1.000→0.889、MRR 0.849→0.733，
    # 耗时 56s→532s，明确变差 —— 默认关闭。要重开请先用「全文而非 snippet」再测一轮。
    RERANKER_ENABLED: bool = False                    # 无 sentence-transformers 时自动跳过
    RERANKER_MODEL: str = "BAAI/bge-reranker-base"    # 278M，CPU 单批 30 条约 300~500ms
    RERANKER_TOP_N: int = 30                          # 参与精排的候选数
    RERANKER_SCORE_THRESHOLD: float = 0.0             # 归一化后低于该分的候选不展示

    # ── MinIO (Object Storage) ──────────────────────────────
    MINIO_ENABLED: bool = False
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET: str = "diagnostic-logs"
    MINIO_SECURE: bool = False

    # ── Knowledge Images（对象存储 + 本地目录回退） ───────────
    KNOWLEDGE_IMAGE_DIR: str = "data/knowledge_images"
    MINIO_KNOWLEDGE_BUCKET: str = "knowledge-images"
    IMAGE_URL_TTL_SECONDS: int = 3600
    MAX_IMAGE_SIZE_MB: int = 10

    # ── 黄金集证据快照（独立于日志桶，不随 ILM 清理） ─────────
    # 为什么单独一个桶：日志走 30 天 ILM，而黄金集样本要长期可重放；
    # 混在同一个桶里，清理策略一改就把样本的证据基础删掉了。
    MINIO_SNAPSHOT_BUCKET: str = "replay-snapshots"
    SNAPSHOT_DIR: str = "data/replay_snapshots"

    # ── Ollama (Local LLM) ──────────────────────────────────
    OLLAMA_ENABLED: bool = False
    OLLAMA_HOST: str = "http://localhost:11434"

    # ── Worker (Celery) ─────────────────────────────────────
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"
    CELERY_TASK_TIME_LIMIT: int = 900        # 单任务硬超时（秒）
    CELERY_VISIBILITY_TIMEOUT: int = 3600    # ≥ 单步最长耗时×2，Redis 队列必设
    CELERY_MAX_TASKS_PER_CHILD: int = 50     # worker 子进程回收阈值
    # 上传后是否投递异步预处理链；broker 不可用时仅记日志，不影响上传
    CELERY_ASYNC_INGEST: bool = True
    # 单份日志写入向量库的证据块上限：CPU 上 BGE 约 4 块/秒，
    # 2000 块要 8 分钟（V4 实测），300 块约 1 分钟且信息量足够
    LOG_INDEX_MAX_CHUNKS: int = 300

    # ── Object storage ───────────────────────────────────────
    # 预签名 URL 有效期：15 分钟（文档 P3.4 口径）；桶必须私有
    MINIO_PRESIGN_TTL_SECONDS: int = 900
    # 黄金集证据快照：独立桶，**不受日志 ILM 清理影响**——快照的作用正是让样本
    # 在原始日志过期之后仍可重放，跟日志放同一个桶等于白做。
    MINIO_SNAPSHOT_BUCKET: str = "replay-snapshots"
    # 快照本地回退目录（MinIO 不可用时用；单机开发无需对象存储即可跑通）
    SNAPSHOT_DIR: str = "data/replay_snapshots"

    # ── Mobile Handoff（手机现场采集 → 电脑继续；内部试点，冻结新增能力） ──
    # 草稿包含摘要/OCR/元数据，一次性领取码只保存加盐慢哈希。以下值由服务层
    # 在每次调用时读取环境变量并校验；非法/越界值记 warning 后回落安全默认值。
    MOBILE_HANDOFF_TTL_SECONDS: int = 900          # 有效期（秒）：1..86400，默认 15 分钟
    MOBILE_HANDOFF_CODE_LENGTH: int = 6            # 数字领取码位数：6..12
    MOBILE_HANDOFF_MAX_ATTEMPTS: int = 5           # 单张最大错码次数：1..20，达到后锁死需撤销重发
    # 终态（claimed/revoked/expired）记录自终态时间起的保留期（秒）：0..31536000，默认 7 天
    MOBILE_HANDOFF_RETAIN_SECONDS: int = 604800

    # ── Security ─────────────────────────────────────────────
    SECRET_KEY: str = "CHANGE_ME_IN_PRODUCTION_GENERATE_RANDOM_64_CHAR"
    # JWT 签名密钥：无默认值；缺失/弱值会让认证服务启动失败。
    JWT_SECRET: str = ""
    RATE_LIMIT_ENABLED: bool = False
    # 令牌桶容量按每分钟配额设置：全局所有客户端合计，避免正常页面并发被误限
    RATE_LIMIT_PER_MINUTE: int = 6000
    RATE_LIMIT_PATH_PER_MINUTE: int = 120
    RATE_LIMIT_IP_PER_MINUTE: int = 300
    LOG_DESENSITIZE_ENABLED: bool = False

    # ── Monitoring ───────────────────────────────────────────
    PROMETHEUS_METRICS_ENABLED: bool = False

    @field_validator("DEBUG", "MILVUS_ENABLED", "MINIO_ENABLED", "OLLAMA_ENABLED",
                     "MINIO_SECURE", "RATE_LIMIT_ENABLED", "LOG_DESENSITIZE_ENABLED",
                     "PROMETHEUS_METRICS_ENABLED", "EMBEDDING_HASH_FALLBACK",
                     "KNOWLEDGE_INDEX_ASYNC", mode="before")
    @classmethod
    def parse_bool(cls, v: object) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes", "on")
        return bool(v)

    @field_validator("MILVUS_PORT", "MILVUS_DIM", "EMBEDDING_BATCH_SIZE", "EMBEDDING_DIM",
                     "MAX_UPLOAD_MB", "MAX_DECOMPRESSED_MB", "MAX_DECOMPRESSION_RATIO",
                     "MAX_ARCHIVE_ENTRIES", "MAX_PARSE_LINES", "MAX_ANALYSIS_CHARS",
                     "CLIENT_LOG_RATE_LIMIT_PER_MIN",
                     "RATE_LIMIT_PER_MINUTE", "RATE_LIMIT_PATH_PER_MINUTE",
                     "RATE_LIMIT_IP_PER_MINUTE", mode="before")
    @classmethod
    def parse_int(cls, v: object) -> int:
        if isinstance(v, int):
            return v
        if isinstance(v, str):
            return int(v.strip())
        if isinstance(v, float):
            return int(v)
        return int(bool(v))

    @field_validator("MOBILE_HANDOFF_TTL_SECONDS", "MOBILE_HANDOFF_CODE_LENGTH",
                     "MOBILE_HANDOFF_MAX_ATTEMPTS", "MOBILE_HANDOFF_RETAIN_SECONDS",
                     mode="before")
    @classmethod
    def parse_mobile_handoff_int(cls, v: object, info) -> int:
        # 配置笔误不应让整个服务起不来：与服务层运行时读取共用同一套回落规则。
        return _bounded_mobile_handoff_int(info.field_name, v)


# 取值边界：默认值直接引用 Settings 字段默认值，避免两处维护漂移。
MOBILE_HANDOFF_LIMITS = {
    "MOBILE_HANDOFF_TTL_SECONDS": (1, 86400),
    "MOBILE_HANDOFF_CODE_LENGTH": (6, 12),
    "MOBILE_HANDOFF_MAX_ATTEMPTS": (1, 20),
    "MOBILE_HANDOFF_RETAIN_SECONDS": (0, 365 * 86400),
}


def _bounded_mobile_handoff_int(name: str, raw: object) -> int:
    default = int(Settings.model_fields[name].default)
    minimum, maximum = MOBILE_HANDOFF_LIMITS[name]
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("[mobile-handoff] %s=%r 非法，使用默认值 %s", name, raw, default)
        return default
    if value < minimum or value > maximum:
        logger.warning(
            "[mobile-handoff] %s=%r 超出范围 [%s, %s]，使用默认值 %s",
            name,
            raw,
            minimum,
            maximum,
            default,
        )
        return default
    return value


def mobile_handoff_env_int(name: str) -> int:
    """按次读取并校验移动交接环境变量；非法/越界回落默认值。"""
    return _bounded_mobile_handoff_int(name, os.getenv(name))


settings = Settings()
