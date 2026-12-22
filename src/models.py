from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {
        Decimal: Numeric(15, 2),
        datetime: DateTime(timezone=True),
        dict: JSONB,
        list: JSONB,
    }


class Customer(Base):
    __tablename__ = "customers"
    customer_id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(254), unique=True)


class Loan(Base):
    __tablename__ = "loans"
    __table_args__ = (
        UniqueConstraint("loan_id", "customer_id"),
        CheckConstraint("principal > 0 AND annual_interest_rate BETWEEN 0 AND 100"),
        CheckConstraint("tenure_months BETWEEN 1 AND 360 AND emi_amount > 0"),
        CheckConstraint("outstanding_balance BETWEEN 0 AND principal"),
        CheckConstraint(
            "(status = 'closed' AND outstanding_balance = 0) OR (status = 'active' AND outstanding_balance > 0)"
        ),
    )
    loan_id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    principal: Mapped[Decimal]
    annual_interest_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    tenure_months: Mapped[int]
    emi_amount: Mapped[Decimal]
    outstanding_balance: Mapped[Decimal]
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Repayment(Base):
    __tablename__ = "repayments"
    __table_args__ = (
        UniqueConstraint("loan_id", "due_date"),
        CheckConstraint("amount_due > 0 AND interest_due >= 0 AND interest_due < amount_due"),
        CheckConstraint("amount_paid BETWEEN 0 AND amount_due"),
        CheckConstraint("""(status = 'pending' AND paid_date IS NULL AND amount_paid = 0)
                        OR (status = 'partial' AND paid_date IS NOT NULL AND amount_paid > 0 AND amount_paid < amount_due)
                        OR (status = 'paid' AND paid_date IS NOT NULL AND amount_paid = amount_due)"""),
    )
    repayment_id: Mapped[int] = mapped_column(primary_key=True)
    loan_id: Mapped[int] = mapped_column(ForeignKey("loans.loan_id"))
    due_date: Mapped[date] = mapped_column(Date)
    paid_date: Mapped[date | None]
    amount_due: Mapped[Decimal]
    interest_due: Mapped[Decimal]
    amount_paid: Mapped[Decimal] = mapped_column(default=Decimal("0.00"))
    status: Mapped[str] = mapped_column(String(16), default="pending")


class Receipt(Base):
    """Immutable payment event. The repayment rows are installment projections."""

    __tablename__ = "payment_receipts"
    __table_args__ = (UniqueConstraint("loan_id", "request_id"), CheckConstraint("amount > 0"))
    receipt_id: Mapped[int] = mapped_column(primary_key=True)
    loan_id: Mapped[int] = mapped_column(ForeignKey("loans.loan_id"))
    request_id: Mapped[str] = mapped_column(String(100))
    amount: Mapped[Decimal]
    principal_paid: Mapped[Decimal]
    balance_after: Mapped[Decimal]
    paid_date: Mapped[date]


class Ticket(Base):
    __tablename__ = "support_tickets"
    __table_args__ = (
        ForeignKeyConstraint(["loan_id", "customer_id"], ["loans.loan_id", "loans.customer_id"]),
        CheckConstraint("confidence_score BETWEEN 0 AND 1"),
        CheckConstraint("""(escalated AND status = 'escalated' AND resolved_at IS NULL)
                         OR (NOT escalated AND status = 'resolved' AND resolved_at IS NOT NULL)"""),
    )
    ticket_id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    loan_id: Mapped[int | None]
    query: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(16), index=True)
    resolution_text: Mapped[str] = mapped_column(Text)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(3, 2))
    escalated: Mapped[bool]
    tool_calls_json: Mapped[list]
    citations: Mapped[list]
    handoff: Mapped[dict | None]
    trace: Mapped[dict]
    latency_ms: Mapped[float]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    resolved_at: Mapped[datetime | None]


class AuditLog(Base):
    __tablename__ = "ticket_audit_logs"
    log_id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("support_tickets.ticket_id"), index=True)
    event: Mapped[str] = mapped_column(String(48))
    details: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Waiver(Base):
    __tablename__ = "waiver_requests"
    waiver_id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("support_tickets.ticket_id"), unique=True)
    loan_id: Mapped[int] = mapped_column(ForeignKey("loans.loan_id"), index=True)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(default="pending_review")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
