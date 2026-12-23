from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class ClientLogEntrySchema(BaseModel):
    """Schema for a single frontend client log entry."""

    id: str = Field(..., max_length=64)
    timestamp: datetime                      # 前后端统一使用 ISO 8601
    level: int = Field(..., ge=0, le=5)
    category: str = Field(..., max_length=32)
    message: str = Field(..., max_length=10000)
    context: Optional[Dict[str, Any]] = None
    tags: Optional[List[str]] = None


class ClientLogBatchRequest(BaseModel):
    """Request schema for batch client log ingestion."""

    entries: List[ClientLogEntrySchema] = Field(..., min_length=1, max_length=200)

    @model_validator(mode="after")
    def _limit_total_message_bytes(self) -> "ClientLogBatchRequest":
        if sum(len(entry.message.encode("utf-8")) for entry in self.entries) > 2 * 1024 * 1024:
            raise ValueError("单批日志正文总大小不能超过 2MB")
        return self
