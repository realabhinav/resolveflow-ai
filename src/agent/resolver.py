"""Resolve once per transaction. External planning precedes acquiring ledger locks."""

from datetime import UTC, datetime
from decimal import Decimal
from time import perf_counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.agent.intent import TOPICS, classify
from src.agent.provider import Plan, plan
from src.agent.tools import Tools, summarize
from src.lms.service import Missing, find_loan
from src.models import AuditLog, Customer, Loan, Ticket
from src.rag.retriever import retriever

THRESHOLD = 0.75


def resolve(db: Session, customer_id: int, loan_id: int | None, query: str) -> Ticket:
    start = perf_counter()
    intent = classify(query)
    reason = intent.risk
    if db.get(Customer, customer_id) is None:
        raise Missing("Customer not found")
    if (
        loan_id is not None
        and db.scalar(select(Loan.loan_id).filter_by(loan_id=loan_id, customer_id=customer_id))
        is None
    ):
        raise Missing("Loan not found")
    if not reason and intent.tools and loan_id is None:
        reason = "missing_loan"

    hits = []
    if not reason:
        for topic in intent.topics:
            # Expand each subquery separately to prevent long requests crowding out another intent.
            candidates = retriever().search(f"{TOPICS[topic][0]} {query}", top_k=3)
            hit = next((c for c in candidates if c.chunk.source.startswith(topic + ".md#")), None)
            if hit is None:
                reason = "missing_evidence"
                break
            hits.append(hit)
    score = 0.0 if reason else round(min(0.98, 0.70 + min(h.cosine for h in hits) * 0.55), 2)
    if score < THRESHOLD and not reason:
        reason = "low_confidence"
    decision = Plan("local", ())
    if not reason:
        decision = plan(query, intent.tools, [h.chunk.text for h in hits])
        if decision.review:
            reason = "model_review"
            score = 0.0
    escalated = reason is not None
    category = "+".join(intent.topics) or reason
    handoff = None
    if escalated:
        queue = {
            "fraud": "fraud_response",
            "legal": "legal_review",
            "unsafe": "security_review",
        }.get(reason, "servicing")
        handoff = {
            "queue": queue,
            "reason": reason,
            "topics": list(intent.topics),
            "summary": query[:240],
            "customer_id": customer_id,
            "loan_id": loan_id,
            "action": "Verify identity and review the original ticket.",
        }
    trace = {
        "engine": decision.engine,
        "topics": list(intent.topics),
        "threshold": THRESHOLD,
        "decision": reason or "supported",
        "retrieval": [
            {
                "source": h.chunk.source,
                "rrf": round(h.score, 6),
                "cosine": round(h.cosine, 4),
                "bm25": round(h.bm25, 4),
            }
            for h in hits
        ],
    }
    # Lock before inserting the ticket to keep consistent lock ordering for concurrent writes.
    loan = find_loan(db, loan_id, customer_id=customer_id) if decision.calls else None
    ticket = Ticket(
        customer_id=customer_id,
        loan_id=loan_id,
        query=query,
        category=category,
        status="escalated" if escalated else "resolved",
        resolution_text="",
        confidence_score=Decimal(str(score)),
        escalated=escalated,
        tool_calls_json=[],
        citations=[] if escalated else [h.chunk.source for h in hits],
        trace=trace,
        handoff=handoff,
        latency_ms=0.0,
        resolved_at=None if escalated else datetime.now(UTC),
    )
    db.add(ticket)
    db.flush()
    logs = [AuditLog(ticket_id=ticket.ticket_id, event="routed", details=trace)]
    calls = []
    lines = []
    if loan is not None:
        tools = Tools(db, loan, ticket.ticket_id)
        for name in decision.calls:
            args = {"loan_id": loan.loan_id}
            if name == "log_waiver_request":
                args["reason"] = query
            result = getattr(tools, name)(**args)
            lines.append(summarize(name, result))
            calls.append({"name": name, "loan_id": loan.loan_id, "result": result})
            logs.append(
                AuditLog(
                    ticket_id=ticket.ticket_id,
                    event="tool_called",
                    details={"name": name, "loan_id": loan_id},
                )
            )
    if escalated:
        lines.append(
            f"Ticket #{ticket.ticket_id} has been sent for human review. No account changes were made."
        )
        if reason == "fraud":
            lines.append(
                "Contact the verified fraud support channel immediately. Never share passwords or one-time codes."
            )
    else:
        lines.extend(f"{h.chunk.text} [{h.chunk.source}]" for h in hits)
    ticket.tool_calls_json = calls
    ticket.resolution_text = "\n\n".join(lines)
    ticket.latency_ms = round((perf_counter() - start) * 1000, 3)
    logs.append(
        AuditLog(
            ticket_id=ticket.ticket_id,
            event=ticket.status,
            details={"reason": reason, "citations": ticket.citations, "confidence": score},
        )
    )
    db.add_all(logs)
    db.flush()
    return ticket
