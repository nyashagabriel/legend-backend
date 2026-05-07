"""
people/models.py
================
Human records — not auth, not enrollments.

Student.fees_owed:
  Denormalised running balance maintained exclusively by the
  billing.signals.recalculate_fees_owed post_save signal on LedgerEntry.
  Never write to it directly — treat it as read-only in application code.
  The signal always uses Student.all_objects.filter(...).update(...)
  to bypass TenantManager and avoid thread-local org dependency inside signals.
"""

from django.db import models
from core.models import OrgScopedModel
from organizations.models import BILLING_CYCLE_CHOICES


GENDER_CHOICES = [('M', 'Male'), ('F', 'Female'), ('OTHER', 'Other')]

STUDENT_STATUS_CHOICES = [
    ('ACTIVE',     'Active'),
    ('INACTIVE',   'Inactive'),
    ('GRADUATED',  'Graduated'),
    ('SUSPENDED',  'Suspended'),
]

STUDENT_TYPE_CHOICES = [
    ('ACADEMY', 'Academy'),
    ('PRIVATE', 'Private'),
]


class Teacher(OrgScopedModel):
    user      = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='teacher_records')
    hire_date = models.DateField(null=True, blank=True)
    subjects  = models.JSONField(default=list)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table        = 'fl_teachers'
        unique_together = [('school', 'user')]

    def __str__(self):
        return f'Teacher({self.user_id})'


class Student(OrgScopedModel):
    first_name            = models.TextField()
    last_name             = models.TextField()
    date_of_birth         = models.DateField(null=True, blank=True)
    admission_number      = models.TextField(null=True, blank=True)
    gender                = models.TextField(null=True, blank=True, choices=GENDER_CHOICES)
    status                = models.TextField(default='ACTIVE', choices=STUDENT_STATUS_CHOICES)
    student_type          = models.TextField(default='ACADEMY', choices=STUDENT_TYPE_CHOICES)
    billing_cycle         = models.TextField(default='TERMLY', choices=BILLING_CYCLE_CHOICES)
    guardian_name         = models.TextField(null=True, blank=True)
    guardian_phone        = models.TextField(null=True, blank=True)
    guardian_email        = models.TextField(null=True, blank=True)
    guardian_relationship = models.TextField(null=True, blank=True)

    # ------------------------------------------------------------------ #
    # STRICTLY READ-ONLY in application code.                             #
    # Written only by billing.signals.recalculate_fees_owed.             #
    # ------------------------------------------------------------------ #
    fees_owed = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        db_table        = 'fl_students'
        unique_together = [('school', 'admission_number')]
        indexes         = [models.Index(fields=['school'])]

    @property
    def full_name(self) -> str:
        return f'{self.first_name} {self.last_name}'

    def __str__(self):
        return f'{self.full_name} [{self.admission_number}]'
