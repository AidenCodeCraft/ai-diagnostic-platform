"""add reject fields to knowledge_diagnosis_profiles

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-02

为诊断剧本保留「驳回留痕」用的两列（历史迁移，当前业务已不再使用：
自进化候选审核按产品决策下线，反馈驳回状态落在 answer_feedbacks 表）：
`reject_reason` 记录驳回原因，`rejected_at` 记录驳回时间。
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
