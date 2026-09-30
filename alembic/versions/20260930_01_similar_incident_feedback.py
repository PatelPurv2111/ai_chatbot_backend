"""Feedback on similar-incident suggestions."""

import sqlalchemy as sa

from alembic import op

revision = "20260930_01"
down_revision = "20260928_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "similar_incident_feedback",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("ticket_id", sa.String(64), nullable=False),
        sa.Column("suggested_ticket_id", sa.String(64), nullable=False),
        sa.Column("useful", sa.Boolean(), nullable=False),
        sa.Column("score", sa.Float()),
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
        sa.UniqueConstraint("owner_id", "ticket_id", "suggested_ticket_id"),
    )
    op.create_index(
        "ix_similar_incident_feedback_ticket",
        "similar_incident_feedback",
        ["ticket_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_similar_incident_feedback_ticket", table_name="similar_incident_feedback"
    )
    op.drop_table("similar_incident_feedback")
