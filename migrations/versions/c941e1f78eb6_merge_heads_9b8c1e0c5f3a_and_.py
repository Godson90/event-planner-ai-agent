"""merge heads 9b8c1e0c5f3a and a1b2c3d4e5f6

Revision ID: c941e1f78eb6
Revises: 9b8c1e0c5f3a, a1b2c3d4e5f6
Create Date: 2025-11-28 13:43:37.679792

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c941e1f78eb6'
down_revision = ('9b8c1e0c5f3a', 'a1b2c3d4e5f6')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
