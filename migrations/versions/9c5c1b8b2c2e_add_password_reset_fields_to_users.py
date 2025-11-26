"""Add password reset fields to users

Revision ID: 9c5c1b8b2c2e
Revises: 376d7ad92d33
Create Date: 2025-11-25 17:05:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "9c5c1b8b2c2e"
down_revision = "376d7ad92d33"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("password_reset_token", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("password_reset_sent_at", sa.DateTime(), nullable=True))
        batch_op.create_index(batch_op.f("ix_users_password_reset_token"), ["password_reset_token"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_users_password_reset_token"))
        batch_op.drop_column("password_reset_sent_at")
        batch_op.drop_column("password_reset_token")
