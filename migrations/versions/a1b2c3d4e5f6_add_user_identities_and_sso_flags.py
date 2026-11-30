"""Add user_identities table and SSO flags on users

Revision ID: a1b2c3d4e5f6
Revises: 9c5c1b8b2c2e
Create Date: 2025-11-26 19:55:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a1b2c3d4e5f6"
down_revision = "9c5c1b8b2c2e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add SSO-related flags to users
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "primary_email_verified",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "sso_only",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )

    # Create user_identities table
    op.create_table(
        "user_identities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_login", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("provider", "subject", name="uq_user_identities_provider_subject"),
    )

    op.create_index(
        op.f("ix_user_identities_user_id"),
        "user_identities",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    # Drop user_identities table
    op.drop_index(op.f("ix_user_identities_user_id"), table_name="user_identities")
    op.drop_table("user_identities")

    # Drop SSO-related flags from users
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("sso_only")
        batch_op.drop_column("primary_email_verified")
