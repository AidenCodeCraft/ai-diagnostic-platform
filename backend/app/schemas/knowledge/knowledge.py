from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class KnowledgeCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str
    category: Optional[str] = Field(default=None, max_length=100)
    source: Optional[str] = Field(default=None, max_length=200)
    doc_type: str = Field(default="manual", max_length=50)
    parent_id: Optional[int] = None


class KnowledgeUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    content: Optional[str] = None
    category: Optional[str] = Field(default=None, max_length=100)
    source: Optional[str] = Field(default=None, max_length=200)
    doc_type: Optional[str] = Field(default=None, max_length=50)
    status: Optional[str] = Field(default=None, max_length=50)
    is_pinned: Optional[bool] = None


class KnowledgeImageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    doc_id: Optional[int] = None
    url: str
    caption: Optional[str] = None
    anchor: Optional[str] = None
    mime_type: str = "image/png"
    width: Optional[int] = None
    height: Optional[int] = None


class KnowledgeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    category: Optional[str] = None
    content: str
    source: Optional[str] = None
    doc_type: str
    status: str
    is_pinned: bool = False
    vector_id: Optional[str] = None
    quality_score: Optional[float] = None
    # 索引状态：pending / indexed / failed；null = 无状态记录（历史/种子数据）
    index_state: Optional[str] = None
    index_error: Optional[str] = None
    index_attempts: int = 0
    index_updated_at: Optional[datetime] = None
    images: List[KnowledgeImageResponse] = []
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class KnowledgeSearchResult(BaseModel):
    id: int
    title: str
    category: Optional[str] = None
    doc_type: str
    relevance_score: float = 0.0
    snippet: str = ""


class KnowledgeListResponse(BaseModel):
    items: List[KnowledgeResponse]
    total: int
    page: int = 1
    page_size: int = 20


class KnowledgeTreeNode(BaseModel):
    """Recursive tree node for folder/document hierarchy."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    doc_type: str
    category: Optional[str] = None
    updated_at: Optional[datetime] = None
    children: List["KnowledgeTreeNode"] = []


class KnowledgeTreeResponse(BaseModel):
    tree: List[KnowledgeTreeNode]
