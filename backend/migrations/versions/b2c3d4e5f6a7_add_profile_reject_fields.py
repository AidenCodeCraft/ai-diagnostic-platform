"""add reject fields to knowledge_diagnosis_profiles

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-02

审核驳回从「物理删除」改为「软删除留痕」：

- `status='archived'` 表示该诊断剧本（自进化候选）已被驳回，
  行保留在库中，审核队列里仍以「已驳回」状态展示。
- `reject_reason` / `rejected_at` 记录驳回原因与时间，供审核页回显。

对应业务改动见 `KnowledgeProfileService.reject()` 与
`FeedbackService._distill_rows()`。
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "knowledge_diagnosis_profiles",
        sa.Column("reject_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "knowledge_diagnosis_profiles",
        sa.Column("rejected_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("knowledge_diagnosis_profiles", "rejected_at")
    op.drop_column("knowledge_diagnosis_profiles", "reject_reason")
