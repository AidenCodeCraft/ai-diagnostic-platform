from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.logging_config import get_logger
from app.database.base import Base
from app.models import User, LoginAttempt, ApiKey  # noqa: F401
from app.models import ChatSession, ChatMessage, AgentTask, AnswerFeedback  # noqa: F401
from app.models import Log, Analysis  # noqa: F401
from app.models import (  # noqa: F401
    KnowledgeDocument, KnowledgeImage, KnowledgeImageFeedback, KnowledgeDiagnosisProfile,
    KnowledgeSection, KnowledgeDocumentMeta,
)
from app.models import (  # noqa: F401
    ClientLogEntry, AdminAuditLog,
)

logger = get_logger(__name__)

engine_kwargs = {}
if not settings.DATABASE_URL.startswith("sqlite"):
    # 高并发下默认池（5+10）不够用；SQLite（测试）不支持这些参数
    engine_kwargs = {
        "pool_size": int(getattr(settings, "DB_POOL_SIZE", 20)),
        "max_overflow": int(getattr(settings, "DB_MAX_OVERFLOW", 60)),
        "pool_recycle": int(getattr(settings, "DB_POOL_RECYCLE", 1800)),
        "pool_pre_ping": True,
    }

engine = create_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    **engine_kwargs,
)
logger.info("Database engine created: %s", settings.DATABASE_URL.split("@")[-1] if "@" in settings.DATABASE_URL else "local")

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


def _apply_compat_migrations() -> None:
    """兼容性补列：create_all 只建新表，不会给已有表补列。

    对没有 alembic 基线的部署（早期用 create_all 建库）做幂等补列，
    避免新增字段导致线上 500。生产仍建议使用 Alembic 管理迁移。
    """
    from sqlalchemy import inspect, text

    # (表名, 列名, 列定义) —— 与 migrations/versions 的增量迁移保持同步
    patches = [
        ("chat_sessions", "is_pinned", "BOOLEAN DEFAULT FALSE NOT NULL"),
        ("chat_sessions", "is_deleted", "BOOLEAN DEFAULT FALSE NOT NULL"),
        ("chat_sessions", "deleted_at", "TIMESTAMP WITH TIME ZONE"),
        ("chat_messages", "versions", "JSON"),
        ("chat_messages", "active_version", "INTEGER"),
        ("chat_messages", "image_ids", "JSON"),
        ("chat_messages", "status", "VARCHAR(20) DEFAULT 'ok' NOT NULL"),
        ("chat_messages", "error_message", "TEXT"),
        ("chat_messages", "analysis_id", "INTEGER"),
        ("chat_messages", "log_id", "INTEGER"),
        ("chat_messages", "request_id", "VARCHAR(64)"),
        ("analyses", "request_id", "VARCHAR(64)"),
        ("logs", "request_id", "VARCHAR(64)"),
        ("users", "theme", "VARCHAR(20)"),
        ("users", "permissions", "JSON"),
        ("knowledge_diagnosis_profiles", "reject_reason", "TEXT"),
        ("knowledge_diagnosis_profiles", "rejected_at", "TIMESTAMP WITHOUT TIME ZONE"),
        # 黄金集标准答案：考卷必须自带答案，否则无法判定回答对错
        ("golden_samples", "expected_answer", "TEXT"),
    ]

    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        for table, column, ddl in patches:
            if table not in tables:
                continue
            columns = {c["name"] for c in inspector.get_columns(table)}
            if column in columns:
                continue
            with engine.begin() as conn:
                if engine.dialect.name == "postgresql":
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ddl}"))
                else:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            logger.info("Applied compatibility migration: %s.%s", table, column)
    except Exception as exc:  # noqa: BLE001 - 补列失败不阻断启动
        logger.warning("Compatibility migration failed: %s", exc)


def _apply_retired_module_migrations() -> None:
    """移除已下线的「组织与成员」「项目管理」模块留下的列与表。

    这两个模块（organizations / organization_members / projects）从未有真实业务
    数据，产品上直接删除。对其派生列做幂等清理：先 drop 引用列再 drop 表，
    避免历史库里残留外键把后续 DELETE 卡住。
    """
    from sqlalchemy import inspect, text

    dropped_columns = [
        ("chat_sessions", "project_id"),
        ("knowledge_documents", "project_id"),
        ("logs", "project_id"),
        ("users", "organization_id"),
    ]
    dropped_tables = ["organization_members", "organizations", "projects"]

    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        for table, column in dropped_columns:
            if table not in tables:
                continue
            columns = {c["name"] for c in inspector.get_columns(table)}
            if column not in columns:
                continue
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}"))
            logger.info("Dropped retired column: %s.%s", table, column)
        for table in dropped_tables:
            if table not in tables:
                continue
            with engine.begin() as conn:
                conn.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            logger.info("Dropped retired table: %s", table)
    except Exception as exc:  # noqa: BLE001 - 清理失败不阻断启动
        logger.warning("Retired module cleanup failed: %s", exc)


def init_db() -> None:
    logger.debug("Initializing database tables...")
    Base.metadata.create_all(bind=engine)
    _apply_compat_migrations()
    _apply_retired_module_migrations()


def get_db():
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_session():
    init_db()
    logger.debug("Creating new DB session")
    return SessionLocal()
