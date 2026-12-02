"""create answer feedbacks table

Revision ID: a1b2c3d4e5f6
Revises: e7f1a2b3c4d5
Create Date: 2026-12-02

回答反馈记录表：一行承载一次用户反馈。

- `kind='helpful'`：用户点了「有帮助」，直接计入质量统计。
- `kind='not_helpful'`：用户点了「无帮助」并提交了类型（+ 可选文本），
  同时进入内容审核队列（`status='pending'`）。
- `type_code` 存枚举 code、`type_label` 留展示名快照，新增类型不影响历史数据。
- `question` / `answer_excerpt` 是提交时的上下文快照：会话被软删除或消息被
  编辑重发后，审核页与统计页仍然拿得到当时的提问与回答。
- 审核通过时记录所选知识库路径（`knowledge_parent_id` / `knowledge_path_label`）。

runtime 由 `Base.metadata.create_all` 兜底建表，本迁移用于需要在 Postgres 上
显式管理的部署。
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "e7f1a2b3c4d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "answer_feedbacks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id", sa.Integer(), sa.ForeignKey("chat_sessions.id"), nullable=True
        ),
        sa.Column(
            "message_id", sa.Integer(), sa.ForeignKey("chat_messages.id"), nullable=True
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column(
            "kind", sa.String(20), nullable=False, server_default="not_helpful"
        ),
        sa.Column("type_code", sa.String(40), nullable=True),
        sa.Column("type_label", sa.String(50), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("question", sa.Text(), nullable=True),
        sa.Column("answer_excerpt", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("knowledge_parent_id", sa.Integer(), nullable=True),
        sa.Column("knowledge_path_label", sa.String(500), nullable=True),
        sa.Column("knowledge_doc_id", sa.Integer(), nullable=True),
        sa.Column("reviewed_by", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_answer_feedbacks_session_id", "answer_feedbacks", ["session_id"])
    op.create_index("ix_answer_feedbacks_user_id", "answer_feedbacks", ["user_id"])
    op.create_index("ix_answer_feedbacks_kind", "answer_feedbacks", ["kind"])
    op.create_index("ix_answer_feedbacks_type_code", "answer_feedbacks", ["type_code"])
    op.create_index("ix_answer_feedbacks_status", "answer_feedbacks", ["status"])
    op.create_index("ix_answer_feedbacks_created_at", "answer_feedbacks", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_answer_feedbacks_created_at", table_name="answer_feedbacks")
    op.drop_index("ix_answer_feedbacks_status", table_name="answer_feedbacks")
    op.drop_index("ix_answer_feedbacks_type_code", table_name="answer_feedbacks")
    op.drop_index("ix_answer_feedbacks_kind", table_name="answer_feedbacks")
    op.drop_index("ix_answer_feedbacks_user_id", table_name="answer_feedbacks")
    op.drop_index("ix_answer_feedbacks_session_id", table_name="answer_feedbacks")
    op.drop_table("answer_feedbacks")
