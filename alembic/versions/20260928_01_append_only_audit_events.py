"""Add audit context columns and make audit_events append-only."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20260928_01"
down_revision = "20260926_01"
branch_labels = None
depends_on = None

CONTEXT_COLUMNS = (
    ("resource_type", 64),
    ("resource_id", 255),
    ("customer_id", 255),
    ("site_id", 255),
    ("request_id", 128),
)


def upgrade() -> None:
    op.add_column(
        "audit_events",
        sa.Column("outcome", sa.String(32), nullable=False, server_default="success"),
    )
    op.alter_column("audit_events", "outcome", server_default=None)
    for name, length in CONTEXT_COLUMNS:
        op.add_column("audit_events", sa.Column(name, sa.String(length)))
    op.alter_column(
        "audit_events",
        "payload_json",
        type_=postgresql.JSONB(),
        postgresql_using="payload_json::jsonb",
    )
    op.execute("UPDATE audit_events SET created_at = now() WHERE created_at IS NULL")
    op.alter_column("audit_events", "created_at", nullable=False)
    op.create_index("ix_audit_events_actor_id", "audit_events", ["actor_id"])
    op.create_index("ix_audit_events_created_at", "audit_events", ["created_at"])

    op.execute(
        """
        CREATE FUNCTION audit_events_reject_change() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_events_append_only
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_reject_change()
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_events_no_truncate
        BEFORE TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION audit_events_reject_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_events_no_truncate ON audit_events")
    op.execute("DROP TRIGGER audit_events_append_only ON audit_events")
    op.execute("DROP FUNCTION audit_events_reject_change()")
    op.drop_index("ix_audit_events_created_at", table_name="audit_events")
    op.drop_index("ix_audit_events_actor_id", table_name="audit_events")
    op.alter_column("audit_events", "created_at", nullable=True)
    op.alter_column(
        "audit_events",
        "payload_json",
        type_=sa.Text(),
        postgresql_using="payload_json::text",
    )
    for name, _ in reversed(CONTEXT_COLUMNS):
        op.drop_column("audit_events", name)
    op.drop_column("audit_events", "outcome")
