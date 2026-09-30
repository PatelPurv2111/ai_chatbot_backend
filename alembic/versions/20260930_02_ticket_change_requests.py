"""Controlled ticket changes: drafts, approvals and applied writes."""

import sqlalchemy as sa

from alembic import op

revision = "20260930_02"
down_revision = "20260930_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ticket_change_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("ticket_id", sa.String(64), nullable=False),
        sa.Column("ticket_subject", sa.String(500), nullable=False),
        sa.Column("customer_id", sa.String(255), nullable=False),
        sa.Column("site_id", sa.String(255), nullable=False),
        sa.Column("category", sa.String(128), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("previous_value", sa.String(128)),
        sa.Column("reason", sa.Text()),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("created_by_name", sa.String(255)),
        sa.Column("created_via", sa.String(32), nullable=False),
        sa.Column("idempotency_key", sa.String(128)),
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
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("decided_by", sa.String(255)),
        sa.Column("decided_by_name", sa.String(255)),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decision_note", sa.Text()),
        sa.Column("applied_by", sa.String(255)),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text()),
        sa.Column(
            "retryable", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("reverts_id", sa.Uuid(), sa.ForeignKey("ticket_change_requests.id")),
        sa.Column(
            "reverted_by_id", sa.Uuid(), sa.ForeignKey("ticket_change_requests.id")
        ),
        # One key per author: a resubmitted draft returns the first change.
        sa.UniqueConstraint("created_by", "idempotency_key"),
    )
    op.create_index(
        "ix_ticket_change_requests_ticket", "ticket_change_requests", ["ticket_id"]
    )
    op.create_index(
        "ix_ticket_change_requests_status", "ticket_change_requests", ["status"]
    )
    op.create_index(
        "ix_ticket_change_requests_created_by",
        "ticket_change_requests",
        ["created_by", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ticket_change_requests_created_by", table_name="ticket_change_requests"
    )
    op.drop_index(
        "ix_ticket_change_requests_status", table_name="ticket_change_requests"
    )
    op.drop_index(
        "ix_ticket_change_requests_ticket", table_name="ticket_change_requests"
    )
    op.drop_table("ticket_change_requests")
