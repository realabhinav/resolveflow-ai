"""Business rules for the fictional fixed-rate product. The caller owns the transaction."""

import calendar
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.models import Customer, Loan, Receipt, Repayment

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


class Missing(LookupError):
    pass


class Conflict(ValueError):
    pass


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def add_months(start: date, count: int) -> date:
    year, month = divmod(start.month - 1 + count, 12)
    year += start.year
    month += 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def create_loan(
    db: Session,
    customer_id: int,
    principal: Decimal,
    annual_interest_rate: Decimal,
    tenure_months: int,
    *,
    opened: datetime | None = None,
) -> Loan:
    if db.get(Customer, customer_id) is None:
        raise Missing("Customer not found")
    if not (
        100 <= principal <= 10**10
        and principal == money(principal)
        and 0 <= annual_interest_rate <= 100
        and 1 <= tenure_months <= 360
        and annual_interest_rate == annual_interest_rate.quantize(Decimal(".0001"))
    ):
        raise ValueError("Invalid loan terms")
    opened = opened or datetime.now(UTC)
    with localcontext() as ctx:
        ctx.prec = 48
        rate = annual_interest_rate / Decimal(1200)
        emi = money(
            principal * rate / (1 - (1 + rate) ** -tenure_months)
            if rate
            else principal / tenure_months
        )
        balance = principal
        rows = []
        for i in range(1, tenure_months + 1):
            interest = money(balance * rate)
            component = balance if i == tenure_months else emi - interest
            if component <= 0 or (i < tenure_months and component >= balance):
                raise ValueError("Terms do not amortize to the cent. Reduce the tenure or rate.")
            rows.append(
                Repayment(
                    due_date=add_months(opened.date(), i),
                    amount_due=component + interest,
                    interest_due=interest,
                )
            )
            balance -= component
    loan = Loan(
        customer_id=customer_id,
        principal=principal,
        annual_interest_rate=annual_interest_rate,
        tenure_months=tenure_months,
        emi_amount=emi,
        outstanding_balance=principal,
        created_at=opened,
    )
    db.add(loan)
    db.flush()
    for row in rows:
        row.loan_id = loan.loan_id
    db.add_all(rows)
    db.flush()
    return loan


def find_loan(
    db: Session, loan_id: int, *, customer_id: int | None = None, write: bool = False
) -> Loan:
    stmt = select(Loan).where(Loan.loan_id == loan_id)
    if customer_id is not None:
        stmt = stmt.where(Loan.customer_id == customer_id)
    # Readers and writers lock the same row first, so multi-query snapshots stay coherent.
    loan = db.scalar(stmt.with_for_update(read=not write).execution_options(populate_existing=True))
    if loan is None:
        raise Missing("Loan not found")
    return loan


def schedule(db: Session, loan_id: int) -> list[Repayment]:
    return list(
        db.scalars(
            select(Repayment)
            .where(Repayment.loan_id == loan_id)
            .order_by(Repayment.due_date)
            .execution_options(populate_existing=True)
        )
    )


def last_receipt(db: Session, loan_id: int) -> Receipt | None:
    return db.scalar(
        select(Receipt)
        .where(Receipt.loan_id == loan_id)
        .order_by(Receipt.receipt_id.desc())
        .limit(1)
    )


def record_repayment(
    db: Session, loan_id: int, amount: Decimal, request_id: str, *, paid_on: date | None = None
) -> Receipt:
    if amount <= 0 or money(amount) != amount:
        raise ValueError("Payment must be positive with at most two decimal places")
    loan = find_loan(db, loan_id, write=True)
    existing = db.scalar(select(Receipt).filter_by(loan_id=loan_id, request_id=request_id))
    if existing:
        if existing.amount != amount:
            raise Conflict("Idempotency key reused with different amount")
        return existing
    rows = [row for row in schedule(db, loan_id) if row.status != "paid"]
    if amount > sum(row.amount_due - row.amount_paid for row in rows):
        raise Conflict("Payment exceeds remaining scheduled dues")
    remaining = amount
    principal_paid = ZERO
    today = paid_on or datetime.now(UTC).date()
    for row in rows:
        applied = min(remaining, row.amount_due - row.amount_paid)
        interest_left = max(ZERO, row.interest_due - row.amount_paid)
        principal_paid += max(ZERO, applied - interest_left)
        row.amount_paid += applied
        row.paid_date = today
        row.status = "paid" if row.amount_paid == row.amount_due else "partial"
        remaining -= applied
        if remaining == 0:
            break
    loan.outstanding_balance -= principal_paid
    if loan.outstanding_balance == 0:
        loan.status = "closed"
    receipt = Receipt(
        loan_id=loan_id,
        request_id=request_id,
        amount=amount,
        principal_paid=principal_paid,
        balance_after=loan.outstanding_balance,
        paid_date=today,
    )
    db.add(receipt)
    db.flush()
    return receipt


def foreclosure(db: Session, loan: Loan, as_of: date) -> dict:
    """Indicative quote, excluding future interest, taxes and unposted charges."""
    due_interest = sum(
        (
            max(ZERO, r.interest_due - r.amount_paid)
            for r in schedule(db, loan.loan_id)
            if r.due_date <= as_of
        ),
        ZERO,
    )
    fee = money(loan.outstanding_balance * Decimal("0.02"))
    return {
        "as_of": as_of.isoformat(),
        "principal": str(loan.outstanding_balance),
        "fee": str(fee),
        "due_interest": str(due_interest),
        "total": str(loan.outstanding_balance + fee + due_interest),
    }
