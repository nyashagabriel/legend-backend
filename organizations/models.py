"""
organizations/models.py
=======================
Maps to fees_legend.config + fees_legend.school_members.

Organisation:
  - self-referential parent FK for group-of-schools ownership.
    A group head has parent=NULL and owns N branches with parent=<group.id>.
  - owner FK is the user who created and legally owns this org entity.
  - is_suspended gates all tenant data access (mirrors v5.1 my_school_ids logic).

Membership:
  - Records which users work at which school and in what role.
  - Superadmins are BLOCKED from membership (guard enforced in clean()).
  - Tenant isolation helper equivalent (my_school_ids) lives in a manager method.
"""

from django.core.exceptions import ValidationError
from django.db import models
from core.models import UUIDModel, UnfilteredManager

BILLING_CYCLE_CHOICES = [
    ('MONTHLY',        'Monthly'),
    ('MONTHLY_FIXED',  'Monthly Fixed'),
    ('MONTHLY_CUSTOM', 'Monthly Custom'),
    ('TERMLY',         'Termly'),
    ('YEARLY',         'Yearly'),
    ('CUSTOM',         'Custom'),
]

ROLE_CHOICES = [
    ('OWNER', 'Owner'),
    ('ADMIN', 'Admin'),
    ('STAFF', 'Staff'),
]


# ---------------------------------------------------------------------------
# Organization
# ---------------------------------------------------------------------------
class OrganizationManager(UnfilteredManager):

    def accessible_for(self, user) -> models.QuerySet:
        """
        Python equivalent of fees_legend.my_school_ids().
        Returns the QuerySet of orgs the given user may access.
        """
        if user.is_superadmin:
            return self.all()
        return self.filter(
            models.Q(owner=user, is_suspended=False)
            | models.Q(
                memberships__user=user,
                memberships__is_banned=False,
                is_suspended=False,
            )
        ).distinct()


class Organization(UUIDModel):
    """
    One row = one school / one branch.
    A group of schools is modelled as:
      parent org (parent=NULL, owner=group_owner_user)
        └── branch A (parent=<parent.id>, owner=group_owner_user)
        └── branch B (parent=<parent.id>, owner=group_owner_user)

    The owner_id is always the group/school owner — same user for all branches
    under one group, allowing cross-branch supersets in reporting while keeping
    each branch isolated at the data level.
    """
    parent = models.ForeignKey(
        'self',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='branches',
        db_column='parent_id',
    )
    school_name           = models.TextField(default='New School')
    address               = models.TextField(null=True, blank=True)
    currency              = models.TextField(default='USD')
    logo_url              = models.TextField(null=True, blank=True)
    owner                 = models.ForeignKey(
        'accounts.User',
        on_delete=models.RESTRICT,
        related_name='owned_organizations',
    )
    default_billing_cycle = models.TextField(default='TERMLY', choices=BILLING_CYCLE_CHOICES)
    primary_device_id     = models.TextField(null=True, blank=True)
    is_suspended          = models.BooleanField(default=False)
    created_at            = models.DateTimeField(auto_now_add=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'fl_organizations'
        indexes  = [
            models.Index(fields=['parent']),
            models.Index(fields=['owner']),
        ]

    def __str__(self):
        return self.school_name

    @property
    def is_branch(self) -> bool:
        return self.parent_id is not None

    @property
    def is_group_head(self) -> bool:
        return self.parent_id is None


# ---------------------------------------------------------------------------
# Membership
# ---------------------------------------------------------------------------
class Membership(UUIDModel):
    school    = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='memberships')
    user      = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='memberships')
    role      = models.TextField(choices=ROLE_CHOICES)
    is_banned = models.BooleanField(default=False)
    joined_at = models.DateTimeField(auto_now_add=True)

    objects     = UnfilteredManager()

    class Meta:
        db_table        = 'fl_memberships'
        unique_together = [('school', 'user')]
        indexes         = [
            models.Index(fields=['user']),
            models.Index(fields=['school']),
        ]

    def clean(self):
        if self.user_id and self.user.is_superadmin:
            raise ValidationError(
                'SUPERADMIN_CANNOT_BE_MEMBER: Superadmins operate above school scope.'
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.user_id} @ {self.school_id} [{self.role}]'
