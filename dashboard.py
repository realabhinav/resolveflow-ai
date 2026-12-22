"""Streamlit operator console. All state comes from the API."""

import os

import httpx
import streamlit as st

st.set_page_config(page_title="ResolveFlow | Servicing", page_icon="↗", layout="wide")
API = os.getenv("API_URL", "http://localhost:8000")


def request(path, body=None):
    try:
        response = httpx.request(
            "POST" if body else "GET",
            API + path,
            json=body,
            headers={"X-API-Key": os.getenv("API_KEY", "")},
            timeout=25,
        )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        st.error(f"API returned {exc.response.status_code}. Check the account and request fields.")
        st.stop()
    except httpx.RequestError:
        st.error("Cannot reach the API. Wait for startup and refresh.")
        st.stop()


def currency(value):
    return f"₹{float(value):,.2f}"


with st.sidebar:
    st.title("ResolveFlow")
    st.caption("LOAN SERVICING  /  DEMO")
    people = {r["customer_id"]: r["full_name"] for r in request("/customers")}
    if not people:
        st.info("Run the seed script to load demo accounts.")
        st.stop()
    customer = st.selectbox("Customer", people, format_func=people.get)
    loans = request(f"/loans?customer_id={customer}")
    loan = st.selectbox(
        "Loan", loans + [None], format_func=lambda x: f"LN-{x:04d}" if x else "Policy only"
    )
    st.divider()
    st.caption("SYNTHETIC ACCOUNTS")
    st.write("Use fictional data only. A waiver submission goes to a reviewer.")
    st.button("Refresh ledger and metrics", width="stretch")

st.title("Support desk")
stats = st.empty()
desk, ledger, queue = st.tabs(["Resolve a ticket", "Loan ledger", "Human review"])
with desk:
    left, right = st.columns([5, 6], gap="large")
    with left:
        st.subheader("New request")
        samples = [
            "When is my next EMI due and what is my outstanding balance?",
            "Show my last payment and give me a foreclosure quote.",
            "Please waive my late fee due to a bank error.",
            "How do I update my KYC address?",
            "I suspect fraud on my loan.",
            "",
        ]
        sample = st.selectbox(
            "Start with an example", samples, format_func=lambda s: s or "Custom request"
        )
        with st.form("request"):
            query = st.text_area(
                "Customer message",
                value=sample,
                key=f"message-{samples.index(sample)}",
                height=145,
                max_chars=1500,
            )
            send = st.form_submit_button("Resolve ticket", type="primary")
        if send:
            if len(query.strip()) < 3:
                st.warning("Enter at least three characters.")
            else:
                with st.spinner("Checking policies and ledger…"):
                    st.session_state["ticket"] = request(
                        "/tickets/resolve",
                        {"customer_id": customer, "loan_id": loan, "query": query},
                    )
    with right:
        t = st.session_state.get("ticket")
        if t and (t["customer_id"], t["loan_id"]) == (customer, loan):
            st.subheader(f"Ticket #{t['ticket_id']} · {t['category']}")
            (st.warning if t["escalated"] else st.success)(t["status"].upper())
            st.caption(
                f"Confidence {float(t['confidence_score']):.0%}  ·  {t['latency_ms']:.1f} ms  ·  {t['trace']['engine']}"
            )
            st.text(t["resolution_text"])
            if t["handoff"]:
                st.json(t["handoff"])
            with st.expander("Decision and policy evidence"):
                st.json(t["trace"])
            with st.expander(f"Tool calls ({len(t['tool_calls_json'])})"):
                st.json(t["tool_calls_json"])
        else:
            st.info("Submit a request to see the decision, policy evidence and tool activity.")
with ledger:
    if loan:
        data = request(f"/loans/{loan}")
        a, b, c, d = st.columns(4)
        a.metric("Principal", currency(data["principal"]))
        b.metric("Outstanding", currency(data["outstanding_balance"]))
        c.metric("EMI", currency(data["emi_amount"]))
        d.metric("Annual rate", f"{float(data['annual_interest_rate']):g}%")
        st.caption(
            f"{data['tenure_months']} MONTHS  ·  {data['status'].upper()}  ·  ALL AMOUNTS IN INR"
        )
        st.dataframe(data["schedule"], hide_index=True, width="stretch")
    else:
        st.info("Select an account loan to inspect its schedule.")
with queue:
    st.subheader("Latest escalations across accounts")
    cases = request("/tickets/queue")
    if not cases:
        st.success("No escalations yet.")
    for case in cases:
        h = case["handoff"]
        with st.expander(f"#{case['ticket_id']} · {h['queue']} · {h['reason']}"):
            st.text(case["query"])
            st.json(h)
with stats.container():
    m = request("/tickets/metrics")
    for col, (label, value) in zip(
        st.columns(4),
        [
            ("All tickets", m["total"]),
            ("Auto-resolved", f"{m['auto_resolution_rate']:.1%}"),
            ("Escalated", f"{m['escalation_rate']:.1%}"),
            ("Avg. agent latency", f"{m['average_latency_ms']:.1f} ms"),
        ],
        strict=True,
    ):
        col.metric(label, value, border=True)
