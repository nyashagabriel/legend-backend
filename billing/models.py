"""
billing/models.py
=================
All money logic: fee structures, invoices, payments, ledger, billing schedules.

Critical invariants carried over from the SQL schema:

  1. LedgerEntry is IMMUTABLE — save() raises on update, delete() always raises.
     Corrections are made by inserting a reversal entry (CREDIT to undo a DEBIT).

  2. Student.fees_owed is a denormalised cache.  It is maintained by
     billing.signals.recalculate_fees_owed (post_save on LedgerEntry).
     Never update it from here directly.

  3. Invoice voiding is guarded — cannot void if payment allocations exist.
     Enforced in Invoice.clean().

  4. FeeStructure.billable_months must be non-empty and valid (1–12) when
     recurrence == 'monthly', and must be empty for all other recurrences.
     Enforced in FeeStructure.clean().
"""

from django.core.exceptions import ValidationError
from django.db import models
from core.models import OrgScopedModel, UnfilteredManager
from organizations.models import BILLING_CYCLE_CHOICES


# ---------------------------------------------------------------------------
# Choice constants
# ---------------------------------------------------------------------------
BILLING_TYPE_CHOICES = [
    ('tuition',   'Tuition'),
    ('exam',      'Exam'),
    ('transport', 'Transport'),
    ('penalty',   'Penalty'),
    ('discount',  'Discount'),
    ('custom',    'Custom'),
]

RECURRENCE_CHOICES = [
    ('none',    'None'),
    ('monthly', 'Monthly'),
    ('termly',  'Termly'),
    ('yearly',  'Yearly'),
    ('custom',  'Custom'),
]

INVOICE_STATUS_CHOICES = [
    ('DRAFT',      'Draft'),
    ('PENDING',    'Pending'),
    ('PAID',       'Paid'),
    ('PARTIAL',    'Partial'),
    ('OVERDUE',    'Overdue'),
    ('VOID',       'Void'),
    ('CANCELLED',  'Cancelled'),
]

PAYMENT_METHOD_CHOICES = [
    ('CASH',           'Cash'),
    ('BANK_TRANSFER',  'Bank Transfer'),
    ('MOBILE_MONEY',   'Mobile Money'),
    ('CARD',           'Card'),
    ('OTHER',          'Other'),
]

LEDGER_ENTRY_TYPE_CHOICES = [
    ('DEBIT',  'Debit'),
    ('CREDIT', 'Credit'),
]


# ---------------------------------------------------------------------------
# FeeCategory
# ---------------------------------------------------------------------------
class FeeCategory(OrgScopedModel):
    name       = models.TextField()
    is_taxable = models.BooleanField(default=False)

    class Meta:
        db_table = 'fl_fee_categories'

    def __str__(self):
        return self.name


# ---------------------------------------------------------------------------
# FeeStructure
# ---------------------------------------------------------------------------
class FeeStructure(OrgScopedModel):
    academic_year   = models.ForeignKey('academics.AcademicYear', on_delete=models.CASCADE, related_name='fee_structures')
    category        = models.ForeignKey(FeeCategory, on_delete=models.RESTRICT, related_name='structures')
    name            = models.TextField()
    amount          = models.DecimalField(max_digits=14, decimal_places=2)
    billing_type    = models.TextField(default='tuition', choices=BILLING_TYPE_CHOICES)
    recurrence      = models.TextField(default='termly',  choices=RECURRENCE_CHOICES)
    billable_months = models.JSONField(default=list)  # list[int], 1–12
    target_grade    = models.TextField(null=True, blank=True)

    class Meta:
        db_table = 'fl_fee_structures'

    def clean(self):
        if self.amount is not None and self.amount < 0:
            raise ValidationError('amount must be >= 0.')
        if self.recurrence == 'monthly':
            if not self.billable_months:
                raise ValidationError('billable_months cannot be empty for monthly recurrence.')
            for m in self.billable_months:
                if not isinstance(m, int) or not (1 <= m <= 12):
                    raise ValidationError(f'Invalid month value: {m!r}. Must be int 1–12.')
        else:
            self.billable_months = []

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.name} ({self.recurrence})'


# ---------------------------------------------------------------------------
# BillingSchedule
# ---------------------------------------------------------------------------
class BillingSchedule(OrgScopedModel):
    academic_year = models.ForeignKey('academics.AcademicYear', null=True, blank=True, on_delete=models.SET_NULL, related_name='billing_schedules')
    billing_cycle = models.TextField(choices=BILLING_CYCLE_CHOICES)
    trigger_day   = models.IntegerField(null=True, blank=True)   # 1–28; used for monthly
    trigger_date  = models.DateField(null=True, blank=True)       # used for one-shot custom
    description   = models.TextField(null=True, blank=True)
    is_active     = models.BooleanField(default=True)
    last_run_at   = models.DateTimeField(null=True, blank=True)
    next_run_at   = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'fl_billing_schedules'

    def clean(self):
        if self.trigger_day is not None and not (1 <= self.trigger_day <= 28):
            raise ValidationError('trigger_day must be between 1 and 28.')

    def __str__(self):
        return f'{self.billing_cycle} schedule ({self.school_id})'


