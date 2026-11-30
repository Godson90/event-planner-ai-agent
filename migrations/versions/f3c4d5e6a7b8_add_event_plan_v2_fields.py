"""add EventPlanV2 structured output fields to events

Revision ID: f3c4d5e6a7b8
Revises: 691827ed51cf
Create Date: 2026-04-01 11:05:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f3c4d5e6a7b8'
down_revision = '691827ed51cf'
branch_labels = None
depends_on = None


def _get_column_names(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return {col['name'] for col in inspector.get_columns(table_name)}


def upgrade() -> None:
    existing = _get_column_names('events')

    with op.batch_alter_table('events', schema=None) as batch_op:
        if 'plan_json' not in existing:
            batch_op.add_column(sa.Column('plan_json', sa.JSON(), nullable=True))
        if 'quality_gates' not in existing:
            batch_op.add_column(sa.Column('quality_gates', sa.JSON(), nullable=True))
        if 'quality_score' not in existing:
            batch_op.add_column(sa.Column('quality_score', sa.Float(), nullable=True))
        if 'revision_count' not in existing:
            batch_op.add_column(
                sa.Column('revision_count', sa.Integer(), nullable=False, server_default='0')
            )
        if 'last_stage' not in existing:
            batch_op.add_column(sa.Column('last_stage', sa.String(length=64), nullable=True))


def downgrade() -> None:
    existing = _get_column_names('events')

    with op.batch_alter_table('events', schema=None) as batch_op:
        if 'last_stage' in existing:
            batch_op.drop_column('last_stage')
        if 'revision_count' in existing:
            batch_op.drop_column('revision_count')
        if 'quality_score' in existing:
            batch_op.drop_column('quality_score')
        if 'quality_gates' in existing:
            batch_op.drop_column('quality_gates')
        if 'plan_json' in existing:
            batch_op.drop_column('plan_json')
