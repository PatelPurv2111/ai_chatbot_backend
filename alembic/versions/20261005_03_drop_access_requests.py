"""Drop self-service access requests: leads now create accounts themselves."""

import sqlalchemy as sa

from alembic import op

revision = "20261005_03"
down_revision = "20261005_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("user_accounts", "pending")


def downgrade() -> None:
    op.add_column(
        "user_accounts",
        sa.Column(
            "pending", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
