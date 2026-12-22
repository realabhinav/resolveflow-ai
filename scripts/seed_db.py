"""Bootstrap the demo dataset once. Existing accounts are never reset."""

import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from src.db import engine
from src.lms.service import add_months, create_loan, record_repayment, schedule
from src.models import Base, Customer

NAMES = (
    "Aditi Sharma",
    "Kabir Rao",
    "Priya Menon",
    "Rohan Iyer",
    "Neha Shah",
    "Aarav Kapoor",
    "Nisha Patel",
    "Arjun Das",
    "Meera Krishnan",
    "Imran Qureshi",
    "Sara Joseph",
    "Dev Banerjee",
    "Riya Bhat",
    "Om Prakash",
    "Ananya Sen",
    "Vihaan Jain",
    "Tara Singh",
    "Sahil Khan",
    "Kavya Naidu",
    "Zoya Ali",
)


def seed(db: Session) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(841593)"))
    if db.scalar(select(Customer.customer_id).limit(1)) is not None:
        return
    people = [
        Customer(full_name=name, email=name.lower().replace(" ", ".") + "@example.com")
        for name in NAMES
    ]
    db.add_all(people)
    db.flush()
    now = datetime.now(UTC)
    for i in range(25):
        age = 0 if i == 19 else 4 + i % 8
        term = 6 if i == 18 else (12, 18, 24, 36, 48)[i % 5]
        start = add_months(now.date(), -age)
        loan = create_loan(
            db,
            people[i % 20].customer_id,
            Decimal(85000 + 17500 * i),
            Decimal("9.25") + Decimal("0.5") * (i % 9),
            term,
            opened=now.replace(year=start.year, month=start.month, day=start.day),
        )
        rows = schedule(db, loan.loan_id)
        count = min(term, age - (1 if i % 4 == 2 and i != 18 else 0))
        for j, row in enumerate(rows[:count]):
            when = min(row.due_date + timedelta(days=(2 if j % 5 == 2 else 0)), now.date())
            record_repayment(db, loan.loan_id, row.amount_due, f"seed-{i}-{j}", paid_on=when)
        if i % 4 == 2 and count < term:
            record_repayment(db, loan.loan_id, Decimal("1250"), f"part-{i}", paid_on=now.date())


if __name__ == "__main__":
    Base.metadata.create_all(engine())
    with Session(engine()) as session, session.begin():
        seed(session)
    print("ResolveFlow schema and demo accounts ready.")
