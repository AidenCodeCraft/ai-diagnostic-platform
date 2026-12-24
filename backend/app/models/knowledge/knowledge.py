from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import relationship

from app.database.base import Base


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"

    id = Column(Integer, primary_key=True)
    title = Column(String(200), nullable=False)
    category = Column(String(100), nullable=True)
    content = Column(Text, nullable=False)
    source = Column(String(200), nullable=True)
    doc_type = Column(String(50), default="manual")
    parent_id = Column(Integer, ForeignKey("knowledge_documents.id"), nullable=True)  # 文件夹层级
    status = Column(String(50), default="active")
    is_pinned = Column(Boolean, default=False)
    # 运营人工复核时间：用于区分“最后编辑”与“最后验证有效”，旧数据为空表示未验证。
    last_verified_at = Column(DateTime, nullable=True)
    vector_id = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # 文档包含的图片（selectin 自动随文档加载，避免懒加载在会话关闭后失效）
    images = relationship(
        "KnowledgeImage",
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="KnowledgeImage.position",
        lazy="selectin",
    )


class KnowledgeImage(Base):
    """知识库图片 — 图片的物理载体 + 与文档/章节的关联锚点。"""

    __tablename__ = "knowledge_images"

    id = Column(Integer, primary_key=True)
    doc_id = Column(
        Integer,
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    # 存储键：MinIO object key 或本地相对路径（相对 KNOWLEDGE_IMAGE_DIR）
    storage_key = Column(String(500), nullable=False)
    # 图注 / alt 文本（语义锚点，参与检索匹配）
    caption = Column(String(500), nullable=True)
    # 图片所在的 Markdown 标题/章节锚点
    anchor = Column(String(300), nullable=True)
    # 图片在文档中的出现顺序
    position = Column(Integer, default=0)
    # 图片前后上下文文本（用于向量匹配/校验）
    context_text = Column(Text, nullable=True)
    mime_type = Column(String(100), default="image/png")
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)
    size_bytes = Column(Integer, default=0)
    sha256 = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    document = relationship("KnowledgeDocument", back_populates="images")

    @property
    def url(self) -> str:
        """本平台可访问的图片 URL（由后端流式端点提供）。"""
        return f"/api/v1/knowledge/images/{self.id}"


class KnowledgeImageFeedback(Base):
    """逐图反馈 — 用户标记「不相关」后用于降权，逐步提升关联准确度。"""

    __tablename__ = "knowledge_image_feedbacks"

    id = Column(Integer, primary_key=True)
    image_id = Column(
        Integer,
        ForeignKey("knowledge_images.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    feedback = Column(String(20), nullable=False)  # 'irrelevant'
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class KnowledgeDiagnosisProfile(Base):
    """知识库「诊断剧本」— 让知识条目可执行地驱动日志检索与判定。

    与 KnowledgeDocument 1:1。自进化候选复用同表（status=draft, source=ai_candidate）。
    """

    __tablename__ = "knowledge_diagnosis_profiles"

    id = Column(Integer, primary_key=True)
    doc_id = Column(
        Integer,
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    symptom = Column(Text, nullable=True)
    environment = Column(String(300), nullable=True)
    # 要搜的日志关键词 / 正则 / 排除正则（JSON list[str]）
    log_keywords = Column(JSON, default=list)
    log_patterns = Column(JSON, default=list)
    negative_patterns = Column(JSON, default=list)
    # 命中后如何判定（如版本号格式）
    expected = Column(Text, nullable=True)
    root_cause = Column(Text, nullable=True)
    solution = Column(Text, nullable=True)
    # 可信度（自进化权重）
    confidence = Column(Float, default=0.8)
    status = Column(String(20), default="active")  # draft / active / archived(rejected)
    source = Column(String(20), default="manual")  # manual / ai_candidate
    # 审核驳回留痕：status 置 archived 而不是删除行，驳回后可回溯原因
    reject_reason = Column(Text, nullable=True)
    rejected_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class KnowledgeSection(Base):
    """知识条目的分节 — 带稳定章节键与行号范围，供 AI 精确定位。"""

    __tablename__ = "knowledge_sections"

    id = Column(Integer, primary_key=True)
    doc_id = Column(
        Integer,
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    section_key = Column(String(100), nullable=False)
    title = Column(String(300), nullable=False)
    level = Column(Integer, default=2)
    start_line = Column(Integer, default=0)
    end_line = Column(Integer, default=0)
    content = Column(Text, nullable=True)
    position = Column(Integer, default=0)


class KnowledgeDocumentMeta(Base):
    """知识条目元信息 — 模板、质量分、内容哈希、特征点等。"""

    __tablename__ = "knowledge_document_metas"

    id = Column(Integer, primary_key=True)
    doc_id = Column(
        Integer,
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    quality_score = Column(Float, default=0.0)
    content_hash = Column(String(64), nullable=True)
    template_key = Column(String(50), nullable=True)
    # 特征点（城市/设备类型/版本等），供检索与反问槽位使用
    features = Column(JSON, default=dict)
    normalized_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


# 知识文档索引状态（「审核通过/入库」只代表内容落库，不代表可被检索）
INDEX_STATE_PENDING = "pending"   # 已入队/尝试中，尚无定论
INDEX_STATE_INDEXED = "indexed"   # 索引建立成功，可被检索
INDEX_STATE_FAILED = "failed"     # 索引失败，保留脱敏错误摘要，可重试
INDEX_STATE_VALUES = (INDEX_STATE_PENDING, INDEX_STATE_INDEXED, INDEX_STATE_FAILED)


class KnowledgeIndexState(Base):
    """文档索引状态 — 独立新表，避免给已存在的 knowledge_documents 补列。

    doc_id 唯一；每个文档至多一行。旧数据/种子数据没有该行时，文档 API 返回
    index_state=null（未记录），不会谎报为 indexed。
    """

    __tablename__ = "knowledge_index_states"

    id = Column(Integer, primary_key=True)
    doc_id = Column(
        Integer,
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    state = Column(String(20), nullable=False, default=INDEX_STATE_PENDING)
    # 脱敏后的错误摘要（凭证/令牌已抹去，长度截断）
    last_error = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
