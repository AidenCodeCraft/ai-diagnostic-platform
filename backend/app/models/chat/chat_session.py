from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Integer, String, Text

from app.database.base import Base


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id = Column(Integer, primary_key=True)
    title = Column(String(200), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    log_id = Column(Integer, ForeignKey("logs.id"), nullable=True)
    model = Column(String(50), nullable=True)
    is_pinned = Column(Boolean, default=False, nullable=False)  # 侧栏置顶
    context = Column(JSON, nullable=True)  # { last_analysis: {...}, analysis_mode: 'chat'|'diagnose' }
    # 软删除标记：用户在对话界面「删除」只置位该字段（后台管理显示为「已弃用」），
    # 物理删除只能由后台管理在系统参数允许时执行。
    is_deleted = Column(Boolean, default=False, nullable=False, index=True)
    deleted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("chat_sessions.id"), nullable=False)
    role = Column(String(20), nullable=False)  # user / assistant / system
    content = Column(Text, nullable=False)
    # 实际生成该回答的模型标识（provider/model）。老消息为空时由前端回退到会话模型。
    model = Column(String(120), nullable=True)
    sources = Column(JSON, nullable=True)
    thinking = Column(JSON, nullable=True)  # { text: str, elapsed: int }
    feedback = Column(String(10), nullable=True)  # null / 'like' / 'dislike'
    # 编辑重发的版本历史：[{ content, sources?, thinking? }, ...]（content 始终等于当前版本）
    versions = Column(JSON, nullable=True)
    active_version = Column(Integer, nullable=True)  # versions 中当前展示的下标
    # 提问附带的截图 id 列表（chat_images.id）：历史消息据此回显缩略图
    image_ids = Column(JSON, nullable=True)
    # 消息状态：ok（默认）/ pending（分析进行中）/ failed（失败或超时，可重试）
    status = Column(String(20), nullable=False, default="ok")
    error_message = Column(Text, nullable=True)
    # 附件分析消息关联的分析任务与日志，用于刷新后恢复轮询/重试
    analysis_id = Column(Integer, nullable=True)
    log_id = Column(Integer, nullable=True)
    # 上传幂等键：前端在发起上传前生成并随消息落库，刷新后可据此找回日志
    request_id = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
