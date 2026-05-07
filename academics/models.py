"""
academics/models.py
===================
Time-period and class-structure tables.
All inherit OrgScopedModel — TenantManager scopes them to the current school.
"""

from django.core.exceptions import ValidationError
from django.db import models
from core.models import OrgScopedModel


class AcademicYear(OrgScopedModel):
    name       = models.TextField()
    start_date = models.DateField()
    end_date   = models.DateField()
    is_active  = models.BooleanField(default=False)
    is_locked  = models.BooleanField(default=False)

    class Meta:
        db_table = 'fl_academic_years'
        indexes  = [models.Index(fields=['school'])]

    def clean(self):
        if self.end_date and self.start_date and self.end_date <= self.start_date:
            raise ValidationError('end_date must be after start_date.')

    def __str__(self):
        return f'{self.name} ({self.school_id})'


class Term(OrgScopedModel):
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.CASCADE, related_name='terms')
    name          = models.TextField()
    start_date    = models.DateField()
    end_date      = models.DateField()
    is_active     = models.BooleanField(default=False)

    class Meta:
        db_table = 'fl_terms'
        indexes  = [models.Index(fields=['school'])]

    def clean(self):
        if self.end_date and self.start_date and self.end_date <= self.start_date:
            raise ValidationError('end_date must be after start_date.')

    def __str__(self):
        return f'{self.name} / {self.academic_year_id}'


class Grade(OrgScopedModel):
    name        = models.TextField()
    level_index = models.IntegerField(default=0)

    class Meta:
        db_table = 'fl_grades'
        indexes  = [models.Index(fields=['school'])]
        ordering = ['level_index']

    def __str__(self):
        return self.name


class Class(OrgScopedModel):
    grade   = models.ForeignKey(Grade, on_delete=models.CASCADE, related_name='classes')
    name    = models.TextField()
    teacher = models.ForeignKey(
        'accounts.User',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='taught_classes',
    )

    class Meta:
        db_table = 'fl_classes'
        indexes  = [models.Index(fields=['school'])]
        verbose_name_plural = 'classes'

    def __str__(self):
        return f'{self.grade} — {self.name}'
