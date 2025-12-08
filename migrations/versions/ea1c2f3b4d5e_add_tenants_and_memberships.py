"""Add tenants, tenant_memberships, and tenant_id on events

Revision ID: ea1c2f3b4d5e
Revises: c5d58ef55ab8
Create Date: 2025-12-07 21:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "ea1c2f3b4d5e"
down_revision = "c5d58ef55ab8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create tenants-related tables and tenant_id on events.

    This migration is intentionally conservative to preserve existing data:

    - Creates tenants and tenant_memberships tables.
    - Adds a nullable tenant_id column to events and indexes it.
    - Backfills tenant_id for existing events by creating a personal
      workspace tenant per distinct user_id and assigning their events to it.
    """

    # Create tenants table
    op.create_table(
        "tenants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column("region", sa.String(length=32), nullable=True),
        sa.Column("plan", sa.String(length=32), nullable=False, server_default="standard"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    op.create_index(op.f("ix_tenants_slug"), "tenants", ["slug"], unique=True)
    op.create_index(op.f("ix_tenants_region"), "tenants", ["region"], unique=False)
    op.create_index(op.f("ix_tenants_plan"), "tenants", ["plan"], unique=False)
    op.create_index(op.f("ix_tenants_is_active"), "tenants", ["is_active"], unique=False)

    # Create tenant_memberships table
    op.create_table(
        "tenant_memberships",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="viewer"),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_accessed_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("user_id", "tenant_id", name="uq_tenant_memberships_user_tenant"),
    )

    op.create_index(op.f("ix_tenant_memberships_user_id"), "tenant_memberships", ["user_id"], unique=False)
    op.create_index(op.f("ix_tenant_memberships_tenant_id"), "tenant_memberships", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_tenant_memberships_role"), "tenant_memberships", ["role"], unique=False)
    op.create_index(op.f("ix_tenant_memberships_is_default"), "tenant_memberships", ["is_default"], unique=False)

    # Add tenant_id to events (nullable initially for backward compatibility)
    with op.batch_alter_table("events", schema=None) as batch_op:
        batch_op.add_column(sa.Column("tenant_id", sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f("ix_events_tenant_id"), ["tenant_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_events_tenant_id_tenants", "tenants", ["tenant_id"], ["id"], ondelete="RESTRICT"
        )

    # Backfill tenant_id for existing events using a simple per-user mapping.
    conn = op.get_bind()

    # 1. Build a mapping user_id -> tenant_id, creating tenants and memberships
    existing_users = conn.execute(sa.text("SELECT DISTINCT id, username FROM users")).fetchall()

    user_to_tenant: dict[int, int] = {}

    def _make_slug(base_name: str) -> str:
        import re

        base = (base_name or "tenant").strip().lower() or "tenant"
        base = re.sub(r"[^a-z0-9]+", "-", base).strip("-") or "tenant"

        # Ensure uniqueness by appending a numeric suffix if needed
        candidate = base
        suffix = 1
        while True:
            row = conn.execute(
                sa.text("SELECT id FROM tenants WHERE slug = :slug"), {"slug": candidate}
            ).fetchone()
            if row is None:
                return candidate
            suffix += 1
            candidate = f"{base}-{suffix}"

    for user in existing_users:
        username = user.username or f"user-{user.id}"
        tenant_name = f"{username}'s workspace"
        slug = _make_slug(tenant_name)

        result = conn.execute(
            sa.text(
                "INSERT INTO tenants (name, slug, region, plan, is_active, created_at, updated_at) "
                "VALUES (:name, :slug, :region, :plan, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) "
                "RETURNING id"
            ),
            {
                "name": tenant_name,
                "slug": slug,
                "region": None,
                "plan": "standard",
            },
        )
        tenant_id = result.fetchone()[0]
        user_to_tenant[user.id] = tenant_id

        # Create membership and mark it as default; admin flag is not
        # available in this context, so use viewer by default. The
        # application logic will later upgrade roles when needed.
        conn.execute(
            sa.text(
                "INSERT INTO tenant_memberships (user_id, tenant_id, role, is_default, created_at) "
                "VALUES (:user_id, :tenant_id, :role, 1, CURRENT_TIMESTAMP)"
            ),
            {
                "user_id": user.id,
                "tenant_id": tenant_id,
                "role": "viewer",
            },
        )

    # 2. Assign each existing event to its user's tenant (if any)
    events = conn.execute(sa.text("SELECT id, user_id FROM events WHERE tenant_id IS NULL")).fetchall()
    for event in events:
        tenant_id = user_to_tenant.get(event.user_id)
        if tenant_id is not None:
            conn.execute(
                sa.text("UPDATE events SET tenant_id = :tenant_id WHERE id = :id"),
                {"tenant_id": tenant_id, "id": event.id},
            )

    # Note: we intentionally keep tenant_id nullable to avoid migration
    # failures in case of unexpected data. Application code should treat
    # events without a tenant as belonging to the current tenant only when
    # created before this migration.


def downgrade() -> None:
    """Drop tenant-related structures and tenant_id column.

    This is a destructive operation and will remove all tenant and
    membership information, as well as tenant_id on events.
    """

    with op.batch_alter_table("events", schema=None) as batch_op:
        batch_op.drop_constraint("fk_events_tenant_id_tenants", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_events_tenant_id"))
        batch_op.drop_column("tenant_id")

    op.drop_index(op.f("ix_tenant_memberships_is_default"), table_name="tenant_memberships")
    op.drop_index(op.f("ix_tenant_memberships_role"), table_name="tenant_memberships")
    op.drop_index(op.f("ix_tenant_memberships_tenant_id"), table_name="tenant_memberships")
    op.drop_index(op.f("ix_tenant_memberships_user_id"), table_name="tenant_memberships")
    op.drop_table("tenant_memberships")

    op.drop_index(op.f("ix_tenants_is_active"), table_name="tenants")
    op.drop_index(op.f("ix_tenants_plan"), table_name="tenants")
    op.drop_index(op.f("ix_tenants_region"), table_name="tenants")
    op.drop_index(op.f("ix_tenants_slug"), table_name="tenants")
    op.drop_table("tenants")