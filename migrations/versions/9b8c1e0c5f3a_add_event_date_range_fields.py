"""Add event_date_mode and date range fields to Event

Revision ID: 9b8c1e0c5f3a
Revises: 376d7ad92d33
Create Date: 2025-11-26 17:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9b8c1e0c5f3a'
down_revision = '376d7ad92d33'
branch_labels = None
depends_on = None


def upgrade():
    """Add unified event date fields to events table."""
    with op.batch_alter_table('events', schema=None) as batch_op:
        batch_op.add_column(sa.Column('event_date_mode', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('event_start_date', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('event_end_date', sa.Date(), nullable=True))

    # Backfill existing rows: treat all as single-date events when tentative_date is present.
    conn = op.get_bind()
    events = conn.execute(sa.text("SELECT id, tentative_date FROM events")).fetchall()
    for row in events:
        mode = 'single'
        start_date = None
        end_date = None
        # For now, we simply mark mode as single; start/end remain NULL.
        conn.execute(
            sa.text(
                "UPDATE events SET event_date_mode = :mode, event_start_date = :start_date, "
                "event_end_date = :end_date WHERE id = :id"
            ),
            {"mode": mode, "start_date": start_date, "end_date": end_date, "id": row.id},
        )


def downgrade():
    """Drop unified event date fields from events table."""
    with op.batch_alter_table('events', schema=None) as batch_op:
        batch_op.drop_column('event_end_date')
        batch_op.drop_column('event_start_date')
        batch_op.drop_column('event_date_mode')
