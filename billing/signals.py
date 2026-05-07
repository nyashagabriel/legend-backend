"""
billing/signals.py
==================
Mirrors the trg_ledger_fees_owed + recalculate_fees_owed() trigger pair
from the SQL schema.

On every new LedgerEntry insert (LedgerEntry is immutable, so `created=True`
is the only case we ever receive), the student's fees_owed column is
recalculated as:

    SUM(DEBIT entries) - SUM(CREDIT entries)

Done via a single aggregate query against the full ledger for that student.
Uses Student.all_objects to bypass TenantManager — signals fire outside
the request/response cycle and have no thread-local org context.

Registration: billing/apps.py imports this module in ready().
"""

from django.db.models import Case, DecimalField, F, Sum, When
from django.db.models.signals import post_save
from django.dispatch import receiver


@receiver(post_save, sender='billing.LedgerEntry')
def recalculate_fees_owed(sender, instance, created, **kwargs):
    if not created:
        # LedgerEntry.save() already raises on updates, but guard defensively
        return
    if instance.student_id is None:
        return

    from billing.models import LedgerEntry
    from people.models import Student

    result = LedgerEntry.all_objects.filter(student_id=instance.student_id).aggregate(
        balance=Sum(
            Case(
                When(entry_type='DEBIT',  then=F('amount')),
                When(entry_type='CREDIT', then=-F('amount')),
                output_field=DecimalField(),
            )
        )
    )
    owed = result['balance'] or 0

    # Use all_objects + update() — never instantiate Student here to avoid
    # triggering any further signals or validation.
    Student.all_objects.filter(pk=instance.student_id).update(fees_owed=owed)
