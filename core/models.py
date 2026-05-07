"""
core/models.py
==============
Abstract base classes + tenant scoping machinery.

Every table in fees_legend falls into one of three categories:

  1. UUIDModel           – primary key only (users, sessions, profiles)
  2. OrgScopedModel      – UUID PK + school FK (every tenant-owned table)
  3. Plain Django model  – used nowhere; exists only for completeness

The TenantManager auto-filters get_queryset() by the org stored in thread-local
(populated by core.middleware.TenantMiddleware on every request).
Superadmin and background tasks must use Model.all_objects explicitly.
"""

import threading
import uuid
from django.db import models

# ---------------------------------------------------------------------------
# Thread-local org context — set by TenantMiddleware, consumed by TenantManager
# ---------------------------------------------------------------------------
_thread_locals = threading.local()


def get_current_org_id() -> str | None:
    return getattr(_thread_locals, 'current_org_id', None)


def set_current_org_id(org_id: str | None) -> None:
    _thread_locals.current_org_id = org_id


# ---------------------------------------------------------------------------
# Managers
# ---------------------------------------------------------------------------
class TenantManager(models.Manager):
    """
    Default manager for OrgScopedModel subclasses.
    Transparently filters by the current request's org.
    If no org is set (background tasks, management commands), returns full table —
    caller is responsible for adding their own filter.
    """
    def get_queryset(self):
        qs = super().get_queryset()
        org_id = get_current_org_id()
        if org_id:
            return qs.filter(school_id=org_id)
        return qs


class UnfilteredManager(models.Manager):
    """
    Bypass manager — for superadmin views, signals, background billing engine.
    Always returns the full table regardless of thread-local org context.
    Access as: MyModel.all_objects.filter(...)
    """
    pass


# ---------------------------------------------------------------------------
# Abstract base models
# ---------------------------------------------------------------------------
class UUIDModel(models.Model):
    """
    UUID primary key. Used by tables that are NOT scoped to a school
    (users, sessions, profiles, organisations themselves).
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class OrgScopedModel(UUIDModel):
    """
    Every table that belongs to a single school inherits from this.

    Provides:
      - school FK (maps to db column `school_id`)
      - created_at
      - objects  → TenantManager (auto-filtered by current org)
      - all_objects → UnfilteredManager (superadmin / billing engine)
    """
    school = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        db_column='school_id',
        related_name='+',   # suppress reverse accessor clutter
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantManager()
    all_objects = UnfilteredManager()

    class Meta:
        abstract = True
