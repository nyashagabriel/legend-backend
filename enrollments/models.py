"""
enrollments/models.py
=====================
Links a student to an academic year, class, and grade.
One active enrollment per student per academic year (enforced by unique_together).
"""

from django.db import models
from core.models import OrgScopedModel


class Enrollment(OrgScopedModel):
    student       = models.ForeignKey('people.Student',            on_delete=models.CASCADE,  related_name='enrollments')
    academic_year = models.ForeignKey('academics.AcademicYear',    on_delete=models.CASCADE,  related_name='enrollments')
    class_ref     = models.ForeignKey('academics.Class', null=True, blank=True, on_delete=models.SET_NULL, db_column='class_id', related_name='enrollments')
    grade_level   = models.TextField()
    class_stream  = models.TextField(null=True, blank=True)
    enrollment_date = models.DateTimeField(auto_now_add=True)
    subjects      = models.JSONField(default=list)
    tuition_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_active     = models.BooleanField(default=True)

    class Meta:
        db_table        = 'fl_enrollments'
        unique_together = [('student', 'academic_year')]
        indexes         = [
            models.Index(fields=['school']),
            models.Index(fields=['student']),
        ]

    def __str__(self):
        return f'{self.student_id} / {self.academic_year_id}'
