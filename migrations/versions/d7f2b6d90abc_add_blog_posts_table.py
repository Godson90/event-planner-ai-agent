"""Add blog_posts table

Revision ID: d7f2b6d90abc
Revises: c941e1f78eb6
Create Date: 2025-11-28 18:50:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "d7f2b6d90abc"
down_revision = "c941e1f78eb6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create blog_posts table for public blog articles."""
    op.create_table(
        "blog_posts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("summary", sa.String(length=512), nullable=True),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=False),
        sa.Column(
            "is_published",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )

    # Indexes to match SQLAlchemy model (unique slug, filter/sort helpers)
    op.create_index(
        op.f("ix_blog_posts_slug"),
        "blog_posts",
        ["slug"],
        unique=True,
    )
    op.create_index(
        op.f("ix_blog_posts_published_at"),
        "blog_posts",
        ["published_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_blog_posts_is_published"),
        "blog_posts",
        ["is_published"],
        unique=False,
    )


def downgrade() -> None:
    """Drop blog_posts table and associated indexes."""
    op.drop_index(op.f("ix_blog_posts_is_published"), table_name="blog_posts")
    op.drop_index(op.f("ix_blog_posts_published_at"), table_name="blog_posts")
    op.drop_index(op.f("ix_blog_posts_slug"), table_name="blog_posts")
    op.drop_table("blog_posts")
