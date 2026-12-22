"""Operator API for the local demo. Put identity and authorization at the service boundary."""

import os
from datetime import date, datetime
from decimal import Decimal
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from src.agent.resolver import resolve
from src.db import get_session
from src.lms.service import Conflict, Missing, create_loan, find_loan, record_repayment, schedule
from src.models import Customer, Loan, Ticket


def authorize(x_api_key: Annotated[str | None, Header()] = None) -> None:
    key = os.getenv("API_KEY")
    if key and not compare_digest(key.encode(), (x_api_key or "").encode()):
        raise HTTPException(401, "Invalid API key")


app = FastAPI(title="ResolveFlow AI", version="1.0.0", dependencies=[Depends(authorize)])
DB = Annotated[Session, Depends(get_session)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoanIn(Input):
    customer_id: PositiveInt
    principal: Decimal = Field(ge=100, le=10**10, decimal_places=2)
    annual_interest_rate: Decimal = Field(ge=0, le=100, decimal_places=4)
    tenure_months: int = Field(ge=1, le=360)


class PaymentIn(Input):
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    request_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9._:-]+$")


class TicketIn(Input):
    customer_id: PositiveInt
    loan_id: PositiveInt | None = None
    query: str = Field(min_length=3, max_length=1500, pattern=r"^[^\x00]+$")


class Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Installment(Output):
    repayment_id: int
    due_date: date
    paid_date: date | None
    amount_due: Decimal
    amount_paid: Decimal
    interest_due: Decimal
    status: str


class LoanOut(LoanIn):
    loan_id: int
    emi_amount: Decimal
    outstanding_balance: Decimal
    status: str
    created_at: datetime
    schedule: list[Installment]


class ReceiptOut(Output):
    receipt_id: int
    loan_id: int
    request_id: str
    amount: Decimal
    principal_paid: Decimal
    balance_after: Decimal
    paid_date: date


class TicketOut(Output):
    ticket_id: int
    customer_id: int
    loan_id: int | None
    category: str
    query: str
    status: str
    resolution_text: str
    confidence_score: Decimal
    escalated: bool
    tool_calls_json: list[dict]
    citations: list[str]
    trace: dict
    handoff: dict | None
    latency_ms: float
    created_at: datetime
    resolved_at: datetime | None


@app.exception_handler(Missing)
@app.exception_handler(Conflict)
@app.exception_handler(ValueError)
async def domain_error(request: Request, exc: Exception):
    code = 404 if isinstance(exc, Missing) else 409 if isinstance(exc, Conflict) else 422
    return JSONResponse(status_code=code, content={"detail": str(exc)})


@app.get("/health")
def health(db: DB):
    db.execute(text("SELECT 1 FROM customers LIMIT 1"))
    return {"status": "ok"}


@app.get("/customers")
def customers(db: DB):
    return [
        dict(r)
        for r in db.execute(
            select(Customer.customer_id, Customer.full_name)
            .order_by(Customer.customer_id)
            .limit(200)
        ).mappings()
    ]


@app.get("/loans")
def accounts(customer_id: PositiveInt, db: DB):

    return list(
        db.scalars(select(Loan.loan_id).filter_by(customer_id=customer_id).order_by(Loan.loan_id))
    )


def ledger(db: Session, loan_id: int) -> LoanOut:
    loan = find_loan(db, loan_id)
    return LoanOut(
        **{c.name: getattr(loan, c.name) for c in loan.__table__.columns},
        schedule=schedule(db, loan_id),
    )


@app.post("/loans", status_code=201)
def open_loan(body: LoanIn, db: DB) -> LoanOut:
    with db.begin():
        loan = create_loan(db, **body.model_dump())
        return ledger(db, loan.loan_id)


@app.get("/loans/{loan_id}")
def get_loan(loan_id: PositiveInt, db: DB) -> LoanOut:
    return ledger(db, loan_id)


@app.post("/loans/{loan_id}/repayments")
def pay(loan_id: PositiveInt, body: PaymentIn, db: DB) -> ReceiptOut:
    with db.begin():
        return ReceiptOut.model_validate(record_repayment(db, loan_id, **body.model_dump()))


@app.post("/tickets/resolve")
def submit(body: TicketIn, db: DB) -> TicketOut:
    with db.begin():
        return TicketOut.model_validate(resolve(db, **body.model_dump()))


@app.get("/tickets/metrics")
def metrics(db: DB):
    total, escalated, latency = db.execute(
        select(
            func.count(Ticket.ticket_id),
            func.count(Ticket.ticket_id).filter(Ticket.escalated),
            func.avg(Ticket.latency_ms),
        )
    ).one()
    return {
        "total": total,
        "resolved": total - escalated,
        "escalated": escalated,
        "auto_resolution_rate": (total - escalated) / (total or 1),
        "escalation_rate": escalated / (total or 1),
        "average_latency_ms": round(latency or 0, 3),
    }


@app.get("/tickets/queue")
def queue(db: DB) -> list[TicketOut]:
    rows = db.scalars(
        select(Ticket).where(Ticket.escalated).order_by(Ticket.created_at.desc()).limit(100)
    )
    return [TicketOut.model_validate(row) for row in rows]
