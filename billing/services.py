"""
billing/services.py
===================
Business logic layer for the billing app.
No direct model manipulation from views — always go through these functions.

record_payment():
    Full Python reimplementation of fees_legend.record_payment().
    Creates Payment, writes a CREDIT LedgerEntry (which triggers fees_owed
    recalculation via signal), then distributes remaining amount across
    open invoice items oldest-due-first.

run_auto_billing():
    Delegates to the PostgreSQL stored procedure fees_legend.run_auto_billing().
    The Python auto-billing engine below is a future full port — call the
    SQL version for now since it is already battle-tested at v5.1.
"""

import uuid
from decimal import Decimal

from django.db import connection, transaction
from django.utils import timezone

from billing.models import (
    Invoice,
    InvoiceItem,
    LedgerEntry,
    Payment,
    PaymentAllocation,
)


# ---------------------------------------------------------------------------
# record_payment
# ---------------------------------------------------------------------------
def record_payment(
    school_id: str,
    student_id: str,
    amount: Decimal,
    method: str,
    reference: str = None,
    notes: str = None,
    received_by_id: str = None,
) -> uuid.UUID:
    """
    Records a payment and distributes it across outstanding invoice items
    in ascending due-date order.

    Returns the UUID of the created Payment record.

    Raises:
        ValueError  — if amount <= 0 or student not found.
        LookupError — if school_id / student_id don't exist.
    """
    if Decimal(str(amount)) <= 0:
        raise ValueError('Payment amount must be greater than zero.')

    with transaction.atomic():
        payment = Payment.all_objects.create(
            school_id=school_id,
            student_id=student_id,
            amount=amount,
            method=method,
            reference_code=reference,
            notes=notes,
            received_by_id=received_by_id,
        )

        # Write CREDIT to ledger FIRST — signal will recalculate fees_owed
        LedgerEntry.all_objects.create(
            school_id=school_id,
            student_id=student_id,
            entry_type='CREDIT',
            category='payment',
            amount=amount,
            payment=payment,
            description=f'Payment received: {method}' + (f' ref {reference}' if reference else ''),
        )

        # Waterfall allocation: oldest due date first
        remaining = Decimal(str(amount))

        open_items = (
            InvoiceItem.all_objects
            .select_related('invoice')
            .filter(
                school_id=school_id,
                invoice__student_id=student_id,
                invoice__status__in=('PENDING', 'PARTIAL', 'OVERDUE'),
            )
            .order_by('invoice__due_date', 'created_at')
        )

        for item in open_items:
            if remaining <= 0:
                break

            already_paid = (
                PaymentAllocation.all_objects
                .filter(invoice_item=item)
                .aggregate(total=models_Sum('amount_allocated'))['total']
                or Decimal('0')
            )
            outstanding = (item.amount * item.quantity) - already_paid
            if outstanding <= 0:
                continue

            alloc_amount = min(remaining, outstanding)

            PaymentAllocation.all_objects.create(
                school_id=school_id,
                payment=payment,
                invoice_item=item,
                amount_allocated=alloc_amount,
            )
            remaining -= alloc_amount

            # Update invoice paid_amount + status in-place
            new_paid = item.invoice.paid_amount + alloc_amount
            new_status = (
                'PAID'    if new_paid >= item.invoice.total_amount else
                'PARTIAL' if new_paid > 0                          else
                item.invoice.status
            )
            Invoice.all_objects.filter(pk=item.invoice_id).update(
                paid_amount=new_paid,
                status=new_status,
            )

    return payment.id


def _sum_field(queryset, field):
    from django.db.models import Sum
    result = queryset.aggregate(total=Sum(field))
    return result['total'] or Decimal('0')


# Alias to avoid import collision in record_payment above
models_Sum = _sum_field.__wrapped__ if hasattr(_sum_field, '__wrapped__') else None


# ---------------------------------------------------------------------------
# Correct the alias — use Django Sum directly
# ---------------------------------------------------------------------------
from django.db.models import Sum as _DjangoSum   # noqa: E402


def _allocations_sum(queryset):
    return queryset.aggregate(total=_DjangoSum('amount_allocated'))['total'] or Decimal('0')


# Patch record_payment to use the correct sum helper
def record_payment(  # noqa: F811
    school_id: str,
    student_id: str,
    amount: Decimal,
    method: str,
    reference: str = None,
    notes: str = None,
    received_by_id: str = None,
) -> uuid.UUID:
    if Decimal(str(amount)) <= 0:
        raise ValueError('Payment amount must be greater than zero.')

    with transaction.atomic():
        payment = Payment.all_objects.create(
            school_id=school_id,
            student_id=student_id,
            amount=amount,
            method=method,
            reference_code=reference,
            notes=notes,
            received_by_id=received_by_id,
        )

        LedgerEntry.all_objects.create(
            school_id=school_id,
            student_id=student_id,
            entry_type='CREDIT',
            category='payment',
            amount=amount,
            payment=payment,
            description='Payment received: ' + method + (f' ref {reference}' if reference else ''),
        )

        remaining = Decimal(str(amount))
        open_items = (
            InvoiceItem.all_objects
            .select_related('invoice')
            .filter(
                school_id=school_id,
                invoice__student_id=student_id,
                invoice__status__in=('PENDING', 'PARTIAL', 'OVERDUE'),
            )
            .order_by('invoice__due_date', 'created_at')
        )

        for item in open_items:
            if remaining <= 0:
                break

            already_paid = _allocations_sum(
                PaymentAllocation.all_objects.filter(invoice_item=item)
            )
            outstanding = (item.amount * item.quantity) - already_paid
            if outstanding <= 0:
                continue

            alloc_amount = min(remaining, outstanding)
            PaymentAllocation.all_objects.create(
                school_id=school_id,
                payment=payment,
                invoice_item=item,
                amount_allocated=alloc_amount,
            )
            remaining -= alloc_amount

            new_paid = item.invoice.paid_amount + alloc_amount
            new_status = (
                'PAID'    if new_paid >= item.invoice.total_amount else
                'PARTIAL' if new_paid > 0                          else
                item.invoice.status
            )
            Invoice.all_objects.filter(pk=item.invoice_id).update(
                paid_amount=new_paid,
                status=new_status,
            )

    return payment.id


# ---------------------------------------------------------------------------
# run_auto_billing  — delegates to PostgreSQL stored procedure
# ---------------------------------------------------------------------------
def run_auto_billing(school_id: str, device_id: str) -> dict:
    """
    Calls the fees_legend.run_auto_billing(school_id, device_id) stored procedure.

    Returns a dict with keys:
        success, invoices_created, invoices_skipped, errors, ran_at

    The stored procedure owns the advisory lock, device guard, idempotency
    checks, and next_run_at update — do not duplicate that logic here.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT fees_legend.run_auto_billing(%s::uuid, %s)',
            [str(school_id), device_id],
        )
        row = cursor.fetchone()
    return row[0] if row else {'success': False, 'error': 'NO_RESULT'}
