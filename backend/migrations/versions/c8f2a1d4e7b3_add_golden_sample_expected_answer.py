"""add golden_samples.expected_answer

黄金集作为「考卷」必须自带标准答案，否则无法判定模型回答对错。原表 24 列
里只有 `expected_conclusion`（结论分支）、`kb_expected`（应命中的章节），
没有任何「期望答案正文」列 —— 这是本次改造补上的结构性缺口。

注意：`down_revision` 选 `b7c4d2e9a1f3` 而非 `b2c3d4e5f6a7`。仓库里有两个
迁移文件复用了同一个 revision id `b2c3d4e5f6a7`（`add_profile_reject_fields`
与 `create_token_usage_table`），引用它会触发 alembic 的
"Revision ... is present more than once" 歧义告警。

Revision ID: c8f2a1d4e7b3
Revises: b7c4d2e9a1f3
Create Date: 2026-12-10
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c8f2a1d4e7b3"
down_revision: Union[str, None] = "b7c4d2e9a1f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "golden_samples" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("golden_samples")}
    if "expected_answer" in columns:
        return
    op.add_column("golden_samples", sa.Column("expected_answer", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "golden_samples" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("golden_samples")}
    if "expected_answer" not in columns:
        return
    op.drop_column("golden_samples", "expected_answer")
