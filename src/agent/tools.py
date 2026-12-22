"""Ticket-scoped tool implementations. Never trust a model-supplied account ID."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from src.lms.service import foreclosure, last_receipt, schedule
from src.models import Loan, Waiver


@dataclass
class Tools:
    db: Session
    loan: Loan
    ticket_id: int

    def _check(self, loan_id: int) -> None:
        if self.loan.loan_id != loan_id:
            raise PermissionError("Tool outside ticket scope")

    def get_loan_summary(self, loan_id: int) -> dict:
        self._check(loan_id)
        return {
            "principal": str(self.loan.principal),
            "rate": str(self.loan.annual_interest_rate),
            "months": self.loan.tenure_months,
            "emi": str(self.loan.emi_amount),
            "outstanding": str(self.loan.outstanding_balance),
            "status": self.loan.status,
        }

    def get_emi_schedule(self, loan_id: int) -> dict:
        self._check(loan_id)
        rows = schedule(self.db, loan_id)
        return {
            "installments": [
                {
                    "due_date": r.due_date.isoformat(),
                    "due": str(r.amount_due),
                    "remaining": str(r.amount_due - r.amount_paid),
                    "status": r.status,
                }
                for r in rows
            ]
        }

    def calculate_foreclosure_quote(self, loan_id: int) -> dict:
        self._check(loan_id)
        return foreclosure(self.db, self.loan, datetime.now(UTC).date())

    def check_last_repayment(self, loan_id: int) -> dict:
        self._check(loan_id)
        last = last_receipt(self.db, loan_id)
        return (
            {"receipt": last.receipt_id, "paid": str(last.amount), "on": last.paid_date.isoformat()}
            if last
            else {"receipt": None}
        )

    def log_waiver_request(self, loan_id: int, reason: str) -> dict:
        self._check(loan_id)
        request = Waiver(loan_id=loan_id, ticket_id=self.ticket_id, reason=reason)
        self.db.add(request)
        self.db.flush()
        return {"reference": request.waiver_id, "status": request.status}


def summarize(name: str, data: dict) -> str:
    match name:
        case "get_loan_summary":
            return (
                f"Your {data['status']} loan began at INR {data['principal']} for {data['months']} months "
                f"at {data['rate']}% per year. EMI is INR {data['emi']}. Outstanding principal is INR {data['outstanding']}."
            )
        case "get_emi_schedule":
            pending = [r for r in data["installments"] if r["status"] != "paid"]
            if not pending:
                return "All scheduled instalments are paid."
            return (
                f"{len(pending)} instalment(s) remain. Next unpaid amounts by due date: "
                + ", ".join(f"INR {r['remaining']} on {r['due_date']}" for r in pending[:3])
                + "."
            )
        case "calculate_foreclosure_quote":
            return (
                f"Indicative payoff on {data['as_of']}: INR {data['total']} "
                f"(principal {data['principal']}, due interest {data['due_interest']}, fee {data['fee']})."
            )
        case "check_last_repayment":
            if data["receipt"] is None:
                return "There are no posted payments on this loan."
            return f"Last posted payment: INR {data['paid']} on {data['on']} (receipt {data['receipt']})."
        case "log_waiver_request":
            return (
                f"Waiver request W-{data['reference']} is pending review. No fee has been reversed."
            )
        case _:
            raise ValueError("Unknown tool")
