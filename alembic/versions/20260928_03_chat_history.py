"""Give chat sessions an owner and title; store tool calls and citations."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20260928_03"
down_revision = "20260928_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No chat existed before this phase; old rows would have no owner.
    op.execute("DELETE FROM chat_sessions")
    op.add_column(
        "chat_sessions", sa.Column("owner_id", sa.String(255), nullable=False)
    )
    op.add_column("chat_sessions", sa.Column("title", sa.String(200), nullable=False))
    op.add_column(
        "chat_sessions",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.alter_column("chat_sessions", "created_at", nullable=False)
    op.create_index(
        "ix_chat_sessions_owner_updated", "chat_sessions", ["owner_id", "updated_at"]
    )

    op.alter_column("chat_messages", "session_id", nullable=False)
    op.alter_column("chat_messages", "created_at", nullable=False)
    for column in ("tool_calls_json", "citations_json"):
        op.add_column(
            "chat_messages",
            sa.Column(
                column,
                postgresql.JSONB(),
                server_default=sa.text("'[]'::jsonb"),
                nullable=False,
            ),
        )
    op.add_column("chat_messages", sa.Column("model", sa.String(128)))


def downgrade() -> None:
    op.drop_column("chat_messages", "model")
    op.drop_column("chat_messages", "citations_json")
    op.drop_column("chat_messages", "tool_calls_json")
    op.alter_column("chat_messages", "created_at", nullable=True)
    op.alter_column("chat_messages", "session_id", nullable=True)
    op.drop_index("ix_chat_sessions_owner_updated", table_name="chat_sessions")
    op.drop_column("chat_sessions", "updated_at")
    op.drop_column("chat_sessions", "title")
    op.drop_column("chat_sessions", "owner_id")
    op.alter_column("chat_sessions", "created_at", nullable=True)