# ---------------------------------------------------------------------------
# Invoice
# ---------------------------------------------------------------------------
class Invoice(OrgScopedModel):
    student        = models.ForeignKey('people.Student',          on_delete=models.RESTRICT,  related_name='invoices')
    term           = models.ForeignKey('academics.Term',          null=True, blank=True, on_delete=models.SET_NULL)
    academic_year  = models.ForeignKey('academics.AcademicYear',  null=True, blank=True, on_delete=models.SET_NULL)
    billing_period = models.TextField(null=True, blank=True)
    billing_cycle  = models.TextField(default='TERMLY', choices=BILLING_CYCLE_CHOICES)
    invoice_number = models.TextField()
    due_date       = models.DateField()
    status         = models.TextField(default='DRAFT', choices=INVOICE_STATUS_CHOICES)
    snapshot_grade = models.TextField(null=True, blank=True)
    title          = models.TextField(null=True, blank=True)
    subtotal_amount  = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_amount       = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount_amount  = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_amount     = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    paid_amount      = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    terms_text     = models.TextField(null=True, blank=True)
    footer_legal   = models.TextField(null=True, blank=True)
    idempotency_key = models.TextField(unique=True)

    class Meta:
        db_table = 'fl_invoices'
        indexes  = [
            models.Index(fields=['school']),
            models.Index(fields=['student']),
        ]

    def clean(self):
        if self.status and self.status.upper() in ('VOID', 'CANCELLED') and self.pk:
            # Guard: cannot void if allocations exist
            has_payments = PaymentAllocation.all_objects.filter(
                invoice_item__invoice=self
            ).exists()
            if has_payments:
                raise ValidationError(
                    f'INVOICE_HAS_PAYMENTS: Cannot void {self.invoice_number} — reverse payments first.'
                )

    def __str__(self):
        return self.invoice_number


# ---------------------------------------------------------------------------
# InvoiceItem
# ---------------------------------------------------------------------------
class InvoiceItem(OrgScopedModel):
    invoice       = models.ForeignKey(Invoice,       on_delete=models.CASCADE,  related_name='items')
    fee_structure = models.ForeignKey(FeeStructure,  null=True, blank=True, on_delete=models.SET_NULL)
    description   = models.TextField()
    amount        = models.DecimalField(max_digits=14, decimal_places=2)
    quantity      = models.IntegerField(default=1)

    class Meta:
        db_table = 'fl_invoice_items'

    def clean(self):
        if self.quantity is not None and self.quantity < 1:
            raise ValidationError('quantity must be >= 1.')

    @property
    def line_total(self):
        return self.amount * self.quantity

    def __str__(self):
        return f'{self.description} × {self.quantity}'


# ---------------------------------------------------------------------------
# Payment
# ---------------------------------------------------------------------------
class Payment(OrgScopedModel):
    student        = models.ForeignKey('people.Student', on_delete=models.RESTRICT, related_name='payments')
    amount         = models.DecimalField(max_digits=14, decimal_places=2)
    method         = models.TextField(choices=PAYMENT_METHOD_CHOICES)
    reference_code = models.TextField(null=True, blank=True)
    notes          = models.TextField(null=True, blank=True)
    received_by    = models.ForeignKey('accounts.User', null=True, blank=True, on_delete=models.SET_NULL)
    received_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'fl_payments'
        indexes  = [models.Index(fields=['school'])]

    def clean(self):
        if self.amount is not None and self.amount <= 0:
            raise ValidationError('Payment amount must be greater than zero.')

    def __str__(self):
        return f'{self.method} {self.amount} → {self.student_id}'


# ---------------------------------------------------------------------------
# PaymentAllocation
# ---------------------------------------------------------------------------
class PaymentAllocation(OrgScopedModel):
    payment          = models.ForeignKey(Payment,     on_delete=models.CASCADE,  related_name='allocations')
    invoice_item     = models.ForeignKey(InvoiceItem, on_delete=models.RESTRICT, related_name='allocations')
    amount_allocated = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        db_table = 'fl_payment_allocations'

    def clean(self):
        if self.amount_allocated is not None and self.amount_allocated <= 0:
            raise ValidationError('amount_allocated must be > 0.')

    def __str__(self):
        return f'{self.amount_allocated} → item {self.invoice_item_id}'


# ---------------------------------------------------------------------------
# LedgerEntry  ——  IMMUTABLE
# ---------------------------------------------------------------------------
class ImmutableLedgerManager(UnfilteredManager):
    pass


class LedgerEntry(OrgScopedModel):
    """
    Append-only financial ledger.  Mirrors fees_legend.ledger exactly.

    Mutation protection:
      - save() raises ValueError when called on an existing instance (pk set).
      - delete() always raises ValueError.

    To reverse a mistaken entry, insert a new LedgerEntry with the opposite
    entry_type and a description referencing the original entry UUID.
    """
    student     = models.ForeignKey('people.Student', null=True, blank=True, on_delete=models.SET_NULL, related_name='ledger_entries')
    entry_type  = models.TextField(choices=LEDGER_ENTRY_TYPE_CHOICES)
    category    = models.TextField()
    amount      = models.DecimalField(max_digits=14, decimal_places=2)
    invoice     = models.ForeignKey(Invoice, null=True, blank=True, on_delete=models.SET_NULL, related_name='ledger_entries')
    payment     = models.ForeignKey(Payment, null=True, blank=True, on_delete=models.SET_NULL, related_name='ledger_entries')
    description = models.TextField(null=True, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True)

    objects     = ImmutableLedgerManager()
    all_objects = ImmutableLedgerManager()

    class Meta:
        db_table = 'fl_ledger'
        indexes  = [
            models.Index(fields=['school']),
            models.Index(fields=['student']),
        ]

    # ------------------------------------------------------------------ #
    #  IMMUTABILITY ENFORCEMENT                                            #
    # ------------------------------------------------------------------ #
    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError(
                'IMMUTABLE_LEDGER: Cannot update a ledger entry. '
                'Insert a reversal entry (opposite entry_type) instead.'
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(
            'IMMUTABLE_LEDGER: Cannot delete a ledger entry. '
            'Insert a reversal entry (opposite entry_type) instead.'
        )

    def __str__(self):
        return f'{self.entry_type} {self.amount} [{self.category}]'
