"""Tenancy helpers for the multi-tenant Event Planner SaaS.

This module centralizes basic tenant and membership operations so the
Flask app can remain thin. It intentionally keeps the semantics simple
for the first iteration:

- Each user belongs to at least one Tenant via TenantMembership.
- The first tenant created for a user becomes their default tenant.
- A TenantMembership.role string captures the high-level org role
  (e.g. "org_admin", "event_manager", "contributor", "viewer").

Future iterations can add richer concepts such as multiple workspaces
per tenant, fine-grained permissions, and tenant admin UIs.
"""
from __future__ import annotations

from typing import Optional

from models import Tenant, TenantMembership, User, db


DEFAULT_TENANT_PLAN = "standard"
DEFAULT_TENANT_REGION = None  # Region selection will be introduced later


def _normalize_slug(name: str) -> str:
    """Generate a simple slug from a tenant name.

    This is intentionally conservative and can be extended later. Collisions
    are handled by appending a numeric suffix.
    """

    import re

    base = name.strip().lower() or "tenant"
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-") or "tenant"

    candidate = base
    suffix = 1
    while Tenant.query.filter_by(slug=candidate).first() is not None:
        suffix += 1
        candidate = f"{base}-{suffix}"
    return candidate


def get_default_membership(user: User) -> Optional[TenantMembership]:
    """Return the user's default TenantMembership, if any.

    Preference order:
    1. Membership explicitly marked as is_default.
    2. Oldest membership, if none are marked default.
    """

    if not user or not user.id:
        return None

    q = (
        TenantMembership.query
        .filter_by(user_id=user.id)
        .order_by(TenantMembership.is_default.desc(), TenantMembership.created_at.asc())
    )
    return q.first()


def ensure_default_tenant_for_user(user: User, *, make_admin: bool = False) -> Tenant:
    """Ensure the given user has a default Tenant and membership.

    If the user already has a membership, it is returned. Otherwise a new
    Tenant is created for this user and the user is assigned the appropriate
    role ("org_admin" when make_admin=True, otherwise "viewer").
    """

    if not user or not user.id:
        raise ValueError("User must be a persistent model before assigning a tenant")

    membership = get_default_membership(user)
    if membership and membership.tenant and membership.tenant.is_active:
        return membership.tenant

    # Create a new tenant for this user
    role = "org_admin" if make_admin else "viewer"
    tenant_name = f"{user.username or 'Tenant'}'s workspace"

    tenant = Tenant(
        name=tenant_name,
        slug=_normalize_slug(tenant_name),
        region=DEFAULT_TENANT_REGION,
        plan=DEFAULT_TENANT_PLAN,
        is_active=True,
    )
    db.session.add(tenant)
    db.session.flush()  # ensure tenant.id is available

    membership = TenantMembership(
        user_id=user.id,
        tenant_id=tenant.id,
        role=role,
        is_default=True,
    )
    db.session.add(membership)
    db.session.commit()

    return tenant


def set_default_tenant(user: User, tenant: Tenant) -> None:
    """Mark the given tenant as the user's default workspace.

    This is a small helper that can be used from future settings UIs.
    """

    if not user or not tenant:
        return

    # Clear previous defaults
    TenantMembership.query.filter_by(user_id=user.id, is_default=True).update(
        {TenantMembership.is_default: False}
    )

    membership = (
        TenantMembership.query
        .filter_by(user_id=user.id, tenant_id=tenant.id)
        .first()
    )
    if membership is None:
        membership = TenantMembership(
            user_id=user.id,
            tenant_id=tenant.id,
            role="viewer",
            is_default=True,
        )
        db.session.add(membership)
    else:
        membership.is_default = True

    db.session.commit()
