"""Index the most recent messages in a chat session."""

from alembic import op

revision = "20261217_01"
down_revision = "20261005_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_chat_messages_session_created_id",
        "chat_messages",
        ["session_id", "created_at", "id"],
    )
    op.drop_index("ix_chat_messages_session_id", table_name="chat_messages")


def downgrade() -> None:
    op.create_index("ix_chat_messages_session_id", "chat_messages", ["session_id"])
    op.drop_index("ix_chat_messages_session_created_id", table_name="chat_messages")
