from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.logging_config import get_logger
from app.database.base import Base
import app.models  # noqa: F401 - 导入全部 ORM 模型，确保 create_all 能看到所有表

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


def init_db() -> None:
    """按 ORM 模型创建缺失的表；这是未上线阶段唯一的建表入口。"""
    logger.debug("Initializing database tables from ORM metadata...")
    Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_session():
    logger.debug("Creating new DB session")
    return SessionLocal()
