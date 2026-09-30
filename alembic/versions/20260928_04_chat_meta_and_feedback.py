"""Store answer metadata (versions, timings) and per-user answer feedback."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20260928_04"
down_revision = "20260928_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_messages",
        sa.Column(
            "meta_json",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_table(
        "chat_feedback",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "message_id",
            sa.Uuid(),
            sa.ForeignKey("chat_messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("rating", sa.String(8), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("message_id", "owner_id"),
        sa.CheckConstraint("rating IN ('up', 'down')", name="ck_chat_feedback_rating"),
    )
    op.create_index("ix_chat_feedback_rating", "chat_feedback", ["rating"])


def downgrade() -> None:
    op.drop_index("ix_chat_feedback_rating", table_name="chat_feedback")
    op.drop_table("chat_feedback")
    op.drop_column("chat_messages", "meta_json")
