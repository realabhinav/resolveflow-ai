from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from threading import Barrier

import pytest
from sqlalchemy import func, select

from scripts.seed_db import seed
from src.lms.service import (
    Conflict,
    create_loan,
    find_loan,
    foreclosure,
    record_repayment,
    schedule,
)
from src.models import Customer, Loan, Receipt


def test_seed_independent_and_idempotent(sessions):
    with sessions.begin() as db:
        before = db.scalar(select(func.count()).select_from(Loan))
        seed(db)
        assert db.scalar(select(func.count()).select_from(Customer)) == 20
        assert db.scalar(select(func.count()).select_from(Loan)) == before
        assert len(db.scalars(select(Loan).where(Loan.loan_id <= 25)).all()) == 25
        assert find_loan(db, 19).status == "closed"
        assert schedule(db, 3)[5].status == "partial"


@pytest.mark.parametrize("rate,emi", [("0", "333.33"), ("12", "340.02")])
def test_amortization_month_end_and_rounding(sessions, rate, emi):
    with sessions.begin() as db:
        loan = create_loan(
            db, 1, Decimal("1000"), Decimal(rate), 3, opened=datetime(2024, 1, 31, tzinfo=UTC)
        )
        rows = schedule(db, loan.loan_id)
        assert loan.emi_amount == Decimal(emi)
        assert [r.due_date.day for r in rows] == [29, 31, 30]
        assert sum(r.amount_due - r.interest_due for r in rows) == loan.principal
        assert rows[0].interest_due == (Decimal("10") if rate == "12" else 0)


def test_partial_cross_installment_quote_and_closure(sessions):
    with sessions.begin() as db:
        loan = create_loan(
            db, 1, Decimal(1000), Decimal(12), 3, opened=datetime(2024, 1, 1, tzinfo=UTC)
        )
        key = loan.loan_id
        a = record_repayment(db, key, Decimal("6.00"), "a")
        assert a.principal_paid == 0
        assert foreclosure(db, loan, date(2024, 2, 1))["total"] == "1024.00"
        b = record_repayment(db, key, Decimal("340.02"), "b")
        assert b.principal_paid == Decimal("330.02")
        rows = schedule(db, key)
        assert [r.status for r in rows] == ["paid", "partial", "pending"]
        assert rows[1].amount_paid == 6
        assert loan.outstanding_balance == Decimal("669.98")
        record_repayment(db, key, sum(r.amount_due - r.amount_paid for r in rows), "c")
        assert loan.status == "closed" and loan.outstanding_balance == 0
        assert all(r.status == "paid" for r in rows)
        assert foreclosure(db, loan, date.today())["total"] == "0.00"


def test_rollback_after_flush_and_overpayment(sessions):
    with sessions.begin() as db:
        key = create_loan(db, 2, Decimal(600), Decimal(0), 2).loan_id
    with pytest.raises(Conflict), sessions.begin() as db:
        record_repayment(db, key, Decimal(30), "first")
        record_repayment(db, key, Decimal(571), "excess")
    with sessions.begin() as db:
        assert find_loan(db, key).outstanding_balance == 600
        assert all(r.status == "pending" for r in schedule(db, key))
        assert db.scalar(select(Receipt).filter_by(loan_id=key)) is None


@pytest.mark.parametrize("keys,balance", [(["one", "one"], 900), (["one", "two"], 800)])
def test_concurrent_payments(sessions, keys, balance):
    with sessions.begin() as db:
        key = create_loan(db, 1, Decimal(1000), Decimal(0), 4).loan_id
    barrier = Barrier(2)

    def pay(request_id):
        with sessions.begin() as db:
            barrier.wait(timeout=5)
            return record_repayment(db, key, Decimal(100), request_id).receipt_id

    with ThreadPoolExecutor(2) as pool:
        assert len(set(pool.map(pay, keys))) == len(set(keys))
    with sessions.begin() as db:
        assert find_loan(db, key).outstanding_balance == balance
        assert schedule(db, key)[0].amount_paid == 1000 - balance
